"""計算三鄉有多少土地在公車站牌的服務範圍內，並存成 App 要讀的檔案。

這支程式只能手動執行，不會呼叫 TDX，App 也不會用到它。

用法：
    py -3.13 src/build_spatial.py

輸入（data/raw/）：
    intercity_stops.json      路線站序，用來查站牌座標
    intercity_schedule.json   每週班表
    town_boundary/            鄉鎮界圖資

輸出（data/spatial/）：
    service_area.parquet      各鄉在不同日型、時段的服務面積與比例
    stops.parquet             三鄉與鄰近 500 公尺內的站牌
    map_layers.geojson        畫地圖用的鄉鎮界與服務範圍（經緯度）

服務範圍是以站牌為中心、半徑 500 公尺的直線距離，不是實際步行路線。
"""

import json
import sys
from datetime import date

import duckdb
import geopandas as gpd
import pandas as pd

from build_timetable import (
    BOUNDARY_FILE,
    COUNTY,
    PROJECT_DIR,
    TOWNS,
    BuildError,
    read_raw,
    to_minutes,
)

OUTPUT_DIR = PROJECT_DIR / "data" / "spatial"

# 兩個分析門檻，要調整時改這裡再重新執行
BUFFER_METERS = 500
EVENING_START = "19:00"

# 每種日型用一天代表。2026-12-25 的班表中，週一到週五的服務範圍相同
DAY_TYPES = {"平日": "Wednesday", "假日": "Sunday"}
PERIOD_ALL_DAY = "全天"
PERIOD_EVENING = "入夜後"

# 彰化縣 114 年 12 月人口速報的面積（平方公里）。
# 圖資中芳苑、大城的面積比官方大很多，推測包含潮間帶或海域，
# 所以計算比例時用官方面積當分母。
OFFICIAL_KM2 = {"大城鄉": 63.74, "芳苑鄉": 91.38, "竹塘鄉": 42.17}

# 以公尺為單位的臺灣投影座標，計算距離與面積時使用
METER_CRS = 3826
# 網頁地圖使用的經緯度
MAP_CRS = 4326

# 地圖用的圖形簡化到 20 公尺，縮小檔案；面積用簡化前的圖形計算
SIMPLIFY_METERS = 20


def read_towns():
    """讀取三鄉的鄉鎮界，轉成以公尺為單位。"""
    if not BOUNDARY_FILE.exists():
        raise BuildError(f"找不到鄉鎮界圖資 {BOUNDARY_FILE}")
    boundary = gpd.read_file(BOUNDARY_FILE, encoding="utf-8")
    in_county = boundary["COUNTYNAME"] == COUNTY
    in_towns = boundary["TOWNNAME"].isin(TOWNS)
    towns = boundary[in_county & in_towns][["TOWNNAME", "geometry"]]
    if len(towns) != len(TOWNS):
        raise BuildError("鄉鎮界圖資中找不到完整的三鄉")
    towns = towns.rename(columns={"TOWNNAME": "town"})
    return towns.to_crs(METER_CRS).reset_index(drop=True)


def find_served_stops(schedule_rows, weekday, start_minutes):
    """找出某個星期幾，在指定分鐘數以後仍有車停靠的站牌。"""
    served = set()
    for schedule in schedule_rows:
        for trip in schedule.get("Timetables") or []:
            if trip["ServiceDay"][weekday] != 1:
                continue
            stop_times = sorted(
                trip["StopTimes"], key=lambda item: item["StopSequence"]
            )
            previous_minutes = -1
            for stop in stop_times:
                minutes = to_minutes(stop["DepartureTime"])
                # 時刻比前一站早，代表已經過了午夜
                while minutes < previous_minutes:
                    minutes += 24 * 60
                previous_minutes = minutes
                if minutes >= start_minutes:
                    served.add(stop["StopUID"])
    return served


def make_stop_table(route_rows, towns):
    """列出三鄉與鄰近範圍內的站牌。鄉界外的站牌也會服務界內的居民。"""
    stops = {}
    for route in route_rows:
        for stop in route["Stops"]:
            stops[stop["StopUID"]] = {
                "stop_uid": stop["StopUID"],
                "stop_name": stop["StopName"]["Zh_tw"],
                "lat": stop["StopPosition"]["PositionLat"],
                "lon": stop["StopPosition"]["PositionLon"],
            }
    table = pd.DataFrame(list(stops.values()))
    points = gpd.points_from_xy(table["lon"], table["lat"])
    table = gpd.GeoDataFrame(table, geometry=points, crs=MAP_CRS).to_crs(METER_CRS)

    nearby = towns.union_all().buffer(BUFFER_METERS)
    table = table[table.within(nearby)].reset_index(drop=True)

    # 標出站牌所在的鄉，在三鄉以外的留空
    table["town"] = None
    for town in towns.itertuples():
        table.loc[table.within(town.geometry), "town"] = town.town
    return table


def make_service_shape(stops):
    """把每個站牌的環域合併成一個圖形，重疊的部分只算一次。"""
    return stops.buffer(BUFFER_METERS, quad_segs=32).union_all()


def measure_towns(towns, stops, day_type, period):
    """計算各鄉的服務面積，回傳數字與地圖圖形。"""
    service_shape = make_service_shape(stops)
    rows = []
    shapes = []
    for town in towns.itertuples():
        covered = town.geometry.intersection(service_shape)
        covered_km2 = covered.area / 1_000_000
        official_km2 = OFFICIAL_KM2[town.town]
        rows.append(
            {
                "town": town.town,
                "day_type": day_type,
                "period": period,
                "stop_count": int((stops["town"] == town.town).sum()),
                "covered_km2": round(covered_km2, 3),
                "official_km2": official_km2,
                "boundary_km2": round(town.geometry.area / 1_000_000, 3),
                "covered_ratio": round(covered_km2 / official_km2, 4),
            }
        )
        shapes.append(
            {
                "layer": "服務範圍",
                "town": town.town,
                "day_type": day_type,
                "period": period,
                "geometry": covered,
            }
        )
    return rows, shapes


def build_all():
    """整理出服務面積、站牌與地圖圖層。"""
    stops_file = read_raw("intercity_stops.json")
    schedule_file = read_raw("intercity_schedule.json")
    data_date = date.fromisoformat(schedule_file["downloaded_at"][:10])

    towns = read_towns()
    stops = make_stop_table(stops_file["rows"], towns)
    periods = {PERIOD_ALL_DAY: 0, PERIOD_EVENING: to_minutes(EVENING_START)}

    area_rows = []
    shapes = [
        {"layer": "鄉鎮界", "town": town.town, "geometry": town.geometry}
        for town in towns.itertuples()
    ]
    for day_type, weekday in DAY_TYPES.items():
        for period, start_minutes in periods.items():
            served = find_served_stops(schedule_file["rows"], weekday, start_minutes)
            is_served = stops["stop_uid"].isin(served)
            # 例如「平日全天」「假日入夜後」，記錄每個站牌有沒有車
            stops[day_type + period] = is_served
            rows, new_shapes = measure_towns(
                towns, stops[is_served], day_type, period
            )
            area_rows += rows
            shapes += new_shapes

    areas = pd.DataFrame(area_rows)
    for table in (areas, stops):
        table["buffer_meters"] = BUFFER_METERS
        table["evening_start"] = EVENING_START
        table["data_date"] = data_date
    layers = gpd.GeoDataFrame(shapes, geometry="geometry", crs=METER_CRS)
    return areas, stops.drop(columns="geometry"), layers


def check_areas(areas):
    """存檔前檢查，不符合就停止，避免覆蓋可用的舊檔。"""
    if not (areas["covered_km2"] > 0).all():
        raise BuildError("有鄉鎮的服務面積是 0，請先確認班表與圖資")
    if not (areas["covered_ratio"] <= 1).all():
        raise BuildError("服務比例超過 100%，請先確認面積")
    table = areas.pivot(
        index=["town", "day_type"], columns="period", values="covered_km2"
    )
    if not (table[PERIOD_EVENING] <= table[PERIOD_ALL_DAY]).all():
        raise BuildError("入夜後的服務面積大於全天，計算有誤")


def save_parquet(table, file_name):
    """先寫到暫存檔，成功後才取代舊檔。"""
    temporary = OUTPUT_DIR / (file_name + ".tmp")
    with duckdb.connect() as connection:
        relation = connection.from_df(table)
        relation = relation.project("* REPLACE (data_date::DATE AS data_date)")
        relation.write_parquet(str(temporary))
    temporary.replace(OUTPUT_DIR / file_name)


def save_layers(layers, file_name):
    """簡化圖形並轉成經緯度，存成 GeoJSON。"""
    simplified = layers.copy()
    simplified["geometry"] = layers.simplify(SIMPLIFY_METERS)
    simplified = simplified.to_crs(MAP_CRS)
    # 小數 5 位約等於 1 公尺，地圖顯示已經足夠
    simplified["geometry"] = simplified.set_precision(0.00001)
    content = json.loads(simplified.to_json(drop_id=True))
    temporary = OUTPUT_DIR / (file_name + ".tmp")
    temporary.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    temporary.replace(OUTPUT_DIR / file_name)


def print_summary(areas, stops):
    """列出各鄉的結果。"""
    print(f"三鄉與鄰近 {BUFFER_METERS} 公尺內的站牌：{len(stops)} 個")
    for row in areas.itertuples():
        print(
            f"{row.town} {row.day_type}{row.period}：{row.stop_count} 個站牌，"
            f"{row.covered_km2:.2f} 平方公里，占官方面積 {row.covered_ratio:.1%}"
        )


def main():
    try:
        areas, stops, layers = build_all()
        check_areas(areas)
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        save_parquet(areas, "service_area.parquet")
        save_parquet(stops, "stops.parquet")
        save_layers(layers, "map_layers.geojson")
    except BuildError as error:
        print(f"計算失敗，已停止。原因：{error}")
        return 1
    print_summary(areas, stops)
    return 0


if __name__ == "__main__":
    sys.exit(main())
