"""build_spatial.py 的自動測試，用簡單圖形驗證面積與時段的計算。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v
"""

import math
import sys
import unittest
from pathlib import Path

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


def make_schedule(times, weekday="Wednesday"):
    """建立一班車，站牌代碼依序為 S1、S2……。"""
    stop_times = [
        {"StopUID": f"S{index}", "StopSequence": index, "DepartureTime": text}
        for index, text in enumerate(times, start=1)
    ]
    trip = {"ServiceDay": {"Wednesday": 0, "Sunday": 0}, "StopTimes": stop_times}
    trip["ServiceDay"][weekday] = 1
    return [{"Timetables": [trip]}]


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
    def test_evening_starts_at_1900(self):
        rows = make_schedule(["18:59", "19:00"])
        served = build_spatial.find_served_stops(rows, "Wednesday", 19 * 60)
        self.assertEqual(served, {"S2"})

    def test_after_midnight_counts_as_evening(self):
        rows = make_schedule(["23:50", "00:10", "00:20"])
        served = build_spatial.find_served_stops(rows, "Wednesday", 19 * 60)
        self.assertEqual(served, {"S1", "S2", "S3"})

    def test_other_weekday_is_ignored(self):
        rows = make_schedule(["08:00"], weekday="Sunday")
        self.assertEqual(build_spatial.find_served_stops(rows, "Wednesday", 0), set())


if __name__ == "__main__":
    unittest.main()
