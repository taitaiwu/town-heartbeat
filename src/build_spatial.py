"""計算彰化縣 26 個鄉鎮市有多少土地在公車站牌的服務範圍內，並存成 App 要讀的檔案。

這支程式只能手動執行，不會呼叫 TDX，App 也不會用到它。

用法：
    py -3.13 src/build_spatial.py

更新班表時，要先執行 src/build_timetable.py，再執行這支程式。

輸入：
    data/raw/intercity_stops_county.json    公路客運站序，用來查站牌座標
    data/raw/city_stops.json                市區公車站序
    data/raw/town_boundary/                 鄉鎮界圖資
    data/timetable/                         整理好的班表，和 App 查詢用的是同一份

輸出（data/spatial/）：
    service_area.parquet      各鄉在不同日型、時段的服務面積與比例
    stops.parquet             全縣與鄰近 500 公尺內的站牌
    map_layers.geojson        畫地圖用的鄉鎮界與服務範圍（經緯度）

服務範圍是以站牌為中心、半徑 500 公尺的直線距離，不是實際步行路線。
"""

import json
import sys

import duckdb
import geopandas as gpd
import pandas as pd

from build_timetable import (
    PROJECT_DIR,
    BuildError,
    list_county_towns,
    read_boundary,
    read_raw,
    to_minutes,
)

OUTPUT_DIR = PROJECT_DIR / "data" / "spatial"
TIMETABLE_DIR = PROJECT_DIR / "data" / "timetable"
STOP_FILES = ["intercity_stops_county.json", "city_stops.json"]

# 兩個分析門檻，要調整時改這裡再重新執行
BUFFER_METERS = 500
EVENING_START = "19:00"

# 每種日型用一天代表，值是班表的欄位名稱。2026-12-25 的班表中，全縣二千多個站牌裡，
# 週五比週三多 5 個有車的站，週六比週日多 25 個有車的站，差異很小
DAY_TYPES = {"平日": "wed", "假日": "sun"}
PERIOD_ALL_DAY = "全天"
PERIOD_EVENING = "入夜後"

# 彰化縣 114 年 12 月人口速報的面積（平方公里）。
# 圖資中芳苑、大城、鹿港、伸港等沿海鄉鎮的面積比官方大很多，推測包含潮間帶或海域，
# 所以計算比例時用官方面積當分母。
OFFICIAL_KM2 = {
    "彰化市": 65.69, "員林市": 40.04, "鹿港鎮": 39.46, "和美鎮": 39.93, "北斗鎮": 19.25,
    "溪湖鎮": 32.06, "田中鎮": 34.61, "二林鎮": 92.85, "線西鄉": 18.09, "伸港鄉": 22.33,
    "福興鄉": 49.89, "秀水鄉": 29.34, "花壇鄉": 36.35, "芬園鄉": 38.02, "大村鄉": 30.78,
    "埔鹽鄉": 38.61, "埔心鄉": 20.95, "永靖鄉": 20.64, "社頭鄉": 36.14, "二水鄉": 29.44,
    "田尾鄉": 24.04, "埤頭鄉": 42.75, "芳苑鄉": 91.38, "大城鄉": 63.74, "竹塘鄉": 42.17,
    "溪州鄉": 75.83,
}

# 以公尺為單位的臺灣投影座標，計算距離與面積時使用
METER_CRS = 3826
# 網頁地圖使用的經緯度
MAP_CRS = 4326

# 地圖用的圖形簡化到 20 公尺，縮小檔案；面積用簡化前的圖形計算
SIMPLIFY_METERS = 20


def read_towns():
    """讀取全縣 26 個鄉鎮市的界線，轉成以公尺為單位。"""
    boundary = read_boundary(list_county_towns())
    towns = boundary[["TOWNNAME", "geometry"]].rename(columns={"TOWNNAME": "town"})
    return towns.to_crs(METER_CRS).reset_index(drop=True)


def open_timetable(folder):
    """把整理好的班表讀進記憶體，方便用 SQL 查詢。"""
    connection = duckdb.connect()
    for name in ("stop_times", "missing_stops"):
        path = folder / f"{name}.parquet"
        if not path.exists():
            raise BuildError(f"找不到 {path}，請先執行 src/build_timetable.py")
        connection.execute(f"CREATE TABLE {name} AS SELECT * FROM read_parquet(?)", [str(path)])
    return connection


def find_served_stops(connection, weekday, start_minutes):
    """找出某個星期幾，在指定分鐘數以後仍有車停靠的站牌。weekday 是欄位名稱，例如 wed。

    有些班次缺少後面幾站的時刻，但站序顯示會停靠（B-03）。它們到站的時間一定
    晚於起站發車時刻，所以起站在指定時間以後發車才算；其餘無法確定的不算。
    """
    start_time = f"{start_minutes // 60:02d}:{start_minutes % 60:02d}"
    rows = connection.execute(
        f"""
        SELECT stop_uid FROM stop_times
        WHERE {weekday} AND departure_minutes >= ?
        UNION
        SELECT stop_uid FROM missing_stops
        WHERE {weekday} AND NOT has_time AND coalesce(start_time, '00:00') >= ?
        """,
        [start_minutes, start_time],
    ).fetchall()
    return {row[0] for row in rows}


def make_stop_table(route_rows, towns):
    """列出全縣與鄰近範圍內的站牌。縣界外的站牌也會服務界內的居民。"""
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

    # 標出站牌所在的鄉鎮市，在縣外的留空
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
    route_rows = []
    for file_name in STOP_FILES:
        route_rows += read_raw(file_name)["rows"]

    towns = read_towns()
    stops = make_stop_table(route_rows, towns)
    connection = open_timetable(TIMETABLE_DIR)
    # 公路客運與市區公車的日期不同時，用較舊的一天，和 App 相同
    data_date = connection.execute("SELECT min(data_date) FROM stop_times").fetchone()[0]
    periods = {PERIOD_ALL_DAY: 0, PERIOD_EVENING: to_minutes(EVENING_START)}

    area_rows = []
    shapes = [
        {"layer": "鄉鎮界", "town": town.town, "geometry": town.geometry}
        for town in towns.itertuples()
    ]
    for day_type, weekday in DAY_TYPES.items():
        for period, start_minutes in periods.items():
            served = find_served_stops(connection, weekday, start_minutes)
            is_served = stops["stop_uid"].isin(served)
            # 例如「平日全天」「假日入夜後」，記錄每個站牌有沒有車
            stops[day_type + period] = is_served
            rows, new_shapes = measure_towns(
                towns, stops[is_served], day_type, period
            )
            area_rows += rows
            shapes += new_shapes

    connection.close()

    areas = pd.DataFrame(area_rows)
    for table in (areas, stops):
        table["buffer_meters"] = BUFFER_METERS
        table["evening_start"] = EVENING_START
        table["data_date"] = data_date
    layers = gpd.GeoDataFrame(shapes, geometry="geometry", crs=METER_CRS)
    return areas, stops.drop(columns="geometry"), layers


def check_areas(areas):
    """存檔前檢查，不符合就停止，避免覆蓋可用的舊檔。"""
    # 入夜後可能真的沒有車，所以只檢查全天
    all_day = areas[areas["period"] == PERIOD_ALL_DAY]
    if not (all_day["covered_km2"] > 0).all():
        raise BuildError("有鄉鎮市的全天服務面積是 0，請先確認班表與圖資")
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
    print(f"全縣與鄰近 {BUFFER_METERS} 公尺內的站牌：{len(stops)} 個")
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
