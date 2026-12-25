"""app.py 的自動測試：用固定的時間重現四種畫面與過期狀態，並檢查地圖。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

讀的是 data/timetable/ 與 data/spatial/ 的真實資料。更新班表後，若例子中的時刻改變，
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
        text, countdown = self.show("三塊厝（溪湖鎮，6715、6716、6743）", "大城", taiwan_time(MONDAY, 12, 0))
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


    def test_only_missing_times(self):
        """完全查不到時刻時，要說明有車並列出路線與業者電話。"""
        text, countdown = self.show("鹿港乘車處", "頂見口", taiwan_time(MONDAY, 12, 0))
        for expected in ("有直達車，但班表缺少時刻", "6902", "17:05 從鹿港乘車處發車", "撥打彰化客運"):
            self.assertIn(expected, text)
        self.assertNotIn("查無資料", text)
        self.assertNotIn("當日無班次", text)
        self.assertIsNone(countdown.last_ms)

    def test_unaffected_query_has_no_notice(self):
        text, _ = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 12, 0))
        self.assertNotIn("缺少", text)

    def test_partly_missing_times(self):
        """查得到部分班次時，不能把最後一班寫成末班車，也不倒數。"""
        origin, home = "車路口", "長順街口"
        text, countdown = self.show(origin, home, taiwan_time(MONDAY, 5, 0))
        self.assertIn("實際末班車可能更晚", text)
        self.assertIn("目前查得到的最晚一班", text)
        self.assertIsNone(countdown.last_ms)
        ended, _ = self.show(origin, home, taiwan_time(MONDAY, 23, 59))
        self.assertIn("查得到的班次都已開走", ended)
        self.assertNotIn("今晚已無車", ended)


class HelperTest(unittest.TestCase):
    """檢查電話、連結與選單。"""

    def test_format_days(self):
        weekdays = [True] * 5 + [False] * 2
        self.assertEqual(app.format_days([True] * 7), "每天")
        self.assertEqual(app.format_days(weekdays), "週一至週五")
        self.assertEqual(app.format_days([not runs for runs in weekdays]), "週六、週日")
        self.assertEqual(app.format_days([False] * 4 + [True] * 3), "週五、週六、週日")

    def test_unknown_start_time_is_hidden(self):
        """6919 的起站時刻是佔位值，只列路線。"""
        rows = timetable.run_query(
            "SELECT DISTINCT start_time FROM missing_stops WHERE route_name = ?", ["6919"]
        )
        self.assertEqual(rows, [{"start_time": None}])
        trip = {"sub_route_name": "6919", "operator": "彰化客運", "start_stop": "彰化",
                "days": [True] * 7, "start_time": None}
        self.assertEqual(app.list_missing_lines([trip]), ["6919（彰化客運，每天行駛）"])

    def test_live_url(self):
        main = app.get_live_url({"route_name": "6712", "sub_route_name": "6712", "source": "公路客運"})
        branch = app.get_live_url({"route_name": "6712", "sub_route_name": "6712A", "source": "公路客運"})
        self.assertIn("rno=67120&", main)
        self.assertIn("rno=6712A&", branch)

    def test_city_bus_uses_county_website(self):
        rows = timetable.run_query("SELECT DISTINCT source FROM stop_times WHERE route_name = ?", ["7路"])
        self.assertEqual([row["source"] for row in rows], [app.CITY_SOURCE])
        url = app.get_live_url({"route_name": "7路", "sub_route_name": "7路", **rows[0]})
        self.assertEqual(url, app.CITY_LIVE_URL)

    def test_every_operator_has_phone(self):
        rows = timetable.run_query(
            "SELECT operator FROM stop_times UNION SELECT operator FROM missing_stops", []
        )
        for row in rows:
            self.assertIn(row["operator"], app.PHONES)


class MapTest(unittest.TestCase):
    """檢查服務範圍地圖。"""

    def get_stop_count(self, day_type, period):
        """從圖中取出有車的站牌數。"""
        figure = app.make_map(day_type, period)
        trace = next(item for item in figure.data if item.name == "有車的站牌")
        return len(trace.x)

    def test_every_choice_can_be_drawn(self):
        for day_type in app.DAY_TYPES:
            for period in app.PERIODS:
                with self.subTest(day_type=day_type, period=period):
                    figure = app.make_map(day_type, period)
                    self.assertTrue(figure.data[0].x)
                    towns = "".join(item.text for item in figure.layout.annotations)
                    for town in app.MAP_TOWNS:
                        self.assertIn(town, towns)

    def test_evening_has_fewer_stops(self):
        for day_type in app.DAY_TYPES:
            self.assertLess(self.get_stop_count(day_type, "入夜後"), self.get_stop_count(day_type, "全天"))

    def test_outline_separates_shapes(self):
        square = [[0, 0], [1, 0], [1, 1], [0, 0]]
        lons, lats = app.get_outline({"type": "MultiPolygon", "coordinates": [[square], [square]]})
        self.assertEqual(lons, [0, 1, 1, 0, None] * 2)
        self.assertEqual(lats, [0, 0, 1, 0, None] * 2)

    def test_source_is_shown(self):
        box, rc = solara.render(app.ServiceMap(), handle_error=False)
        self.addCleanup(rc.close)
        text = get_text(box)
        self.assertIn("不是即時資料", text)
        self.assertIn("班表日期：2026-12-25", text)

    def test_area_table(self):
        table = app.make_area_table(timetable.list_service_areas("平日"))
        self.assertIn("| 大城鄉 | 14.0%（8.9 km²） | 4.9%（3.1 km²） |", table)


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
        self.choose(box, "1. 家鄉在哪個鄉鎮市？", "大城鄉")
        self.choose(box, "2. 在哪一站下車？", "西港")
        self.choose(box, "3. 從哪一站出發？", "二林轉運站")
        self.assertIn("18:26（推估）", get_text(box))
        # 改選別的鄉，舊的結果要清掉
        self.choose(box, "1. 家鄉在哪個鄉鎮市？", "竹塘鄉")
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
