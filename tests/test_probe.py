"""src/probe_daytime.py 的自動測試。全部使用假資料，不會連網，也不會真的等待。"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
import probe_daytime
import probe_live
from download_timetable import TAIWAN_TIME, DownloadError

NOW = datetime(2026, 12, 27, 14, 0, tzinfo=TAIWAN_TIME)


def make_row(plate="A", duty=1, speed=30, minutes_ago=1, bus_status=0):
    return {"PlateNumb": plate, "RouteUID": "THB6710", "SubRouteUID": "THB671001",
            "BusPosition": {"PositionLon": 120.4, "PositionLat": 23.9}, "Speed": speed, "Azimuth": 90,
            "DutyStatus": duty, "BusStatus": bus_status,
            "GPSTime": (NOW - timedelta(minutes=minutes_ago)).isoformat()}


class DaytimeTest(unittest.TestCase):
    def test_next_time(self):
        self.assertEqual(probe_daytime.get_next_time("15:30", NOW).day, 27)
        self.assertEqual(probe_daytime.get_next_time("14:00", NOW).day, 28)
        with self.assertRaises(ValueError):
            probe_daytime.get_next_time("下午", NOW)

    def test_late_wake_up_is_refused(self):
        now = datetime.now(TAIWAN_TIME)
        self.assertTrue(probe_daytime.wait_until(now - timedelta(minutes=1)))
        self.assertFalse(probe_daytime.wait_until(now - timedelta(hours=5)))

    def test_judge(self):
        passed, _ = probe_daytime.judge([make_row(), make_row("B", duty=0), make_row("C", duty=2, speed=0)], NOW)
        self.assertTrue(passed)
        passed, text = probe_daytime.judge([make_row(), make_row("B", duty=2)], NOW)
        self.assertFalse(passed)
        self.assertIn("勤務狀態 2 有 1 輛", text)
        for rows in ([], [make_row(minutes_ago=60)], [make_row(speed=0)], [make_row(bus_status=99)]):
            self.assertIn("無法判斷", probe_daytime.judge(rows, NOW)[1])


class ArgumentTest(unittest.TestCase):
    def test_count_is_limited(self):
        self.assertEqual(probe_live.read_run_arguments(["run", "1"]), (1, "n1"))
        self.assertEqual(probe_live.read_run_arguments(["run", "10", "a1"]), (10, "a1"))
        self.assertEqual(probe_live.read_run_arguments(["run", "1", "city_n1"]), (1, "city_n1"))
        for text in ("run 3", "run 11 a1", "run 0 a1", "run", "run x a1", "run 1 b2", "run 3 city_n1", "show 1 a1"):
            with self.subTest(text):
                self.assertIsNone(probe_live.read_run_arguments(text.split()))


class CityTest(unittest.TestCase):
    """市區公車用另一支 API，存檔名稱不可和公路客運的快照混在一起。"""

    def test_dataset_is_found_from_source(self):
        for dataset, (path, _, prefix) in probe_live.DATASETS.items():
            self.assertEqual(probe_live.get_dataset("TDX " + path), dataset)
            self.assertEqual(prefix.startswith("live_city"), dataset.startswith("city"))
        with self.assertRaises(DownloadError):
            probe_live.get_dataset("TDX 其他資料")

    def test_city_asks_for_its_own_time_column(self):
        for dataset in ("city_n1", "city_a1"):
            columns = probe_live.DATASETS[dataset][1].split(",")
            self.assertIn("SrcUpdateTime", columns)
            self.assertNotIn("SrcTransTime", columns)


class RunTest(unittest.TestCase):
    """用假的 TDX 跑完整個流程，檔案只寫到暫存資料夾。"""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.calls = 0
        for target, name, value in (
            (probe_daytime, "RAW_DIR", self.folder),
            (probe_daytime, "REPORT_PATH", self.folder / "report.txt"),
            (probe_daytime, "wait_until", lambda target: True),
            (probe_live, "RAW_DIR", self.folder),
            (probe_live, "SECONDS_BETWEEN_PROBES", 1),
            (probe_live, "get_route_ids", lambda dataset="n1": ["THB6710"]),
            (probe_live, "load_env_file", lambda: None),
            (probe_live, "get_token", lambda: "token"),
            (probe_live, "call_tdx", self.call_tdx),
        ):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.error = None

    def call_tdx(self, token, path, columns, row_filter):
        self.calls += 1
        if self.error:
            raise self.error
        row = make_row()
        row["GPSTime"] = datetime.now(TAIWAN_TIME).isoformat()
        row["BusPosition"]["PositionLon"] += self.calls / 100
        return [row], 100

    def run_main(self):
        output = io.StringIO()
        with patch.object(sys, "argv", ["probe_daytime.py"]), contextlib.redirect_stdout(output):
            code = probe_daytime.main()
        return code, output.getvalue()

    def test_full_run_then_refuses_to_run_again(self):
        code, text = self.run_main()
        self.assertEqual((code, self.calls), (0, 2))
        self.assertIn("位置改變：1", text)
        self.assertIn("通過：正在移動 1 輛", (self.folder / "report.txt").read_text(encoding="utf-8"))
        saved = json.loads(next(self.folder.glob("live_a1_*.json")).read_text(encoding="utf-8"))
        self.assertIn("RealTimeByFrequency", saved["source"])
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.calls, 2)

    def test_failure_is_saved_without_retry(self):
        self.error = DownloadError("HTTP 429")
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.calls, 1)
        self.assertIn("HTTP 429", (self.folder / "report.txt").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
