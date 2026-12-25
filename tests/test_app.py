"""app.py 的自動測試：用固定的時間重現四種畫面與過期狀態。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

讀的是 data/timetable/ 的真實班表。更新班表後，若例子中的時刻改變，
這裡的預期結果也要跟著改。
"""

import unittest
from datetime import date, datetime
from unittest.mock import patch

import solara
from solara.server import settings

import app
import timetable

MONDAY = date(2026, 12, 28)


def taiwan_time(day, hour, minute):
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=timetable.TAIWAN_TIME)


def list_widgets(widget):
    """列出畫面上的所有元件，包含最內層的文字。"""
    found = [widget]
    if not isinstance(widget, str):
        for child in getattr(widget, "children", None) or []:
            found += list_widgets(child)
    return found


def get_text(box):
    return "\n".join(item for item in list_widgets(box) if isinstance(item, str))


def get_countdown(box):
    return next(item for item in list_widgets(box) if hasattr(item, "last_ms"))


class BusResultTest(unittest.TestCase):
    """檢查各種狀態顯示的內容。"""

    def show(self, origin, home, now, expired=False):
        """查詢並畫出結果，回傳畫面文字與倒數元件。"""
        result = timetable.find_buses(origin, home, now)
        element = app.BusResult(result, now, expired, on_refresh=lambda: None)
        box, rc = solara.render(element, handle_error=False)
        self.addCleanup(rc.close)
        return get_text(box), get_countdown(box)

    def test_running(self):
        text, countdown = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 12, 0))
        for expected in ("下一班車", "末班車", "18:26（推估）", "最後一班表訂車", "17:50（表訂）"):
            self.assertIn(expected, text)
        self.assertEqual(
            countdown.last_ms, app.to_milliseconds(taiwan_time(MONDAY, 18, 26))
        )
        self.assertTrue(countdown.last_estimated)
        self.assertNotIn("國定假日", text)

    def test_next_bus_is_last_bus(self):
        """只剩末班車時，不重複顯示同一班車。"""
        text, countdown = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 18, 10))
        self.assertNotIn("下一班車", text)
        self.assertEqual(countdown.next_ms, countdown.last_ms)

    def test_ended(self):
        text, countdown = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 22, 0))
        self.assertIn("今晚已無車", text)
        self.assertIn("下一個營運日的首班車", text)
        self.assertIn("12/29（二）", text)
        self.assertIsNone(countdown.last_ms)

    def test_no_service(self):
        text, countdown = self.show("三塊厝", "大城", taiwan_time(MONDAY, 12, 0))
        self.assertIn("當日無班次", text)
        self.assertIn("下一個營運日的首班車", text)
        self.assertIsNone(countdown.last_ms)

    def test_no_data(self):
        text, countdown = self.show("不存在", "西港", taiwan_time(MONDAY, 12, 0))
        self.assertIn("查無資料", text)
        self.assertNotIn("首班車", text)
        self.assertIsNone(countdown.last_ms)

    def test_expired_stops_countdown(self):
        now = taiwan_time(date(2027, 1, 25), 12, 0)
        text, countdown = self.show("二林轉運站", "西港", now, expired=True)
        self.assertIn("末班車", text)
        self.assertIsNone(countdown.next_ms)
        self.assertIsNone(countdown.last_ms)

    def test_holiday_warning(self):
        today, _ = self.show("二林轉運站", "西港", taiwan_time(date(2027, 1, 1), 12, 0))
        self.assertIn("國定假日", today)
        # 12/31 晚上查詢時，下一個營運日是元旦，也要提醒
        eve, _ = self.show("二林轉運站", "西港", taiwan_time(date(2026, 12, 31), 23, 0))
        self.assertIn("國定假日", eve)


class HelperTest(unittest.TestCase):
    """檢查電話、連結與選單。"""

    def test_live_url(self):
        main = app.get_live_url({"route_name": "6712", "sub_route_name": "6712"})
        branch = app.get_live_url({"route_name": "6712", "sub_route_name": "6712A"})
        self.assertIn("rno=67120&", main)
        self.assertIn("rno=6712A&", branch)

    def test_every_operator_has_phone(self):
        rows = timetable.run_query("SELECT DISTINCT operator FROM stop_times", [])
        for row in rows:
            self.assertIn(row["operator"], app.PHONES)


class AssetTest(unittest.TestCase):
    """檢查 LINE 斷線修正（B-02）的檔案有被 Solara 找到。"""

    def test_custom_js_is_used(self):
        found = [path / "custom.js" for path in settings.assets.extra_paths()]
        self.assertTrue(found and found[0].is_file())
        self.assertIn("pagehide", found[0].read_text(encoding="utf-8"))


class PageTest(unittest.TestCase):
    """檢查整個頁面。"""

    def show_page(self, now):
        patcher = patch.object(timetable, "get_taiwan_now", return_value=now)
        patcher.start()
        self.addCleanup(patcher.stop)
        box, rc = solara.render(app.Page(), handle_error=False)
        self.addCleanup(rc.close)
        return box

    def choose(self, box, label, value):
        """找到指定的選單並選一個值。"""
        for item in list_widgets(box):
            if getattr(item, "label", None) == label:
                item.v_model = value
                return
        self.fail(f"找不到選單：{label}")

    def test_choose_stops(self):
        box = self.show_page(taiwan_time(MONDAY, 12, 0))
        self.choose(box, "1. 家鄉在哪一鄉？", "大城鄉")
        self.choose(box, "2. 在哪一站下車？", "西港")
        self.choose(box, "3. 從哪一站出發？", "二林轉運站")
        self.assertIn("18:26（推估）", get_text(box))
        # 改選別的鄉，舊的結果要清掉
        self.choose(box, "1. 家鄉在哪一鄉？", "竹塘鄉")
        self.assertNotIn("18:26（推估）", get_text(box))

    def test_source_and_expired_notice(self):
        fresh = get_text(self.show_page(taiwan_time(date(2027, 1, 24), 12, 0)))
        self.assertIn("依班表計算", fresh)
        self.assertIn("資料日期：2026-12-25", fresh)
        self.assertNotIn("班表已過期", fresh)
        expired = get_text(self.show_page(taiwan_time(date(2027, 1, 25), 12, 0)))
        self.assertIn("班表已過期", expired)


if __name__ == "__main__":
    unittest.main()
