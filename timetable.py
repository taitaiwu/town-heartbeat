"""讀取整理好的班表，計算下一班車與末班車。

這裡只讀 data/timetable/、data/spatial/ 與 data/profile/ 的 Parquet，不連網，也不呼叫 TDX。
所有結果都依班表計算，不是即時動態。

主要給頁面使用的函式：
    get_taiwan_now()                 現在的臺灣時間
    get_data_date()                  班表資料日期
    is_expired(data_date, today)     班表是否過期
    list_home_stops(town)            某個鄉鎮市可以下車的站牌
    list_origin_stops(home)          有車直達家鄉站的出發站
    list_home_routes(town)           上面兩種站牌各有哪些路線，顯示在選單的站名後面
    list_origin_routes(home)
    list_direct_routes(origin, home) 兩站之間的直達路線，用來對應即時資料
    find_buses(origin, home, now)    下一班車、末班車、狀態與缺少時刻的班次
    list_detours(origin, home, now)  兩站之間進行中或一天內開始的改道公告
    list_service_areas(day_type)     各鄉全天與入夜後的服務範圍
    list_map_stops()                 地圖上的站牌
    list_town_trips(town, date)      某一天停靠某鄉的車次，用來畫心跳
    list_town_counts(date)           某一天各鄉鎮市的車次數，與沒有時刻的車次數
    list_town_profiles()             各鄉鎮市的人口、學校、診所、消防分隊與派出所
"""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import duckdb

DATA_DIR = Path(__file__).resolve().parent / "data" / "timetable"
SPATIAL_DIR = Path(__file__).resolve().parent / "data" / "spatial"
PROFILE_DIR = Path(__file__).resolve().parent / "data" / "profile"

# Asia/Taipei 沒有日光節約時間，固定比 UTC 快 8 小時。
# 用固定時差，就不必依賴伺服器有沒有安裝時區資料。
TAIWAN_TIME = timezone(timedelta(hours=8), "Asia/Taipei")

# find_buses() 會回傳的六種狀態
STATUS_RUNNING = "還有車"
STATUS_NOT_STARTED = "首班車還沒開"
STATUS_ENDED = "今晚已無車"
STATUS_NO_SERVICE = "當日無班次"
STATUS_NO_TIME = "缺少時刻"
STATUS_NO_DATA = "查無資料"

# 班表中星期一到星期日的欄位名稱
WEEKDAY_COLUMNS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]

# 找前一個或下一個營運日時，最多看幾天
MAX_DAYS_AHEAD = 14

# 班表資料日期超過幾天就算過期
MAX_DATA_AGE_DAYS = 30

# 同一天至少幾條路線有班次停駛，才判斷為國定假日並提醒使用者。
# 2026-12-31 只有 1 條路線的 1 班車停駛，真正的假日有 15 條以上
MIN_SUSPENDED_ROUTES = 3

# 業者公告的改道，TDX 班表沒有反映，所以人工輸入；期間結束後自動失效。
# start 起、end 之前，routes（主要編號）的車不停靠 stops。
# 依公路局「公路客運即時動態資訊網」各路線頁面的公告，2026-12-30 查詢
DETOURS = [
    {
        "routes": ["6290"],
        "stops": ["鹿港鎮公所", "舊台糖火車站"],
        "start": datetime(2026, 12, 31, 12, tzinfo=TAIWAN_TIME),
        "end": datetime(2027, 1, 4, tzinfo=TAIWAN_TIME),
        "period": "12/31 12:00 至 1/3",
        "reason": "元旦連假交通管制",
        "advice": "公告建議改用鹿港站或福興鄉公所。",
        "operator": "中鹿客運",
        "code": "62900",
    },
    {
        "routes": ["6902", "6904", "6906", "6934"],
        "stops": ["民生路口", "民生國小", "市公所", "中小企銀"],
        "start": datetime(2026, 12, 25, tzinfo=TAIWAN_TIME),
        "end": datetime(2027, 1, 1, tzinfo=TAIWAN_TIME),
        "period": "12/25 至 12/31",
        "reason": "民生國小道路施工",
        "advice": "公告沒有寫替代站牌，請先向業者確認。",
        "operator": "彰化客運",
        "code": "69020",
    },
]

# 改道開始前多久就先提醒
DETOUR_NOTICE_AHEAD = timedelta(days=1)


def create_connection(data_dir, spatial_dir=SPATIAL_DIR, profile_dir=PROFILE_DIR):
    """把 Parquet 讀進記憶體，然後關閉 DuckDB 的讀檔與連網功能。"""
    connection = duckdb.connect()
    connection.execute(
        "CREATE TABLE stop_times AS SELECT * FROM read_parquet(?)",
        [str(data_dir / "stop_times.parquet")],
    )
    connection.execute(
        "CREATE TABLE suspended_dates AS SELECT * FROM read_parquet(?)",
        [str(data_dir / "suspended_dates.parquet")],
    )
    connection.execute(
        "CREATE TABLE missing_stops AS SELECT * FROM read_parquet(?)",
        [str(data_dir / "missing_stops.parquet")],
    )
    connection.execute(
        "CREATE TABLE service_area AS SELECT * FROM read_parquet(?)",
        [str(spatial_dir / "service_area.parquet")],
    )
    connection.execute(
        "CREATE TABLE map_stops AS SELECT * FROM read_parquet(?)",
        [str(spatial_dir / "stops.parquet")],
    )
    connection.execute(
        "CREATE TABLE town_profile AS SELECT * FROM read_parquet(?)",
        [str(profile_dir / "town_profile.parquet")],
    )
    # 建完表就關閉，不要移除這一行；之後的查詢都讀不到檔案
    connection.execute("SET enable_external_access = false")
    return connection


# 伺服器啟動時建立一次，之後每次查詢用 cursor() 開自己的 cursor
_con = create_connection(DATA_DIR)


def run_query(sql, values):
    """執行參數化查詢，每一列轉成一個 dict。"""
    cursor = _con.cursor()
    cursor.execute(sql, values)
    columns = [item[0] for item in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


def get_taiwan_now():
    """取得現在的臺灣時間。Render 的時鐘是 UTC，不能直接用 datetime.now()。"""
    return datetime.now(TAIWAN_TIME)


def get_data_date():
    """取得班表資料日期。公路客運與市區公車的日期不同時，用較舊的一天。"""
    rows = run_query("SELECT min(data_date) AS data_date FROM stop_times", [])
    return rows[0]["data_date"]


def is_expired(data_date, today):
    """班表是否過期。剛好 30 天仍有效，第 31 天起算過期。"""
    return (today - data_date).days > MAX_DATA_AGE_DAYS


def list_service_areas(day_type):
    """列出某種日型（平日或假日）各鄉全天與入夜後的服務範圍。"""
    return run_query(
        """
        SELECT town, period, stop_count, covered_km2, official_km2,
               covered_ratio, data_date
        FROM service_area
        WHERE day_type = ?
        ORDER BY town, period
        """,
        [day_type],
    )


def list_map_stops():
    """列出地圖上的站牌。「平日全天」等四個欄位記錄該時段有沒有車。"""
    return run_query("SELECT * FROM map_stops ORDER BY stop_uid", [])


def list_town_profiles():
    """列出 26 個鄉鎮市的人口、學校、診所、消防分隊與派出所，由 src/build_profile.py 整理。"""
    return run_query("SELECT * FROM town_profile ORDER BY town", [])


def list_home_stops(town):
    """列出某個鄉鎮市可以下車的站牌名稱，包含有車停靠但缺少時刻的站。"""
    rows = run_query(
        """
        SELECT stop_name
        FROM stop_times
        WHERE town = ? AND boarding <> '只可上車'
        UNION
        SELECT stop_name
        FROM missing_stops
        WHERE town = ? AND boarding <> '只可上車' AND NOT has_time
        ORDER BY stop_name
        """,
        [town, town],
    )
    return [row["stop_name"] for row in rows]


def list_timed_origins(home):
    """列出有時刻可查的出發站，只算停在家鄉站之前、而且可以上車的站。"""
    rows = run_query(
        """
        SELECT DISTINCT origin.stop_name
        FROM stop_times AS origin
        JOIN stop_times AS home
          ON origin.trip_id = home.trip_id
         AND origin.stop_sequence < home.stop_sequence
        WHERE home.stop_name = ?
          AND origin.stop_name <> home.stop_name
          AND origin.boarding <> '只可下車'
          AND home.boarding <> '只可上車'
        ORDER BY origin.stop_name
        """,
        [home],
    )
    return [row["stop_name"] for row in rows]


def list_missing_origins(home):
    """列出有直達車、但出發站或家鄉站缺少時刻的出發站。"""
    rows = run_query(
        """
        SELECT DISTINCT origin.stop_name
        FROM missing_stops AS origin
        JOIN missing_stops AS home
          ON origin.trip_id = home.trip_id
         AND origin.stop_sequence < home.stop_sequence
        WHERE home.stop_name = ?
          AND origin.stop_name <> home.stop_name
          AND origin.boarding <> '只可下車'
          AND home.boarding <> '只可上車'
          AND NOT home.has_time
        """,
        [home],
    )
    return [row["stop_name"] for row in rows]


def list_origin_stops(home):
    """列出有車直達家鄉站的出發站，包含缺少時刻的班次。"""
    return sorted(set(list_timed_origins(home)) | set(list_missing_origins(home)))


def group_routes(rows):
    """把「站名、路線」的資料列整理成 dict：站名對應到路線清單，順序不變。"""
    routes = {}
    for row in rows:
        routes.setdefault(row["stop_name"], []).append(row["route_name"])
    return routes


def list_home_routes(town):
    """列出某個鄉鎮市每個站牌可以下車的路線，包含缺少時刻的班次。

    路線用主要編號，例如 6738A 算在 6738。編號短的排前面，6路才會在 10路之前。
    """
    rows = run_query(
        """
        SELECT stop_name, route_name
        FROM (
            SELECT stop_name, route_name
            FROM stop_times
            WHERE town = ? AND boarding <> '只可上車'
            UNION
            SELECT stop_name, route_name
            FROM missing_stops
            WHERE town = ? AND boarding <> '只可上車'
        )
        ORDER BY stop_name, length(route_name), route_name
        """,
        [town, town],
    )
    return group_routes(rows)


def list_origin_routes(home):
    """列出每個出發站直達家鄉站的路線，包含缺少時刻的班次。不能直達的路線不列。"""
    rows = run_query(
        """
        SELECT stop_name, route_name
        FROM (
            SELECT origin.stop_name, origin.route_name
            FROM stop_times AS origin
            JOIN stop_times AS home
              ON origin.trip_id = home.trip_id
             AND origin.stop_sequence < home.stop_sequence
            WHERE home.stop_name = ?
              AND origin.boarding <> '只可下車'
              AND home.boarding <> '只可上車'
            UNION
            SELECT origin.stop_name, origin.route_name
            FROM missing_stops AS origin
            JOIN missing_stops AS home
              ON origin.trip_id = home.trip_id
             AND origin.stop_sequence < home.stop_sequence
            WHERE home.stop_name = ?
              AND origin.boarding <> '只可下車'
              AND home.boarding <> '只可上車'
        )
        ORDER BY stop_name, length(route_name), route_name
        """,
        [home, home],
    )
    return group_routes(rows)


def list_direct_routes(origin, home):
    """列出兩站之間的直達路線與出發站代碼，不分行駛日，包含缺少時刻的班次。

    trip_id 第一個「-」之前的部分，就是即時資料的 SubRouteUID（2026-12-26 實測）。
    同名站可能有好幾個代碼，因此同一條路線可能有多列。
    """
    return run_query(
        """
        SELECT split_part(origin.trip_id, '-', 1) AS sub_route_uid,
               origin.sub_route_name,
               origin.operator,
               origin.stop_uid
        FROM stop_times AS origin
        JOIN stop_times AS home
          ON origin.trip_id = home.trip_id
         AND origin.stop_sequence < home.stop_sequence
        WHERE origin.stop_name = ?
          AND home.stop_name = ?
          AND origin.boarding <> '只可下車'
          AND home.boarding <> '只可上車'
        UNION
        SELECT split_part(origin.trip_id, '-', 1),
               origin.sub_route_name,
               origin.operator,
               origin.stop_uid
        FROM missing_stops AS origin
        JOIN missing_stops AS home
          ON origin.trip_id = home.trip_id
         AND origin.stop_sequence < home.stop_sequence
        WHERE origin.stop_name = ?
          AND home.stop_name = ?
          AND origin.boarding <> '只可下車'
          AND home.boarding <> '只可上車'
        ORDER BY sub_route_name, sub_route_uid, stop_uid
        """,
        [origin, home, origin, home],
    )


def list_ride_ranges(origin, home):
    """列出直達路線上，出發站與家鄉站各是第幾站，用來計算公車離家鄉站還有幾站。

    不分行駛日，包含缺少時刻的班次。站序與即時資料的 StopSequence 相同（2026-12-28 以快照核對）。
    環狀路線可能經過出發站好幾次，因此同一條路線可能有多列。
    """
    return run_query(
        """
        WITH stops AS (
            SELECT trip_id, stop_name, stop_sequence, boarding FROM stop_times
            UNION ALL
            SELECT trip_id, stop_name, stop_sequence, boarding FROM missing_stops
        ),
        rides AS (
            SELECT origin.trip_id,
                   origin.stop_sequence AS origin_sequence,
                   min(home.stop_sequence) AS home_sequence
            FROM stops AS origin
            JOIN stops AS home
              ON origin.trip_id = home.trip_id
             AND origin.stop_sequence < home.stop_sequence
            WHERE origin.stop_name = ?
              AND home.stop_name = ?
              AND origin.boarding <> '只可下車'
              AND home.boarding <> '只可上車'
            GROUP BY origin.trip_id, origin.stop_sequence
        )
        SELECT DISTINCT split_part(trip_id, '-', 1) AS sub_route_uid,
               origin_sequence, home_sequence
        FROM rides
        ORDER BY sub_route_uid, origin_sequence, home_sequence
        """,
        [origin, home],
    )


def list_missing_trips(origin, home, service_date):
    """列出兩站之間有直達車、但缺少時刻的班次。

    中斷之後的站都沒有時刻，所以只要檢查家鄉站。
    runs_today 表示這班車在該營運日行駛，而且沒有停駛。
    因改道而不停靠這兩站的班次不列；沒有到站時刻，所以用起站的發車時刻判斷。
    """
    rows = run_query(
        """
        SELECT DISTINCT origin.trip_id,
               origin.route_name,
               origin.sub_route_name,
               origin.operator,
               origin.source,
               origin.start_stop,
               origin.start_time,
               origin.mon, origin.tue, origin.wed, origin.thu,
               origin.fri, origin.sat, origin.sun,
               suspended.trip_id IS NOT NULL AS is_suspended
        FROM missing_stops AS origin
        JOIN missing_stops AS home
          ON origin.trip_id = home.trip_id
         AND origin.stop_sequence < home.stop_sequence
        LEFT JOIN suspended_dates AS suspended
          ON origin.trip_id = suspended.trip_id
         AND suspended.date = ?
        WHERE origin.stop_name = ?
          AND home.stop_name = ?
          AND origin.boarding <> '只可下車'
          AND home.boarding <> '只可上車'
          AND NOT home.has_time
        ORDER BY origin.sub_route_name, origin.start_time, origin.trip_id
        """,
        [service_date, origin, home],
    )
    for row in rows:
        # 依星期一到星期日的順序排成清單
        row["days"] = [row.pop(name) for name in WEEKDAY_COLUMNS]
        is_suspended = row.pop("is_suspended")
        row["runs_today"] = row["days"][service_date.weekday()] and not is_suspended
    return [row for row in rows if not is_missing_trip_skipped(row, origin, home, service_date)]


def has_suspension(service_date):
    """這一天是否有多條路線停駛。有的話多半是國定假日，頁面應提醒使用者。"""
    rows = run_query(
        """
        SELECT count(DISTINCT route_name) AS total
        FROM stop_times
        WHERE trip_id IN (SELECT trip_id FROM suspended_dates WHERE date = ?)
        """,
        [service_date],
    )
    return rows[0]["total"] >= MIN_SUSPENDED_ROUTES


def list_town_trips(town, service_date):
    """列出某個營運日停靠某鄉的車次，依時刻排序，已扣除停駛。

    同一車次在同一鄉停很多站，只算一次，時刻用它在該鄉的第一站。
    不分方向，所以也包含只經過該鄉、開往其他地方的車。
    """
    rows = run_query(
        """
        SELECT trip_id, sub_route_name, destination, stop_name,
               departure_minutes, time_type
        FROM stop_times
        WHERE town = ?
          AND CASE ?
                WHEN 0 THEN mon
                WHEN 1 THEN tue
                WHEN 2 THEN wed
                WHEN 3 THEN thu
                WHEN 4 THEN fri
                WHEN 5 THEN sat
                WHEN 6 THEN sun
              END
          AND trip_id NOT IN (
                SELECT trip_id FROM suspended_dates WHERE date = ?
              )
        QUALIFY row_number() OVER (
                  PARTITION BY trip_id ORDER BY stop_sequence
                ) = 1
        ORDER BY departure_minutes, trip_id
        """,
        [town, service_date.weekday(), service_date],
    )
    for row in rows:
        row["time"] = to_datetime(service_date, row["departure_minutes"])
    return rows


def list_town_counts(service_date):
    """計算某個營運日停靠各鄉鎮市的車次數，已扣除停駛。

    trip_count 的算法和 list_town_trips() 相同；untimed_count 是站序顯示會停靠、
    但在該鄉鎮市完全沒有時刻的車次，沒有算在 trip_count 裡。
    """
    weekday = service_date.weekday()
    return run_query(
        """
        WITH timed AS (
            SELECT DISTINCT town, trip_id
            FROM stop_times
            WHERE town IS NOT NULL
              AND CASE ?
                    WHEN 0 THEN mon
                    WHEN 1 THEN tue
                    WHEN 2 THEN wed
                    WHEN 3 THEN thu
                    WHEN 4 THEN fri
                    WHEN 5 THEN sat
                    WHEN 6 THEN sun
                  END
        ),
        untimed AS (
            SELECT DISTINCT town, trip_id
            FROM missing_stops
            WHERE town IS NOT NULL
              AND CASE ?
                    WHEN 0 THEN mon
                    WHEN 1 THEN tue
                    WHEN 2 THEN wed
                    WHEN 3 THEN thu
                    WHEN 4 THEN fri
                    WHEN 5 THEN sat
                    WHEN 6 THEN sun
                  END
            EXCEPT
            SELECT town, trip_id FROM stop_times
        ),
        all_trips AS (
            SELECT town, trip_id, true AS has_time FROM timed
            UNION ALL
            SELECT town, trip_id, false FROM untimed
        )
        SELECT town,
               count(*) FILTER (has_time) AS trip_count,
               count(*) FILTER (NOT has_time) AS untimed_count
        FROM all_trips
        WHERE trip_id NOT IN (SELECT trip_id FROM suspended_dates WHERE date = ?)
        GROUP BY town
        ORDER BY town
        """,
        [weekday, weekday, service_date],
    )


def list_untimed_stops(service_date):
    """列出某個營運日會停靠、但在該鄉鎮市完全沒有時刻的班次，每個站牌一列，已扣除停駛。

    start_time 是起站的發車時間（例如 "17:05"），少數班次連這個也沒有，是 None。
    """
    return run_query(
        """
        SELECT town,
               trip_id,
               split_part(trip_id, '-', 1) AS sub_route_uid,
               sub_route_name,
               operator,
               stop_uid,
               start_time
        FROM missing_stops
        WHERE town IS NOT NULL
          AND CASE ?
                WHEN 0 THEN mon
                WHEN 1 THEN tue
                WHEN 2 THEN wed
                WHEN 3 THEN thu
                WHEN 4 THEN fri
                WHEN 5 THEN sat
                WHEN 6 THEN sun
              END
          AND trip_id NOT IN (SELECT trip_id FROM suspended_dates WHERE date = ?)
          AND (town, trip_id) NOT IN (
                SELECT (town, trip_id) FROM stop_times WHERE town IS NOT NULL
              )
        ORDER BY town, trip_id, stop_sequence
        """,
        [service_date.weekday(), service_date],
    )


def to_datetime(service_date, minutes):
    """把營運日與分鐘數換成臺灣時間。分鐘數超過 1440 時會進到隔天。"""
    midnight = datetime(
        service_date.year, service_date.month, service_date.day, tzinfo=TAIWAN_TIME
    )
    return midnight + timedelta(minutes=minutes)


def is_skipped(route_name, stop_name, moment):
    """這條路線在這個時間是否因為改道，不停靠這一站。"""
    return any(
        route_name in detour["routes"]
        and stop_name in detour["stops"]
        and detour["start"] <= moment < detour["end"]
        for detour in DETOURS
    )


def is_missing_trip_skipped(trip, origin, home, service_date):
    """缺少時刻的班次在起站發車時，是否已經在改道期間。沒有發車時刻時當作照常停靠。"""
    if not trip["start_time"]:
        return False
    hour, minute = trip["start_time"].split(":")
    start = to_datetime(service_date, int(hour) * 60 + int(minute))
    return any(is_skipped(trip["route_name"], stop, start) for stop in (origin, home))


def list_detours(origin, home, now):
    """列出影響這兩站直達車、而且正在進行或一天內開始的改道公告。

    回傳的 routes 與 stops 只留下和這兩站有關的部分。
    """
    direct_routes = list_origin_routes(home).get(origin, [])
    detours = []
    for detour in DETOURS:
        routes = [route for route in direct_routes if route in detour["routes"]]
        stops = [stop for stop in (origin, home) if stop in detour["stops"]]
        is_near = detour["start"] - DETOUR_NOTICE_AHEAD <= now < detour["end"]
        if routes and stops and is_near:
            detours.append({**detour, "routes": routes, "stops": stops})
    return detours


def get_departures(origin, home, service_date):
    """列出某個營運日從出發站到家鄉站的所有班次，依出發時間排序。

    依星期幾選班次，再扣除當天停駛，以及因改道而不停靠這兩站的班次。
    環狀路線可能經過家鄉站兩次，只留上車後先到的那一次。
    """
    rows = run_query(
        """
        SELECT origin.trip_id,
               origin.route_name,
               origin.sub_route_name,
               origin.operator,
               origin.source,
               origin.destination,
               origin.departure_minutes AS origin_minutes,
               origin.time_type AS departure_type,
               home.departure_minutes AS home_minutes,
               home.time_type AS arrival_type
        FROM stop_times AS origin
        JOIN stop_times AS home
          ON origin.trip_id = home.trip_id
         AND origin.stop_sequence < home.stop_sequence
        WHERE origin.stop_name = ?
          AND home.stop_name = ?
          AND origin.boarding <> '只可下車'
          AND home.boarding <> '只可上車'
          AND CASE ?
                WHEN 0 THEN origin.mon
                WHEN 1 THEN origin.tue
                WHEN 2 THEN origin.wed
                WHEN 3 THEN origin.thu
                WHEN 4 THEN origin.fri
                WHEN 5 THEN origin.sat
                WHEN 6 THEN origin.sun
              END
          AND origin.trip_id NOT IN (
                SELECT trip_id FROM suspended_dates WHERE date = ?
              )
        QUALIFY row_number() OVER (
                  PARTITION BY origin.trip_id, origin.stop_sequence
                  ORDER BY home.stop_sequence
                ) = 1
        ORDER BY origin_minutes, home_minutes, origin.trip_id
        """,
        [origin, home, service_date.weekday(), service_date],
    )
    for row in rows:
        row["departure"] = to_datetime(service_date, row.pop("origin_minutes"))
        row["arrival"] = to_datetime(service_date, row.pop("home_minutes"))
    return [
        row
        for row in rows
        if not is_skipped(row["route_name"], origin, row["departure"])
        and not is_skipped(row["route_name"], home, row["arrival"])
    ]


def keep_remaining(departures, now):
    """只留下還沒開走的班次。"""
    return [bus for bus in departures if bus["departure"] >= now]


def find_last_scheduled_bus(departures):
    """找出最後一班在出發站有「表訂」時刻的車，沒有時回傳 None。"""
    scheduled = [bus for bus in departures if bus["departure_type"] == "表訂"]
    return scheduled[-1] if scheduled else None


def find_service_day(origin, home, service_date, step):
    """找出最近一個有車的營運日，回傳（日期, 班次）。step 是 1 往後找，是 -1 往前找。

    找不到時回傳（None, 空清單）。
    """
    for days in range(1, MAX_DAYS_AHEAD + 1):
        day = service_date + timedelta(days=days * step)
        departures = get_departures(origin, home, day)
        if departures:
            return day, departures
    return None, []


def has_missing_trips(origin, home, first_day, last_day):
    """這段日期內（包含頭尾），是否有行駛但缺少時刻的班次。"""
    day = first_day
    while day <= last_day:
        if any(trip["runs_today"] for trip in list_missing_trips(origin, home, day)):
            return True
        day += timedelta(days=1)
    return False


def find_outage(origin, home, service_date, departures, status):
    """找出現在所在的斷線時段：末班車發車後，到下一班首班車發車前。

    departures 是 service_date 當天的班次。回傳的 dict：
        last_bus    斷線前的末班車
        first_bus   恢復後的首班車
        is_certain  這段期間沒有缺少時刻的班次；有的話實際時段可能較短
    前後 14 天內找不到末班車或首班車時，回傳 None。
    """
    start_day, before = service_date, departures
    end_day, after = service_date, departures
    if status != STATUS_ENDED:
        start_day, before = find_service_day(origin, home, service_date, -1)
    if status != STATUS_NOT_STARTED:
        end_day, after = find_service_day(origin, home, service_date, 1)
    if not before or not after:
        return None
    return {
        "last_bus": before[-1],
        "first_bus": after[0],
        "is_certain": not has_missing_trips(origin, home, start_day, end_day),
    }


def find_buses(origin, home, now):
    """找出下一班車與末班車。now 必須是帶有時區的時間。

    回傳的 dict：
        status          六種狀態之一
        service_date    計算所用的營運日
        next_bus        下一班車；沒有時為 None
        last_bus        該營運日的末班車，可能已經開走；沒有時為 None
        last_scheduled_bus  該營運日最後一班在出發站有表訂時刻的車；沒有時為 None
        next_first_bus  今天沒有車可搭時，下一個營運日的首班車
        outage          現在所在的斷線時段，格式見 find_outage()；還有車或查不到時為 None
        has_suspension  該營運日是否有多條路線停駛（多半是國定假日）
        missing_trips   兩站之間有直達車、但班表缺少時刻的班次；有的話末班車不能確定
        detours         影響這兩站的改道公告，格式見 DETOURS；不停靠的班次已經扣除
    """
    if now.tzinfo is None:
        raise ValueError("now 必須帶有時區，請使用 get_taiwan_now()")
    now = now.astimezone(TAIWAN_TIME)

    # 過了午夜，前一天的末班車可能還沒開，這時仍算前一個營運日
    service_date = now.date() - timedelta(days=1)
    departures = get_departures(origin, home, service_date)
    remaining = keep_remaining(departures, now)
    if not remaining:
        service_date = now.date()
        departures = get_departures(origin, home, service_date)
        remaining = keep_remaining(departures, now)

    result = {
        "status": STATUS_RUNNING,
        "service_date": service_date,
        "next_bus": None,
        "last_bus": departures[-1] if departures else None,
        "last_scheduled_bus": find_last_scheduled_bus(departures),
        "next_first_bus": None,
        "outage": None,
        "has_suspension": has_suspension(service_date),
        "missing_trips": list_missing_trips(origin, home, service_date),
        "detours": list_detours(origin, home, now),
    }
    if remaining:
        result["next_bus"] = remaining[0]
        # 今天的車都還沒開，仍在前一班末班車之後的斷線時段。
        # 營運日是昨天時，剩下的是跨午夜的車，算還有車
        if service_date == now.date() and len(remaining) == len(departures):
            result["status"] = STATUS_NOT_STARTED
            result["outage"] = find_outage(origin, home, service_date, departures, STATUS_NOT_STARTED)
        return result

    if departures:
        result["status"] = STATUS_ENDED
    elif origin in list_timed_origins(home):
        result["status"] = STATUS_NO_SERVICE
    elif result["missing_trips"]:
        result["status"] = STATUS_NO_TIME
        return result
    elif result["detours"]:
        # 有直達車，但今天全部因為改道不停靠
        result["status"] = STATUS_NO_SERVICE
    else:
        result["status"] = STATUS_NO_DATA
        return result

    _, next_departures = find_service_day(origin, home, service_date, 1)
    result["next_first_bus"] = next_departures[0] if next_departures else None
    result["outage"] = find_outage(origin, home, service_date, departures, result["status"])
    return result
