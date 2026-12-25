"""把 data/raw/ 的班表整理成 App 要讀的 Parquet。

這支程式只能手動執行，不會呼叫 TDX，App 也不會用到它。

用法：
    py -3.13 src/build_timetable.py

輸入（data/raw/）：
    intercity_stops_county.json         公路客運站序，用來查站牌座標與上下車限制
    intercity_schedule_county_*.json    公路客運每週班表，可能分成好幾個檔案
    city_stops.json                     市區公車站序
    city_schedule.json                  市區公車每週班表
    town_boundary/                      鄉鎮界圖資

輸出（data/timetable/）：
    stop_times.parquet        每班車在每一站的時刻，一站一列
    suspended_dates.parquet   個別班次的停駛日期，一天一列
    missing_stops.parquet     時刻中途中斷的班次與完整站序，頁面用來提醒使用者

只保留停靠彰化縣的班次，但會留下該班車的所有站牌，
因為出發地可能在縣外（例如高鐵臺中站）。

不同地方的站牌可能同名，例如芳苑與伸港都有「草湖」。相距較遠的同名站會在
站名後加上地名，寫成「草湖（芳苑鄉）」，App 查詢時才不會混在一起。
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
# 服務範圍地圖（build_spatial.py）目前只做三鄉；班表是全縣 26 個鄉鎮市
TOWNS = ["大城鄉", "芳苑鄉", "竹塘鄉"]

# 同名站牌相距超過這個距離，就當成不同地方。
# 同一站的去程、回程站牌可能相距一公里多，所以不能設得太小
SAME_STOP_METERS = 2000

# 每一組資料：站序檔、班表檔、資料來源
INTERCITY_SOURCE = "TDX 公路客運每週班表"
CITY_SOURCE = "TDX 市區公車每週班表"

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


def read_boundary(towns):
    """讀取指定鄉鎮的界線。"""
    if not BOUNDARY_FILE.exists():
        raise BuildError(f"找不到鄉鎮界圖資 {BOUNDARY_FILE}")
    boundary = gpd.read_file(BOUNDARY_FILE, encoding="utf-8")
    in_county = boundary["COUNTYNAME"] == COUNTY
    in_towns = boundary["TOWNNAME"].isin(towns)
    boundary = boundary[in_county & in_towns]
    if len(boundary) != len(towns):
        raise BuildError("鄉鎮界圖資中找不到指定的所有鄉鎮")
    return boundary


def list_county_towns():
    """從鄉鎮界圖資列出彰化縣的 26 個鄉鎮市。"""
    if not BOUNDARY_FILE.exists():
        raise BuildError(f"找不到鄉鎮界圖資 {BOUNDARY_FILE}")
    boundary = gpd.read_file(BOUNDARY_FILE, encoding="utf-8")
    return sorted(boundary.loc[boundary["COUNTYNAME"] == COUNTY, "TOWNNAME"])


def list_county_files():
    """列出全縣要用的檔案。公路客運班表可能分成好幾個檔案。"""
    paths = sorted(RAW_DIR.glob("intercity_schedule_county_*.json"))
    if len(paths) == 0:
        raise BuildError("找不到全縣的公路客運班表，請先下載第 3、4 批")
    files = [
        ("intercity_stops_county.json", path.name, INTERCITY_SOURCE) for path in paths
    ]
    files.append(("city_stops.json", "city_schedule.json", CITY_SOURCE))
    return files


def add_town(stop_table, towns):
    """用座標判斷站牌位於哪個鄉鎮；不在指定鄉鎮的留空。"""
    boundary = read_boundary(towns)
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


def number_schedules(schedule_rows):
    """替同一附屬路線、同一方向的班表列編號。

    TDX 有時把一條附屬路線拆成好幾列，TripID 各自從 1 開始，
    例如市區公車 9 路與 10 路，所以要靠編號分辨不同的班次。
    """
    counts = {}
    for schedule in schedule_rows:
        route_key = (schedule["SubRouteUID"], schedule["Direction"])
        counts[route_key] = counts.get(route_key, 0) + 1
        schedule["part"] = counts[route_key]


def make_trip_id(schedule, trip):
    """組出不會重複的班次代碼。第 2 列以後的班表列才加上編號。"""
    trip_id = f"{schedule['SubRouteUID']}-{schedule['Direction']}-{trip['TripID']}"
    if schedule["part"] > 1:
        trip_id += f"-part{schedule['part']}"
    return trip_id


def make_stop_rows(
    schedule, trip, stop_info, boarding, operators, data_date, source
):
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
                "source": source,
                "data_date": data_date,
            }
        )
    return rows


def list_shown_stops(route_stops, trip):
    """列出時刻中途中斷的班次會經過的站牌，格式為 [(站牌, 有沒有時刻), …]。

    TDX 有些班次只給前幾站的時刻，後面的站都沒有（見改善計畫 B-03）。
    最後一個有時刻的站之前，沒有時刻的站視為不停靠，不列入。
    """
    timed = {stop["StopUID"] for stop in trip["StopTimes"]}
    ordered = sorted(route_stops, key=lambda item: item["StopSequence"])
    positions = [i for i, stop in enumerate(ordered) if stop["StopUID"] in timed]
    if not positions:
        return []
    shown = []
    for index, stop in enumerate(ordered):
        has_time = stop["StopUID"] in timed
        if has_time or index > positions[-1]:
            shown.append((stop, has_time))
    return shown


def make_missing_rows(schedule, trip, route_stops, stop_info, operators, data_date, source):
    """班次缺少縣內站牌的時刻時，把完整站序拆成一站一列；沒有缺漏時回傳空的清單。"""
    shown = list_shown_stops(route_stops, trip)
    if not any(
        not has_time and stop_info[stop["StopUID"]]["town"] for stop, has_time in shown
    ):
        return []

    first = min(trip["StopTimes"], key=lambda item: item["StopSequence"])
    start_time = first["DepartureTime"]
    # 6919 的起站時刻是 00:00，很可能是佔位值，不當成真的發車時刻
    if start_time == "00:00":
        start_time = None
    service_days = {
        column: trip["ServiceDay"][name] == 1 for name, column in WEEKDAYS.items()
    }
    rows = []
    for index, (stop, has_time) in enumerate(shown):
        info = stop_info[stop["StopUID"]]
        rows.append(
            {
                "trip_id": make_trip_id(schedule, trip),
                "route_name": schedule["RouteName"]["Zh_tw"],
                "sub_route_name": schedule["SubRouteName"]["Zh_tw"],
                "operator": operators.get((schedule["SubRouteUID"], schedule["Direction"])),
                "start_stop": first["StopName"]["Zh_tw"],
                "start_time": start_time,
                "stop_sequence": index + 1,
                "stop_uid": stop["StopUID"],
                "stop_name": stop["StopName"]["Zh_tw"],
                "town": info["town"],
                "lat": info["lat"],
                "lon": info["lon"],
                "boarding": BOARDING_NAMES.get(stop["StopBoarding"]),
                "has_time": has_time,
                **service_days,
                "source": source,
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


def build_one_source(stops_name, schedule_name, source, towns):
    """整理一組站序檔與班表檔，只保留停靠指定鄉鎮的班次。

    回傳時刻、停駛日期，以及缺少縣內時刻的班次。
    """
    stops_file = read_raw(stops_name)
    schedule_file = read_raw(schedule_name)
    data_date = date.fromisoformat(schedule_file["downloaded_at"][:10])

    stop_info = add_town(get_stop_table(stops_file["rows"]), towns)
    boarding, operators = get_boarding_and_operators(stops_file["rows"])

    route_stops = {
        (route["SubRouteUID"], route["Direction"]): route["Stops"]
        for route in stops_file["rows"]
    }

    number_schedules(schedule_file["rows"])
    stop_rows = []
    suspended_rows = []
    missing_rows = []
    for schedule in schedule_file["rows"]:
        stops = route_stops.get((schedule["SubRouteUID"], schedule["Direction"]), [])
        for trip in schedule.get("Timetables") or []:
            # 要在下面的篩選之前檢查，因為有些班次連一個縣內時刻都沒有
            missing_rows += make_missing_rows(
                schedule, trip, stops, stop_info, operators, data_date, source
            )
            # 只有 1 站的班次無法搭乘，可能是 TDX 資料不完整
            if len(trip["StopTimes"]) < 2:
                continue
            stop_towns = [
                stop_info.get(stop["StopUID"], {}).get("town")
                for stop in trip["StopTimes"]
            ]
            if not any(stop_towns):
                continue
            stop_rows += make_stop_rows(
                schedule, trip, stop_info, boarding, operators, data_date, source
            )
            suspended_rows += make_suspended_rows(schedule, trip)
    return stop_rows, suspended_rows, missing_rows


def find_places(stops):
    """查出每個站牌所在的地名。縣內只寫鄉鎮市，縣外加上縣市。"""
    boundary = gpd.read_file(BOUNDARY_FILE, encoding="utf-8")
    points = gpd.GeoDataFrame(
        stops, geometry=gpd.points_from_xy(stops["lon"], stops["lat"]), crs=boundary.crs
    )
    joined = gpd.sjoin(
        points,
        boundary[["COUNTYNAME", "TOWNNAME", "geometry"]],
        how="left",
        predicate="within",
    )
    names = []
    for row in joined.itertuples():
        if not isinstance(row.TOWNNAME, str):
            names.append("縣外")
        elif row.COUNTYNAME == COUNTY:
            names.append(row.TOWNNAME)
        else:
            names.append(row.COUNTYNAME + row.TOWNNAME)
    joined["place"] = names
    # 換成以公尺為單位的座標，才能計算距離
    return joined.to_crs(3826)


def split_by_distance(points):
    """把站牌依距離分組，相距 SAME_STOP_METERS 以內的算同一組。"""
    merged = points.buffer(SAME_STOP_METERS / 2).union_all()
    shapes = list(getattr(merged, "geoms", [merged]))
    return [points[points.within(shape)] for shape in shapes]


def make_stop_labels(stop_times):
    """替相距較遠的同名站取不同的名稱，回傳 {站牌代碼: 新站名}。"""
    columns = ["stop_uid", "stop_name", "lat", "lon"]
    points = find_places(stop_times[columns].drop_duplicates("stop_uid"))
    routes = stop_times.groupby("stop_uid")["route_name"].agg(set)

    labels = {}
    for name, same_name in points.groupby("stop_name"):
        groups = split_by_distance(same_name)
        if len(groups) == 1:
            continue
        places = ["、".join(sorted(set(group["place"]))) for group in groups]
        for group, place in zip(groups, places):
            label = place
            # 同一個鄉鎮有兩處同名站時，再加上路線才分得出來
            if places.count(place) > 1:
                names = set().union(*(routes[uid] for uid in group["stop_uid"]))
                label += "，" + "、".join(sorted(names))
            for uid in group["stop_uid"]:
                labels[uid] = f"{name}（{label}）"
        used = {labels[group["stop_uid"].iloc[0]] for group in groups}
        if len(used) != len(groups):
            raise BuildError(f"同名站「{name}」加上地名後仍無法分辨")
    return labels


def rename_stops(stop_times):
    """套用新站名，沒有改名的維持原樣。"""
    labels = make_stop_labels(stop_times)
    new_names = stop_times["stop_uid"].map(labels)
    stop_times["stop_name"] = new_names.fillna(stop_times["stop_name"])
    return stop_times


def rename_missing_stops(missing, stop_times):
    """讓缺漏清單的站名與班表一致，例如「草湖」要寫成「草湖（伸港鄉）」。

    stop_times 必須是加註地名之前的班表。班表中有同一個站牌時直接用它的站名；
    沒有時，找附近的同名站；同名站都太遠時，自己加上地名。
    """
    columns = ["stop_uid", "stop_name", "lat", "lon"]
    known = find_places(stop_times[columns].drop_duplicates("stop_uid"))
    labels = make_stop_labels(stop_times)
    names = {row.stop_uid: labels.get(row.stop_uid, row.stop_name) for row in known.itertuples()}

    for row in find_places(missing[columns].drop_duplicates("stop_uid")).itertuples():
        if row.stop_uid in names:
            continue
        same_name = known[known["stop_name"] == row.stop_name]
        if len(same_name) == 0:
            names[row.stop_uid] = row.stop_name
            continue
        distances = same_name.distance(row.geometry)
        nearest = same_name.loc[distances.idxmin(), "stop_uid"]
        if distances.min() <= SAME_STOP_METERS:
            names[row.stop_uid] = names[nearest]
        else:
            names[row.stop_uid] = f"{row.stop_name}（{row.place}）"
    missing["stop_name"] = missing["stop_uid"].map(names)
    return missing


def build_tables(files, towns):
    """整理出班次時刻表、停駛日期表與缺漏清單。"""
    stop_rows = []
    suspended_rows = []
    missing_rows = []
    for stops_name, schedule_name, source in files:
        new_stops, new_suspended, new_missing = build_one_source(
            stops_name, schedule_name, source, towns
        )
        stop_rows += new_stops
        suspended_rows += new_suspended
        missing_rows += new_missing

    stop_times = pd.DataFrame(stop_rows)
    if not missing_rows:
        raise BuildError("沒有找到任何缺漏班次，與已知情形不符，請先確認原始檔")
    missing = rename_missing_stops(pd.DataFrame(missing_rows), stop_times)
    stop_times = rename_stops(stop_times)
    suspended = pd.DataFrame(suspended_rows, columns=["trip_id", "date", "reason"])
    return stop_times, suspended, missing


def check_tables(stop_times, towns):
    """存檔前檢查，不符合就停止，避免覆蓋可用的舊檔。"""
    if len(stop_times) == 0:
        raise BuildError("沒有任何停靠指定鄉鎮的班次")
    missing_towns = set(towns) - set(stop_times["town"].dropna())
    if missing_towns:
        raise BuildError(f"這些鄉鎮沒有班次：{missing_towns}")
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


def print_summary(stop_times, suspended, missing):
    """列出各鄉鎮的路線、站名數與班次數。"""
    print(f"班次 {stop_times['trip_id'].nunique()} 班，時刻 {len(stop_times)} 筆")
    print(f"停駛日期 {len(suspended)} 筆")
    print(f"缺少縣內時刻的班次 {missing['trip_id'].nunique()} 班")
    print(f"沒有上下車資訊的時刻 {stop_times['boarding'].isna().sum()} 筆")
    for town, rows in stop_times.groupby("town"):
        routes = "、".join(sorted(rows["route_name"].unique()))
        print(
            f"{town}：{rows['stop_name'].nunique()} 個站名，"
            f"{rows['trip_id'].nunique()} 班，路線 {routes}"
        )


def main():
    try:
        towns = list_county_towns()
        stop_times, suspended, missing = build_tables(list_county_files(), towns)
        check_tables(stop_times, towns)
        save_parquet(stop_times, "stop_times.parquet", ["trip_id", "stop_sequence"])
        save_parquet(suspended, "suspended_dates.parquet", ["trip_id", "date"])
        save_parquet(missing, "missing_stops.parquet", ["trip_id", "stop_sequence"])
    except BuildError as error:
        print(f"整理失敗，已停止。原因：{error}")
        return 1
    print_summary(stop_times, suspended, missing)
    return 0


if __name__ == "__main__":
    sys.exit(main())
