"""src/build_timetable.py 的自動測試。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

不會連網。需要 data/raw/ 的測試，在沒有原始檔的電腦上會略過。
"""

import sys
import unittest
from pathlib import Path

import duckdb

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR / "src"))

import build_timetable as build

HAS_TOWN_FILES = (build.RAW_DIR / "intercity_schedule.json").exists()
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
    @unittest.skipUnless(HAS_TOWN_FILES, "本機沒有三鄉的原始檔")
    def test_three_towns_match_the_file_used_by_the_app(self):
        stop_times, _ = build.build_tables()
        path = str(build.OUTPUT_DIR / "stop_times.parquet")
        with duckdb.connect() as connection:
            saved = connection.execute(
                "SELECT * FROM read_parquet(?)", [path]
            ).fetchdf()
        columns = ["trip_id", "stop_sequence", "stop_uid", "town", "departure_minutes"]
        order = ["trip_id", "stop_sequence"]
        new_rows = stop_times.sort_values(order)[columns].fillna("").values.tolist()
        old_rows = saved.sort_values(order)[columns].fillna("").values.tolist()
        self.assertEqual(new_rows, old_rows)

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


if __name__ == "__main__":
    unittest.main()
