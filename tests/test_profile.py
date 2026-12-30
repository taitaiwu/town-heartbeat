"""src/download_profile.py 與 src/build_profile.py 的自動測試。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

不會連網。需要 data/raw/profile/ 的測試，在沒有原始檔的電腦上會略過。
"""

import io
import json
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path
from unittest.mock import patch

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR / "src"))

import build_profile as build
import download_profile as download

import timetable

HAS_RAW_FILES = (build.RAW_DIR / "download_dates.json").exists()
TODAY = date(2026, 12, 27)


def make_clinic(kind="一般診所（醫務室）", address="彰化縣大城鄉中平路１號", end_date="20280229", times=""):
    return {"醫事機構種類": kind, "地址": address, "終止合約或歇業日期": end_date, "固定看診時段": times}


class CalculationTest(unittest.TestCase):
    def test_median_age(self):
        # 0 歲 2 人、1 歲 2 人：剛好在滿 1 歲的地方分成兩半
        self.assertEqual(build.get_median_age([2, 2]), 1)
        self.assertEqual(build.get_median_age([0, 0, 4]), 2.5)

    def test_clinics(self):
        clinics = [
            make_clinic(times="星期一晚上看診、星期二晚上休診"),
            make_clinic(times="星期一晚上休診、星期六晚上看診"),  # 只有假日夜診
            make_clinic("專科診所"),
            make_clinic("牙醫診所"),
            make_clinic("中醫一般診所"),
            make_clinic("醫院"),
            make_clinic(end_date="20261226"),  # 合約前一天到期
            make_clinic(end_date="20261227"),  # 今天是最後一天
            make_clinic(address="臺中市大里區中平路１號"),
        ]
        result = build.count_clinics(clinics, ["大城鄉"], TODAY)
        self.assertEqual(result, {"大城鄉": {"clinics": 4, "evening_clinics": 1, "dental_clinics": 1}})

    def test_fire_stations(self):
        names = ["消防局局本部", "第四大隊", "第四大隊大城分隊", "埔心物流中心"]
        rows = [{"firestrongholds": name, "address": "彰化縣大城鄉南平路911號"} for name in names]
        self.assertEqual(build.count_fire_stations(rows, ["大城鄉"]), {"大城鄉": 1})

    def test_police_stations(self):
        names = ["彰化縣警察局", "芳苑分局", "大城分駐所", "西港派出所"]
        rows = [{"中文單位名稱": name, "地址": "彰化縣大城鄉東平路114號"} for name in names]
        rows.append({"中文單位名稱": "大里派出所", "地址": "臺中市大里區東平路114號"})
        self.assertEqual(build.count_police_stations(rows, ["大城鄉"]), {"大城鄉": 2})


class DownloadTest(unittest.TestCase):
    def test_csv_is_taken_from_zip(self):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("manifest.csv", "檔案清單")
            archive.writestr("PoliceAddress.csv", "資料表")
        self.assertEqual(download.extract_csv(buffer.getvalue()).decode("utf-8"), "資料表")
        with self.assertRaises(download.DownloadError):
            download.extract_csv(b"<html>")

    def test_incomplete_or_empty_answer_is_rejected(self):
        row = {"site_id": "彰化縣大城鄉"}
        answers = [
            {"totalPage": "1", "totalDataSize": "2", "responseData": [row]},
            {"responseCode": "OD-0102-S", "responseMessage": "查無資料"},
        ]
        for answer in answers:
            with self.subTest(answer=answer), patch.object(download, "fetch", return_value=json.dumps(answer)):
                with self.assertRaises(download.DownloadError):
                    download.fetch_county_rows("ODRP014", "11412")

    def test_only_county_rows_are_kept(self):
        rows = [{"site_id": "彰化縣大城鄉"}, {"site_id": "臺中市大里區"}]
        answer = json.dumps({"totalPage": "1", "totalDataSize": "2", "responseData": rows})
        with patch.object(download, "fetch", return_value=answer):
            self.assertEqual(download.fetch_county_rows("ODRP014", "11412"), rows[:1])

    def test_failed_download_keeps_old_file(self):
        with tempfile.TemporaryDirectory() as folder:
            old = Path(folder) / "clinics.csv"
            old.write_text("舊資料", encoding="utf-8")
            with (patch.object(download, "RAW_DIR", Path(folder)), patch.object(download, "fetch", return_value=b"<html>"),
                  patch.object(download, "fetch_county_rows", return_value=[])):
                with self.assertRaises(download.DownloadError):
                    download.download_all(refresh=True)
            self.assertEqual(old.read_text(encoding="utf-8"), "舊資料")


class SavedTableTest(unittest.TestCase):
    """檢查 App 使用的 town_profile.parquet。"""

    def test_totals(self):
        rows = timetable.list_town_profiles()
        self.assertEqual(len(rows), 26)
        self.assertEqual(sum(row["population"] for row in rows), 1210206)
        self.assertEqual(sum(row["fire_stations"] for row in rows), 32)
        self.assertEqual(sum(row["police_stations"] for row in rows), 73)
        self.assertEqual({row["town"]: row["police_stations"] for row in rows}["大城鄉"], 2)

    def test_dacheng(self):
        row = next(row for row in timetable.list_town_profiles() if row["town"] == "大城鄉")
        self.assertEqual((row["births"], row["deaths"], row["students"]), (57, 238, 311))
        self.assertEqual((row["clinics"], row["evening_clinics"], row["dental_clinics"]), (2, 0, 0))

    @unittest.skipUnless(HAS_RAW_FILES, "沒有原始檔")
    def test_saved_file_matches_raw_files(self):
        table = build.build_table()
        build.check_table(table)
        self.assertEqual(table.to_dict("records"), timetable.list_town_profiles())


if __name__ == "__main__":
    unittest.main()
