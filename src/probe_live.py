"""實測 TDX 公路客運與彰化縣市區公車的預估到站（N1）與車輛位置（A1），記錄筆數、傳輸量與欄位內容。

這支程式只能手動執行，App 不會用到它。每次執行前要先取得使用者同意。

用法：
    python src/probe_live.py                只顯示計畫，不連網
    python src/probe_live.py run 2          呼叫 TDX 2 次，中間間隔 65 秒
    python src/probe_live.py run 1          呼叫 TDX 1 次（備用）
    python src/probe_live.py run 2 a1       改查車輛位置，次數可以是 1 到 10（錄製連續移動的快照用）
    python src/probe_live.py run 1 city_n1  改查市區公車的預估到站，次數可以是 1 到 2
    python src/probe_live.py run 1 city_a1  改查市區公車的車輛位置，次數可以是 1 到 10
    python src/probe_live.py show 檔案...   重新整理已存的檔案，不連網

每次呼叫的原始回應會先存到 data/raw/，檔名含時間，不會覆蓋舊檔。
失敗時顯示原因並停止，不自動重試。
"""

import json
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path

import duckdb

from download_timetable import (
    MAX_ROWS,
    PROJECT_DIR,
    RAW_DIR,
    TAIWAN_TIME,
    DownloadError,
    call_tdx,
    get_token,
    load_env_file,
)

LIVE_PATH = "EstimatedTimeOfArrival/InterCity"
VEHICLE_PATH = "RealTimeByFrequency/InterCity"
CITY_LIVE_PATH = "EstimatedTimeOfArrival/City/ChanghuaCounty"
CITY_VEHICLE_PATH = "RealTimeByFrequency/City/ChanghuaCounty"

# 欄位名稱依 TDX 公車 API 規格檔（2026-12-26 查閱）
LIVE_COLUMNS = (
    "PlateNumb,StopUID,StopName,RouteUID,RouteName,SubRouteUID,Direction,"
    "EstimateTime,ScheduledTime,StopCountDown,StopSequence,StopStatus,"
    "NextBusTime,IsLastBus,Estimates,DataTime,SrcTransTime,UpdateTime"
)

# 欄位名稱依 TDX 公車 API 規格檔（2026-12-27 查閱）
VEHICLE_COLUMNS = (
    "PlateNumb,RouteUID,SubRouteUID,Direction,BusPosition,Speed,Azimuth,"
    "DutyStatus,BusStatus,GPSTime,SrcTransTime,UpdateTime"
)

# 市區公車沒有 SrcTransTime，改提供 SrcUpdateTime（依規格檔，2026-12-29 查閱）
CITY_LIVE_COLUMNS = LIVE_COLUMNS.replace("SrcTransTime", "SrcUpdateTime")
CITY_VEHICLE_COLUMNS = VEHICLE_COLUMNS.replace("SrcTransTime", "SrcUpdateTime")

# 每種資料的路徑、欄位與存檔名稱
DATASETS = {
    "n1": (LIVE_PATH, LIVE_COLUMNS, "live_n1"),
    "a1": (VEHICLE_PATH, VEHICLE_COLUMNS, "live_a1"),
    "city_n1": (CITY_LIVE_PATH, CITY_LIVE_COLUMNS, "live_city_n1"),
    "city_a1": (CITY_VEHICLE_PATH, CITY_VEHICLE_COLUMNS, "live_city_a1"),
}

# 每種資料一次最多呼叫幾次，避免打錯數字用掉太多額度
MAX_COUNTS = {"n1": 2, "a1": 10, "city_n1": 2, "city_a1": 10}

# 比預定的 60 秒快取稍長，用來觀察資料多久更新一次
SECONDS_BETWEEN_PROBES = 65

# 只查班表中的路線。公路客運與市區公車是不同的 API，代碼開頭與站序檔也不同
ROUTE_CONDITION = "trip_id LIKE 'THB%'"
CITY_ROUTE_CONDITION = "trip_id LIKE 'CHA%'"
STOPS_FILE = "intercity_stops_county.json"
CITY_STOPS_FILE = "city_stops.json"

STATUS_NAMES = {
    0: "正常",
    1: "尚未發車",
    2: "交管不停靠",
    3: "末班車已過",
    4: "今日未營運",
}


def run_timetable_query(sql):
    """查詢整理好的班表。"""
    path = PROJECT_DIR / "data" / "timetable" / "stop_times.parquet"
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE stop_times AS SELECT * FROM read_parquet(?)", [str(path)]
    )
    return connection.execute(sql).fetchall()


def is_city(dataset):
    """這種資料是不是市區公車。"""
    return dataset.startswith("city_")


def get_route_ids(dataset="n1"):
    """從班表取出路線名稱，再到站序檔查出路線代碼。"""
    condition = CITY_ROUTE_CONDITION if is_city(dataset) else ROUTE_CONDITION
    file_name = CITY_STOPS_FILE if is_city(dataset) else STOPS_FILE
    names = {
        row[0]
        for row in run_timetable_query(
            f"SELECT DISTINCT route_name FROM stop_times WHERE {condition}"
        )
    }
    path = RAW_DIR / file_name
    if not path.exists():
        raise DownloadError(f"找不到 data/raw/{file_name}")
    rows = json.loads(path.read_text(encoding="utf-8"))["rows"]
    routes = {
        row["RouteUID"]: row["RouteName"]["Zh_tw"]
        for row in rows
        if row["RouteName"]["Zh_tw"] in names
    }
    missing = names - set(routes.values())
    if missing:
        raise DownloadError(f"查不到路線代碼：{sorted(missing)}")
    return sorted(routes)


def build_filter(route_ids):
    """組成只取回指定路線的篩選條件。"""
    return " or ".join(f"RouteUID eq '{route_id}'" for route_id in route_ids)


def save_response(rows, size, row_filter, requested_at, dataset="n1"):
    """存下原始回應。0 筆也是實測結果，所以一樣存檔。"""
    path, _, file_prefix = DATASETS[dataset]
    content = {
        "source": "TDX " + path,
        "filter": row_filter,
        "requested_at": requested_at.isoformat(timespec="seconds"),
        "transfer_bytes": size,
        "rows": rows,
    }
    file_name = f"{file_prefix}_{requested_at:%Y%m%d_%H%M%S}.json"
    target = RAW_DIR / file_name
    target.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return target


def print_columns(rows, columns=LIVE_COLUMNS):
    """列出每個欄位有值的筆數與一個範例。"""
    print("欄位（有值筆數／範例）：")
    for name in columns.split(","):
        values = [row[name] for row in rows if row.get(name) is not None]
        example = json.dumps(values[0], ensure_ascii=False) if values else "無"
        print(f"  {name}：{len(values)}／{example[:120]}")


def print_routes(rows, route_ids):
    """列出每條路線的筆數與車輛狀態，沒有資料的路線也要列出。"""
    print("各路線：")
    for route_id in route_ids:
        route_rows = [row for row in rows if row.get("RouteUID") == route_id]
        counts = Counter(row.get("StopStatus") for row in route_rows)
        parts = [
            f"{STATUS_NAMES.get(status, status)} {count}"
            for status, count in counts.items()
        ]
        print(f"  {route_id}：{len(route_rows)} 筆　{'、'.join(parts) or '無資料'}")


def print_stop_match(rows, condition=ROUTE_CONDITION):
    """檢查各鄉鎮市的站牌有多少出現在即時資料中。condition 決定查公路客運或市區公車。"""
    stops = run_timetable_query(
        "SELECT DISTINCT town, stop_uid FROM stop_times "
        f"WHERE {condition} AND town IS NOT NULL"
    )
    live_stops = {row.get("StopUID") for row in rows}
    total = Counter(town for town, _ in stops)
    found = Counter(town for town, stop_uid in stops if stop_uid in live_stops)
    print("各鄉鎮市站牌出現在即時資料中的數量：")
    for town in sorted(total):
        print(f"  {town}：{found[town]}／{total[town]}")


def print_vehicles(rows, requested_at):
    """列出車輛的狀態分布，以及每輛車的位置與回報時間，用來檢查 App 的篩選條件。"""
    for name in ("DutyStatus", "BusStatus", "Direction"):
        counts = Counter(row.get(name) for row in rows)
        print(f"{name}：{'、'.join(f'{value}={count}' for value, count in counts.items())}")
    print(f"車牌數：{len({row.get('PlateNumb') for row in rows})}")
    print("每輛車（距離呼叫時間幾秒前回報）：")
    for row in rows:
        gps_time = row.get("GPSTime")
        age = "無"
        if gps_time:
            age = round((requested_at - datetime.fromisoformat(gps_time)).total_seconds())
        position = row.get("BusPosition") or {}
        print(
            f"  {row.get('PlateNumb')} {row.get('SubRouteUID')}　{age} 秒前　"
            f"({position.get('PositionLat')}, {position.get('PositionLon')})　"
            f"速度 {row.get('Speed')}　方位 {row.get('Azimuth')}　"
            f"勤務 {row.get('DutyStatus')}　行車 {row.get('BusStatus')}"
        )


def get_dataset(source):
    """從存檔中的來源找出是哪一種資料。"""
    for dataset, (path, _, _) in DATASETS.items():
        if source.endswith(path):
            return dataset
    raise DownloadError(f"不認得的資料來源：{source}")


def print_summary(path):
    """整理一個已存的檔案。"""
    content = json.loads(path.read_text(encoding="utf-8"))
    rows = content["rows"]
    print(f"\n===== {path.name} =====")
    print(f"呼叫時間：{content['requested_at']}")
    print(f"筆數：{len(rows)}，傳輸 {content['transfer_bytes'] / 1024:.1f} KB")
    if len(rows) >= MAX_ROWS:
        print(f"注意：筆數達到上限 {MAX_ROWS}，資料可能不完整")
    if len(rows) == 0:
        print("沒有資料。這不代表沒有車，要再確認時段與篩選條件")
        return
    times = [row["UpdateTime"] for row in rows if row.get("UpdateTime")]
    if times:
        print(f"UpdateTime：{min(times)} 至 {max(times)}")
    dataset = get_dataset(content["source"])
    columns = DATASETS[dataset][1]
    if dataset.endswith("a1"):
        print_vehicles(rows, datetime.fromisoformat(content["requested_at"]))
        print_columns(rows, columns)
        return
    print_routes(rows, get_route_ids(dataset))
    print_stop_match(rows, CITY_ROUTE_CONDITION if is_city(dataset) else ROUTE_CONDITION)
    print_columns(rows, columns)


def index_rows(path):
    """用車牌、子路線、方向、站牌與站序辨識同一筆資料。"""
    rows = json.loads(path.read_text(encoding="utf-8"))["rows"]
    names = ("PlateNumb", "SubRouteUID", "Direction", "StopUID", "StopSequence")
    return {tuple(row.get(name) for name in names): row for row in rows}


def print_moves(first_path, second_path):
    """比較兩次車輛位置，看有幾輛車移動了。"""
    first, second = [
        {row["PlateNumb"]: row for row in json.loads(path.read_text(encoding="utf-8"))["rows"]}
        for path in (first_path, second_path)
    ]
    both = first.keys() & second.keys()
    moved = [plate for plate in both if first[plate]["BusPosition"] != second[plate]["BusPosition"]]
    print("\n===== 兩次比較 =====")
    print(f"兩次都有的車：{len(both)}，位置改變：{len(moved)}")


def print_changes(first_path, second_path):
    """比較兩次回應，看資料是否已經更新。"""
    first = index_rows(first_path)
    second = index_rows(second_path)
    both = first.keys() & second.keys()
    print("\n===== 兩次比較 =====")
    print(f"兩次都有：{len(both)}，只在第 1 次：{len(first.keys() - both)}，"
          f"只在第 2 次：{len(second.keys() - both)}")
    for name in ("EstimateTime", "StopStatus", "DataTime", "UpdateTime"):
        changed = [key for key in both if first[key].get(name) != second[key].get(name)]
        print(f"  {name} 有變動：{len(changed)}")


def show_files(paths):
    """整理已存的檔案；剛好兩個檔案時也比較差異。"""
    for path in paths:
        print_summary(path)
    if len(paths) == 2:
        if all(path.name.startswith(("live_a1", "live_city_a1")) for path in paths):
            print_moves(paths[0], paths[1])
        else:
            print_changes(paths[0], paths[1])


def probe(count, dataset="n1"):
    """依序呼叫 TDX，每次都先存檔，全部完成後才整理。"""
    api_path, columns, _ = DATASETS[dataset]
    row_filter = build_filter(get_route_ids(dataset))
    load_env_file()
    token = get_token()
    paths = []
    for index in range(count):
        if index > 0:
            print(f"等待 {SECONDS_BETWEEN_PROBES} 秒…", flush=True)
            time.sleep(SECONDS_BETWEEN_PROBES)
        print(f"第 {index + 1} 次：{api_path}", flush=True)
        requested_at = datetime.now(TAIWAN_TIME)
        rows, size = call_tdx(token, api_path, columns, row_filter)
        if not isinstance(rows, list):
            raise DownloadError(f"回傳格式不是清單：{str(rows)[:300]}")
        path = save_response(rows, size, row_filter, requested_at, dataset)
        print(f"  已存成 {path.name}")
        paths.append(path)
    show_files(paths)
    return paths


def read_run_arguments(arguments):
    """解讀 run 後面的次數與資料種類，不符合用法時回傳 None。"""
    if len(arguments) == 2:
        arguments = arguments + ["n1"]
    if len(arguments) != 3 or arguments[0] != "run" or arguments[2] not in DATASETS:
        return None
    allowed = [str(count) for count in range(1, MAX_COUNTS[arguments[2]] + 1)]
    if arguments[1] not in allowed:
        return None
    return int(arguments[1]), arguments[2]


def show_plan():
    """顯示用法與要查詢的路線，不連網。"""
    print(__doc__)
    for title, dataset in (("公路客運", "n1"), ("市區公車", "city_n1")):
        route_ids = get_route_ids(dataset)
        print(f"{title}要查詢的路線共 {len(route_ids)} 條：{'、'.join(route_ids)}")


def main():
    arguments = sys.argv[1:]
    try:
        run_arguments = read_run_arguments(arguments)
        if run_arguments:
            probe(*run_arguments)
        elif len(arguments) >= 2 and arguments[0] == "show":
            show_files([Path(item) for item in arguments[1:]])
        else:
            show_plan()
    except DownloadError as error:
        print(f"實測失敗，已停止。已存的檔案會保留。\n原因：{error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
