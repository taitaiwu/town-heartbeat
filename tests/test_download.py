"""src/download_timetable.py 全縣批次的自動測試。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

全部使用假資料，不會連網，也不會呼叫 TDX。
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import download_timetable as download


def make_route(route_id, lat, lon):
    position = {"PositionLat": lat, "PositionLon": lon}
    return {"RouteUID": route_id, "Stops": [{"StopPosition": position}]}


class CountyBatchTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for patcher in (
            patch.object(download, "RAW_DIR", self.folder),
            patch("urllib.request.urlopen", side_effect=AssertionError("不可連網")),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def save_stops(self, rows):
        path = self.folder / "intercity_stops_county.json"
        path.write_text(json.dumps({"rows": rows}), encoding="utf-8")

    def test_original_area_filter_is_unchanged(self):
        self.assertIn("PositionLat ge 23.8 and", download.area_filter())
        self.assertIn("PositionLon le 120.48)", download.area_filter())

    def test_county_stops_use_one_call_and_a_new_file(self):
        jobs = download.get_jobs("3")
        self.assertEqual([job[0] for job in jobs], ["intercity_stops_county.json"])
        self.assertIn("PositionLat le 24.21", jobs[0][3])

    def test_every_route_is_queried_exactly_once(self):
        routes = [f"THB{number}" for number in range(130)]
        self.save_stops([])
        with patch.object(download, "find_county_routes", return_value=routes):
            jobs = download.get_jobs("4")
        self.assertEqual(len(jobs), 3)
        self.assertEqual(len({job[0] for job in jobs}), 3)
        queried = [part for job in jobs for part in job[3].split(" or ")]
        self.assertEqual(queried, [f"RouteUID eq '{route}'" for route in routes])

    def test_schedule_needs_the_stops_first(self):
        with self.assertRaises(download.DownloadError):
            download.get_jobs("4")

    def test_plan_does_not_connect(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            download.run_batch("3", refresh=False, plan_only=True)
        self.assertIn("1 次", output.getvalue())
        self.assertEqual(list(self.folder.iterdir()), [])

    @unittest.skipUnless(download.BOUNDARY_FILE.exists(), "本機沒有鄉鎮界圖資")
    def test_routes_outside_the_county_are_removed(self):
        rows = [
            make_route("彰化市", 24.0817, 120.5385),
            make_route("臺中市", 24.1369, 120.6850),
        ]
        self.assertEqual(download.find_county_routes(rows), ["彰化市"])


if __name__ == "__main__":
    unittest.main()
