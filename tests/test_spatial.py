"""build_spatial.py 的自動測試，用簡單圖形驗證面積與時段的計算。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v
"""

import math
import sys
import unittest
from pathlib import Path

import duckdb
import geopandas as gpd
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import build_spatial  # noqa: E402

# 半徑 500 公尺的圓面積（平方公里）
CIRCLE_KM2 = math.pi * 0.5**2


def make_towns():
    """一個邊長 10 公里的假想鄉。"""
    shape = box(200_000, 2_640_000, 210_000, 2_650_000)
    return gpd.GeoDataFrame({"town": ["竹塘鄉"]}, geometry=[shape], crs=3826)


def make_stops(points):
    """用公尺座標建立站牌。"""
    geometry = [Point(x, y) for x, y in points]
    return gpd.GeoDataFrame(
        {"town": ["竹塘鄉"] * len(points)}, geometry=geometry, crs=3826
    )


def measure(points):
    rows, _ = build_spatial.measure_towns(
        make_towns(), make_stops(points), "平日", "全天"
    )
    return rows[0]


def make_timetable(rows, missing=()):
    """建立小型班表。rows 是（站牌, 分鐘數, 週三有沒有車），missing 是（站牌, 起站時刻）。"""
    connection = duckdb.connect()
    connection.execute("CREATE TABLE stop_times (stop_uid VARCHAR, departure_minutes INTEGER, wed BOOLEAN)")
    connection.execute("CREATE TABLE missing_stops (stop_uid VARCHAR, start_time VARCHAR, has_time BOOLEAN, wed BOOLEAN)")
    for row in rows:
        connection.execute("INSERT INTO stop_times VALUES (?, ?, ?)", list(row))
    for stop, start_time in missing:
        connection.execute("INSERT INTO missing_stops VALUES (?, ?, false, true)", [stop, start_time])
    return connection


class ServiceAreaTest(unittest.TestCase):
    def test_single_stop_is_a_circle(self):
        row = measure([(205_000, 2_645_000)])
        self.assertAlmostEqual(row["covered_km2"], CIRCLE_KM2, delta=0.002)

    def test_overlap_is_counted_once(self):
        row = measure([(205_000, 2_645_000), (205_000, 2_645_000)])
        self.assertAlmostEqual(row["covered_km2"], CIRCLE_KM2, delta=0.002)

    def test_area_outside_town_is_excluded(self):
        # 站牌剛好在鄉界上，只有一半在界內
        row = measure([(200_000, 2_645_000)])
        self.assertAlmostEqual(row["covered_km2"], CIRCLE_KM2 / 2, delta=0.002)

    def test_ratio_uses_official_area(self):
        row = measure([(205_000, 2_645_000)])
        self.assertAlmostEqual(row["covered_ratio"], CIRCLE_KM2 / 42.17, places=3)


class ServedStopsTest(unittest.TestCase):
    def find(self, start_minutes, rows, missing=()):
        connection = make_timetable(rows, missing)
        self.addCleanup(connection.close)
        return build_spatial.find_served_stops(connection, "wed", start_minutes)

    def test_evening_starts_at_1900(self):
        self.assertEqual(self.find(19 * 60, [("S1", 1139, True), ("S2", 1140, True)]), {"S2"})

    def test_after_midnight_counts_as_evening(self):
        self.assertEqual(self.find(19 * 60, [("S1", 1450, True)]), {"S1"})

    def test_other_weekday_is_ignored(self):
        self.assertEqual(self.find(0, [("S1", 480, False)]), set())

    def test_missing_times(self):
        """缺少時刻的站：全天都算有車，入夜後只算確定 19:00 以後才發車的。"""
        missing = [("S1", "18:30"), ("S2", "19:00"), ("S3", None)]
        self.assertEqual(self.find(0, [], missing), {"S1", "S2", "S3"})
        self.assertEqual(self.find(19 * 60, [], missing), {"S2"})


class OfficialAreaTest(unittest.TestCase):
    def test_total_matches_the_report(self):
        """26 個鄉鎮市的面積加總，要等於人口速報的全縣面積 1,074.40。"""
        self.assertEqual(len(build_spatial.OFFICIAL_KM2), 26)
        self.assertAlmostEqual(sum(build_spatial.OFFICIAL_KM2.values()), 1074.40, delta=0.1)


if __name__ == "__main__":
    unittest.main()
