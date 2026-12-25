"""src/build_timetable.py 的自動測試。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

不會連網。需要 data/raw/ 的測試，在沒有原始檔的電腦上會略過。
"""

import sys
import unittest
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR / "src"))

import build_timetable as build

HAS_COUNTY_FILES = (build.RAW_DIR / "intercity_schedule_county_1.json").exists()


class TripIdTest(unittest.TestCase):
    def test_split_schedule_rows_get_different_trip_ids(self):
        rows = [
            {"SubRouteUID": "A", "Direction": 0},
            {"SubRouteUID": "A", "Direction": 1},
            {"SubRouteUID": "A", "Direction": 0},
        ]
        build.number_schedules(rows)
        trip_ids = [build.make_trip_id(row, {"TripID": "1"}) for row in rows]
        self.assertEqual(trip_ids, ["A-0-1", "A-1-1", "A-0-1-part2"])


class RealDataTest(unittest.TestCase):
    @unittest.skipUnless(HAS_COUNTY_FILES, "本機沒有全縣的原始檔")
    def test_county_covers_every_town_without_duplicates(self):
        towns = build.list_county_towns()
        self.assertEqual(len(towns), 26)
        stop_times, _ = build.build_tables(build.list_county_files(), towns)
        # 有缺漏或重複時會丟出 BuildError
        build.check_tables(stop_times, towns)
        self.assertEqual(
            set(stop_times["source"]), {build.INTERCITY_SOURCE, build.CITY_SOURCE}
        )
        # 只有 1 站的班次不能留下
        self.assertGreaterEqual(stop_times.groupby("trip_id").size().min(), 2)

        # 同名站的範圍不能太大，否則代表不同地方的站混在一起。
        # 0.03 度約 3 公里；整串相鄰的站牌可能略超過 SAME_STOP_METERS
        spread = stop_times.groupby("stop_name")[["lat", "lon"]].agg(
            lambda values: values.max() - values.min()
        )
        self.assertLess(spread.max().max(), 0.03)


if __name__ == "__main__":
    unittest.main()
