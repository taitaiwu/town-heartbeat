"""live.py 的自動測試。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

全部使用模擬回應與假時鐘，不會連網，也不會呼叫 TDX。
"""

import gzip
import io
import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import live
import timetable

ROWS = [{"RouteUID": "THB6707", "StopUID": "THB1", "EstimateTime": 120}]
SNAPSHOT_TIME = datetime(2026, 12, 28, 18, 0, tzinfo=timetable.TAIWAN_TIME)
SNAPSHOT = live.make_result(live.KIND_SNAPSHOT, [{"StopUID": "快照站"}], SNAPSHOT_TIME)
FAKE_KEYS = {"TDX_CLIENT_ID": "test-id", "TDX_CLIENT_SECRET": "test-secret"}


class FakeResponse:
    """假的 HTTP 回應。"""

    def __init__(self, content, is_gzip=True):
        body = content if isinstance(content, bytes) else json.dumps(content).encode()
        self.body = gzip.compress(body) if is_gzip else body
        self.headers = {"Content-Encoding": "gzip"} if is_gzip else {}

    def __enter__(self):
        return self

    def __exit__(self, *details):
        return False

    def read(self):
        return self.body


class FakeTdx:
    """假的 TDX，記錄登入與查詢各被呼叫幾次。"""

    def __init__(self):
        self.logins = 0
        self.requests = []
        self.live_answer = ROWS
        self.login_error = None
        self.delay = 0

    def urlopen(self, request, timeout):
        if request.full_url == live.TOKEN_URL:
            self.logins += 1
            if self.login_error is not None:
                raise self.login_error
            token = f"token-{self.logins}"
            return FakeResponse({"access_token": token, "expires_in": 86400})
        self.requests.append(request)
        time.sleep(self.delay)
        if isinstance(self.live_answer, Exception):
            raise self.live_answer
        if isinstance(self.live_answer, FakeResponse):
            return self.live_answer
        return FakeResponse(self.live_answer)


def http_error(status):
    return urllib.error.HTTPError("https://example.test", status, "", {}, io.BytesIO())


class LiveTestCase(unittest.TestCase):
    """共用準備：假的 TDX、假時鐘、假金鑰。"""

    def setUp(self):
        self.tdx = FakeTdx()
        self.now = 1000.0
        self.cache = live.LiveCache(SNAPSHOT, clock=lambda: self.now)
        environment = {**FAKE_KEYS, "LIVE_MODE": "live"}
        for patcher in (
            patch("urllib.request.urlopen", self.tdx.urlopen),
            patch.dict("os.environ", environment),
            patch.object(live, "_cache", self.cache),
            patch.object(live, "_snapshot", SNAPSHOT),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class CacheTest(LiveTestCase):
    def test_first_call_returns_live_data(self):
        result = live.get_live_data()
        self.assertEqual(result["kind"], live.KIND_LIVE)
        self.assertEqual(result["rows"], ROWS)
        self.assertEqual(result["message"], "")
        self.assertIsNotNone(result["fetched_at"].tzinfo)

    def test_no_call_until_someone_asks(self):
        self.assertEqual((self.tdx.logins, len(self.tdx.requests)), (0, 0))

    def test_only_one_call_within_60_seconds(self):
        for _ in range(5):
            live.get_live_data()
        self.now += 59.9
        live.get_live_data()
        self.assertEqual(len(self.tdx.requests), 1)

    def test_calls_again_after_60_seconds_and_reuses_token(self):
        live.get_live_data()
        self.now += 60
        live.get_live_data()
        self.assertEqual(len(self.tdx.requests), 2)
        self.assertEqual(self.tdx.logins, 1)

    def test_token_is_renewed_before_it_expires(self):
        live.get_live_data()
        self.now += 86400 - live.TOKEN_MARGIN_SECONDS
        live.get_live_data()
        self.assertEqual(self.tdx.logins, 2)

    def test_simultaneous_users_share_one_call(self):
        self.tdx.delay = 0.1
        results = []
        start = threading.Barrier(10)

        def visit():
            start.wait()
            results.append(live.get_live_data())

        threads = [threading.Thread(target=visit) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(self.tdx.requests), 1)
        self.assertEqual([item["kind"] for item in results], [live.KIND_LIVE] * 10)

    def test_empty_response_is_a_valid_result(self):
        self.tdx.live_answer = []
        result = live.get_live_data()
        self.assertEqual((result["kind"], result["rows"]), (live.KIND_LIVE, []))


class FailureTest(LiveTestCase):
    def test_failure_without_history_uses_snapshot(self):
        failures = {
            "429": http_error(429),
            "500": http_error(500),
            "逾時": TimeoutError("timed out"),
            "斷網": urllib.error.URLError("no network"),
            "壞掉的內容": FakeResponse(b"<html>", is_gzip=False),
            "不是清單": {"message": "error"},
            "筆數達上限": [{}] * live.MAX_ROWS,
        }
        for name, answer in failures.items():
            with self.subTest(name):
                self.tdx.live_answer = answer
                result = live.LiveCache(SNAPSHOT, clock=lambda: self.now).get()
                self.assertEqual(result["kind"], live.KIND_SNAPSHOT)
                self.assertEqual(result["fetched_at"], SNAPSHOT_TIME)
                self.assertNotEqual(result["message"], "")

    def test_failure_uses_last_success_with_its_original_time(self):
        first = live.get_live_data()
        self.now += 60
        self.tdx.live_answer = http_error(429)
        result = live.get_live_data()
        self.assertEqual(result["kind"], live.KIND_LAST_SUCCESS)
        self.assertEqual(result["rows"], ROWS)
        self.assertEqual(result["fetched_at"], first["fetched_at"])
        self.assertIn("429", result["message"])

    def test_waits_before_retrying_then_recovers(self):
        self.tdx.live_answer = http_error(429)
        live.get_live_data()
        self.now += 59.9
        live.get_live_data()
        self.assertEqual(len(self.tdx.requests), 1)

        self.tdx.live_answer = ROWS
        self.now += 0.1
        result = live.get_live_data()
        self.assertEqual(len(self.tdx.requests), 2)
        self.assertEqual((result["kind"], result["message"]), (live.KIND_LIVE, ""))

    def test_rejected_token_triggers_new_login_next_time(self):
        self.tdx.live_answer = http_error(401)
        live.get_live_data()
        self.assertEqual(self.tdx.logins, 1)
        self.now += 60
        self.tdx.live_answer = ROWS
        self.assertEqual(live.get_live_data()["kind"], live.KIND_LIVE)
        self.assertEqual(self.tdx.logins, 2)

    def test_wrong_key_does_not_query_or_leak_the_key(self):
        self.tdx.login_error = http_error(401)
        result = live.get_live_data()
        live.get_live_data()
        self.assertEqual((self.tdx.logins, len(self.tdx.requests)), (1, 0))
        self.assertEqual(result["kind"], live.KIND_SNAPSHOT)
        self.assertNotIn("test-secret", result["message"])

    def test_missing_key_does_not_connect(self):
        with patch.dict("os.environ", {"TDX_CLIENT_SECRET": ""}):
            result = live.get_live_data()
        self.assertEqual(self.tdx.logins, 0)
        self.assertEqual(result["kind"], live.KIND_SNAPSHOT)
        self.assertIn("金鑰", result["message"])


class SnapshotTest(LiveTestCase):
    def assert_snapshot_without_call(self, result):
        self.assertEqual(result["kind"], live.KIND_SNAPSHOT)
        self.assertEqual(result["fetched_at"], SNAPSHOT_TIME)
        self.assertEqual((self.tdx.logins, len(self.tdx.requests)), (0, 0))

    def test_page_switch_uses_snapshot(self):
        self.assert_snapshot_without_call(live.get_live_data(use_snapshot=True))

    def test_only_live_mode_may_call_tdx(self):
        for mode in ("", "snapshot", "打錯字"):
            with self.subTest(mode), patch.dict("os.environ", {"LIVE_MODE": mode}):
                self.assert_snapshot_without_call(live.get_live_data())

    def test_load_snapshot_file(self):
        content = {"requested_at": SNAPSHOT_TIME.isoformat(), "rows": ROWS}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "live_n1.json"
            path.write_text(json.dumps(content), encoding="utf-8")
            result = live.load_snapshot(path)
        self.assertEqual(result["kind"], live.KIND_SNAPSHOT)
        self.assertEqual(result["rows"], ROWS)
        self.assertEqual(result["fetched_at"], SNAPSHOT_TIME)

    def test_missing_or_broken_snapshot_does_not_crash(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "live_n1.json"
            self.assertEqual(live.load_snapshot(path)["kind"], live.KIND_NONE)
            for text in ("{壞掉", "[]", '{"rows": []}'):
                with self.subTest(text):
                    path.write_text(text, encoding="utf-8")
                    self.assertEqual(live.load_snapshot(path)["kind"], live.KIND_NONE)


class VehicleDataTest(LiveTestCase):
    """檢查車輛位置的快取，與預估到站分開計算。"""

    def setUp(self):
        super().setUp()
        cache = live.LiveCache(SNAPSHOT, clock=lambda: self.now, request=live.request_vehicle_rows)
        for name, value in (("_vehicle_cache", cache), ("_vehicle_snapshot", SNAPSHOT)):
            patcher = patch.object(live, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_request_asks_for_positions_of_all_routes(self):
        live.get_vehicle_data()
        address = self.tdx.requests[0].full_url
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(address).query)
        self.assertTrue(address.startswith(live.VEHICLE_URL + "?"))
        self.assertEqual(query["$select"], [live.VEHICLE_COLUMNS])
        for route_id in live.ROUTE_IDS:
            self.assertIn(f"RouteUID eq '{route_id}'", query["$filter"][0])

    def test_only_one_call_within_60_seconds(self):
        for _ in range(5):
            live.get_vehicle_data()
        self.assertEqual(len(self.tdx.requests), 1)
        self.now += 60
        live.get_vehicle_data()
        self.assertEqual(len(self.tdx.requests), 2)

    def test_arrivals_and_positions_do_not_mix(self):
        self.tdx.live_answer = [{"PlateNumb": "車"}]
        live.get_vehicle_data()
        self.tdx.live_answer = ROWS
        self.assertEqual(live.get_live_data()["rows"], ROWS)
        self.assertEqual(live.get_vehicle_data()["rows"], [{"PlateNumb": "車"}])

    def test_snapshot_mode_does_not_connect(self):
        self.assertEqual(live.get_vehicle_data(use_snapshot=True)["kind"], live.KIND_SNAPSHOT)
        with patch.dict("os.environ", {"LIVE_MODE": ""}):
            self.assertEqual(live.get_vehicle_data()["kind"], live.KIND_SNAPSHOT)
        self.assertEqual((self.tdx.logins, len(self.tdx.requests)), (0, 0))

    def test_failure_falls_back(self):
        self.tdx.live_answer = http_error(429)
        result = live.get_vehicle_data()
        self.assertEqual(result["kind"], live.KIND_SNAPSHOT)
        self.assertIn("429", result["message"])


    def test_recent_results_are_kept_for_movement(self):
        for _ in range(live.HISTORY_SIZE + 2):
            live.get_vehicle_data()
            self.now += 60
        result = live.get_vehicle_data()
        self.assertEqual(len(result["frames"]), live.HISTORY_SIZE)
        self.assertEqual(result["frames"][-1]["rows"], result["rows"])

    def test_vehicle_snapshots_are_joined_in_order(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            self.assertEqual(live.load_vehicle_snapshot(folder)["kind"], live.KIND_NONE)
            for minute in (1, 0, 2):
                moment = SNAPSHOT_TIME.replace(minute=minute)
                content = {"requested_at": moment.isoformat(), "rows": [{"PlateNumb": str(minute)}]}
                path = folder / f"live_a1_20261228_18{minute:02d}00.json"
                path.write_text(json.dumps(content), encoding="utf-8")
            (folder / "live_a1_20261228_180300.json").write_text("{壞掉", encoding="utf-8")
            result = live.load_vehicle_snapshot(folder)
        self.assertEqual(result["kind"], live.KIND_SNAPSHOT)
        self.assertEqual([frame["fetched_at"].minute for frame in result["frames"]], [0, 1, 2])
        self.assertEqual(result["rows"], [{"PlateNumb": "2"}])


class RequestTest(LiveTestCase):
    def test_request_follows_quota_rules(self):
        live.get_live_data()
        request = self.tdx.requests[0]
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(request.full_url).query)
        self.assertEqual(request.get_header("Accept-encoding"), "gzip")
        self.assertEqual(request.get_header("Authorization"), "Bearer token-1")
        self.assertEqual(query["$select"], [live.LIVE_COLUMNS])
        for route_id in live.ROUTE_IDS:
            self.assertIn(f"RouteUID eq '{route_id}'", query["$filter"][0])

    def test_cache_and_retry_are_at_least_60_seconds(self):
        self.assertGreaterEqual(live.CACHE_SECONDS, 60)
        self.assertGreaterEqual(live.RETRY_SECONDS, 60)

    def test_routes_match_the_timetable(self):
        """即時資料涵蓋班表中的全部路線，路線代碼是 trip_id 的前 7 個字。"""
        for prefix, route_ids in (("THB%", live.ROUTE_IDS), ("CHA%", live.CITY_ROUTE_IDS)):
            rows = timetable.run_query(
                "SELECT DISTINCT left(trip_id, 7) AS route_id FROM stop_times WHERE trip_id LIKE ?",
                [prefix],
            )
            self.assertEqual(sorted(route_ids), sorted(row["route_id"] for row in rows))


class CityTest(LiveTestCase):
    """檢查市區公車的查詢，以及和公路客運合併的規則。"""

    BOTH = (live.INTERCITY, live.CITY)

    def setUp(self):
        super().setUp()
        self.city_snapshot = live.make_result(live.KIND_SNAPSHOT, [{"StopUID": "市區快照站"}], SNAPSHOT_TIME)
        cache = live.LiveCache(
            self.city_snapshot, clock=lambda: self.now, request=live.request_city_live_rows, tokens=self.cache.tokens
        )
        for name, value in (("_city_cache", cache), ("_city_snapshot", self.city_snapshot)):
            patcher = patch.object(live, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def make(self, kind, name, minutes=0, message=""):
        moment = SNAPSHOT_TIME + timedelta(minutes=minutes)
        return live.make_result(kind, [{"PlateNumb": name}], moment, message)

    def combine(self, intercity, city):
        return live.combine_results({live.INTERCITY: intercity, live.CITY: city})

    def test_only_asks_for_needed_system(self):
        live.get_live_data()
        self.assertTrue(self.tdx.requests[0].full_url.startswith(live.LIVE_URL + "?"))
        live.get_live_data(systems=(live.CITY,))
        self.assertEqual(len(self.tdx.requests), 2)
        address = self.tdx.requests[1].full_url
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(address).query)
        self.assertTrue(address.startswith(live.CITY_LIVE_URL + "?"))
        self.assertIn("DataTime", query["$select"][0].split(","))
        self.assertEqual(query["$filter"][0].count("RouteUID eq"), len(live.CITY_ROUTE_IDS))

    def test_both_share_login_and_cache(self):
        for _ in range(3):
            result = live.get_live_data(systems=self.BOTH)
        self.assertEqual((self.tdx.logins, len(self.tdx.requests)), (1, 2))
        self.assertEqual((result["kind"], len(result["rows"])), (live.KIND_LIVE, 2 * len(ROWS)))

    def test_snapshot_mode_does_not_connect(self):
        result = live.get_live_data(True, self.BOTH)
        self.assertEqual([row["StopUID"] for row in result["rows"]], ["快照站", "市區快照站"])
        self.assertEqual((self.tdx.logins, len(self.tdx.requests)), (0, 0))

    def test_snapshot_is_never_mixed_with_current_data(self):
        result = self.combine(self.make(live.KIND_LIVE, "A", 60), self.make(live.KIND_SNAPSHOT, "B", 0, "HTTP 429"))
        self.assertEqual((result["kind"], result["rows"]), (live.KIND_LIVE, [{"PlateNumb": "A"}]))
        self.assertEqual(result["message"], "市區公車：HTTP 429")

    def test_mixed_result_is_not_called_live(self):
        result = self.combine(
            self.make(live.KIND_LIVE, "A", 2), self.make(live.KIND_LAST_SUCCESS, "B", 1, "HTTP 429"))
        self.assertEqual((result["kind"], len(result["rows"])), (live.KIND_LAST_SUCCESS, 2))
        self.assertEqual(result["fetched_at"], SNAPSHOT_TIME + timedelta(minutes=1))

    def test_old_result_is_dropped(self):
        result = self.combine(
            self.make(live.KIND_LIVE, "A", 30), self.make(live.KIND_LAST_SUCCESS, "B", 0, "HTTP 429"))
        self.assertEqual((result["kind"], result["rows"]), (live.KIND_LIVE, [{"PlateNumb": "A"}]))

    def test_nothing_available(self):
        empty = live.make_result(live.KIND_NONE, [], None, "沒有快照檔")
        result = self.combine(empty, empty)
        self.assertEqual(result["kind"], live.KIND_NONE)
        self.assertIn("市區公車：沒有快照檔", result["message"])

    def test_frames_are_paired_from_the_newest(self):
        first, last = self.make(live.KIND_LIVE, "A1", 0), self.make(live.KIND_LIVE, "A2", 1)
        intercity = {**last, "frames": first["frames"] + last["frames"]}
        frames = self.combine(intercity, self.make(live.KIND_LIVE, "B", 1))["frames"]
        plates = [[row["PlateNumb"] for row in frame["rows"]] for frame in frames]
        self.assertEqual(plates, [["A1"], ["A2", "B"]])


def make_row(sub_route, stop, status=0, seconds=None, sent="2026-12-26T14:00:00+08:00"):
    """組成一筆 N1 資料。"""
    return {"SubRouteUID": sub_route, "StopUID": stop, "StopStatus": status,
            "EstimateTime": seconds, "SrcTransTime": sent}


def make_route(sub_route, name, stop):
    return {"sub_route_uid": sub_route, "sub_route_name": name, "operator": "員林客運", "stop_uid": stop}


def make_near_row(plate, sequence, countdown, seconds=300, sub_route="A1"):
    """組成一筆有車牌與剩餘站數的 N1 資料。"""
    row = make_row(sub_route, f"S{sequence}", 0, seconds)
    return {**row, "PlateNumb": plate, "StopSequence": sequence, "StopCountDown": countdown}


class ApproachTest(unittest.TestCase):
    """檢查公車離家鄉站還有幾站。家鄉站是第 20 站，出發站是第 10 站。"""

    RANGES = [{"sub_route_uid": "A1", "origin_sequence": 10, "home_sequence": 20}]

    def test_bus_behind_another_bus(self):
        """家鄉站只有前一輛車的資料時，後一輛要從前面的站換算，而且沒有預估時刻。"""
        rows = [make_near_row("NEAR", 20, 3), make_near_row("FAR", 15, 1), make_near_row("FAR", 16, 2)]
        near, far = live.find_approaching(rows, self.RANGES)
        self.assertEqual((near["plate"], near["stops_left"]), ("NEAR", 3))
        self.assertEqual(near["arrival"].minute, 5)
        self.assertEqual((far["plate"], far["stops_left"], far["arrival"]), ("FAR", 6, None))

    def test_same_bus_keeps_the_arrival_time(self):
        rows = [make_near_row("A", 18, 1), make_near_row("A", 20, 3), make_near_row("A", 19, 2)]
        for order in (rows, rows[::-1]):
            buses = live.find_approaching(order, self.RANGES)
            self.assertEqual(len(buses), 1)
            self.assertEqual(buses[0]["stops_left"], 3)
            self.assertIsNotNone(buses[0]["arrival"])

    def test_unrelated_rows_are_ignored(self):
        rows = [
            make_near_row("-1", 20, 0), make_near_row("PASSED", 21, 1), make_near_row("BEFORE", 10, 1),
            make_near_row("OTHER", 20, 1, sub_route="A2"), make_near_row("NOTIME", 20, 1, seconds=None),
            make_row("A1", "S20", 0, 60),
        ]
        self.assertEqual(live.find_approaching(rows, self.RANGES), [])


class ArrivalTest(unittest.TestCase):
    """檢查從即時資料挑出各路線的到站時間。"""

    def test_arrival_is_counted_from_source_time(self):
        items = live.find_arrivals([make_row("THB671001", "S1", 0, 480)], [make_route("THB671001", "6710", "S1")])
        self.assertEqual(items[0]["arrival"], datetime(2026, 12, 26, 14, 8, tzinfo=timetable.TAIWAN_TIME))

    def test_order_and_status(self):
        rows = [make_row("A1", "S1", 3), make_row("B1", "S1", 0, 900), make_row("C1", "S1", 0, 60)]
        routes = [make_route(uid, uid[0], "S1") for uid in ("D1", "A1", "B1", "C1")]
        items = live.find_arrivals(rows, routes)
        self.assertEqual([item["sub_route_name"] for item in items], ["C", "B", "A", "D"])
        self.assertEqual([item["status"] for item in items[2:]], ["末班車已過", live.STATUS_UNKNOWN])

    def test_other_direction_and_stop_are_ignored(self):
        """反方向或其他站的車不能當成到出發站的車。"""
        rows = [make_row("THB671002", "S1", 0, 60), make_row("THB671001", "S2", 0, 60)]
        items = live.find_arrivals(rows, [make_route("THB671001", "6710", "S1")])
        self.assertIsNone(items[0]["arrival"])

    def test_same_route_keeps_the_nearest_bus(self):
        rows = [make_row("A1", "S1", 0, 900), make_row("A1", "S2", 0, 60)]
        items = live.find_arrivals(rows, [make_route("A1", "A", "S1"), make_route("A1", "A", "S2")])
        self.assertEqual([item["arrival"].minute for item in items], [1])

    def test_broken_time_does_not_crash(self):
        rows = [make_row("A1", "S1", 0, 60, sent=None)]
        self.assertIsNone(live.find_arrivals(rows, [make_route("A1", "A", "S1")])[0]["arrival"])

    def test_covered_routes(self):
        self.assertTrue(live.is_covered("THB6738A1"))
        self.assertTrue(live.is_covered("THB629001"))
        self.assertTrue(live.is_covered("CHA0625B2"))
        self.assertFalse(live.is_covered("CHA999901"))

    def test_city_arrival_uses_data_time(self):
        """市區公車沒有 SrcTransTime，要從 DataTime 起算。"""
        row = {"SubRouteUID": "CHA001602", "StopUID": "S1", "StopStatus": 0, "EstimateTime": 60,
               "DataTime": "2026-12-29T17:23:59+08:00"}
        items = live.find_arrivals([row], [make_route("CHA001602", "16路", "S1")])
        self.assertEqual(f"{items[0]['arrival']:%H:%M:%S}", "17:24:59")

    def test_list_systems(self):
        intercity, city = make_route("THB671001", "6710", "S1"), make_route("CHA001601", "16路", "S1")
        self.assertEqual(live.list_systems([intercity]), (live.INTERCITY,))
        self.assertEqual(live.list_systems([city, intercity, city]), (live.INTERCITY, live.CITY))


def make_vehicle(plate="A", time="14:00:00", **changes):
    """組成一筆 A1 資料。欄位名稱依 TDX 規格檔。"""
    row = {"PlateNumb": plate, "SubRouteUID": "THB671001",
           "BusPosition": {"PositionLon": 120.4, "PositionLat": 23.9}, "Speed": 30, "Azimuth": 90,
           "DutyStatus": 1, "BusStatus": 0, "GPSTime": f"2026-12-26T{time}+08:00"}
    row.update(changes)
    return row


class VehicleTest(unittest.TestCase):
    """檢查哪些車會畫在地圖上。"""

    NOW = datetime(2026, 12, 26, 14, 2, tzinfo=timetable.TAIWAN_TIME)

    def find(self, *rows):
        return live.find_vehicles(rows, self.NOW)

    def test_running_bus(self):
        vehicle = self.find(make_vehicle())[0]
        self.assertEqual((vehicle["lon"], vehicle["lat"], vehicle["azimuth"]), (120.4, 23.9, 90))
        self.assertEqual(vehicle["reported_at"].minute, 0)

    def test_buses_not_in_service_are_hidden(self):
        for changes in ({"DutyStatus": 2}, {"BusStatus": 5}, {"BusStatus": 99}, {"BusStatus": 101}):
            with self.subTest(changes):
                self.assertEqual(self.find(make_vehicle(**changes)), [])

    def test_duty_status_zero_is_shown(self):
        """1630 與 1652 的車在行駛中也回報 0（2026-12-27 實測）。"""
        self.assertEqual(len(self.find(make_vehicle(DutyStatus=0))), 1)
        self.assertEqual(self.find(make_vehicle(DutyStatus=0, time="13:56:59")), [])

    def test_old_position_is_hidden(self):
        self.assertEqual(len(self.find(make_vehicle(time="13:57:00"))), 1)
        self.assertEqual(self.find(make_vehicle(time="13:56:59")), [])

    def test_same_bus_keeps_the_newest_position(self):
        found = self.find(make_vehicle(time="14:01:00"), make_vehicle(time="14:00:00"), make_vehicle("B"))
        self.assertEqual([(item["plate"], item["reported_at"].minute) for item in found], [("A", 1), ("B", 0)])

    def test_stopped_bus_has_no_direction(self):
        self.assertIsNone(self.find(make_vehicle(Speed=0, Azimuth=0))[0]["azimuth"])
        self.assertEqual(self.find(make_vehicle(Azimuth=0))[0]["azimuth"], 0)

    def test_broken_rows_are_skipped(self):
        for changes in ({"BusPosition": None}, {"BusPosition": {}}, {"GPSTime": None},
                        {"GPSTime": "2026-12-26T14:00:00"}, {"GPSTime": "壞掉"}):
            with self.subTest(changes):
                self.assertEqual(self.find(make_vehicle(**changes)), [])


class TrackTest(unittest.TestCase):
    """檢查每輛車前後幾次的位置。"""

    def make_frame(self, minute, *rows):
        fetched_at = datetime(2026, 12, 26, 14, minute, tzinfo=timetable.TAIWAN_TIME)
        return {"rows": list(rows), "fetched_at": fetched_at}

    def get_minutes(self, tracks, plate="A"):
        return [item["reported_at"].minute for item in tracks[plate]]

    def test_same_or_older_reports_are_not_added(self):
        times = ["14:01:00", "14:01:00", "14:00:00", "14:04:00"]
        frames = [self.make_frame(index + 1, make_vehicle(time=time)) for index, time in enumerate(times)]
        self.assertEqual(self.get_minutes(live.find_tracks(frames)), [1, 4])

    def test_live_ignores_old_results_and_finished_buses(self):
        frames = [
            self.make_frame(0, make_vehicle(time="14:00:00")),
            self.make_frame(19, make_vehicle(time="14:19:00"), make_vehicle("B", "14:19:00")),
            self.make_frame(20, make_vehicle(time="14:20:00"), make_vehicle("B", "14:20:00", DutyStatus=2)),
        ]
        tracks = live.find_tracks(frames, frames[-1]["fetched_at"])
        self.assertEqual(list(tracks), ["A"])
        self.assertEqual(self.get_minutes(tracks), [19, 20])
        self.assertEqual(live.find_tracks(frames, frames[-1]["fetched_at"].replace(minute=40)), {})


if __name__ == "__main__":
    unittest.main()
