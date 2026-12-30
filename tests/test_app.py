"""app.py 的自動測試：用固定的時間重現四種畫面與過期狀態，並檢查地圖。

執行方式（在專案根目錄）：
    py -3.13 -m unittest discover -s tests -v

讀的是 data/timetable/ 與 data/spatial/ 的真實資料。更新班表後，若例子中的時刻改變，
這裡的預期結果也要跟著改。
"""

import time
import unittest
from datetime import date, datetime, timedelta
from unittest.mock import patch

import solara
from solara.server import settings

import app
import live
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


def click_button(box, label):
    next(item for item in list_widgets(box) if getattr(item, "children", None) == [label]).click()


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

    def test_detour_notice(self):
        """改道期間寫明不停靠的站與來源，倒數改用其他路線的末班車。"""
        day = date(2026, 12, 30)
        text, countdown = self.show("中小企銀", "彰化", taiwan_time(day, 18, 0))
        for expected in ("6902、6904、6906、6934 因民生國小道路施工改道", "不停靠「中小企銀」", "21:21"):
            self.assertIn(expected, text)
        self.assertNotIn("21:44", text)
        self.assertNotIn("缺少部分班次", text)
        self.assertEqual(countdown.last_ms, app.to_milliseconds(taiwan_time(day, 21, 21)))
        text, _ = self.show("中小企銀", "彰化", taiwan_time(date(2027, 1, 4), 18, 0))
        self.assertNotIn("改道", text)
        self.assertIn("21:44", text)

    def test_detour_notice_without_times(self):
        """從臺中搭 6290 回鹿港鎮公所：班次沒有時刻，仍要提醒不停靠。"""
        text, _ = self.show("臺中車站(復興路)", "鹿港鎮公所", taiwan_time(date(2026, 12, 31), 18, 0))
        self.assertIn("不停靠「鹿港鎮公所」", text)
        self.assertIn("鹿港站或福興鄉公所", text)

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

    def test_outage_before_first_bus(self):
        """凌晨要顯示斷線中，不能倒數今晚的末班車。"""
        text, countdown = self.show("二林轉運站", "西港", taiwan_time(date(2026, 12, 30), 3, 12))
        for expected in ("斷線中，今天的首班車還沒開", "距離首班車還有\n2 小時 48 分", "今天的首班車",
                         "12/29（二）18:26（推估）～06:00（表訂），共約 11 小時 34 分"):
            self.assertIn(expected, text)
        self.assertNotIn("今晚已無車", text)
        self.assertIsNone(countdown.last_ms)

    def test_outage_after_last_bus(self):
        text, _ = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 22, 0))
        self.assertIn("斷線中，今晚已無車", text)
        self.assertIn("距離首班車還有\n8 小時", text)

    def test_no_outage_while_running_or_expired(self):
        running, _ = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 12, 0))
        self.assertNotIn("斷線", running)
        expired, _ = self.show("二林轉運站", "西港", taiwan_time(date(2027, 1, 25), 3, 0), expired=True)
        self.assertNotIn("斷線時段", expired)

    def test_uncertain_outage(self):
        """有班次缺少時刻時，不能斷定現在是斷線中。"""
        text, _ = self.show("車路口", "長順街口", taiwan_time(MONDAY, 3, 0))
        self.assertIn("查得到時刻的班次，今天都還沒開", text)
        self.assertIn("實際的斷線時段可能較短", text)
        self.assertNotIn("斷線中", text)

    def test_format_duration(self):
        for minutes, expected in [(0, "不到 1 分鐘"), (59, "59 分"), (120, "2 小時"), (1501, "1 天 1 小時 1 分")]:
            with self.subTest(minutes=minutes):
                self.assertEqual(app.format_duration(timedelta(minutes=minutes)), expected)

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


class FamilyMessageTest(unittest.TestCase):
    """檢查傳給家人的三種訊息。不會真的傳送。"""

    def show(self, origin, home, now, expired=False):
        result = timetable.find_buses(origin, home, now)
        box, rc = solara.render(app.FamilyMessage(origin, home, result, now, expired), handle_error=False)
        self.addCleanup(rc.close)
        return box

    def get_message(self, box):
        """要傳送的訊息；還沒選好時是 None。"""
        texts = [item.text for item in list_widgets(box) if hasattr(item, "liff_ids")]
        return texts[0] if texts else None

    def get_select(self, box):
        return next(item for item in list_widgets(box) if getattr(item, "label", None) == "您搭的是哪一班？")

    def choose_ride(self, box, label):
        self.get_select(box).v_model = label

    def test_pickup(self):
        box = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 22, 0))
        self.assertIsNone(self.get_message(box))
        click_button(box, app.MESSAGE_PICKUP)
        self.assertEqual(
            self.get_message(box),
            "依班表，從二林轉運站往西港的末班車（18:26）已經開走了。我在二林轉運站，可以來接我嗎？",
        )

    def test_pickup_after_midnight(self):
        """凌晨首班車還沒開，仍可以請家人來接，並寫出首班車時刻。"""
        box = self.show("二林轉運站", "西港", taiwan_time(date(2026, 12, 30), 3, 12))
        click_button(box, app.MESSAGE_PICKUP)
        self.assertEqual(
            self.get_message(box),
            "依班表，從二林轉運站往西港的末班車（18:26）已經開走了。首班車要等到 06:00。"
            "我在二林轉運站，可以來接我嗎？",
        )
        texts = self.list_flex_texts(self.get_share(box).flex["contents"])
        self.assertIn("首班車要等到 06:00。我在二林轉運站，可以來接我嗎？", texts)
        self.assertIn("18:26", texts)

    def test_find_missed_bus(self):
        """當天沒有車也能用；到了中午、隔了兩天、不確定或過期就不行。"""
        last_bus = {"departure": taiwan_time(MONDAY, 21, 0)}
        def find(hours, is_certain=True, expired=False):
            result = {"status": timetable.STATUS_NO_SERVICE, "missing_trips": [], "last_bus": None,
                      "outage": {"last_bus": last_bus, "first_bus": None, "is_certain": is_certain}}
            return app.find_missed_bus(result, last_bus["departure"] + timedelta(hours=hours), expired)

        self.assertEqual(find(4), last_bus)  # 隔天 01:00
        self.assertEqual(find(14), last_bus)  # 隔天 11:00
        self.assertIsNone(find(15))  # 隔天 12:00
        self.assertIsNone(find(28))  # 兩天後 01:00
        self.assertIsNone(find(4, is_certain=False))
        self.assertIsNone(find(4, expired=True))

    def test_no_pickup_unless_last_bus_is_certain(self):
        """還有車、班表過期、班次缺少時刻時，都不能說末班車已經開走。"""
        boxes = [
            self.show("二林轉運站", "西港", taiwan_time(date(2027, 1, 25), 3, 0), expired=True),
            self.show("車路口", "長順街口", taiwan_time(MONDAY, 3, 0)),
            self.show("二林轉運站", "西港", taiwan_time(MONDAY, 12, 0)),
            self.show("二林轉運站", "西港", taiwan_time(date(2027, 1, 25), 22, 0), expired=True),
            self.show("車路口", "長順街口", taiwan_time(MONDAY, 23, 59)),
        ]
        for box in boxes:
            self.assertNotIn(app.MESSAGE_PICKUP, get_text(box))
            self.assertIn(app.MESSAGE_BOARDED, get_text(box))

    def test_boarded_and_arriving(self):
        now = taiwan_time(MONDAY, 18, 30)
        label, trip = next(
            item for item in app.list_rides("二林轉運站", "西港", now).items() if item[0].startswith("18:26")
        )
        clock = f"{trip['arrival']:%H:%M}"
        box = self.show("二林轉運站", "西港", now)
        click_button(box, app.MESSAGE_BOARDED)
        self.assertIsNone(self.get_message(box))  # 還沒選班次，不能傳
        self.choose_ride(box, label)
        self.assertEqual(
            self.get_message(box),
            f"我搭上 {trip['sub_route_name']} 往{trip['destination']}的公車了，會在西港下車。依班表約 {clock} 到站。",
        )
        click_button(box, app.MESSAGE_ARRIVING)
        self.assertEqual(self.get_message(box), f"我搭的公車快到西港了。依班表約 {clock} 到站。")

    def test_reminder_before_arrival(self):
        rides = app.list_rides("二林轉運站", "西港", taiwan_time(MONDAY, 18, 30))
        label, trip = next(item for item in rides.items() if item[0].startswith("18:26"))
        for minutes, expected in ((11, False), (10, True), (0, True), (-1, False)):
            box = self.show("二林轉運站", "西港", trip["arrival"] - timedelta(minutes=minutes))
            click_button(box, app.MESSAGE_BOARDED)
            self.choose_ride(box, label)
            self.assertEqual("依班表快到西港了" in get_text(box), expected, minutes)

    def test_late_bus_has_no_time(self):
        """到站時間已過，公車可能誤點，不能再寫班表時刻。"""
        now = taiwan_time(MONDAY, 18, 30)
        trip = {"sub_route_name": "6709", "destination": "二林", "arrival": now - timedelta(minutes=5)}
        self.assertEqual(app.make_boarded_message("西港", trip, now), "我搭上 6709 往二林的公車了，會在西港下車。")
        self.assertEqual(app.make_arriving_message("西港", trip, now), "我搭的公車快到西港了。")

    def test_expired_and_missing_have_no_time(self):
        expired = self.show("二林轉運站", "西港", taiwan_time(date(2027, 1, 25), 18, 30), expired=True)
        missing = self.show("鹿港乘車處", "頂見口", taiwan_time(MONDAY, 17, 30))
        for box, home in ((expired, "西港"), (missing, "頂見口")):
            click_button(box, app.MESSAGE_BOARDED)
            self.assertEqual(self.get_select(box).items, [app.OTHER_RIDE])
            self.choose_ride(box, app.OTHER_RIDE)
            self.assertEqual(self.get_message(box), f"我搭上公車了，會在{home}下車。")

    def test_ride_after_midnight(self):
        """前一天發車、過了午夜才到的車仍在選單中，而且選單文字不變。"""
        def make_trip(day):
            start = taiwan_time(day, 23, 50)
            return {"sub_route_name": "9999", "destination": "測試", "departure": start,
                    "arrival": start + timedelta(minutes=40)}

        with patch.object(timetable, "get_departures", side_effect=lambda origin, home, day: [make_trip(day)]):
            before = app.list_rides("甲", "乙", taiwan_time(MONDAY, 23, 55))
            after = app.list_rides("甲", "乙", taiwan_time(MONDAY + timedelta(days=1), 0, 10))
        self.assertEqual(list(before), ["23:50 9999 往測試"])
        self.assertEqual(before, after)

    def get_share(self, box):
        return next(item for item in list_widgets(box) if hasattr(item, "liff_ids"))

    def list_flex_texts(self, part):
        """列出 LINE 卡片裡的所有文字。"""
        if isinstance(part, list):
            return [text for item in part for text in self.list_flex_texts(item)]
        if not isinstance(part, dict):
            return []
        own = [part["text"]] if part.get("type") == "text" else []
        return own + [text for value in part.values() for text in self.list_flex_texts(value)]

    def test_pickup_card(self):
        box = self.show("二林轉運站", "西港", taiwan_time(MONDAY, 22, 0))
        click_button(box, app.MESSAGE_PICKUP)
        share = self.get_share(box)
        self.assertEqual(self.list_flex_texts(share.flex["contents"]), [
            "末班車已經開走了", "二林轉運站 → 西港", "18:26", "末班車發車時刻（依班表）",
            "我在二林轉運站，可以來接我嗎？",
        ])
        self.assertEqual(share.flex["type"], "flex")
        self.assertEqual(share.flex["altText"], share.text)
        # 開發版與正式版的 LIFF ID 都要交給元件
        self.assertEqual(set(share.liff_ids), {"developing", "published"})
        self.assertNotEqual(share.liff_ids["developing"], share.liff_ids["published"])
        action = share.flex["contents"]["footer"]["contents"][0]["action"]
        self.assertEqual(action["uri"], app.APP_URL)

    def test_ride_cards(self):
        """有時刻時寫出來；誤點或沒選班次時，不能留下時刻，也不能有空白文字。"""
        now = taiwan_time(MONDAY, 18, 30)
        coming = {"sub_route_name": "6709", "destination": "二林", "arrival": now + timedelta(minutes=5)}
        late = {**coming, "arrival": now - timedelta(minutes=5)}
        note = "約到西港的時刻（依班表）"
        cases = (
            (app.MESSAGE_BOARDED, coming, ["我上車了", "6709 往二林", "18:35", note, "我會在西港下車。"]),
            (app.MESSAGE_ARRIVING, late, ["快到站了", "6709 往二林", "我搭的公車快到西港了。"]),
            (app.MESSAGE_ARRIVING, None, ["快到站了", "我搭的公車快到西港了。"]),
        )
        for kind, trip, expected in cases:
            flex = app.make_flex(app.make_ride_card(kind, "西港", trip, now), "通知文字")
            self.assertEqual(self.list_flex_texts(flex["contents"]), expected)

    def test_no_service_shows_nothing(self):
        box = self.show("三塊厝（溪湖鎮，6715、6716、6743）", "大城", taiwan_time(MONDAY, 12, 0))
        self.assertNotIn("傳 LINE 給家人", get_text(box))


class LivePanelTest(unittest.TestCase):
    """檢查即時到站的顯示。資料都是假的，不會連網。"""

    NOW = taiwan_time(MONDAY, 12, 0)

    def make_data(self, kind, message="", minutes=8):
        """準備一筆「幾分鐘後到二林轉運站」的資料。"""
        self.routes = [
            route for route in timetable.list_direct_routes("二林轉運站", "西港")
            if live.is_covered(route["sub_route_uid"])
        ]
        row = {"SubRouteUID": self.routes[0]["sub_route_uid"], "StopUID": self.routes[0]["stop_uid"],
               "StopStatus": 0, "EstimateTime": minutes * 60 + 5, "SrcTransTime": self.NOW.isoformat()}
        return live.make_result(kind, [row], self.NOW, message)

    def show(self, data, now):
        box, rc = solara.render(app.LivePanel(data, self.routes, now), handle_error=False)
        self.addCleanup(rc.close)
        return get_text(box)

    def test_live(self):
        text = self.show(self.make_data(live.KIND_LIVE), self.NOW)
        for expected in ("資料種類：即時", "2026-12-28 12:00", "約 8 分鐘後到站（約 12:08）",
                         "交通部運輸資料流通服務平臺（TDX）", "不代表沒有車"):
            self.assertIn(expected, text)
        self.assertNotIn("快照", text)

    def test_snapshot_uses_its_own_time_and_is_lanoticeed(self):
        text = self.show(self.make_data(live.KIND_SNAPSHOT), self.NOW + timedelta(days=3))
        self.assertIn("資料種類：快照", text)
        self.assertIn("請勿用來搭車", text)
        self.assertIn("當時約 8 分鐘後到站", text)
        self.assertNotIn("資料種類：即時", text)

    def test_same_status_is_merged(self):
        """沒有預估時間的路線依狀態合併成一行，有預估時間的不受影響。"""
        items = [
            {"sub_route_name": name, "operator": "彰化客運", "status": status, "arrival": arrival}
            for name, status, arrival in (
                ("6901", "正常", self.NOW + timedelta(minutes=8)), ("6902", "尚未發車", None),
                ("6906", "尚未發車", None), ("6934", "末班車已過", None), ("6935", "正常", None),
            )
        ]
        data = self.make_data(live.KIND_LIVE)
        with patch.object(live, "find_arrivals", lambda rows, routes: items):
            lines = self.show(data, self.NOW).splitlines()
        for expected in ("6901（彰化客運）", "約 8 分鐘後到站（約 12:08）", "尚未發車：6902、6906",
                         "末班車已過：6934", "沒有預估時間：6935"):
            self.assertIn(expected, lines)

    def test_last_success_shows_reason_and_passed_time(self):
        data = self.make_data(live.KIND_LAST_SUCCESS, "TDX 呼叫次數過多（HTTP 429）")
        text = self.show(data, self.NOW + timedelta(minutes=20))
        for expected in ("最近一次成功的資料", "HTTP 429", "時間已過"):
            self.assertIn(expected, text)

    def test_nothing_available(self):
        self.make_data(live.KIND_LIVE)
        text = self.show(live.make_result(live.KIND_NONE, [], None, "沒有快照檔"), self.NOW)
        self.assertIn("目前沒有即時資料", text)
        self.assertIn("沒有快照檔", text)


class LiveArrivalsTest(unittest.TestCase):
    """檢查什麼時候會取得即時資料。"""

    def show(self, origin, home, answer):
        self.calls = []

        def fake_get(use_snapshot=False, systems=()):
            self.calls.append((use_snapshot, systems))
            if isinstance(answer, Exception):
                raise answer
            return answer

        patcher = patch.object(live, "get_live_data", fake_get)
        patcher.start()
        self.addCleanup(patcher.stop)
        element = app.LiveArrivals(origin, home, taiwan_time(MONDAY, 12, 0), False, lambda value: None)
        box, rc = solara.render(element, handle_error=False)
        self.addCleanup(rc.close)
        return box

    def wait_for(self, box, expected):
        """資料在背景取得，最多等 5 秒。"""
        for _ in range(100):
            if expected in get_text(box):
                return
            time.sleep(0.05)
        self.fail(f"沒有出現：{expected}\n{get_text(box)}")

    def test_covered_route_loads_once(self):
        box = self.show("二林轉運站", "西港", live.make_result(live.KIND_NONE, [], None, "測試訊息"))
        self.wait_for(box, "測試訊息")
        # 只有公路客運的查詢，不會多呼叫市區公車的 API
        self.assertEqual(self.calls, [(False, (live.INTERCITY,))])

    def test_city_route_asks_for_city_data_only(self):
        # 這兩站之間只有市區公車 18路
        box = self.show("C119軍機公園", "孔子廟", live.make_result(live.KIND_LIVE, [], taiwan_time(MONDAY, 12, 0)))
        self.wait_for(box, "（TDX）市區公車預估到站")
        self.assertEqual(self.calls, [(False, (live.CITY,))])

    def test_uncovered_route_does_not_load(self):
        with patch.object(live, "is_covered", lambda sub_route_uid: False):
            box = self.show("C119軍機公園", "孔子廟", None)
        self.assertIn("尚未納入即時到站的路線", get_text(box))
        time.sleep(0.2)
        self.assertEqual(self.calls, [])

    def test_unexpected_error_does_not_break_the_page(self):
        box = self.show("二林轉運站", "西港", RuntimeError("測試錯誤"))
        self.wait_for(box, "即時資料發生錯誤")


class ArrivalAlertTest(unittest.TestCase):
    """檢查「快到站時提醒我」。不會呼叫 TDX，也不會真的傳送。"""

    NOW = taiwan_time(MONDAY, 18, 30)

    def setUp(self):
        self.ride = timetable.list_ride_ranges("二林轉運站", "西港")[0]
        self.answer = self.make_data(8, 12)
        self.now = self.NOW
        self.calls = 0
        for target, name, fake in (
            (live, "get_live_data", self.fake_get), (timetable, "get_taiwan_now", lambda: self.now),
        ):
            patcher = patch.object(target, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)

    def fake_get(self, use_snapshot=False, systems=()):
        self.calls += 1
        return self.answer

    def make_data(self, stops, minutes, kind=live.KIND_LIVE, now=NOW, plate="517-U8"):
        row = {
            "SubRouteUID": self.ride["sub_route_uid"], "StopUID": "X", "PlateNumb": plate, "StopStatus": 0,
            "StopSequence": self.ride["home_sequence"], "StopCountDown": stops,
            "EstimateTime": minutes * 60, "SrcTransTime": now.isoformat(),
        }
        return live.make_result(kind, [row], now)

    def show(self, origin="二林轉運站", home="西港"):
        box, rc = solara.render(app.ArrivalAlert(origin, home, False), handle_error=False)
        self.addCleanup(rc.close)
        return box

    def get_notice(self, box):
        return next((item for item in list_widgets(box) if hasattr(item, "alert") and hasattr(item, "timer")), None)

    def wait_until(self, check):
        """資料在背景取得，最多等 5 秒。"""
        for _ in range(100):
            if check():
                return
            time.sleep(0.05)
        self.fail("等不到預期的畫面")

    def choose(self, box, label, value):
        next(item for item in list_widgets(box) if getattr(item, "label", None) == label).v_model = value

    def turn_on(self, box):
        next(item for item in list_widgets(box) if getattr(item, "label", None) == "快到站時提醒我").v_model = True

    def start(self, rule):
        box = self.show()
        self.turn_on(box)
        self.wait_until(lambda: "517-U8" in str([getattr(item, "items", "") for item in list_widgets(box)]))
        self.choose(box, "您搭的是哪一輛？請核對車牌", app.get_bus_label(
            {"sub_route_uid": self.ride["sub_route_uid"], "plate": "517-U8"}
        ))
        self.choose(box, "什麼時候提醒？", rule)
        return box

    def update(self, box, answer, now):
        """模擬瀏覽器計時到了，取得下一份資料。"""
        self.answer, self.now = answer, now
        calls, notice = self.calls, self.get_notice(box)
        notice._handle_custom_msg({"event": "refresh", "data": None}, [])
        self.wait_until(lambda: self.calls > calls and not self.is_loading(box))

    def is_loading(self, box):
        return self.get_notice(box).timer["ms"] == live.CACHE_SECONDS * 1000

    def get_message(self, box):
        texts = [item.text for item in list_widgets(box) if hasattr(item, "liff_ids")]
        return texts[0] if texts else None

    def test_nothing_is_loaded_until_switched_on(self):
        box = self.show()
        time.sleep(0.2)
        self.assertEqual(self.calls, 0)
        self.assertIsNone(self.get_notice(box))

    def test_uncovered_route_has_no_switch(self):
        with patch.object(live, "is_covered", lambda sub_route_uid: False):
            widgets = list_widgets(self.show("C119軍機公園", "孔子廟"))
        self.assertNotIn("快到站時提醒我", str([getattr(item, "label", "") for item in widgets]))

    def test_alert_by_stops(self):
        box = self.start("前 3 站")
        self.assertEqual(self.get_notice(box).alert, app.ALERT_WAITING)
        self.assertIn("還有 8 站", get_text(box))
        self.assertIsNone(self.get_message(box))

        notice = self.get_notice(box)
        later = self.NOW + timedelta(minutes=7)
        self.update(box, self.make_data(3, 5, now=later), later)
        self.wait_until(lambda: self.get_notice(box).alert == app.ALERT_DUE)
        self.assertIn("快到西港了", notice.message)
        self.assertIs(self.get_notice(box), notice)  # 重建元件會讓大字提醒消失
        message = self.get_message(box)
        self.assertIn("還有 3 站，約 18:42 到站（即時，資料時間 18:37）", message)
        self.assertIn("請準備下車", get_text(box))

        # 過站後車子從資料中消失，不再提醒一次，訊息也不寫舊的時刻
        after = later + timedelta(minutes=6)
        self.update(box, self.make_data(2, 5, now=after, plate="NEXT"), after)
        self.assertEqual(self.get_notice(box).alert, app.ALERT_DUE)
        self.assertEqual(self.get_message(box), "我搭的公車快到西港了。")

    def test_alert_by_minutes(self):
        box = self.start("大約剩 10 分鐘")
        self.assertEqual(self.get_notice(box).alert, app.ALERT_WAITING)
        self.choose(box, "什麼時候提醒？", "大約剩 5 分鐘")
        later = self.NOW + timedelta(minutes=7)
        self.update(box, self.make_data(3, 5, now=later), later)
        self.wait_until(lambda: self.get_notice(box).alert == app.ALERT_DUE)

    def test_bus_disappears_before_the_alert(self):
        box = self.start("前 1 站（下一站就到，可能來不及）")
        later = self.NOW + timedelta(minutes=9)
        self.update(box, self.make_data(2, 5, now=later, plate="NEXT"), later)
        self.wait_until(lambda: self.get_notice(box).alert == app.ALERT_LOST)
        self.assertIn("查不到這輛車了", get_text(box))
        self.assertIsNone(self.get_message(box))

    def test_snapshot_and_old_data_never_alert(self):
        cases = [
            (self.make_data(1, 1, kind=live.KIND_SNAPSHOT), "快照"),
            (self.make_data(1, 1, now=self.NOW - timedelta(minutes=6)), "沒有夠新的即時資料"),
            (live.make_result(live.KIND_NONE, [], None, "沒有"), "沒有夠新的即時資料"),
        ]
        for answer, expected in cases:
            self.answer = answer
            box = self.show()
            self.turn_on(box)
            self.wait_until(lambda: expected in get_text(box))
            self.assertEqual(self.get_notice(box).alert, app.ALERT_WAITING)

    def test_checks_earlier_when_minutes_are_close(self):
        bus = {"arrival": self.NOW + timedelta(minutes=5, seconds=20), "stops_left": 4}
        data = self.make_data(4, 5)
        self.assertEqual(app.get_alert_seconds(data, bus, ("minutes", 5), self.NOW), 21)
        self.assertEqual(app.get_alert_seconds(data, bus, ("stops", 3), self.NOW), 61)

    def test_message_without_arrival_time(self):
        bus = {"sub_route_uid": self.ride["sub_route_uid"], "stops_left": 3, "arrival": None}
        text, card = app.make_near_message("西港", bus, self.make_data(3, 5))
        self.assertIn("還有 3 站（即時", text)
        self.assertEqual(card["clock"], "")
        self.assertNotIn("", [part["text"] for part in app.make_flex(card, text)["contents"]["body"]["contents"]])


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
                    for town in app.TOWNS:
                        self.assertIn(town[:-1], towns)

    def test_every_town_can_be_enlarged(self):
        for town in app.TOWNS:
            with self.subTest(town=town):
                figure = app.make_map("平日", "全天", town)
                self.assertEqual([item.text for item in figure.layout.annotations], [f"<b>{town}</b>"])
                lon, lat = app.get_town_center(town)
                left, right = figure.layout.xaxis.range
                bottom, top = figure.layout.yaxis.range
                self.assertTrue(left < lon < right and bottom < lat < top)

    def test_evening_has_fewer_stops(self):
        for day_type in app.DAY_TYPES:
            self.assertLess(self.get_stop_count(day_type, "入夜後"), self.get_stop_count(day_type, "全天"))

    def test_outline_separates_shapes(self):
        square = [[0, 0], [1, 0], [1, 1], [0, 0]]
        lons, lats = app.get_outline({"type": "MultiPolygon", "coordinates": [[square], [square]]})
        self.assertEqual(lons, [0, 1, 1, 0, None] * 2)
        self.assertEqual(lats, [0, 0, 1, 0, None] * 2)

    def test_source_is_shown(self):
        element = app.ServiceMap(taiwan_time(MONDAY, 12, 0), False, lambda value: None, on_refresh=lambda: None)
        box, rc = solara.render(element, handle_error=False)
        self.addCleanup(rc.close)
        text = get_text(box)
        self.assertIn("不是即時資料", text)
        self.assertIn("班表日期：2026-12-25", text)

    def test_area_table(self):
        table = app.make_area_table(timetable.list_service_areas("平日"))
        self.assertEqual(len(table.splitlines()), 2 + 26)
        # 入夜後比例最低的排第一
        self.assertEqual(table.splitlines()[2], "| 大城鄉 | 15.2%（9.7 km²） | 4.9%（3.1 km²） |")

    def test_area_table_is_split_on_wide_screens(self):
        """電腦上分成兩半，手機上是一張；鄉鎮市與順序都不變。"""
        table = app.make_area_table(timetable.list_service_areas("平日"))
        self.assertEqual(app.split_area_table(table, 375), [table])
        left, right = [part.splitlines() for part in app.split_area_table(table, app.WIDE_SCREEN)]
        self.assertEqual((len(left), len(right)), (2 + 13, 2 + 13))
        self.assertEqual(left[:2], right[:2])
        self.assertEqual(left + right[2:], table.splitlines())


class BusLayerTest(unittest.TestCase):
    """檢查地圖上的公車光標。資料都是假的，不會連網。"""

    NOW = taiwan_time(MONDAY, 12, 0)

    def make_row(self, plate, lon, lat, azimuth=45, speed=30, sub_route="THB671001"):
        return {"PlateNumb": plate, "SubRouteUID": sub_route, "Speed": speed, "Azimuth": azimuth,
                "BusPosition": {"PositionLon": lon, "PositionLat": lat},
                "DutyStatus": 1, "BusStatus": 0, "GPSTime": self.NOW.isoformat()}

    def make_rows(self):
        """芳苑 1 輛、彰化市 1 輛（停著）、臺北 1 輛。"""
        fangyuan, changhua = app.get_town_center("芳苑鄉"), app.get_town_center("彰化市")
        return [self.make_row("A", *fangyuan), self.make_row("B", *changhua, speed=0),
                self.make_row("C", 121.5, 25.0)]

    def show(self, answer, now=None):
        """畫出地圖頁，回傳畫面。self.calls 記錄取得資料的次數。"""
        self.calls = []

        def fake_get(use_snapshot=False, systems=()):
            self.assertEqual(systems, (live.INTERCITY, live.CITY))
            self.calls.append(use_snapshot)
            if isinstance(answer, Exception):
                raise answer
            return answer

        patcher = patch.object(live, "get_vehicle_data", fake_get)
        patcher.start()
        self.addCleanup(patcher.stop)
        element = app.ServiceMap(now or self.NOW, False, lambda value: None, on_refresh=lambda: None)
        box, rc = solara.render(element, handle_error=False)
        self.addCleanup(rc.close)
        return box

    def turn_on(self, box, expected):
        """打開開關，等資料出現，最多 5 秒。"""
        switch = next(item for item in list_widgets(box) if "行駛中的公車" in str(getattr(item, "label", "")))
        switch.v_model = True
        for _ in range(100):
            if expected in get_text(box):
                return get_text(box)
            time.sleep(0.05)
        self.fail(f"沒有出現：{expected}\n{get_text(box)}")

    def test_panel_notes_depend_on_kind(self):
        """即時資料要說明畫面延遲，快照要警告；簡易地圖上的車不會連續移動，不寫移動的說明。"""
        cases = (
            (live.KIND_LIVE, True, ["慢約 90 秒", "是推估", "1–2 分鐘"], ["請勿用來搭車"]),
            (live.KIND_SNAPSHOT, True, ["請勿用來搭車", "是推估"], ["慢約", "1–2 分鐘"]),
            (live.KIND_LIVE, False, ["不代表沒有車"], ["慢約", "是推估", "1–2 分鐘"]),
        )
        for kind, is_moving, shown, hidden in cases:
            with self.subTest(kind=kind, is_moving=is_moving):
                data = live.make_result(kind, [], self.NOW)
                box, rc = solara.render(app.BusPanel(data, None, 2, 3, is_moving), handle_error=False)
                self.addCleanup(rc.close)
                text = get_text(box)
                for expected in shown + [f"資料種類：{kind}", "地圖範圍內 2 輛，範圍外 1 輛", "來源：TDX"]:
                    self.assertIn(expected, text)
                for unexpected in hidden:
                    self.assertNotIn(unexpected, text)

    def test_no_query_until_switched_on(self):
        box = self.show(live.make_result(live.KIND_LIVE, self.make_rows(), self.NOW))
        time.sleep(0.2)
        self.assertEqual(self.calls, [])
        text = self.turn_on(box, "資料種類：即時")
        self.assertEqual(self.calls, [False])
        self.assertIn("地圖範圍內 2 輛，範圍外 1 輛", text)
        self.assertIn("2026-12-28 12:00", text)
        self.assertNotIn("快照，不是現在", text)

    def test_snapshot_uses_its_own_time_and_is_lanoticeed(self):
        data = live.make_result(live.KIND_SNAPSHOT, self.make_rows(), self.NOW)
        text = self.turn_on(self.show(data, self.NOW + timedelta(days=3)), "資料種類：快照")
        self.assertIn("請勿用來搭車", text)
        self.assertIn("地圖範圍內 2 輛", text)

    def test_old_result_does_not_show_old_positions(self):
        data = live.make_result(live.KIND_LAST_SUCCESS, self.make_rows(), self.NOW, "TDX 呼叫次數過多（HTTP 429）")
        text = self.turn_on(self.show(data, self.NOW + timedelta(minutes=10)), "HTTP 429")
        self.assertIn("地圖範圍內 0 輛，範圍外 0 輛", text)

    def test_no_data_and_error_do_not_break_the_page(self):
        box = self.show(live.make_result(live.KIND_NONE, [], None, "沒有快照檔"))
        self.assertIn("沒有快照檔", self.turn_on(box, "目前沒有公車位置資料"))
        self.turn_on(self.show(RuntimeError("測試錯誤")), "公車位置發生錯誤")

    def test_markers(self):
        vehicles = app.keep_in_map(live.find_vehicles(self.make_rows(), self.NOW), app.WHOLE_COUNTY)
        figure = app.make_map("平日", "全天", vehicles=vehicles)
        trace = figure.data[-1]
        self.assertEqual(trace.name, "行駛中的公車")
        self.assertEqual(list(trace.marker.symbol), ["arrow-wide", "circle"])
        self.assertEqual(trace.marker.angle[0], 45)
        # 名稱的白底不能蓋住公車
        self.assertEqual({item.bgcolor for item in figure.layout.annotations}, {"rgba(255, 255, 255, 0)"})
        self.assertIn("6710 往南王功（員林客運）", trace.text[0])
        self.assertIn("12:00:00", trace.text[0])
        self.assertEqual([item["plate"] for item in app.keep_in_map(vehicles, "芳苑鄉")], ["A"])

    def make_frames(self):
        """A 車每分鐘往東開，共 3 次；C 車只有第 1 次出現。"""
        frames = []
        for index in range(3):
            moment = self.NOW + timedelta(minutes=index)
            rows = [self.make_row("A", 120.4 + index / 100, 23.9)]
            if index == 0:
                rows.append(self.make_row("C", 120.5, 23.9))
            for row in rows:
                row["GPSTime"] = moment.isoformat()
            frames.append({"rows": rows, "fetched_at": moment})
        return frames

    def test_live_bus_data(self):
        frames = self.make_frames()
        last = frames[-1]
        data = live.make_result(live.KIND_LIVE, last["rows"], last["fetched_at"], frames=frames)
        buses = app.make_bus_data(data, last["fetched_at"] + timedelta(seconds=20))
        self.assertIsNone(buses["replay"])
        # C 車已經不在最新的結果中
        self.assertEqual([track["plate"] for track in buses["tracks"]], ["A"])
        times = [sample["time"] for sample in buses["tracks"][0]["samples"]]
        self.assertEqual([later - times[0] for later in times], [0, 60000, 120000])
        # 60 秒快取剩 40 秒，再多等 1 秒
        self.assertEqual(buses["refresh_ms"], 41000)

    def test_snapshot_bus_data_is_replayed(self):
        frames = self.make_frames()
        last = frames[-1]
        data = live.make_result(live.KIND_SNAPSHOT, last["rows"], last["fetched_at"], frames=frames)
        buses = app.make_bus_data(data, self.NOW + timedelta(days=3))
        self.assertEqual(buses["replay"]["end"] - buses["replay"]["start"], 120000)
        self.assertEqual({track["plate"] for track in buses["tracks"]}, {"A", "C"})

    def test_refresh_time_without_live_data(self):
        old = live.make_result(live.KIND_LAST_SUCCESS, [], self.NOW, "失敗")
        self.assertEqual(app.get_refresh_seconds(None, self.NOW), 60)
        self.assertEqual(app.get_refresh_seconds(old, self.NOW + timedelta(minutes=9)), 60)
        stale = live.make_result(live.KIND_LIVE, [], self.NOW)
        self.assertEqual(app.get_refresh_seconds(stale, self.NOW + timedelta(minutes=9)), 5)

    def test_failed_street_map_uses_simple_map(self):
        box = self.show(live.make_result(live.KIND_LIVE, self.make_rows(), self.NOW))
        self.assertIn("推估", self.turn_on(box, "資料種類：即時"))
        bus_map = next(item for item in list_widgets(box) if hasattr(item, "stops"))
        bus_map._handle_event(None, {"event": "failed", "data": None}, None)
        text = get_text(box)
        self.assertIn("改用簡易地圖", text)
        self.assertFalse(any(hasattr(item, "stops") for item in list_widgets(box)))

    def test_base_map_can_be_switched_off(self):
        box = self.show(live.make_result(live.KIND_LIVE, self.make_rows(), self.NOW))
        self.assertNotIn("顯示街道底圖", [getattr(item, "label", "") for item in list_widgets(box)])
        self.turn_on(box, "資料種類：即時")
        bus_map = next(item for item in list_widgets(box) if hasattr(item, "show_base"))
        self.assertTrue(bus_map.show_base)
        switch = next(item for item in list_widgets(box) if getattr(item, "label", "") == "顯示街道底圖")
        switch.v_model = False
        self.assertFalse(bus_map.show_base)
        # 切換底圖不會多查一次 TDX
        self.assertEqual(self.calls, [False])
        self.assertEqual(len(bus_map.names), 26)

    def test_tapping_does_not_reset_the_map(self):
        """手機點一下會被當成點兩下，所以要關掉點兩下重設範圍，否則會跳回全縣。"""
        box = self.show(live.make_result(live.KIND_LIVE, [], self.NOW))
        chart = next(item for item in list_widgets(box) if isinstance(item, app.go.FigureWidget))
        self.assertIs(chart.get_state()["_config"]["doubleClick"], False)
        select = next(item for item in list_widgets(box) if getattr(item, "label", "") == "顯示範圍")
        select.v_model = "大城鄉"
        self.assertEqual(list(chart.layout.xaxis.range), app.get_town_bounds("大城鄉")[0])

    def test_switches_are_grouped(self):
        """三個開關放在同一組，快照開關只在打開公車後出現。"""
        with patch.object(live, "is_live_enabled", lambda: True):
            box = self.show(live.make_result(live.KIND_LIVE, self.make_rows(), self.NOW))
            self.assertNotIn("改看快照（展示用）", [getattr(item, "label", "") for item in list_widgets(box)])
            self.turn_on(box, "資料種類：即時")
            group = next(item for item in list_widgets(box) if "map-switches" in str(getattr(item, "class_", "")))
            labels = [item.label for item in list_widgets(group) if getattr(item, "label", "")]
        self.assertEqual(labels, ["顯示行駛中的公車", "顯示街道底圖", "改看快照（展示用）"])

    def test_street_map_layers(self):
        self.assertEqual(len(app.list_features("鄉鎮界")["features"]), 26)
        for day_type in app.DAY_TYPES:
            for period in app.PERIODS:
                self.assertTrue(app.list_features("服務範圍", day_type, period)["features"])
        points = app.list_stop_points("平日", "入夜後")
        self.assertEqual(len(points), len(app.MAP_STOPS))
        self.assertEqual(sum(point[3] for point in points), len([s for s in app.MAP_STOPS if s["平日入夜後"]]))

    def test_unknown_route_does_not_crash(self):
        rows = [self.make_row("A", 120.4, 23.9, sub_route="THB9999")]
        vehicle = live.find_vehicles(rows, self.NOW)[0]
        self.assertIn("路線不明", app.describe_vehicle(vehicle))


class HeartbeatTest(unittest.TestCase):
    """檢查鄉鎮心跳。"""

    def show(self, now, expired=False, towns=("大城鄉", "芳苑鄉", "竹塘鄉")):
        element = app.TownHeartbeats(now, date(2026, 12, 25), expired, on_refresh=lambda: None)
        box, rc = solara.render(element, handle_error=False)
        self.addCleanup(rc.close)
        if towns:
            self.choose(box, towns)
        return box, get_text(box)

    def choose(self, box, towns):
        menu = next(item for item in list_widgets(box) if "最多 3 個" in str(getattr(item, "label", "")))
        menu.v_model = list(towns)

    def count_hearts(self, box):
        return sum("town-heart" in str(getattr(item, "class_", "")).split() for item in list_widgets(box))

    def count_in_layout(self, box, name):
        """直接放在排列容器裡的愛心數；多包一層時會變成 1，畫面就會排成一直行。"""
        layout = next(item for item in list_widgets(box) if name in str(getattr(item, "class_", "")).split())
        return len(layout.children)

    def count_beating(self, box):
        return sum("animation" in str(getattr(item, "style_", "")) for item in list_widgets(box))

    def test_line_never_goes_back(self):
        """班次相鄰或同一分鐘時，折線不會往回畫，每個時刻都有一次跳動。"""
        xs, ys = app.make_heartbeat_line([2, 300, 301, 301, 1438])
        self.assertEqual(xs, sorted(xs))
        self.assertEqual(ys.count(1), 4)
        self.assertEqual(app.make_heartbeat_line([]), ([0, 1440], [0, 0]))

    def test_daytime(self):
        box, text = self.show(taiwan_time(MONDAY, 12, 0))
        for expected in ("39 班", "101 班", "18 班", "每千人 2.8 班", "每千人 3.4 班", "每千人 1.3 班",
                         "最晚 約 23:22", "大城鄉另有 1 班車缺少時刻", "不是即時資料", "2026-12-25"):
            self.assertIn(expected, text)
        self.assertEqual(self.count_beating(box), 3)
        for word in ("瀕死", "快不行"):
            self.assertNotIn(word, text)

    def test_hearts_stop_after_last_bus(self):
        """20:30 時竹塘的最晚一班（19:56）已過，另外兩鄉還有車。"""
        box, text = self.show(taiwan_time(MONDAY, 20, 30))
        self.assertEqual(self.count_beating(box), 2)
        self.assertIn("明天 約 06:15", text)  # 竹塘沒有缺少時刻的班次
        box, _ = self.show(taiwan_time(MONDAY, 3, 0))
        self.assertEqual(self.count_beating(box), 0)

    def test_population_matches_the_report(self):
        """26 個鄉鎮市的人口加總，要等於人口速報的全縣總計。"""
        self.assertEqual(set(app.POPULATIONS), set(app.TOWNS))
        self.assertEqual(sum(app.POPULATIONS.values()), 1210206)

    def test_heart_is_never_too_fast(self):
        """愛心每秒不超過 3 下，避免閃爍。"""
        for day in (MONDAY, date(2027, 1, 8), date(2027, 1, 9), date(2027, 1, 10)):
            for row in timetable.list_town_counts(day):
                beats = app.get_rate(row["town"], row["trip_count"]) * app.BEATS_PER_RATE
                self.assertLess(beats, 180, row)

    def test_missing_times_may_still_have_buses(self):
        """福興有很晚但缺少時刻的 6290，最晚一班過後不能說沒有車。"""
        now = taiwan_time(MONDAY, 23, 0)
        trips = timetable.list_town_trips("福興鄉", MONDAY)
        self.assertEqual(app.get_heart_status(trips, trips, now, untimed_count=28), (False, "可能還有車"))

    def test_ranking(self):
        counts = {row["town"]: row for row in timetable.list_town_counts(MONDAY)}
        for metric, first in ((app.METRIC_COUNT, "彰化市"), (app.METRIC_RATE, "芬園鄉")):
            bars = app.make_ranking_figure(counts, metric, ["大城鄉"]).data[0]
            self.assertEqual(len(bars.y), 26)
            self.assertEqual(bars.y[-1], first)
            self.assertEqual(bars.marker.color.count(app.HEART_COLOR), 1)

    def test_whole_county_before_choosing(self):
        """還沒選擇時列出 26 個鄉鎮市，不畫心電圖；過期時都不跳。"""
        box, text = self.show(taiwan_time(MONDAY, 12, 0), towns=())
        self.assertEqual(self.count_hearts(box), 26)
        self.assertEqual(self.count_in_layout(box, "heart-grid"), 26)
        self.assertEqual(self.count_beating(box), 26)
        self.assertNotIn("正在比較", text)
        self.assertNotIn("最晚一班：", text)
        box, _ = self.show(taiwan_time(MONDAY, 12, 0), expired=True, towns=())
        self.assertEqual(self.count_hearts(box), 26)
        self.assertEqual(self.count_beating(box), 0)

    def test_choose_other_towns(self):
        box, _ = self.show(taiwan_time(MONDAY, 12, 0))
        self.assertEqual(self.count_in_layout(box, "heart-row"), 3)
        self.choose(box, ["大城鄉", "芳苑鄉", "竹塘鄉", "福興鄉"])
        text = get_text(box)
        self.assertIn("福興鄉最晚一班", text)
        self.assertIn("福興鄉另有 28 班車缺少時刻", text)
        self.assertNotIn("大城鄉最晚一班", text)
        # 清空選擇後，回到全縣
        self.choose(box, [])
        self.assertEqual(self.count_hearts(box), 26)

    def test_expired_does_not_beat(self):
        box, text = self.show(taiwan_time(date(2027, 1, 25), 12, 0), expired=True)
        self.assertEqual(self.count_beating(box), 0)
        self.assertNotIn("還有車", text)

    def test_holiday(self):
        _, text = self.show(taiwan_time(date(2027, 1, 1), 12, 0))
        self.assertIn("已扣除停駛", text)

    def test_town_without_trips(self):
        self.assertEqual(app.get_heart_status([], [], taiwan_time(MONDAY, 12, 0)), (False, "今天沒有班次"))
        self.assertTrue(app.make_heartbeat_figure({"大城鄉": []}, 720).data)

    def test_zoomed_figure(self):
        """放大後只顯示選定的時段，「現在」不在時段內就不畫。"""
        trips = {"彰化市": timetable.list_town_trips("彰化市", MONDAY)}
        figure = app.make_heartbeat_figure(trips, 720, hours=(17, 18))
        self.assertEqual(list(figure.layout.xaxis.range), [1020, 1080])
        self.assertEqual(figure.layout.xaxis.ticktext[1], "17:10")
        self.assertEqual(len(figure.layout.shapes), 0)
        figure = app.make_heartbeat_figure(trips, 720, hours=(9, 15))
        self.assertEqual(figure.layout.xaxis.ticktext, ("9:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00"))
        self.assertEqual(len(figure.layout.shapes), 1)
        # 有過了午夜的班次時，時間軸要能看到那一班
        self.assertEqual(app.get_last_hour({"大城鄉": []}), 24)
        self.assertEqual(app.get_last_hour({"大城鄉": [{"departure_minutes": 1450}]}), 25)

    def test_zoom_controls(self):
        """放大時先看現在的時段，滑桿可以換時段，選回全天後滑桿消失。"""
        def find_slider():
            return next((item for item in list_widgets(box) if type(item).__name__ == "Slider"), None)

        def choose_span(name):
            group = next(
                item for item in list_widgets(box)
                if type(item).__name__ == "BtnToggle" and len(item.children) == len(app.HEART_SPANS)
            )
            group.v_model = name

        box, text = self.show(taiwan_time(MONDAY, 23, 30), towns=("彰化市",))
        self.assertIsNone(find_slider())
        choose_span("6 小時")
        self.assertIn("顯示 18:00 到 24:00", str(find_slider().label))
        choose_span("1 小時")
        find_slider().v_model = 17
        self.assertIn("顯示 17:00 到 18:00", str(find_slider().label))
        choose_span("全天")
        self.assertIsNone(find_slider())


class NightMapTest(unittest.TestCase):
    """檢查「今晚回家」一開始的夜間地圖。"""

    def get_light(self, town, now, untimed=False):
        return app.get_town_light(app.list_night_trips(town, now), now, untimed)[0]

    def show_map(self, now, answer=None):
        """畫出地圖，回傳畫面文字與查詢 TDX 的次數。有 answer 時代替 TDX 的回應，不會連網。"""
        with (
            patch.object(live, "is_live_enabled", return_value=answer is not None),
            patch.object(live, "get_live_data", return_value=answer) as get_data,
        ):
            box, rc = solara.render(app.NightMap(now, False, 0, on_refresh=lambda: None), handle_error=False)
            self.addCleanup(rc.close)
            end = time.time() + 5
            while "正在用 TDX" in get_text(box) and time.time() < end:
                time.sleep(0.02)
            return get_text(box), get_data.call_count

    def make_answer(self, now, minutes):
        """6290 在福興鄉的站牌（THB305759），minutes 分鐘後到站。"""
        row = {
            "SubRouteUID": "THB629001", "StopUID": "THB305759", "StopStatus": 0,
            "SrcTransTime": now.isoformat(), "EstimateTime": minutes * 60, "PlateNumb": "測試-01",
        }
        return live.make_result(live.KIND_LIVE, [row], now)

    def test_untimed_trips_end_after_the_longest_trip(self):
        """缺少時刻的班次，發車 5 小時後當作開完；沒有起站時間的一直不確定。"""
        day = date(2026, 12, 30)
        stop = {"start_time": "17:05"}
        self.assertTrue(app.may_still_run(stop, day, taiwan_time(day, 22, 5)))
        self.assertFalse(app.may_still_run(stop, day, taiwan_time(day, 22, 6)))
        self.assertTrue(app.may_still_run({"start_time": None}, day, taiwan_time(day, 23, 59)))

    def test_longest_trip_covers_the_timetable(self):
        """更新班表後，如果有全程更久的班次，LONGEST_TRIP 也要跟著改。"""
        longest = timetable.run_query(
            "SELECT max(d) AS minutes FROM (SELECT max(departure_minutes) - min(departure_minutes) AS d "
            "FROM stop_times GROUP BY trip_id)", [],
        )[0]["minutes"]
        self.assertLessEqual(timedelta(minutes=longest), app.LONGEST_TRIP)

    def test_untimed_stops_match_the_counts(self):
        """和「鄉鎮心跳」用的缺少時刻班次數相同。"""
        for day in (date(2026, 12, 30), date(2027, 1, 1), date(2027, 1, 2)):
            trips = {}
            for stop in timetable.list_untimed_stops(day):
                trips.setdefault(stop["town"], set()).add(stop["trip_id"])
            counts = {row["town"]: row["untimed_count"] for row in timetable.list_town_counts(day)}
            self.assertEqual(
                {town: len(ids) for town, ids in trips.items()}, {town: n for town, n in counts.items() if n},
            )

    def test_live_bus_lights_up_a_town(self):
        """22:30 福興鄉依班表不確定，即時資料查到有車就點亮；沒查到不會說沒有車。"""
        now = taiwan_time(date(2026, 12, 30), 22, 30)
        text, count = self.show_map(now)
        self.assertIn("9 個鄉鎮市還亮著", text)
        self.assertIn("其中 3 個有虛線框", text)
        self.assertEqual(count, 0)
        text, count = self.show_map(now, self.make_answer(now, 10))
        self.assertIn("10 個鄉鎮市還亮著", text)
        self.assertIn("福興鄉依即時資料還有車", text)
        self.assertEqual(count, 1)
        text, _ = self.show_map(now, self.make_answer(now, -5))
        self.assertIn("9 個鄉鎮市還亮著", text)
        self.assertIn("不代表沒有車", text)

    def test_old_and_snapshot_data_never_light_up(self):
        now = taiwan_time(date(2026, 12, 30), 22, 30)
        old = self.make_answer(now, 10) | {"fetched_at": now - timedelta(minutes=6)}
        for answer in (old, self.make_answer(now, 10) | {"kind": live.KIND_SNAPSHOT}):
            text, _ = self.show_map(now, answer)
            self.assertIn("9 個鄉鎮市還亮著", text)
            self.assertIn("無法確認", text)

    def test_no_query_when_the_timetable_is_enough(self):
        """白天全縣都亮著，不必花 TDX 額度。"""
        now = taiwan_time(date(2026, 12, 30), 12, 0)
        self.assertEqual(self.show_map(now, self.make_answer(now, 10))[1], 0)

    def test_lights_go_out_after_last_bus(self):
        """週三竹塘鄉最晚一班約 19:56。"""
        day = date(2026, 12, 30)
        self.assertEqual(self.get_light("竹塘鄉", taiwan_time(day, 19, 56)), app.LIGHT_ON)
        self.assertEqual(self.get_light("竹塘鄉", taiwan_time(day, 19, 57)), app.LIGHT_OFF)
        self.assertEqual(self.get_light("竹塘鄉", taiwan_time(day, 19, 57), True), app.LIGHT_UNSURE)

    def test_bus_after_midnight_belongs_to_the_night_before(self):
        """田中鎮 00:10 還有一班，開走後要暗到早上的首班車。"""
        day = date(2026, 12, 30)
        self.assertEqual(self.get_light("田中鎮", taiwan_time(day, 0, 5)), app.LIGHT_ON)
        for hour, minute in ((0, 11), (2, 59), (3, 0), (5, 0)):
            self.assertEqual(self.get_light("田中鎮", taiwan_time(day, hour, minute)), app.LIGHT_OFF)
        self.assertEqual(self.get_light("田中鎮", taiwan_time(day, 12, 0)), app.LIGHT_ON)

    def test_no_trips(self):
        self.assertEqual(app.get_town_light([], taiwan_time(MONDAY, 12, 0))[0], app.LIGHT_OFF)

    def test_colors_follow_lights(self):
        lights = {town: (app.LIGHT_ON, "") for town in app.TOWNS}
        lights["竹塘鄉"] = (app.LIGHT_OFF, "")
        figure = app.make_night_map(lights, 340)
        fills = {trace.name: trace.fillcolor for trace in figure.data[:-1]}
        self.assertEqual(set(fills), set(app.TOWNS))
        self.assertEqual(fills["竹塘鄉"], app.LIGHT_FILLS[app.LIGHT_OFF])
        self.assertEqual(fills["大城鄉"], app.LIGHT_FILLS[app.LIGHT_ON])


class ProfileTest(unittest.TestCase):
    """檢查鄉鎮病歷。"""

    def show(self, now=taiwan_time(MONDAY, 12, 0), town=None, expired=False):
        self.found = []
        element = app.TownProfile(
            now, date(2026, 12, 25), expired, town, on_find_bus=self.found.append, on_refresh=lambda: None
        )
        box, rc = solara.render(element, handle_error=False)
        self.addCleanup(rc.close)
        return box, get_text(box)

    def choose(self, box, label, value):
        next(item for item in list_widgets(box) if getattr(item, "label", None) == label).v_model = value
        return get_text(box)

    def test_default_town(self):
        box, text = self.show()
        for expected in ("大城鄉　52.0 歲", "14,146 人，5 年瘦了 12.2%", "「瘦了」指人口減少", "病歷摘要", "57 人", "238 人", "4.2 人", "−28.7%",
                         "39 班", "全縣居中，第 13 少", "4.9%", "西港派出所", "5 年前是 5 所",
                         "基本資料", "全縣並列最少", "牙醫診所", "消防分隊", "派出所（含分駐所）", "不是即時資料"):
            self.assertIn(expected, text)
        # 一開始不對照，選了才出現
        self.assertNotIn("對照：", text)
        click_button(box, "查大城鄉的今晚末班車")
        self.assertEqual(self.found, ["大城鄉"])

    def test_every_town_can_be_shown(self):
        box, _ = self.show()
        for town in app.TOWNS:
            with self.subTest(town=town):
                text = self.choose(box, "選擇鄉鎮市", town)
                self.assertIn(f"{town}　", text)
                # 沒有資料的鄉鎮不能寫派出所的駐守情形
                self.assertEqual("不駐警" in text, town in app.POLICE_NOTES)
                self.assertEqual("民靖" in text, town == "竹塘鄉")

    def test_population_growth_and_compare(self):
        box, text = self.show(town="大村鄉")
        self.assertIn("5 年胖了 1.2%", text)
        self.assertIn("「胖了」指人口增加", text)
        label = "和其他鄉鎮市對照（可不選）"
        self.assertIn("對照：員林市 44.0 歲", self.choose(box, label, "員林市"))
        self.assertNotIn("對照：", self.choose(box, label, app.NO_COMPARE))
        # 和自己對照時，只顯示一欄
        self.assertNotIn("對照：", self.choose(box, label, "大村鄉"))

    def test_fire_and_police_stations_are_not_ranked(self):
        rows = {row[0]: row for row in app.BASIC_ROWS}
        self.assertIsNone(rows["消防分隊"][2])
        self.assertIsNone(rows["派出所（含分駐所）"][2])

    def test_rank_with_ties(self):
        values = {"甲": {"n": 3}, "乙": {"n": 3}, "丙": {"n": 1}}
        self.assertEqual(app.describe_rank(values, "甲", "n", "多少"), "全縣並列最多")
        self.assertEqual(app.describe_rank(values, "丙", "n", "多少"), "全縣最少")

    def test_rank_badges(self):
        """名次放在小框裡，全縣最高或最低的才用醒目的顏色。"""
        box, _ = self.show()
        badges = {}
        for item in list_widgets(box):
            if "rank-badge" in str(getattr(item, "class_", "")):
                badges[item.children[0]] = item.class_
        self.assertIn("rank-extreme", badges["全縣最低"])
        self.assertIn("rank-extreme", badges["全縣並列最少"])
        self.assertNotIn("rank-extreme", badges["全縣第 3 少"])

    def test_rank_counts_from_the_nearer_end(self):
        values = {str(number): {"n": number} for number in range(1, 27)}
        for town, expected in (("26", "全縣最高"), ("23", "全縣第 4 高"), ("4", "全縣第 4 低"), ("13", "全縣居中，第 13 低")):
            self.assertEqual(app.describe_rank(values, town, "n", "高低"), expected)

    def test_rank_of_changes(self):
        """增加的不能寫成減幅，只和同方向的比較。"""
        values = {"甲": {"n": -0.2}, "乙": {"n": -0.1}, "丙": {"n": 0.1}, "丁": {"n": 0.3}}
        for town, expected in (("甲", "減幅全縣最大"), ("乙", "減幅全縣最小"), ("丙", "增幅全縣第 2 大")):
            self.assertEqual(app.describe_rank(values, town, "n", "增減"), expected)

    def test_summary(self):
        values = app.get_town_values(MONDAY)
        self.assertEqual(
            [sentence for _, sentence in app.make_summary(values, "大城鄉")],
            [
                "5 年少了 12.2%，減幅全縣最大。",
                "每出生 1 人，有 4.2 人過世，比例全縣最高。",
                "平日晚上 7 點後，有 4.9% 的土地在有車的站牌 500 公尺內，全縣最低。",
            ],
        )
        self.assertEqual(app.make_summary(values, "大村鄉")[0][1], "5 年多了 1.2%，增幅全縣最大。")
        for town in app.TOWNS:
            self.assertEqual(len(app.make_summary(values, town)), 3)

    def test_heart_stops_when_expired(self):
        def is_beating(box):
            return any("animation" in str(getattr(item, "style_", "")) for item in list_widgets(box))

        self.assertTrue(is_beating(self.show()[0]))
        self.assertFalse(is_beating(self.show(taiwan_time(MONDAY, 3, 0))[0]))
        self.assertFalse(is_beating(self.show(expired=True)[0]))

    def test_population_is_the_same_in_both_pages(self):
        """心跳頁用主計處人口，病歷用戶政司人口，兩者要相同。"""
        self.assertEqual({town: row["population"] for town, row in app.PROFILES.items()}, app.POPULATIONS)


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

    def test_night_map_before_choosing(self):
        """選好出發站以前顯示夜間地圖，選好後換成查詢結果；班表過期時不顯示。"""
        box = self.show_page(taiwan_time(date(2026, 12, 30), 12, 0))
        self.assertIn("現在 12:00，26 個鄉鎮市還亮著", get_text(box))
        self.assertIn("下一個熄燈：二水鄉", get_text(box))
        self.choose(box, "1. 家鄉在哪個鄉鎮市？", "大城鄉")
        self.assertIn("還亮著", get_text(box))
        self.choose(box, "2. 在哪一站下車？", "西港")
        self.choose(box, "3. 從哪一站出發？", "二林轉運站")
        self.assertNotIn("還亮著", get_text(box))
        expired = self.show_page(taiwan_time(date(2027, 1, 25), 12, 0))
        self.assertNotIn("還亮著", get_text(expired))

    def test_night_map_slider(self):
        """拖動滑桿會改看那個時刻，標題不能寫成現在；按「回到現在」會恢復。"""
        def find_slider():
            return next(item for item in list_widgets(box) if type(item).__name__ == "Slider")

        box = self.show_page(taiwan_time(date(2026, 12, 30), 12, 7))
        # 12:07 在 12:00 那一格：從凌晨 3 點起第 36 格
        self.assertEqual(find_slider().v_model, 36)
        self.assertNotIn("回到現在", get_text(box))
        find_slider().v_model = 78
        self.assertIn("假設是 22:30，9 個鄉鎮市還亮著", get_text(box))
        self.assertNotIn("現在 12:07", get_text(box))
        find_slider().v_model = 84
        self.assertIn("隔天 00:00，4 個鄉鎮市還亮著", get_text(box))
        click_button(box, "回到現在")
        self.assertIn("現在 12:07，26 個鄉鎮市還亮著", get_text(box))
        self.assertEqual(find_slider().v_model, 36)

    def test_night_map_follows_the_clock(self):
        """沒有拖動滑桿時，時間往前走不會被當成使用者選的時間。"""
        box = self.show_page(taiwan_time(date(2026, 12, 30), 12, 7))
        with patch.object(timetable, "get_taiwan_now", return_value=taiwan_time(date(2026, 12, 30), 19, 30)):
            get_countdown(box)._handle_custom_msg({"event": "refresh", "data": None}, [])
            text = get_text(box)
        self.assertIn("現在 19:30，24 個鄉鎮市還亮著", text)
        self.assertNotIn("假設是", text)

    def show_with_live(self, now, answer):
        """允許即時資料，但用 answer 代替 TDX 的回應，不會連網。選好二林轉運站到西港。"""
        real_get = live.get_live_data

        def fake_get(use_snapshot=False, systems=()):
            return real_get(use_snapshot, systems) if use_snapshot else answer

        for patcher in (
            patch.object(live, "is_live_enabled", return_value=True),
            patch.object(live, "get_live_data", side_effect=fake_get),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        box = self.show_page(now)
        self.choose(box, "1. 家鄉在哪個鄉鎮市？", "大城鄉")
        self.choose(box, "2. 在哪一站下車？", "西港")
        self.choose(box, "3. 從哪一站出發？", "二林轉運站")
        return box

    def test_snapshot_switch_moves_timetable_to_recorded_time(self):
        """凌晨改看快照，班表也回到錄製的傍晚；關掉後回到現在。"""
        now = taiwan_time(date(2026, 12, 31), 1, 0)
        box = self.show_with_live(now, live.make_result(live.KIND_LIVE, [], now))
        self.assertIn("距離首班車還有", get_text(box))
        self.assertIn("傳 LINE 給家人", get_text(box).splitlines())

        self.choose(box, "改看快照（展示用）", True)
        text = get_text(box)
        recorded = live.get_snapshot_time(live.SNAPSHOT_RUNNING)
        self.assertIn(f"假設現在是快照的錄製時間 {recorded:%Y-%m-%d %H:%M}", text)
        self.assertIn("錄製當時，距離斷線還有\n約 ", text)
        self.assertIn("18:26（推估）", text)
        self.assertNotIn("距離首班車還有", text)
        # 不逐秒倒數，也不能傳出過去的時刻
        self.assertIsNone(get_countdown(box).last_ms)
        self.assertNotIn("傳 LINE 給家人", text.splitlines())

        self.choose(box, "改看快照（展示用）", False)
        self.assertIn("距離首班車還有", get_text(box))
        self.assertNotIn("錄製當時", get_text(box))

    def test_snapshot_without_buses(self):
        """選「沒有班次」時，即時到站與班表都回到晚上收班後。"""
        now = taiwan_time(date(2026, 12, 31), 12, 0)
        box = self.show_with_live(now, live.make_result(live.KIND_LIVE, [], now))
        self.choose(box, "改看快照（展示用）", True)
        toggle = next(
            item for item in list_widgets(box)
            if type(item).__name__ == "BtnToggle" and live.SNAPSHOT_ENDED in get_text(item)
        )
        toggle.v_model = live.SNAPSHOT_ENDED
        end = time.monotonic() + 5
        while "末班車已過：" not in get_text(box) and time.monotonic() < end:
            time.sleep(0.02)
        text = get_text(box)
        self.assertIn("末班車已過：", text)
        self.assertIn("假設現在是快照的錄製時間 2026-12-28 21:01", text)
        self.assertIn("斷線中，今晚已無車", text)
        self.assertNotIn("錄製當時，距離斷線還有", text)

    def test_automatic_snapshot_keeps_current_time(self):
        """連線失敗而自動改用快照時，班表仍用現在的時間。"""
        now = taiwan_time(date(2026, 12, 31), 1, 0)
        answer = live.make_result(live.KIND_SNAPSHOT, [], taiwan_time(date(2026, 12, 29), 17, 27), "連線失敗")
        text = get_text(self.show_with_live(now, answer))
        self.assertIn("距離首班車還有", text)
        self.assertNotIn("假設現在是快照的錄製時間", text)

    def test_stop_menus_show_routes(self):
        """站牌選單列出路線，但選到的值仍是站名。"""
        box = self.show_page(taiwan_time(MONDAY, 12, 0))
        self.choose(box, "1. 家鄉在哪個鄉鎮市？", "芳苑鄉")
        self.choose(box, "2. 在哪一站下車？", "芳苑")
        for label, stop in [("2. 在哪一站下車？", "芳苑"), ("3. 從哪一站出發？", "二林轉運站")]:
            with self.subTest(label=label):
                menu = next(item for item in list_widgets(box) if getattr(item, "label", None) == label)
                titles = {item["value"]: item["title"] for item in menu.items}
                self.assertRegex(titles[stop], f"^{stop}｜\\d")

    def test_format_stop(self):
        self.assertEqual(app.format_stop("甲", []), "甲")
        self.assertEqual(app.format_stop("甲", ["6710"]), "甲｜6710")
        self.assertEqual(app.format_stop("甲", ["6710", "6738"]), "甲｜6710、6738")
        self.assertEqual(app.format_stop("甲", ["6710", "6713", "6738"]), "甲｜6710、6713…")

    def test_profile_leads_to_last_bus(self):
        """從鄉鎮病歷按下按鈕，會切到今晚回家並選好鄉鎮市。"""
        box = self.show_page(taiwan_time(MONDAY, 12, 0))
        toggle = next(item for item in list_widgets(box) if type(item).__name__ == "BtnToggle")
        toggle.v_model = app.VIEW_PROFILE
        self.assertIn("大城鄉　52.0 歲", get_text(box))
        click_button(box, "查大城鄉的今晚末班車")
        labels = [getattr(item, "label", None) for item in list_widgets(box)]
        self.assertIn("2. 在哪一站下車？", labels)

    def test_source_page_opens_from_every_view(self):
        """每一頁都能進入資料來源，按「回到」會回到原本的頁面。"""
        for view in (app.VIEW_HOME, app.VIEW_HEART, app.VIEW_PROFILE, app.VIEW_MAP):
            with self.subTest(view=view):
                box = self.show_page(taiwan_time(MONDAY, 12, 0))
                toggle = next(item for item in list_widgets(box) if type(item).__name__ == "BtnToggle")
                toggle.v_model = view
                click_button(box, "資料來源與授權")
                for title in app.SOURCES:
                    self.assertIn(title, get_text(box).splitlines())
                # 已經在資料來源頁，下方不再顯示進入的按鈕
                self.assertNotIn("資料來源與授權", get_text(box))
                click_button(box, f"回到「{view}」")
                self.assertEqual(toggle.v_model, view)
                self.assertIn("資料來源與授權", get_text(box))

    def test_limits_page_opens_from_every_view(self):
        """每一頁都能進入使用限制，剛才的頁面排最前面，按「回到」會回到原本的頁面。"""
        for view in app.PAGE_LIMITS:
            with self.subTest(view=view):
                box = self.show_page(taiwan_time(MONDAY, 12, 0))
                toggle = next(item for item in list_widgets(box) if type(item).__name__ == "BtnToggle")
                toggle.v_model = view
                with patch.object(solara, "Markdown", wraps=solara.Markdown) as markdown:
                    click_button(box, "使用限制")
                texts = [call.args[0] for call in markdown.call_args_list]
                self.assertEqual(texts[0], app.PAGE_LIMITS[view])
                self.assertCountEqual(texts, app.PAGE_LIMITS.values())
                # 已經在使用限制頁，下方不再顯示進入的按鈕
                self.assertNotIn("資料來源與授權", get_text(box))
                click_button(box, f"回到「{view}」")
                self.assertEqual(toggle.v_model, view)
                self.assertIn("使用限制", get_text(box))

    def test_source_page_keeps_chosen_stops(self):
        """看完資料來源再回到今晚回家，選好的站牌還在。"""
        box = self.show_page(taiwan_time(MONDAY, 12, 0))
        self.choose(box, "1. 家鄉在哪個鄉鎮市？", "大城鄉")
        self.choose(box, "2. 在哪一站下車？", "西港")
        self.choose(box, "3. 從哪一站出發？", "二林轉運站")
        click_button(box, "資料來源與授權")
        self.assertNotIn("18:26（推估）", get_text(box))
        click_button(box, f"回到「{app.VIEW_HOME}」")
        self.assertIn("18:26（推估）", get_text(box))

    def test_source_page_content(self):
        """資料來源頁要有平臺全名、授權連結，日期要和資料檔相同。"""
        # Markdown 會轉成 HTML 放進元件，所以檢查傳給 Markdown 的文字
        with patch.object(solara, "Markdown", wraps=solara.Markdown) as markdown:
            element = app.SourcePage(timetable.get_data_date(), app.VIEW_HOME, on_back=lambda: None)
            _, rc = solara.render(element, handle_error=False)
            self.addCleanup(rc.close)
        text = "\n".join(call.args[0] for call in markdown.call_args_list)
        clinic_date = app.PROFILES["大城鄉"]["clinic_date"]
        for expected in (
            "交通部運輸資料流通服務平臺（TDX）", f"資料日期 {timetable.get_data_date()}", f"{clinic_date} 下載",
            "不是即時資料", "內政部國土測繪中心", "https://tdx.transportdata.tw/term", "https://data.gov.tw/license",
        ):
            self.assertIn(expected, text)
        # 日期都有填入，沒有留下大括號
        self.assertNotIn("{", text)

    def test_clinic_date_is_the_same_for_all_towns(self):
        """資料來源頁只寫一個診所下載日期，所以各鄉鎮市必須相同。"""
        self.assertEqual(len({row["clinic_date"] for row in app.PROFILES.values()}), 1)

    def test_expired_notice(self):
        """標題區不寫資料日期，只在班表過期時顯示警告。"""
        fresh = get_text(self.show_page(taiwan_time(date(2027, 1, 24), 12, 0)))
        self.assertNotIn("資料日期：", fresh)
        self.assertNotIn("班表已過期", fresh)
        expired = get_text(self.show_page(taiwan_time(date(2027, 1, 25), 12, 0)))
        self.assertIn("班表已過期", expired)


if __name__ == "__main__":
    unittest.main()
