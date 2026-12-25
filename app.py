"""
你的家鄉，今晚幾點斷線？：彰化縣大城、芳苑、竹塘三鄉的末班車 App。

「今晚回家」頁面（F-04）：選擇家鄉站與出發站，顯示下一班車、末班車與倒數。
結果都依班表計算，不是即時動態，也不會呼叫 TDX。

執行方式（Windows）：py -3.13 -m solara run app.py --no-open
"""

from pathlib import Path

import solara
from solara.server import settings

import timetable

# LINE MINI App 開發版（Developing）的 LIFF ID。它會出現在網址裡，不是金鑰。
LIFF_ID = "2013395650-dV7cghZf"

# 讓 Solara 載入 assets/custom.js，避免在 LINE 裡斷線（B-02）。
# 預設會去專案的上一層找 assets，所以要自己指定。
settings.assets.extra_locations = [str(Path(__file__).resolve().parent / "assets")]

TOWNS = ["大城鄉", "芳苑鄉", "竹塘鄉"]
WEEKDAYS = "一二三四五六日"

# 業者電話，來源是各業者官網（2026-12-25 查詢）。1630、1652 是國道客運
PHONES = {
    "員林客運": "04-832-1141",
    "統聯客運": "0800-241-560",
}

LIVE_URL = "https://www.taiwanbus.tw/eBUSPage/Query/QueryResult.aspx?rno={code}&lan=C"

LIMITS = """
- **依班表計算，不是即時動態。** 塞車、改道或臨時停駛都不會反映在這裡。
- **推估時刻可能不準。** 業者通常只公告起站的發車時刻，中途各站是推估值，請提早到站等車。
- **國定假日班次可能不同。** 停駛資料只到 2027 年 1 月 3 日，之後的假日不會出現提醒。
- **尚未納入幸福巴士。** 查不到車，不代表當地沒有其他交通服務。
- **只列出直達車，** 不包含轉乘。
- **搭車前請向客運業者確認，** 尤其是末班車。
"""


@solara.component_vue("liff_status.vue")
def LiffStatus(liff_id):
    """載入 LIFF SDK 並顯示初始化結果，畫面寫在 liff_status.vue。"""


@solara.component_vue("countdown.vue")
def Countdown(next_ms, next_estimated, last_ms, last_estimated, event_refresh):
    """在瀏覽器倒數，並定時呼叫 event_refresh，畫面寫在 countdown.vue。"""


def format_time(moment, today):
    """今天只寫時刻，其他日子加上日期與星期。"""
    clock = moment.strftime("%H:%M")
    if moment.date() == today:
        return clock
    return f"{moment.month}/{moment.day}（{WEEKDAYS[moment.weekday()]}）{clock}"


def to_milliseconds(moment):
    """換成瀏覽器使用的時間格式：1970 年起的毫秒數。"""
    return int(moment.timestamp() * 1000)


def get_live_url(bus):
    """公路局即時動態頁的網址。主路線的代碼要在編號後加 0，附屬路線直接用編號。"""
    code = bus["sub_route_name"]
    if code == bus["route_name"]:
        code += "0"
    return LIVE_URL.format(code=code)


def get_shown_buses(result):
    """列出畫面上會出現的班次，略過空的，同一班只留一次。"""
    buses = {}
    for key in ("next_bus", "last_bus", "last_scheduled_bus", "next_first_bus"):
        bus = result[key]
        if bus:
            buses[bus["trip_id"]] = bus
    return list(buses.values())


def needs_holiday_warning(result):
    """今天或下一個營運日有班次停駛時，要提醒使用者。"""
    if result["has_suspension"]:
        return True
    first_bus = result["next_first_bus"]
    return first_bus is not None and timetable.has_suspension(first_bus["departure"].date())


@solara.component
def StopSelect(label, stops, value, on_value):
    """可以打字搜尋的站牌選單。最多有一百多站，只用捲的不好找。"""
    solara.v.Autocomplete(
        label=label,
        items=stops,
        v_model=value,
        on_v_model=on_value,
        variant="outlined",
        hide_details=True,
        no_data_text="找不到符合的站牌",
    )


@solara.component
def BusCard(title, bus, today):
    """一班車的時刻、時刻類型與路線。"""
    with solara.Column(gap="0px", style={"padding": "12px 16px", "border": "1px solid #ccc", "border-radius": "8px"}):
        solara.Text(title)
        solara.Text(
            f"{format_time(bus['departure'], today)}（{bus['departure_type']}）",
            style={"font-size": "24px", "font-weight": "bold"},
        )
        solara.Text(f"{bus['operator']} {bus['sub_route_name']}，往{bus['destination']}")
        solara.Text(f"{format_time(bus['arrival'], today)}（{bus['arrival_type']}）到家鄉站")


@solara.component
def ContactLinks(buses):
    """業者電話與公路局即時動態連結，相同的只列一次。"""
    operators = sorted({bus["operator"] for bus in buses})
    routes = {bus["sub_route_name"]: get_live_url(bus) for bus in buses}

    solara.Text("搭車前先確認", style={"font-weight": "bold"})
    for operator in operators:
        phone = PHONES.get(operator)
        if phone:
            solara.v.Btn(children=[f"撥打{operator} {phone}"], href=f"tel:{phone}", variant="outlined")
    for route, url in sorted(routes.items()):
        solara.v.Btn(
            children=[f"{route} 官方即時動態"],
            href=url,
            variant="outlined",
            attributes={"target": "_blank", "rel": "noopener"},  # 開新分頁
        )


@solara.component
def BusResult(result, now, expired, on_refresh):
    """依四種狀態顯示結果。expired 為真時不倒數。"""
    today = now.date()
    status = result["status"]
    next_bus, last_bus = result["next_bus"], result["last_bus"]
    scheduled_bus, first_bus = result["last_scheduled_bus"], result["next_first_bus"]

    # 沒有車可倒數時也要放這個元件，跨到隔天才會自動更新
    counting = status == timetable.STATUS_RUNNING and not expired
    Countdown(
        next_ms=to_milliseconds(next_bus["departure"]) if counting else None,
        next_estimated=counting and next_bus["departure_type"] != "表訂",
        last_ms=to_milliseconds(last_bus["departure"]) if counting else None,
        last_estimated=counting and last_bus["departure_type"] != "表訂",
        event_refresh=lambda *_: on_refresh(),
    )

    if status == timetable.STATUS_ENDED:
        solara.Info("今晚已無車。末班車依班表已經開走。")
    elif status == timetable.STATUS_NO_SERVICE:
        solara.Info("當日無班次。這兩站之間今天沒有直達車。")
    elif status == timetable.STATUS_NO_DATA:
        solara.Warning("查無資料。班表中找不到這兩站之間的直達車，不代表當地沒有其他交通服務。")

    if needs_holiday_warning(result):
        solara.Warning("適逢國定假日或停駛日，班次可能與平常不同，請先向業者確認。")

    if next_bus and next_bus["trip_id"] != last_bus["trip_id"]:
        BusCard("下一班車", next_bus, today)
    if last_bus:
        BusCard("末班車", last_bus, today)
    if scheduled_bus and last_bus["departure_type"] != "表訂":
        BusCard("最後一班表訂車（時刻較可靠）", scheduled_bus, today)
    if first_bus:
        BusCard("下一個營運日的首班車", first_bus, today)

    buses = get_shown_buses(result)
    if buses:
        ContactLinks(buses)


@solara.component
def DataSource(data_date, expired):
    """班表的種類、來源與資料日期。"""
    if expired:
        solara.Error(
            f"班表已過期（資料超過 {timetable.MAX_DATA_AGE_DAYS} 天），已停止倒數。"
            "以下時刻僅供參考，請向業者確認。"
        )
    solara.Text(f"依班表計算｜來源：交通部 TDX 公路客運班表｜資料日期：{data_date}")


@solara.component
def Page():
    town, set_town = solara.use_state(None)
    home, set_home = solara.use_state(None)
    origin, set_origin = solara.use_state(None)
    # 數字加 1 就會重新執行 Page，用新的時間再算一次
    _, set_refresh_count = solara.use_state(0)

    def choose_town(value):
        set_town(value)
        set_home(None)
        set_origin(None)

    def choose_home(value):
        set_home(value)
        set_origin(None)

    now = timetable.get_taiwan_now()
    data_date = timetable.get_data_date()
    expired = timetable.is_expired(data_date, now.date())

    solara.Title("你的家鄉，今晚幾點斷線？")
    with solara.Column(gap="12px", style={"padding": "16px", "max-width": "560px", "margin": "0 auto"}):
        solara.Text(
            "你的家鄉，今晚幾點斷線？",
            style={"font-size": "26px", "font-weight": "bold", "line-height": "1.4"},
        )
        solara.Text("查詢大城、芳苑、竹塘的回家末班車。")
        DataSource(data_date, expired)

        solara.Select("1. 家鄉在哪一鄉？", values=TOWNS, value=town, on_value=choose_town)
        if town:
            StopSelect("2. 在哪一站下車？", timetable.list_home_stops(town), home, choose_home)
        if home:
            StopSelect("3. 從哪一站出發？", timetable.list_origin_stops(home), origin, set_origin)
        if origin:
            BusResult(
                timetable.find_buses(origin, home, now),
                now,
                expired,
                on_refresh=lambda: set_refresh_count(lambda count: count + 1),
            )

        solara.Markdown("### 使用限制\n" + LIMITS)
        LiffStatus(liff_id=LIFF_ID)
