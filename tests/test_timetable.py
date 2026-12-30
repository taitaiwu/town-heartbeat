"""timetable.py 的自動測試。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

計算規則用固定的小型測試資料驗證，不受真實班表更新影響；
最後一組才讀 data/timetable/，確認真實資料可以正常查詢。
"""

import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import duckdb

import timetable

WEEKDAY_ONLY = [True] * 5 + [False] * 2
WEEKEND_ONLY = [False] * 5 + [True] * 2
SATURDAY_ONLY = [False] * 5 + [True, False]
EVERY_DAY = [True] * 7

# 2026-12-14 是星期一，2026-12-19 是星期六
MONDAY = date(2026, 12, 14)
SATURDAY = date(2026, 12, 19)
SUSPENDED_MONDAY = date(2026, 12, 21)

BOTH, ON_ONLY, OFF_ONLY = "可上下車", "只可上車", "只可下車"

# 每班車：代碼、行駛日、[(站名, 分鐘數, 上下車限制), …]
TRIPS = [
    ("平日早班", WEEKDAY_ONLY, [("車站", 480, ON_ONLY), ("中途", 500, BOTH), ("家", 520, OFF_ONLY)]),
    ("平日末班", WEEKDAY_ONLY, [("車站", 1260, ON_ONLY), ("中途", 1280, BOTH), ("家", 1300, OFF_ONLY)]),
    ("假日班", WEEKEND_ONLY, [("車站", 600, ON_ONLY), ("中途", 620, BOTH), ("家", 640, OFF_ONLY)]),
    # 反方向：比回家方向的末班車還晚，不能被當成末班車
    ("反方向", EVERY_DAY, [("家", 1380, ON_ONLY), ("中途", 1400, BOTH), ("車站", 1420, OFF_ONLY)]),
    # 跨午夜：23:50 從夜站出發，00:10 到中繼，00:30 到夜家
    ("跨午夜", SATURDAY_ONLY, [("夜站", 1430, ON_ONLY), ("中繼", 1450, BOTH), ("夜家", 1470, OFF_ONLY)]),
    # 上下車限制：下客站不能上車，上客站不能下車
    ("限制", EVERY_DAY, [("甲", 700, ON_ONLY), ("下客站", 710, OFF_ONLY), ("上客站", 720, ON_ONLY), ("乙", 730, OFF_ONLY)]),
    # 另一條路線比「平日早班」晚經過中途站，而且是從中途站發車，所以是表訂
    ("中途發車", WEEKDAY_ONLY, [("中途", 900, ON_ONLY), ("丙", 930, OFF_ONLY)]),
    # 環狀路線：經過「環家」兩次，第二次是繞一圈回來
    ("環狀", WEEKDAY_ONLY, [("環站", 600, ON_ONLY), ("環家", 610, BOTH), ("遠處", 630, BOTH), ("環家", 650, OFF_ONLY)]),
    ("經過中途", WEEKDAY_ONLY, [("丁", 940, ON_ONLY), ("中途", 960, BOTH), ("丙", 990, OFF_ONLY)]),
]

# 缺少時刻的班次：代碼、行駛日、起站時刻、[(站名, 上下車限制, 有沒有時刻), …]
MISSING_TRIPS = [
    ("缺時刻", WEEKDAY_ONLY, "20:00", [("車站", ON_ONLY, True), ("新站", BOTH, False), ("家", OFF_ONLY, False)]),
]


def write_test_data(folder):
    """把測試班次寫成與正式資料相同欄位的 Parquet。"""
    with duckdb.connect() as connection:
        connection.execute(
            """
            CREATE TABLE stop_times (
                trip_id VARCHAR, route_name VARCHAR, sub_route_name VARCHAR,
                operator VARCHAR, destination VARCHAR, stop_sequence INTEGER,
                stop_name VARCHAR, town VARCHAR, boarding VARCHAR,
                departure_minutes INTEGER, time_type VARCHAR,
                mon BOOLEAN, tue BOOLEAN, wed BOOLEAN, thu BOOLEAN,
                fri BOOLEAN, sat BOOLEAN, sun BOOLEAN, data_date DATE,
                source VARCHAR
            )
            """
        )
        connection.execute(
            "CREATE TABLE suspended_dates (trip_id VARCHAR, date DATE, reason VARCHAR)"
        )
        for trip_id, days, stops in TRIPS:
            for index, (name, minutes, boarding) in enumerate(stops):
                row = [trip_id, "測試", "測試", "測試客運", stops[-1][0], index + 1, name]
                row += ["大城鄉" if name == "家" else None, boarding, minutes]
                row += ["表訂" if index == 0 else "推估", *days, date(2026, 12, 1), "測試來源"]
                marks = ", ".join(["?"] * len(row))
                connection.execute(f"INSERT INTO stop_times VALUES ({marks})", row)
        connection.execute(
            "INSERT INTO suspended_dates VALUES (?, ?, ?)",
            ["平日末班", SUSPENDED_MONDAY, "國定假日停駛"],
        )
        connection.execute(
            """
            CREATE TABLE missing_stops (
                trip_id VARCHAR, route_name VARCHAR, sub_route_name VARCHAR,
                operator VARCHAR, start_stop VARCHAR, start_time VARCHAR,
                stop_sequence INTEGER, stop_name VARCHAR, town VARCHAR,
                boarding VARCHAR, has_time BOOLEAN,
                mon BOOLEAN, tue BOOLEAN, wed BOOLEAN, thu BOOLEAN,
                fri BOOLEAN, sat BOOLEAN, sun BOOLEAN, source VARCHAR
            )
            """
        )
        for trip_id, days, start_time, stops in MISSING_TRIPS:
            for index, (name, boarding, has_time) in enumerate(stops):
                row = [trip_id, "測試", "測試", "測試客運", stops[0][0], start_time, index + 1, name]
                row += [None if has_time else "大城鄉", boarding, has_time, *days, "測試來源"]
                marks = ", ".join(["?"] * len(row))
                connection.execute(f"INSERT INTO missing_stops VALUES ({marks})", row)
        for name in ("stop_times", "suspended_dates", "missing_stops"):
            connection.table(name).write_parquet(str(folder / f"{name}.parquet"))


def taiwan_time(day, hour, minute, second=0):
    return datetime(
        day.year, day.month, day.day, hour, minute, second,
        tzinfo=timetable.TAIWAN_TIME,
    )


class RuleTest(unittest.TestCase):
    """用小型測試資料檢查計算規則。"""

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as folder:
            write_test_data(Path(folder))
            connection = timetable.create_connection(Path(folder))
        cls.addClassCleanup(connection.close)
        patcher = patch.object(timetable, "_con", connection)
        patcher.start()
        cls.addClassCleanup(patcher.stop)
        # 測試資料只有一條路線，所以 1 條停駛就算假日
        limit = patch.object(timetable, "MIN_SUSPENDED_ROUTES", 1)
        limit.start()
        cls.addClassCleanup(limit.stop)

    def test_before_last_bus(self):
        result = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 12, 0))
        self.assertEqual(result["status"], timetable.STATUS_RUNNING)
        self.assertEqual(result["next_bus"]["trip_id"], "平日末班")
        self.assertEqual(result["last_bus"]["departure"], taiwan_time(MONDAY, 21, 0))
        self.assertEqual(result["last_bus"]["arrival"], taiwan_time(MONDAY, 21, 40))

    def test_next_bus_is_not_last_bus(self):
        result = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 7, 0))
        self.assertEqual(result["next_bus"]["trip_id"], "平日早班")
        self.assertEqual(result["last_bus"]["trip_id"], "平日末班")

    def test_exact_departure_time(self):
        """整點還算有車，過 1 秒就算開走。"""
        on_time = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 21, 0))
        late = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 21, 0, 1))
        self.assertEqual(on_time["status"], timetable.STATUS_RUNNING)
        self.assertEqual(late["status"], timetable.STATUS_ENDED)

    def test_after_last_bus(self):
        result = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 22, 0))
        self.assertEqual(result["status"], timetable.STATUS_ENDED)
        self.assertIsNone(result["next_bus"])
        self.assertEqual(result["last_bus"]["trip_id"], "平日末班")
        tomorrow = MONDAY + timedelta(days=1)
        self.assertEqual(
            result["next_first_bus"]["departure"], taiwan_time(tomorrow, 8, 0)
        )

    def check_outage(self, result, last_departure, first_departure):
        self.assertEqual(result["outage"]["last_bus"]["departure"], last_departure)
        self.assertEqual(result["outage"]["first_bus"]["departure"], first_departure)

    def test_outage_before_first_bus(self):
        """凌晨首班車還沒開，斷線時段從前一天末班車算起。"""
        friday = SATURDAY - timedelta(days=1)
        result = timetable.find_buses("中途", "家", taiwan_time(SATURDAY, 3, 0))
        self.assertEqual(result["status"], timetable.STATUS_NOT_STARTED)
        self.assertEqual(result["next_bus"]["trip_id"], "假日班")
        self.check_outage(result, taiwan_time(friday, 21, 20), taiwan_time(SATURDAY, 10, 20))
        self.assertTrue(result["outage"]["is_certain"])

    def test_outage_is_the_same_before_and_after_midnight(self):
        """同一段斷線時間，過了午夜查詢的結果不變。"""
        friday = SATURDAY - timedelta(days=1)
        before = timetable.find_buses("中途", "家", taiwan_time(friday, 23, 59))
        after = timetable.find_buses("中途", "家", taiwan_time(SATURDAY, 0, 0))
        self.assertEqual(before["status"], timetable.STATUS_ENDED)
        self.assertEqual(after["status"], timetable.STATUS_NOT_STARTED)
        self.assertEqual(before["outage"], after["outage"])

    def test_outage_ends_when_first_bus_leaves(self):
        """首班車發車的那一刻仍算斷線，過 1 秒就恢復。"""
        on_time = timetable.find_buses("中途", "家", taiwan_time(MONDAY, 8, 20))
        late = timetable.find_buses("中途", "家", taiwan_time(MONDAY, 8, 20, 1))
        self.assertEqual(on_time["status"], timetable.STATUS_NOT_STARTED)
        self.assertEqual(late["status"], timetable.STATUS_RUNNING)
        self.assertIsNone(late["outage"])

    def test_outage_covers_days_without_service(self):
        """中間幾天沒有車時，斷線時段延續到下一個有車的日子。"""
        last_saturday = SATURDAY - timedelta(days=7)
        result = timetable.find_buses("夜站", "夜家", taiwan_time(MONDAY, 12, 0))
        self.assertEqual(result["status"], timetable.STATUS_NO_SERVICE)
        self.check_outage(result, taiwan_time(last_saturday, 23, 50), taiwan_time(SATURDAY, 23, 50))

    def test_outage_with_missing_trip_is_not_certain(self):
        """缺少時刻的班次可能在這段時間行駛，不能當成確定的斷線時段。"""
        result = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 3, 0))
        self.assertEqual(result["status"], timetable.STATUS_NOT_STARTED)
        self.assertFalse(result["outage"]["is_certain"])

    def test_no_outage_without_times(self):
        for origin, home in [("不存在", "家"), ("車站", "新站")]:
            with self.subTest(origin=origin, home=home):
                self.assertIsNone(timetable.find_buses(origin, home, taiwan_time(MONDAY, 3, 0))["outage"])

    def test_opposite_direction_is_excluded(self):
        trips = timetable.get_departures("車站", "家", MONDAY)
        self.assertEqual([bus["trip_id"] for bus in trips], ["平日早班", "平日末班"])

    def test_weekday_and_weekend(self):
        trips = timetable.get_departures("車站", "家", SATURDAY)
        self.assertEqual([bus["trip_id"] for bus in trips], ["假日班"])

    def test_after_midnight_uses_previous_service_day(self):
        """星期日 00:05 查詢，星期六的車 00:10 才到中繼站，仍算有車。"""
        sunday = SATURDAY + timedelta(days=1)
        result = timetable.find_buses("中繼", "夜家", taiwan_time(sunday, 0, 5))
        self.assertEqual(result["status"], timetable.STATUS_RUNNING)
        self.assertEqual(result["service_date"], SATURDAY)
        self.assertEqual(result["last_bus"]["departure"], taiwan_time(sunday, 0, 10))

    def test_before_midnight(self):
        result = timetable.find_buses("夜站", "夜家", taiwan_time(SATURDAY, 23, 0))
        sunday = SATURDAY + timedelta(days=1)
        self.assertEqual(result["last_bus"]["departure"], taiwan_time(SATURDAY, 23, 50))
        self.assertEqual(result["last_bus"]["arrival"], taiwan_time(sunday, 0, 30))

    def test_no_service_today(self):
        result = timetable.find_buses("夜站", "夜家", taiwan_time(MONDAY, 12, 0))
        self.assertEqual(result["status"], timetable.STATUS_NO_SERVICE)
        self.assertIsNone(result["last_bus"])
        self.assertEqual(
            result["next_first_bus"]["departure"], taiwan_time(SATURDAY, 23, 50)
        )

    def test_no_data(self):
        now = taiwan_time(MONDAY, 12, 0)
        for origin, home in [("不存在", "家"), ("車站", "夜家"), ("' OR 1=1 --", "家")]:
            with self.subTest(origin=origin, home=home):
                result = timetable.find_buses(origin, home, now)
                self.assertEqual(result["status"], timetable.STATUS_NO_DATA)
                self.assertIsNone(result["next_first_bus"])

    def test_suspended_trip(self):
        result = timetable.find_buses("車站", "家", taiwan_time(SUSPENDED_MONDAY, 7, 0))
        self.assertEqual(result["last_bus"]["trip_id"], "平日早班")
        self.assertTrue(result["has_suspension"])
        normal = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 7, 0))
        self.assertFalse(normal["has_suspension"])

    def test_boarding_limits(self):
        self.assertEqual(len(timetable.get_departures("甲", "乙", MONDAY)), 1)
        self.assertEqual(timetable.get_departures("下客站", "乙", MONDAY), [])
        self.assertEqual(timetable.get_departures("甲", "上客站", MONDAY), [])

    def test_stop_lists(self):
        self.assertEqual(timetable.list_home_stops("大城鄉"), ["家", "新站"])
        self.assertEqual(timetable.list_timed_origins("家"), ["中途", "車站"])
        # 新站只出現在缺少時刻的班次，也要能選到
        self.assertEqual(timetable.list_origin_stops("家"), ["中途", "新站", "車站"])

    def test_missing_trip_keeps_known_buses(self):
        """有缺少時刻的班次時，查得到的班次照常計算，並列出缺漏。"""
        result = timetable.find_buses("車站", "家", taiwan_time(MONDAY, 12, 0))
        self.assertEqual(result["last_bus"]["trip_id"], "平日末班")
        self.assertEqual([trip["trip_id"] for trip in result["missing_trips"]], ["缺時刻"])
        self.assertTrue(result["missing_trips"][0]["runs_today"])
        weekend = timetable.find_buses("車站", "家", taiwan_time(SATURDAY, 9, 0))
        self.assertFalse(weekend["missing_trips"][0]["runs_today"])

    def test_only_missing_trips(self):
        """只有缺少時刻的班次時，不能寫成查無資料或當日無班次。"""
        for origin, home in [("車站", "新站"), ("新站", "家")]:
            with self.subTest(origin=origin, home=home):
                result = timetable.find_buses(origin, home, taiwan_time(MONDAY, 12, 0))
                self.assertEqual(result["status"], timetable.STATUS_NO_TIME)
                self.assertIsNone(result["last_bus"])

    def test_missing_trip_does_not_affect_other_stops(self):
        for origin, home in [("中途", "家"), ("家", "車站")]:
            with self.subTest(origin=origin, home=home):
                result = timetable.find_buses(origin, home, taiwan_time(MONDAY, 12, 0))
                self.assertEqual(result["missing_trips"], [])

    def test_loop_route_keeps_first_arrival(self):
        """環狀路線經過家鄉站兩次時，只列先到的那一次。"""
        trips = timetable.get_departures("環站", "環家", MONDAY)
        self.assertEqual([bus["arrival"] for bus in trips], [taiwan_time(MONDAY, 10, 10)])
        from_far = timetable.get_departures("遠處", "環家", MONDAY)
        self.assertEqual([bus["arrival"] for bus in from_far], [taiwan_time(MONDAY, 10, 50)])

    def test_utc_time_is_converted(self):
        """UTC 13:30 是臺灣 21:30，末班車已經開走。"""
        now = datetime(2026, 12, 14, 13, 30, tzinfo=timezone.utc)
        result = timetable.find_buses("車站", "家", now)
        self.assertEqual(result["status"], timetable.STATUS_ENDED)

    def test_time_without_timezone_is_rejected(self):
        with self.assertRaises(ValueError):
            timetable.find_buses("車站", "家", datetime(2026, 12, 14, 12, 0))

    def test_time_type(self):
        bus = timetable.get_departures("車站", "家", MONDAY)[0]
        self.assertEqual((bus["departure_type"], bus["arrival_type"]), ("表訂", "推估"))


    def test_last_scheduled_bus(self):
        """末班車是推估時，另外找得到較早的表訂車；全是推估時為 None。"""
        now = taiwan_time(MONDAY, 12, 0)
        result = timetable.find_buses("中途", "丙", now)
        self.assertEqual(result["last_bus"]["trip_id"], "經過中途")
        self.assertEqual(result["last_scheduled_bus"]["trip_id"], "中途發車")
        only_estimated = timetable.find_buses("中途", "家", now)
        self.assertIsNone(only_estimated["last_scheduled_bus"])

    def test_town_trips(self):
        """不分方向列出停靠該鄉的車次，並扣除停駛與當天不行駛的班次。"""
        def list_trips(day):
            return [(trip["trip_id"], trip["departure_minutes"]) for trip in timetable.list_town_trips("大城鄉", day)]

        self.assertEqual(list_trips(MONDAY), [("平日早班", 520), ("平日末班", 1300), ("反方向", 1380)])
        self.assertEqual(list_trips(SUSPENDED_MONDAY), [("平日早班", 520), ("反方向", 1380)])
        self.assertEqual(list_trips(SATURDAY), [("假日班", 640), ("反方向", 1380)])

    def test_town_counts(self):
        """有時刻與缺少時刻的車次分開計算，並扣除停駛的班次。"""
        def count(day):
            rows = {row["town"]: row for row in timetable.list_town_counts(day)}
            return rows["大城鄉"]["trip_count"], rows["大城鄉"]["untimed_count"]

        self.assertEqual(count(MONDAY), (3, 1))
        self.assertEqual(count(SUSPENDED_MONDAY), (2, 1))
        self.assertEqual(count(SATURDAY), (2, 0))

    def test_expired(self):
        data_date = date(2026, 12, 25)
        self.assertFalse(timetable.is_expired(data_date, date(2027, 1, 24)))
        self.assertTrue(timetable.is_expired(data_date, date(2027, 1, 25)))


class RealDataTest(unittest.TestCase):
    """確認 data/timetable/ 的真實班表可以查詢。"""

    def test_last_scheduled_bus_example(self):
        """二林轉運站往西港：末班車是推估的 6737，最後一班表訂車是 6712A。"""
        now = taiwan_time(date(2026, 12, 28), 12, 0)
        result = timetable.find_buses("二林轉運站", "西港", now)
        last, scheduled = result["last_bus"], result["last_scheduled_bus"]
        self.assertEqual((last["sub_route_name"], last["departure_type"]), ("6737", "推估"))
        self.assertEqual(last["departure"], taiwan_time(date(2026, 12, 28), 18, 26))
        self.assertEqual(scheduled["sub_route_name"], "6712A")
        self.assertEqual(scheduled["departure"], taiwan_time(date(2026, 12, 28), 17, 50))

    def test_town_trips_match_parquet(self):
        """26 個鄉鎮市的班次數與直接查 Parquet 的結果相同，同一車次只算一次。"""
        path = str(timetable.DATA_DIR / "stop_times.parquet")
        for column, day in (("mon", date(2026, 12, 28)), ("sat", date(2027, 1, 9))):
            with duckdb.connect() as connection:
                rows = connection.execute(
                    f"SELECT town, count(DISTINCT trip_id) FROM read_parquet(?) WHERE {column} GROUP BY town", [path]
                ).fetchall()
            expected = {town: count for town, count in rows if town}
            self.assertEqual(len(expected), 26)
            counts = {row["town"]: row["trip_count"] for row in timetable.list_town_counts(day)}
            self.assertEqual(counts, expected)
            for town in expected:
                with self.subTest(town=town, day=day):
                    self.assertEqual(len(timetable.list_town_trips(town, day)), expected[town])

    def test_every_stop_has_routes(self):
        """選單列得出來的站都要有路線，而且和站牌清單完全相同。"""
        rows = timetable.run_query("SELECT DISTINCT town FROM stop_times WHERE town IS NOT NULL", [])
        for town in [row["town"] for row in rows]:
            with self.subTest(town=town):
                self.assertEqual(set(timetable.list_home_routes(town)), set(timetable.list_home_stops(town)))
        for home in timetable.list_home_stops("芳苑鄉") + ["鹿港站", "潭墘村"]:
            with self.subTest(home=home):
                routes = timetable.list_origin_routes(home)
                routes.pop(home, None)  # 環狀路線會經過同一站兩次，但不能當出發站
                self.assertEqual(set(routes), set(timetable.list_origin_stops(home)))

    def test_origin_routes_are_direct(self):
        """出發站只列直達的路線：主要編號要和直達路線的查詢結果一致。"""
        origin_routes = timetable.list_origin_routes("芳苑")
        for origin in timetable.list_origin_stops("芳苑"):
            with self.subTest(origin=origin):
                direct = timetable.list_direct_routes(origin, "芳苑")
                self.assertTrue(direct)
                expected = {row["sub_route_name"].rstrip("ABCDEFG") for row in direct}
                self.assertEqual(set(origin_routes[origin]), expected)

    def test_routes_are_sorted_by_number(self):
        """6路要排在 10路前面。"""
        for routes in timetable.list_home_routes("彰化市").values():
            self.assertEqual(routes, sorted(set(routes), key=lambda name: (len(name), name)))

    def test_every_town_and_stop_has_origin(self):
        rows = timetable.run_query(
            "SELECT DISTINCT town FROM stop_times WHERE town IS NOT NULL", []
        )
        self.assertEqual(len(rows), 26)
        for town in [row["town"] for row in rows]:
            stops = timetable.list_home_stops(town)
            self.assertTrue(stops, town)
            for stop in stops:
                with self.subTest(town=town, stop=stop):
                    self.assertTrue(timetable.list_origin_stops(stop))

    def test_known_missing_routes(self):
        """臺中往鹿港、鹿港往線西的車缺少時刻，但都要選得到。"""
        now = taiwan_time(date(2026, 12, 28), 12, 0)
        for origin, home, route, count in [
            ("臺中車站(復興路)", "鹿港站", "6290", 35),
            ("鹿港乘車處", "頂見口", "6902", 6),
        ]:
            with self.subTest(origin=origin, home=home):
                self.assertIn(origin, timetable.list_origin_stops(home))
                trips = timetable.find_buses(origin, home, now)["missing_trips"]
                names = [trip["sub_route_name"] for trip in trips]
                self.assertEqual(names.count(route), count)
        self.assertIn("鹿港站", timetable.list_home_stops("鹿港鎮"))
        self.assertIn("潭墘村", timetable.list_home_stops("大城鄉"))

    def test_one_suspended_route_is_not_a_holiday(self):
        """12/31 只有 1 條路線停駛，不能讓所有人看到假日提醒；元旦則要提醒。"""
        self.assertFalse(timetable.has_suspension(date(2026, 12, 31)))
        self.assertTrue(timetable.has_suspension(date(2027, 1, 1)))

    def test_same_name_stops_are_separated(self):
        """芳苑與伸港都有草湖，兩邊的路線不能混在一起。"""
        self.assertIn("草湖（芳苑鄉）", timetable.list_home_stops("芳苑鄉"))
        self.assertIn("草湖（伸港鄉）", timetable.list_home_stops("伸港鄉"))
        sql = "SELECT DISTINCT route_name FROM stop_times WHERE stop_name = ?"
        fangyuan = {row["route_name"] for row in timetable.run_query(sql, ["草湖（芳苑鄉）"])}
        shengang = {row["route_name"] for row in timetable.run_query(sql, ["草湖（伸港鄉）"])}
        self.assertTrue(fangyuan and shengang)
        self.assertFalse(fangyuan & shengang)

    def test_service_areas_cover_every_town_and_period(self):
        for day_type in ("平日", "假日"):
            rows = timetable.list_service_areas(day_type)
            found = {(row["town"], row["period"]) for row in rows}
            self.assertEqual(len(rows), 52)
            self.assertEqual(len(found), 52)
        self.assertEqual(timetable.list_service_areas("不存在"), [])

    def test_map_stops(self):
        stops = timetable.list_map_stops()
        self.assertTrue(stops)
        for name in ("平日全天", "平日入夜後", "假日全天", "假日入夜後"):
            self.assertIn(name, stops[0])

    def test_external_access_is_disabled(self):
        path = str(timetable.DATA_DIR / "stop_times.parquet")
        with self.assertRaises(duckdb.PermissionException):
            timetable.run_query("SELECT * FROM read_parquet(?)", [path])

    def test_taiwan_now(self):
        self.assertEqual(timetable.get_taiwan_now().utcoffset(), timedelta(hours=8))


class DetourTest(unittest.TestCase):
    """用真實班表檢查改道期間不停靠的班次。"""

    def test_skipped_period(self):
        """12/31 中午到 1/3 不停靠，只限公告列出的路線與站牌。"""
        noon = taiwan_time(date(2026, 12, 31), 12, 0)
        self.assertFalse(timetable.is_skipped("6290", "鹿港鎮公所", noon - timedelta(minutes=1)))
        self.assertTrue(timetable.is_skipped("6290", "鹿港鎮公所", noon))
        self.assertTrue(timetable.is_skipped("6290", "舊台糖火車站", taiwan_time(date(2027, 1, 3), 23, 59)))
        self.assertFalse(timetable.is_skipped("6290", "舊台糖火車站", taiwan_time(date(2027, 1, 4), 0, 0)))
        self.assertFalse(timetable.is_skipped("6290", "鹿港站", noon))
        self.assertFalse(timetable.is_skipped("6900", "鹿港鎮公所", noon))

    def test_last_bus_uses_other_route(self):
        """施工期間，中小企銀往彰化的末班車改成 6900；結束後回到 6906。"""
        for day, expected in ((date(2026, 12, 30), ("6900", "21:21")), (date(2027, 1, 4), ("6906", "21:44"))):
            last = timetable.find_buses("中小企銀", "彰化", taiwan_time(day, 12, 0))["last_bus"]
            self.assertEqual((last["route_name"], f"{last['departure']:%H:%M}"), expected)

    def test_missing_trips(self):
        """元旦 6290 全天不停靠鹿港鎮公所，沒有時刻的班次也不列；鹿港站照常列出。"""
        noon = taiwan_time(date(2027, 1, 1), 12, 0)
        result = timetable.find_buses("臺中車站(復興路)", "鹿港鎮公所", noon)
        self.assertEqual((result["status"], result["missing_trips"]), (timetable.STATUS_NO_SERVICE, []))
        result = timetable.find_buses("臺中車站(復興路)", "鹿港站", noon)
        self.assertEqual(result["status"], timetable.STATUS_NO_TIME)
        self.assertTrue(result["missing_trips"])

    def test_no_direct_bus(self):
        """直達車全部不停靠時，當天沒有班次，並找出恢復後的首班車。"""
        result = timetable.find_buses("下見口", "市公所", taiwan_time(date(2026, 12, 31), 12, 0))
        self.assertEqual(result["status"], timetable.STATUS_NO_SERVICE)
        self.assertEqual(len(result["detours"]), 1)
        self.assertEqual(result["next_first_bus"]["departure"].date(), date(2027, 1, 1))

    def test_construction_ends_after_new_years_eve(self):
        """彰化客運的施工改道到 12/31 為止，出發站與家鄉站都要檢查。"""
        skipped = set(timetable.DETOURS[1]["routes"])
        for origin, home in (("民生路口", "鹿港乘車處"), ("鹿港乘車處", "民生國小")):
            before = timetable.get_departures(origin, home, date(2026, 12, 31))
            after = timetable.get_departures(origin, home, date(2027, 1, 1))
            self.assertFalse(skipped & {trip["route_name"] for trip in before})
            self.assertTrue(skipped & {trip["route_name"] for trip in after})

    def test_notice_period(self):
        """開始前一天提醒，結束後消失；沒有相關路線的兩站不提醒。"""
        def count(origin, home, day, hour):
            return len(timetable.list_detours(origin, home, taiwan_time(day, hour, 0)))

        taichung = "臺中車站(復興路)"
        self.assertEqual(count(taichung, "鹿港鎮公所", date(2026, 12, 30), 11), 0)
        self.assertEqual(count(taichung, "鹿港鎮公所", date(2026, 12, 30), 12), 1)
        self.assertEqual(count(taichung, "鹿港鎮公所", date(2027, 1, 3), 23), 1)
        self.assertEqual(count(taichung, "鹿港鎮公所", date(2027, 1, 4), 0), 0)
        self.assertEqual(count(taichung, "鹿港站", date(2027, 1, 1), 12), 0)
        # 6290 往臺中方向在縣內只能上車，不是這兩站的直達車
        self.assertEqual(count("鹿港鎮公所", "福興鄉公所", date(2027, 1, 1), 12), 0)
        self.assertEqual(count("二林轉運站", "西港", date(2026, 12, 31), 12), 0)

    def test_names_exist_in_timetable(self):
        """公告的路線與站名都要能對到班表，避免打錯字而沒有作用。"""
        for detour in timetable.DETOURS:
            for stop in detour["stops"]:
                rows = timetable.run_query("SELECT DISTINCT route_name FROM stop_times WHERE stop_name = ?", [stop])
                self.assertTrue({row["route_name"] for row in rows} & set(detour["routes"]), stop)


class DirectRouteTest(unittest.TestCase):
    """檢查直達路線，用來對應即時資料。"""

    def test_direction_matters(self):
        go = timetable.list_direct_routes("二林轉運站", "西港")
        back = timetable.list_direct_routes("西港", "二林轉運站")
        self.assertTrue(go and back)
        self.assertFalse({row["sub_route_uid"] for row in go} & {row["sub_route_uid"] for row in back})

    def test_includes_routes_without_times(self):
        names = {row["sub_route_name"] for row in timetable.list_direct_routes("鹿港乘車處", "頂見口")}
        self.assertIn("6902", names)

    def test_unknown_stop(self):
        self.assertEqual(timetable.list_direct_routes("不存在", "西港"), [])

    def test_ride_ranges_cover_the_direct_routes(self):
        """每條直達路線都要有站序，出發站在家鄉站之前。鹿港到頂見口缺少時刻，也要查得到。"""
        for origin, home in (("二林轉運站", "西港"), ("鹿港乘車處", "頂見口")):
            ranges = timetable.list_ride_ranges(origin, home)
            expected = {row["sub_route_uid"] for row in timetable.list_direct_routes(origin, home)}
            self.assertEqual({row["sub_route_uid"] for row in ranges}, expected)
            for row in ranges:
                self.assertLess(row["origin_sequence"], row["home_sequence"])
        self.assertEqual(timetable.list_ride_ranges("不存在", "西港"), [])


if __name__ == "__main__":
    unittest.main()
