"""把 data/raw/ 的公路客運班表整理成 App 要讀的 Parquet。

這支程式只能手動執行，不會呼叫 TDX，App 也不會用到它。

用法：
    py -3.13 src/build_timetable.py

輸入（data/raw/）：
    intercity_stops.json      路線站序，用來查站牌座標與上下車限制
    intercity_schedule.json   每週班表
    town_boundary/            鄉鎮界圖資

輸出（data/timetable/）：
    stop_times.parquet        每班車在每一站的時刻，一站一列
    suspended_dates.parquet   個別班次的停駛日期，一天一列

只保留停靠大城、芳苑、竹塘的班次，但會留下該班車的所有站牌，
因為出發地可能在三鄉以外（例如高鐵臺中站）。
"""

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import duckdb
import geopandas as gpd
import pandas as pd

PROJECT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_DIR / "data" / "raw"
OUTPUT_DIR = PROJECT_DIR / "data" / "timetable"
BOUNDARY_FILE = RAW_DIR / "town_boundary" / "TOWN_MOI_1140318.shp"

COUNTY = "彰化縣"
TOWNS = ["大城鄉", "芳苑鄉", "竹塘鄉"]

WEEKDAYS = {
    "Monday": "mon",
    "Tuesday": "tue",
    "Wednesday": "wed",
    "Thursday": "thu",
    "Friday": "fri",
    "Saturday": "sat",
    "Sunday": "sun",
}

# TDX 把這些日期的 ServiceStatus 寫成 0（正常營運），與說明文字矛盾。
# 比對 2026-12-25 的每日時刻表後，判斷應視為停駛（見改善計畫 F-02）。
SUSPENDED_DESCRIPTIONS = ["國定假日停駛", "未營運"]

# 上下車限制：TDX 的 StopBoarding
BOARDING_NAMES = {-1: "只可下車", 0: "可上下車", 1: "只可上車"}


class BuildError(Exception):
    """資料不符合預期，訊息會直接顯示給使用者。"""


def read_raw(file_name):
    """讀取 download_timetable.py 存下的檔案。"""
    path = RAW_DIR / file_name
    if not path.exists():
        raise BuildError(f"找不到 {path}，請先下載班表")
    return json.loads(path.read_text(encoding="utf-8"))


def get_stop_table(route_rows):
    """列出所有站牌與座標，每個站牌一列。"""
    stops = {}
    for route in route_rows:
        for stop in route["Stops"]:
            stops[stop["StopUID"]] = {
                "stop_uid": stop["StopUID"],
                "lat": stop["StopPosition"]["PositionLat"],
                "lon": stop["StopPosition"]["PositionLon"],
            }
    return pd.DataFrame(list(stops.values()))


def add_town(stop_table):
    """用座標判斷站牌位於三鄉中的哪一鄉；不在三鄉的留空。"""
    if not BOUNDARY_FILE.exists():
        raise BuildError(f"找不到鄉鎮界圖資 {BOUNDARY_FILE}")
    boundary = gpd.read_file(BOUNDARY_FILE, encoding="utf-8")
    in_county = boundary["COUNTYNAME"] == COUNTY
    in_towns = boundary["TOWNNAME"].isin(TOWNS)
    boundary = boundary[in_county & in_towns]
    if len(boundary) != len(TOWNS):
        raise BuildError("鄉鎮界圖資中找不到完整的三鄉")

    # 站牌座標視為與圖資相同的 TWD97 經緯度
    points = gpd.points_from_xy(stop_table["lon"], stop_table["lat"])
    stops = gpd.GeoDataFrame(stop_table, geometry=points, crs=boundary.crs)
    joined = gpd.sjoin(
        stops, boundary[["TOWNNAME", "geometry"]], how="left", predicate="within"
    )
    return {
        row.stop_uid: {
            "lat": row.lat,
            "lon": row.lon,
            "town": row.TOWNNAME if isinstance(row.TOWNNAME, str) else None,
        }
        for row in joined.itertuples()
    }


def get_boarding_and_operators(route_rows):
    """整理每條附屬路線的上下車限制與業者名稱。"""
    boarding = {}
    operators = {}
    for route in route_rows:
        route_key = (route["SubRouteUID"], route["Direction"])
        names = [item["OperatorName"]["Zh_tw"] for item in route["Operators"]]
        operators[route_key] = "、".join(names)
        for stop in route["Stops"]:
            boarding[(*route_key, stop["StopUID"])] = stop["StopBoarding"]
    return boarding, operators


def to_minutes(text):
    """把 HH:MM 換成從 00:00 起算的分鐘數。"""
    hours, minutes = text.split(":")[:2]
    return int(hours) * 60 + int(minutes)


def make_trip_id(schedule, trip):
    """組出不會重複的班次代碼。TDX 的 TripID 只在同一附屬路線內不重複。"""
    return f"{schedule['SubRouteUID']}-{schedule['Direction']}-{trip['TripID']}"


def make_stop_rows(schedule, trip, stop_info, boarding, operators, data_date):
    """把一班車拆成一站一列。"""
    route_key = (schedule["SubRouteUID"], schedule["Direction"])
    stop_times = sorted(trip["StopTimes"], key=lambda item: item["StopSequence"])
    service_days = {
        column: trip["ServiceDay"][name] == 1 for name, column in WEEKDAYS.items()
    }

    rows = []
    previous_minutes = -1
    day_offset = 0
    for index, stop in enumerate(stop_times):
        minutes = to_minutes(stop["DepartureTime"]) + day_offset
        # 時刻比前一站早，代表已經過了午夜
        if minutes < previous_minutes:
            minutes += 24 * 60
            day_offset += 24 * 60
        previous_minutes = minutes

        stop_uid = stop["StopUID"]
        info = stop_info.get(stop_uid)
        if info is None:
            raise BuildError(f"站牌 {stop_uid} 沒有座標")
        boarding_code = boarding.get((*route_key, stop_uid))
        rows.append(
            {
                "trip_id": make_trip_id(schedule, trip),
                "route_name": schedule["RouteName"]["Zh_tw"],
                "sub_route_name": schedule["SubRouteName"]["Zh_tw"],
                "direction": schedule["Direction"],
                "operator": operators.get(route_key),
                "destination": stop_times[-1]["StopName"]["Zh_tw"],
                "stop_sequence": stop["StopSequence"],
                "stop_uid": stop_uid,
                "stop_name": stop["StopName"]["Zh_tw"],
                "town": info["town"],
                "lat": info["lat"],
                "lon": info["lon"],
                "boarding": BOARDING_NAMES.get(boarding_code),
                "departure_time": stop["DepartureTime"],
                # 跨午夜後會大於 1440，方便直接比較先後
                "departure_minutes": minutes,
                # TDX 每日時刻表顯示，只有第一站是表訂時刻
                "time_type": "表訂" if index == 0 else "推估",
                **service_days,
                "source": "TDX 公路客運每週班表",
                "data_date": data_date,
            }
        )
    return rows


def list_dates(special_day):
    """列出一筆特殊營運日包含的所有日期。"""
    dates = [date.fromisoformat(text) for text in special_day.get("Dates") or []]
    period = special_day.get("DatePeriod")
    if period:
        current = date.fromisoformat(period["StartDate"])
        end = date.fromisoformat(period["EndDate"])
        while current <= end:
            dates.append(current)
            current += timedelta(days=1)
    return dates


def make_suspended_rows(schedule, trip):
    """列出一班車的停駛日期，同一天只留一列。"""
    reasons = {}
    for special_day in trip.get("SpecialDays") or []:
        description = special_day.get("Description")
        if description not in SUSPENDED_DESCRIPTIONS:
            raise BuildError(f"沒看過的特殊營運日說明：{description}，請先確認意義")
        for day in list_dates(special_day):
            reasons.setdefault(day, description)
    trip_id = make_trip_id(schedule, trip)
    return [
        {"trip_id": trip_id, "date": day, "reason": reason}
        for day, reason in sorted(reasons.items())
    ]


def build_tables():
    """整理出班次時刻表與停駛日期表。"""
    stops_file = read_raw("intercity_stops.json")
    schedule_file = read_raw("intercity_schedule.json")
    data_date = date.fromisoformat(schedule_file["downloaded_at"][:10])

    stop_info = add_town(get_stop_table(stops_file["rows"]))
    boarding, operators = get_boarding_and_operators(stops_file["rows"])

    stop_rows = []
    suspended_rows = []
    for schedule in schedule_file["rows"]:
        for trip in schedule.get("Timetables") or []:
            towns = [
                stop_info.get(stop["StopUID"], {}).get("town")
                for stop in trip["StopTimes"]
            ]
            if not any(towns):
                continue
            stop_rows += make_stop_rows(
                schedule, trip, stop_info, boarding, operators, data_date
            )
            suspended_rows += make_suspended_rows(schedule, trip)

    stop_times = pd.DataFrame(stop_rows)
    suspended = pd.DataFrame(suspended_rows, columns=["trip_id", "date", "reason"])
    return stop_times, suspended


def check_tables(stop_times):
    """存檔前檢查，不符合就停止，避免覆蓋可用的舊檔。"""
    if len(stop_times) == 0:
        raise BuildError("沒有任何停靠三鄉的班次")
    missing_towns = set(TOWNS) - set(stop_times["town"].dropna())
    if missing_towns:
        raise BuildError(f"這些鄉沒有班次：{missing_towns}")
    if stop_times.duplicated(["trip_id", "stop_sequence"]).any():
        raise BuildError("同一班車有重複的站序")
    # 上下車限制允許空白，其餘欄位都要有值
    required = stop_times.drop(columns=["town", "boarding"])
    if required.isna().any().any():
        raise BuildError("有必填欄位是空的")


def save_parquet(table, file_name, sort_columns):
    """先寫到暫存檔，成功後才取代舊檔。"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    temporary = OUTPUT_DIR / (file_name + ".tmp")
    sorted_table = table.sort_values(sort_columns)
    with duckdb.connect() as connection:
        relation = connection.from_df(sorted_table)
        if file_name == "suspended_dates.parquet":
            relation = relation.project(
                "trip_id::VARCHAR AS trip_id, date::DATE AS date,"
                " reason::VARCHAR AS reason"
            )
        else:
            relation = relation.project("* REPLACE (data_date::DATE AS data_date)")
        relation.write_parquet(str(temporary))
    temporary.replace(OUTPUT_DIR / file_name)


def print_summary(stop_times, suspended):
    """列出三鄉各自的路線、站名數與班次數。"""
    print(f"班次 {stop_times['trip_id'].nunique()} 班，時刻 {len(stop_times)} 筆")
    print(f"停駛日期 {len(suspended)} 筆")
    print(f"沒有上下車資訊的時刻 {stop_times['boarding'].isna().sum()} 筆")
    for town, rows in stop_times.groupby("town"):
        routes = "、".join(sorted(rows["route_name"].unique()))
        print(
            f"{town}：{rows['stop_name'].nunique()} 個站名，"
            f"{rows['trip_id'].nunique()} 班，路線 {routes}"
        )


def main():
    try:
        stop_times, suspended = build_tables()
        check_tables(stop_times)
        save_parquet(stop_times, "stop_times.parquet", ["trip_id", "stop_sequence"])
        save_parquet(suspended, "suspended_dates.parquet", ["trip_id", "date"])
    except BuildError as error:
        print(f"整理失敗，已停止。原因：{error}")
        return 1
    print_summary(stop_times, suspended)
    return 0


if __name__ == "__main__":
    sys.exit(main())
