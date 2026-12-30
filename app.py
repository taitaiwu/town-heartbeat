"""
你的家鄉，今晚幾點斷線？：彰化縣 26 個鄉鎮市的末班車 App。

「今晚回家」（F-04、F-09）：選擇家鄉站與出發站，顯示即時到站、下一班車、末班車與倒數。
「傳 LINE 給家人」（F-06）：在「今晚回家」產生訊息，由使用者自己選聊天室送出。
「快到站時提醒我」（F-17）：依即時到站資料，在前幾站或剩幾分鐘時震動並顯示大字，不發出聲音，並備好給家人的卡片。
「鄉鎮心跳」（F-05、F-11）：比較各鄉鎮市今天的班次，每一班車畫成一次心跳。
「鄉鎮病歷」（F-07）：把一個鄉鎮市的人口、學校、班次與夜間服務放在同一頁，可和另一個鄉鎮市對照。
「服務範圍地圖」（F-10、F-12）：比較全天與入夜後，有多少土地在公車站牌附近，也可以顯示行駛中的公車。
「資料來源」（F-20）：集中列出各項資料的來源、時間與授權，從每頁最下方的按鈕進入。
末班車與倒數都依班表計算。即時資料只透過 live.py 取得，這裡不直接呼叫 TDX。

執行方式（Windows）：py -3.13 -m solara run app.py --no-open
"""

import json
import math
from datetime import timedelta
from pathlib import Path

import plotly.graph_objects as go
import solara
import solara.lab
from solara.server import settings

import live
import timetable

# LINE MINI App 的 LIFF ID，開發版與正式版不同。它會出現在網址裡，不是金鑰。
# 正式版的 Endpoint URL 要設成 https://town-heartbeat.onrender.com/?channel=published，
# 網頁才知道要用 published；沒有這個參數時用 developing。
LIFF_IDS = {
    "developing": "2013395650-dV7cghZf",
    "published": "2013395653-M3kYE5ys",
}

# 讓 Solara 載入 assets/custom.js，避免在 LINE 裡斷線（B-02）。
# 預設會去專案的上一層找 assets，所以要自己指定。
settings.assets.extra_locations = [str(Path(__file__).resolve().parent / "assets")]

VIEW_HOME = "今晚回家"
VIEW_HEART = "鄉鎮心跳"
VIEW_PROFILE = "鄉鎮病歷"
VIEW_MAP = "服務範圍地圖"
# 不放在上方選單，從每頁最下方的按鈕進入
VIEW_SOURCES = "資料來源"
VIEW_LIMITS = "使用限制"

# 頁面的外觀：灰底、白色卡片，標題列用深藍色配琥珀色。
# 選擇器前面加上 .page，才能蓋過 Vuetify 的預設樣式
THEME_CSS = """
.page.v-sheet { background: #f3f4f6; min-height: 100vh; }
/* Solara 會在元件外面自動加一層白底，也要改成透明 */
.page .v-sheet.clear, .page .page-body > .v-sheet:not(.card) { background: transparent; }
.page .main-button { background: #10151c !important; color: #f5f0e6 !important; }
.page .hero { background: #10151c; color: #f5f0e6; padding: 24px 32px 16px; border-radius: 0; }
.page .hero-title { font-size: 32px; font-weight: 700; line-height: 1.4; }
.page .card { background: white; border: 1px solid #e5e7eb; border-radius: 12px; padding: 20px 24px; }
.page .card-title { font-size: 20px; font-weight: 700; color: #111827; }
.page .note { color: #5b6472; font-size: 14px; line-height: 1.6; }
.page .bus-card { border: 1px solid #e5e7eb; border-left: 5px solid #f2b544; border-radius: 8px; padding: 12px 16px; }
.page .profile-summary {
    display: flex; flex-direction: column; gap: 8px; line-height: 1.6;
    background: #fdf6e7; border-left: 5px solid #f2b544; border-radius: 8px; padding: 12px 16px;
}
.page .rank-badge {
    display: inline-block; margin-top: 2px; padding: 0 8px; border-radius: 6px;
    font-size: 13px; line-height: 1.6; background: #f3f4f6; color: #4b5563; border: 1px solid #e5e7eb;
}
/* 全縣最高或最低的項目，用琥珀色標出來 */
.page .rank-badge.rank-extreme { background: #fdf6e7; color: #7a4a00; border-color: #f2b544; font-weight: 700; }
.page .live-card { border-left: 5px solid #1976d2; }
/* 即時到站的一條路線：左邊路線、右邊時間，放不下時換行 */
.page .live-row {
    display: flex; flex-wrap: wrap; justify-content: space-between; gap: 0 12px;
    padding: 6px 0; border-bottom: 1px solid #e5e7eb;
}
/* 開關下方預留給錯誤訊息的空白用不到，拿掉才會靠近下面的選項或開關 */
.page .snapshot-choice .v-input__details, .page .map-switches .v-input__details { display: none; }
/* 地圖頁的三個開關排緊一點，40 px 高仍方便用手指按 */
.page .map-switches .v-input { --v-input-control-height: 40px; }

/* 四個頁面按鈕：要放進手機寬度，所以縮小左右留白 */
.page .view-buttons { max-width: 100%; background: transparent; }
.page .view-buttons .v-btn {
    flex: 1 1 auto; min-width: 0 !important; padding: 0 6px !important; letter-spacing: 0;
    background: transparent; color: #d5d9e0; border-radius: 8px !important;
}
.page .view-buttons .v-btn--active { background: #f2b544; color: #10151c; font-weight: 700; }
@media (max-width: 599px) {
    .page .hero { padding: 16px 16px 12px; }
    .page .hero-title { font-size: 26px; }
    .page .card { padding: 16px; }
}
"""

# 依螢幕寬度調整版面：頁面與螢幕等寬，手機和平板是單欄，電腦是雙欄。
# minmax(0, …) 讓欄位可以縮小，圖表才不會把頁面撐寬
LAYOUT_CSS = """
.page { width: 100%; }
.page-body { padding: 16px 32px 32px; }
.two-columns { display: flex; flex-direction: column; gap: 16px; }
.sections { display: grid; gap: 16px; grid-template-columns: minmax(0, 1fr); }
@media (max-width: 599px) {
    .page-body { padding: 12px 8px 24px; }
}
@media (min-width: 960px) {
    /* 左右兩欄的卡片拉到一樣高 */
    .two-columns { display: grid; align-items: stretch; }
    /* 卡片拉高時，裡面的選單維持原本的高度 */
    .two-columns .card .v-input { flex-grow: 0; }
    .heart-layout { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
    .profile-layout { grid-template-columns: minmax(0, 2fr) minmax(0, 3fr); }
    .home-layout, .map-layout, .profile-layout { grid-template-rows: auto 1fr; }
    .profile-layout { grid-template-areas: "summary sections" "heart sections"; }
    .home-layout {
        grid-template-columns: minmax(0, 2fr) minmax(0, 3fr);
        grid-template-areas: "controls results" "details results";
    }
    .map-layout {
        grid-template-columns: minmax(0, 3fr) minmax(0, 2fr);
        grid-template-areas: "figure controls" "figure details";
    }
    .area-controls { grid-area: controls; }
    .area-results { grid-area: results; }
    .area-figure { grid-area: figure; }
    .area-details { grid-area: details; }
    .area-summary { grid-area: summary; }
    .area-heart { grid-area: heart; }
    .area-sections { grid-area: sections; }
    /* 比例表分成左右兩半 */
    .area-tables { display: grid; gap: 32px; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
}
/* 「鄉鎮病歷」的表格要夠寬才排兩欄，否則文字會擠在一起 */
@media (min-width: 1200px) {
    /* 表格排成兩欄後變矮，「心跳」移到下方橫跨整排，左右才會差不多高 */
    .profile-layout { grid-template-areas: "summary sections" "heart heart"; grid-template-rows: auto auto; }
    .sections { grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); }
}
"""

TOWNS = [
    "彰化市", "員林市", "和美鎮", "鹿港鎮", "溪湖鎮", "二林鎮", "田中鎮", "北斗鎮",
    "花壇鄉", "芬園鄉", "大村鄉", "永靖鄉", "伸港鄉", "線西鄉", "福興鄉", "秀水鄉",
    "埔心鄉", "埔鹽鄉", "大城鄉", "芳苑鄉", "竹塘鄉", "社頭鄉", "二水鄉", "田尾鄉",
    "埤頭鄉", "溪州鄉",
]
WEEKDAYS = "一二三四五六日"

# 業者電話，2026-12-25 與 12-26 查詢。
# 員林、統聯、彰化客運與和美鎮公所來自各自官網；
# 中鹿、國光、南投客運來自彰化縣公車動態資訊網（chbus.chcg.gov.tw）
PHONES = {
    "員林客運": "04-832-1141",
    "統聯客運": "0800-241-560",
    "彰化客運": "04-722-5111",
    "中鹿客運": "04-2383-1067",
    "國光客運": "02-2381-0731",
    "南投客運": "049-298-4031",
    "和美鎮公所": "04-756-0620",
}

# 傳給家人的三種訊息
MESSAGE_PICKUP = "請家人來接"
MESSAGE_BOARDED = "我上車了"
MESSAGE_ARRIVING = "快到站了"

# 卡片上方的底色，文字都是白色
CARD_COLORS = {MESSAGE_PICKUP: "#b5480b", MESSAGE_BOARDED: "#0b57d0", MESSAGE_ARRIVING: "#10151c"}

# 卡片按鈕連到一般網址，家人不需要 MINI App 的測試者權限也打得開
APP_URL = "https://town-heartbeat.onrender.com/"

# 選單的最後一項：清單裡沒有搭乘的班次時使用，訊息不寫路線與時刻
OTHER_RIDE = "其他班次（不寫時刻）"

# 選單列出可能正在搭的車：最多提早 15 分鐘發車，到站時間最多過了 60 分鐘（公車可能誤點）
RIDE_EARLY = timedelta(minutes=15)
RIDE_LATE = timedelta(minutes=60)

# 過了午夜，仍可以為昨晚的末班車傳「請家人來接」，到中午 12 點為止
PICKUP_END_HOUR = 12

# 依班表再幾分鐘到站時，提醒使用者傳「快到站了」
ARRIVING_SOON = timedelta(minutes=10)

# 市區公車不在公路局的網站上，要到縣府網站自己選路線
CITY_SOURCE = "TDX 市區公車每週班表"
# 站牌選單的站名後面最多列幾條路線，超過就用刪節號
MAX_STOP_ROUTES = 2

CITY_LIVE_URL = "https://chbus.chcg.gov.tw/driving-map"
LIVE_URL = "https://www.taiwanbus.tw/eBUSPage/Query/QueryResult.aspx?rno={code}&lan=C"

# 最重要的一條限制，直接顯示在「今晚回家」；其他的放在「使用限制」頁
HOME_NOTICE = "**末班車與倒數依班表計算，不是即時動態。**\n\n塞車、臨時停駛與大部分的改道都不會反映在這裡。"

# 夜間地圖：凌晨 3 點以前的車算前一晚的，否則 00:10 的班次會讓鄉鎮市從半夜亮到早上
NIGHT_END_HOUR = 3
# 夜間地圖的滑桿每格幾分鐘，以及一天共有幾格
SLIDER_MINUTES = 15
SLIDER_STEPS = 24 * 60 // SLIDER_MINUTES
# 缺少時刻的班次，從起站發車多久後當作已經開完。班表中全程最長約 4 小時 52 分
LONGEST_TRIP = timedelta(hours=5)
LIGHT_ON = "亮著"
LIGHT_OFF = "已熄燈"
LIGHT_UNSURE = "可能還有車"
LIGHT_FILLS = {LIGHT_ON: "#f2b544", LIGHT_OFF: "#232b36", LIGHT_UNSURE: "#232b36"}
LIGHT_TEXTS = {LIGHT_ON: "#10151c", LIGHT_OFF: "#aab2bf", LIGHT_UNSURE: "#f2b544"}
NIGHT_COLOR = "#10151c"

LIMITS = """
- **即時到站涵蓋班表中的 54 條公路客運與 16 條市區公車。** 沒有資料不代表沒有車。
- **推估時刻可能不準。** 業者通常只公告起站的發車時刻，中途各站是推估值，請提早到站等車。
- **部分班次缺少時刻。** TDX 有些班次只給前幾站的時刻，查到相關路線時會顯示提醒。
- **改道只收錄兩則公告。** 6290 的元旦管制（12/31 至 1/3）與彰化客運的民生國小施工（12/25 至 12/31），依公路局網站 2026 年 12 月 30 日的內容人工輸入；其他改道不會顯示。
- **國定假日班次可能不同。** 停駛資料只到 2027 年 1 月 3 日，之後的假日不會出現提醒。
- **尚未納入幸福巴士。** 查不到車，不代表當地沒有其他交通服務。
- **同名站可能在不同地方。** 站名後面有括號時，請確認括號裡的地名。
- **只列出直達車，** 不包含轉乘。
- **地圖亮著不代表有車載您回家。** 只表示還有班次會停靠該鄉鎮市，不分方向與路線。
- **地圖的虛線框表示可能還有車。** 缺少時刻的班次，從起站發車 5 小時後當作已經開完；嚴重誤點時可能不準。晚上會再查公路客運的即時到站，查到有車才點亮，查不到不代表沒有車。
- **搭車前請向客運業者確認，** 尤其是末班車。
"""

# 日型與時段的名稱要和 src/build_spatial.py 相同
DAY_TYPES = ["平日", "假日"]
PERIODS = ["全天", "入夜後"]

# 地圖選單的第一個選項：顯示全部 26 個鄉鎮市
WHOLE_COUNTY = "全縣"

MAP_LIMITS = """
- **500 公尺是直線距離，** 不是實際步行路線。
- **比例是土地面積，不是人口。** 有些沒被涵蓋的土地可能沒有人住。
- **部分站牌缺少時刻，** 全天算有車；入夜後只計入確定 19:00 以後才發車的班次，可能低估。
- **「有車」只表示有班次停靠，** 其中少數班次只能上車或只能下車。
- **中途各站的時刻是推估值，** 接近 19:00 的班次可能前後有出入。
- **沒有扣除國定假日停駛，** 也尚未納入幸福巴士。
- **比例以官方面積計算。** 圖上沿海鄉鎮的範圍比官方面積大，推測包含潮間帶或海域。
- **公車位置涵蓋班表中的 54 條公路客運與 16 條市區公車。** 沒有光標不代表沒有車。
- **公車的移動路徑是推估的。** GPS 位置約每分鐘更新一次，兩次之間以直線連接，轉彎時會偏離道路。
- **公車畫面比實際慢約 1.5 分鐘，** 請勿用來判斷車子是否已經到站；超過 5 分鐘沒有回報的車不會顯示。
"""

# 各鄉鎮市人口，來源：彰化縣政府主計處人口速報（2025 年 12 月底）
POPULATIONS = {
    "彰化市": 220487, "員林市": 122148, "鹿港鎮": 82212, "和美鎮": 86635, "北斗鎮": 33099,
    "溪湖鎮": 52832, "田中鎮": 38273, "二林鎮": 46419, "線西鄉": 16014, "伸港鄉": 38146,
    "福興鄉": 44284, "秀水鄉": 37356, "花壇鄉": 42816, "芬園鄉": 21334, "大村鄉": 38919,
    "埔鹽鄉": 30041, "埔心鄉": 33082, "永靖鄉": 34177, "社頭鄉": 40272, "二水鄉": 13220,
    "田尾鄉": 25251, "埤頭鄉": 27997, "芳苑鄉": 29880, "大城鄉": 14146, "竹塘鄉": 13918,
    "溪州鄉": 27248,
}

# 「鄉鎮心跳」沒有選擇時列出全縣；選擇後最多同時比較 3 個，手機才放得下
MAX_HEART_TOWNS = 3

# 每千人每有 1 班車，愛心每分鐘跳幾下。
# 不直接用班次數，因為彰化市一天五百多班，愛心會快到變成閃爍
BEATS_PER_RATE = 15

METRIC_RATE = "每千人班次"
METRIC_COUNT = "班次數"

# 心電圖上一次跳動的左右寬度上限（分鐘）。班次密集時會自動縮窄，避免重疊
BEAT_WIDTH = 5

# 心電圖一次顯示幾小時。班次多的鄉鎮市一小時有四十多班，縮到 1 小時才分得開
WHOLE_DAY = "全天"
HEART_SPANS = {WHOLE_DAY: 24, "6 小時": 6, "1 小時": 1}
HEART_COLOR = "#b5480b"
REST_COLOR = "#8a8a8a"
BAR_COLOR = "#c4c4c4"

# 愛心的跳動動畫。使用者的裝置設定「減少動態效果」時不跳
HEART_CSS = """
@keyframes town-heartbeat {
    0%, 40%, 100% { transform: scale(1); }
    15% { transform: scale(1.25); }
}
.town-heart { font-size: 40px; line-height: 1.3; }
.heart-row { display: flex; gap: 8px; }
.heart-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(92px, 1fr)); gap: 20px 8px; }
@media (prefers-reduced-motion: reduce) {
    .town-heart { animation: none !important; }
}
"""

HEART_LIMITS = """
- **班次多不代表方便。** 這裡計算所有停靠該鄉鎮市的車，不分方向，也不分停在哪個村里。
- **每千人班次會受人口影響。** 人口少的鄉鎮只要有幾條路線經過，數字就可能偏高。
- **最晚一班不一定能載您回家。** 它可能不經過您的出發站，請到「今晚回家」查詢。
- **時刻是車到該鄉鎮市第一站的時間，** 多數是推估值。
- **尚未納入幸福巴士，** 實際的交通服務可能比圖上多。
"""

# 「鄉鎮病歷」一開始顯示的鄉鎮市
DEFAULT_PROFILE_TOWN = "大城鄉"
# 對照是選用的，一開始不對照
NO_COMPARE = "不對照"

# 只有查到資料的鄉鎮才寫派出所，其他鄉鎮不顯示，也不能寫成「夜間有駐警」。
# 新聞連結寫在下面的 SOURCES
POLICE_NOTES = {
    "大城鄉": "西港派出所",
    "芳苑鄉": "路上派出所",
    "竹塘鄉": "永安派出所",
}

# 學校數容易誤解的鄉鎮，另外說明
SCHOOL_NOTES = {
    "竹塘鄉": "民靖國小自 2025 年 8 月 1 日起併為竹塘國小民靖分校，因此不另計一所；校區仍在，學生計入竹塘國小。",
}

PROFILE_LIMITS = """
- **年齡是人口的年齡中位數，** 代表一半的人比它年長，不代表這個地方健康或衰弱。
- **名次只是排列順序，** 不是評分，也沒有合成總分。數字相同時名次並列。
- **出生與死亡人數少的鄉鎮，** 每年的變化可能很大。
- **診所是有健保特約的西醫診所，包含衛生所，** 不含牙醫、中醫與醫院。
- **看診時段是診所向健保署登記的，** 可能臨時調整，就醫前請先打電話確認。
- **設施少不代表沒有人照顧，** 也可以到鄰近鄉鎮市使用服務。
- **消防分隊只列數量，不排名。** 分隊數不等於人力，也不等於到場速度。
- **派出所包含分駐所，只列數量，不排名。** 不含警察局與分局；數量不等於警力，也不代表夜間有人駐守。
- **班次尚未納入幸福巴士。**
"""

# 「使用限制」頁的內容，每個頁面一張卡片
PAGE_LIMITS = {
    VIEW_HOME: LIMITS,
    VIEW_HEART: HEART_LIMITS,
    VIEW_PROFILE: PROFILE_LIMITS,
    VIEW_MAP: MAP_LIMITS,
}

# 「資料來源」頁的內容，每個標題一張卡片。更新資料後，日期也要跟著改
SOURCES = {
    "公車": """
- **班表、路線與站牌：** [交通部運輸資料流通服務平臺（TDX）](https://tdx.transportdata.tw/)公路客運與市區公車班表，資料日期 {data_date}。末班車、班次與服務範圍都依班表計算，不是即時資料
- **即時到站：** 交通部運輸資料流通服務平臺（TDX）預估到站（N1），頁面會顯示取得時間
- **公車位置：** 交通部運輸資料流通服務平臺（TDX）動態定時資料（A1），頁面會顯示取得時間
- **快照：** 先前從 TDX 錄下的到站與公車位置，頁面會標示「快照」與錄製時間，不是現在的情形
- **業者電話：** 各業者官網與[彰化縣公車動態資訊網](https://chbus.chcg.gov.tw/)，2026-12-25 至 12-26 查詢
""",
    "地圖": """
- **鄉鎮市區界線：** [內政部國土測繪中心](https://data.gov.tw/dataset/7441)，版本 1140318
- **街道底圖：** [內政部國土測繪中心](https://maps.nlsc.gov.tw/)臺灣通用電子地圖，使用時線上載入
- **鄉鎮市面積：** 彰化縣政府主計處，2025 年 12 月
""",
    "人口、學校與夜間服務": """
- **人口與年齡：** [內政部戶政司](https://data.gov.tw/dataset/77132)，2025 年 12 月底，增減與 2020 年 12 月底相比
- **「鄉鎮心跳」的人口：** 彰化縣政府主計處人口速報，2025 年 12 月底
- **出生與死亡：** [內政部戶政司](https://data.gov.tw/dataset/77140)，2025 年 2 月至 2026 年 1 月
- **國小：** [教育部統計處](https://data.gov.tw/dataset/6240)，114 學年，增減與 109 學年相比
- **診所：** [衛生福利部中央健康保險署](https://data.gov.tw/dataset/39283)，{clinic_date} 下載
- **派出所數量：** [內政部警政署](https://data.gov.tw/dataset/5958)，2026-12-04 的資料，包含分駐所
- **派出所夜間駐守：** [聯合報，2026-07-31](https://udn.com/news/story/7320/9663056)，只查到大城、芳苑、竹塘的情形
- **消防分隊：** [彰化縣消防局](https://data.gov.tw/dataset/174692)，2026-12-27 核對
""",
    "授權": """
- **TDX：** 依[資料授權條款](https://tdx.transportdata.tw/term)使用
- **國土測繪中心界線、戶政司、教育部、健保署、消防局、警政署與彰化縣政府主計處：** 依[政府資料開放授權條款第 1 版](https://data.gov.tw/license)使用
- **街道底圖：** 依[國土測繪圖資服務雲服務使用條款](https://maps.nlsc.gov.tw/pro/use_clause.jsp)使用

班次、服務範圍、比例與名次由本專題整理計算，不是各機關發布的數字。
""",
}

# 各鄉鎮市的人口、學校、診所、消防分隊與派出所，伺服器啟動時讀一次
PROFILES = {row["town"]: row for row in timetable.list_town_profiles()}

# 鄉鎮界與服務範圍的圖形，伺服器啟動時讀一次
MAP_FILE = Path(__file__).resolve().parent / "data" / "spatial" / "map_layers.geojson"
MAP_FEATURES = json.loads(MAP_FILE.read_text(encoding="utf-8"))["features"]
MAP_STOPS = timetable.list_map_stops()

# 雙欄版面的最小寬度（px），要和 LAYOUT_CSS 的 min-width 相同
WIDE_SCREEN = 960

# 地圖高度（px）。電腦螢幕較寬，地圖可以畫高一點
MAP_HEIGHT = 480
MAP_HEIGHT_WIDE = 680
# 「今晚回家」的夜間地圖在手機上的高度，要讓地圖剛好填滿寬度
NIGHT_MAP_HEIGHT = 340

# 行駛中公車的光標顏色，要和橘色的站牌與服務範圍分得開
BUS_COLOR = "#0b57d0"

# 公車連續移動的畫面比實際慢幾秒：要等到下一次 GPS 位置，才知道車子開到哪裡。
# 每 60 秒查詢一次，加上車機最多約 20 秒前回報，所以取 90 秒
BUS_DELAY_SECONDS = 90

# 即時資料的快取過期後多等 1 秒再更新，才不會又拿到同一份資料
REFRESH_MARGIN_SECONDS = 1

# 拿到的是舊資料時，至少隔幾秒再更新一次
MIN_REFRESH_SECONDS = 5

# 「快到站時提醒我」的選項：選單文字 → （比較的項目、數字）
ALERT_RULES = {
    "前 5 站": ("stops", 5),
    "前 3 站": ("stops", 3),
    "前 2 站": ("stops", 2),
    "前 1 站（下一站就到，可能來不及）": ("stops", 1),
    "大約剩 10 分鐘": ("minutes", 10),
    "大約剩 5 分鐘": ("minutes", 5),
    "大約剩 3 分鐘": ("minutes", 3),
}

# 提醒的狀態：還沒到、快到站、看不到這輛車
ALERT_WAITING = ""
ALERT_DUE = "due"
ALERT_LOST = "lost"

# 超過這個時間的資料，不能用來判斷車子開到哪裡
MAX_ALERT_DATA_AGE = timedelta(minutes=5)


def list_sub_routes():
    """列出每條子路線的名稱、終點與業者，用即時資料的 SubRouteUID 查詢。"""
    rows = timetable.run_query(
        """
        SELECT DISTINCT split_part(trip_id, '-', 1) AS sub_route_uid,
               sub_route_name, destination, operator
        FROM stop_times
        """,
        [],
    )
    return {row["sub_route_uid"]: row for row in rows}


SUB_ROUTES = list_sub_routes()


@solara.component_vue("components/line_share.vue")
def LineShare(liff_ids, text, card=None, flex=None):
    """預覽訊息並用 LINE 傳送，畫面寫在 components/line_share.vue。text 是空字串時不顯示。

    可以直接選聊天室時傳卡片：card 用來預覽，flex 是真正送出的內容。其他情況只能傳 text。
    """


@solara.component_vue("components/arrival_alert.vue")
def AlertNotice(alert, message, timer, event_refresh):
    """快到站時震動並用整個畫面提醒，不發出聲音，並定時呼叫 event_refresh，寫在 components/arrival_alert.vue。"""


@solara.component_vue("components/screen_width.vue")
def ScreenWidth(event_loaded, event_resized):
    """用瀏覽器的寬度（px）呼叫 event_loaded（剛載入）與 event_resized（寬度改變後）。"""


@solara.component_vue("components/countdown.vue")
def Countdown(next_ms, next_estimated, last_ms, last_estimated, event_refresh):
    """在瀏覽器倒數，並定時呼叫 event_refresh，畫面寫在 components/countdown.vue。"""


@solara.component_vue("components/bus_map.vue")
def BusMap(areas, towns, stops, names, show_base, bounds, buses, height, color, event_refresh, event_failed):
    """有街道底圖、公車連續移動的地圖，畫面與動畫寫在 components/bus_map.vue。"""


class ChartWidget(go.FigureWidget):
    """關掉「點兩下就重設範圍」的 Plotly 圖。

    手機上點一下會被 Plotly 當成點兩下，放大的地圖會跳回全縣（B-07）。
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Plotly 建立圖時會填入自己的設定，所以要在建立之後才加上
        self._config = {**self._config, "doubleClick": False}


@solara.component
def PlotlyFigure(figure, dependencies):
    """和 solara.FigurePlotly 相同，但改用 ChartWidget，因為 FigurePlotly 不能傳入 doubleClick 設定。"""
    element = ChartWidget.element()

    def update_figure():
        widget = solara.get_widget(element)
        widget.layout = figure.layout
        old_count = len(widget.data)
        widget.add_traces(figure.data)
        # 先加新的、再移除舊的，畫面才不會空白一下
        widget.data = widget.data[old_count:]

    solara.use_effect(update_figure, dependencies)
    return element


@solara.component
def Chart(figure, dependencies):
    """放一張 Plotly 圖，寬度跟著螢幕變。dependencies 改變時更新圖的內容。"""
    width, set_width = solara.use_state(0)
    # 寬度設 0 再撐到 100%，圖才不會把整個頁面撐寬，超出手機畫面
    with solara.Div(style={"width": "0", "min-width": "100%", "overflow": "hidden"}):
        ScreenWidth(event_loaded=lambda value: None, event_resized=set_width)
        # Plotly 更新過內容後會固定寬度，不再跟著視窗縮放。換一個 key，寬度或高度改變時就會重畫
        PlotlyFigure(figure, dependencies=dependencies).key(f"chart-{width}-{figure.layout.height}")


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
    """官方即時動態頁的網址。

    公路客運連到公路局：主路線的代碼要在編號後加 0，附屬路線直接用編號。
    市區公車連到縣府網站。
    """
    if bus["source"] == CITY_SOURCE:
        return CITY_LIVE_URL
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


def is_uncertain(result):
    """當天有班次缺少時刻時，查到的最後一班不一定是末班車。"""
    return any(trip["runs_today"] for trip in result["missing_trips"])


def needs_holiday_warning(result):
    """今天或下一個營運日有班次停駛時，要提醒使用者。"""
    if result["has_suspension"]:
        return True
    first_bus = result["next_first_bus"]
    return first_bus is not None and timetable.has_suspension(first_bus["departure"].date())


def format_days(days):
    """把星期一到星期日是否行駛的清單寫成文字。"""
    if all(days):
        return "每天"
    if days == [True] * 5 + [False] * 2:
        return "週一至週五"
    if days == [False] * 5 + [True] * 2:
        return "週六、週日"
    names = [f"週{WEEKDAYS[index]}" for index, runs in enumerate(days) if runs]
    return "、".join(names)


def list_missing_lines(trips):
    """把缺少時刻的班次寫成一行一行的文字，同一路線、同一起站與行駛日只列最晚一班。"""
    groups = {}
    for trip in trips:
        key = (trip["sub_route_name"], trip["operator"], trip["start_stop"], tuple(trip["days"]))
        groups.setdefault(key, []).append(trip["start_time"])
    lines = []
    for (route, operator, start_stop, days), times in groups.items():
        line = f"{route}（{operator}，{format_days(list(days))}行駛）"
        known_times = [time for time in times if time]
        if known_times:
            line += f"：最晚一班 {max(known_times)} 從{start_stop}發車"
        lines.append(line)
    return lines


@solara.component
def MissingNotice(trips, has_result):
    """提醒兩站之間有些直達車缺少時刻。has_result 表示另外有查得到時刻的班次。"""
    if has_result:
        title = "班表缺少部分班次的時刻。"
        if any(trip["runs_today"] for trip in trips):
            title += "實際末班車可能更晚，請向業者確認。"
        else:
            title += "這些班次在查詢的這個營運日不行駛。"
    else:
        title = "有直達車，但班表缺少時刻，無法計算末班車。請向業者確認。"
    solara.Warning(title)
    for line in list_missing_lines(trips):
        solara.Text(line)
    if any(trip["start_time"] for trip in trips):
        solara.Text("時刻是該班車起站的發車時刻，不一定是您出發站的時刻。")


@solara.component
def DetourNotice(detours):
    """提醒哪些路線因為改道，不停靠出發站或家鄉站。"""
    for detour in detours:
        routes = "、".join(detour["routes"])
        stops = "、".join(f"「{stop}」" for stop in detour["stops"])
        solara.Warning(
            f"{routes} 因{detour['reason']}改道，{detour['period']} 不停靠{stops}。{detour['advice']}"
            "這段期間不停靠的班次，不會列為末班車。"
        )
        url = LIVE_URL.format(code=detour["code"])
        solara.Markdown(f"來源：[公路局網站的{detour['operator']}公告]({url})（2026-12-30 查詢）")


def format_stop(stop, routes):
    """在站名後面加上路線，例如「芳苑｜6710、6738…」。路線太多時只列前幾條。"""
    if not routes:
        return stop
    more = "…" if len(routes) > MAX_STOP_ROUTES else ""
    return f"{stop}｜{'、'.join(routes[:MAX_STOP_ROUTES])}{more}"


@solara.component
def StopSelect(label, stops, routes, value, on_value):
    """可以打字搜尋的站牌選單。最多有一百多站，只用捲的不好找。

    routes 是站名對應到路線清單的 dict。選單顯示站名與路線，選到的值仍然只有站名。
    """
    items = [{"title": format_stop(stop, routes.get(stop, [])), "value": stop} for stop in stops]
    solara.v.Autocomplete(
        label=label,
        items=items,
        v_model=value,
        on_v_model=on_value,
        variant="outlined",
        hide_details=True,
        no_data_text="找不到符合的站牌",
    )


@solara.component
def BusCard(title, bus, today):
    """一班車的時刻、時刻類型與路線。"""
    with solara.Column(gap="0px", classes=["bus-card"]):
        solara.Text(title)
        solara.Text(
            f"{format_time(bus['departure'], today)}（{bus['departure_type']}）",
            style={"font-size": "24px", "font-weight": "bold"},
        )
        solara.Text(f"{bus['operator']} {bus['sub_route_name']}，往{bus['destination']}")
        solara.Text(f"{format_time(bus['arrival'], today)}（{bus['arrival_type']}）到家鄉站")


@solara.component
def ContactLinks(buses):
    """業者電話與官方即時動態連結，相同的只列一次。"""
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


def format_arrival(item, now, is_snapshot):
    """把一條路線的預估到站時間寫成文字。now 是用來計算還要幾分鐘的時間。"""
    minutes = math.floor((item["arrival"] - now).total_seconds() / 60)
    clock = item["arrival"].astimezone(timetable.TAIWAN_TIME).strftime("%H:%M")
    if minutes < -1:
        return f"預估 {clock} 到站，時間已過"
    prefix = "當時" if is_snapshot else ""
    if minutes < 1:
        return f"{prefix}即將到站（約 {clock}）"
    return f"{prefix}約 {minutes} 分鐘後到站（約 {clock}）"


def group_by_status(items):
    """把沒有預估時間的路線依狀態合併，回傳 {狀態: [路線, …]}。"""
    groups = {}
    for item in items:
        # 保險用：狀態是「正常」，卻沒有預估時間
        status = "沒有預估時間" if item["status"] == "正常" else item["status"]
        groups.setdefault(status, []).append(item["sub_route_name"])
    return groups


@solara.component
def LivePanel(data, routes, now):
    """顯示即時到站。data 是 live.get_live_data() 的結果，routes 是查詢範圍內的直達路線。"""
    kind, fetched_at = data["kind"], data["fetched_at"]
    if kind == live.KIND_NONE:
        solara.Text("目前沒有即時資料，請參考下方的班表。")
        if data["message"]:
            solara.Text(f"原因：{data['message']}")
        return

    is_snapshot = kind == live.KIND_SNAPSHOT
    if is_snapshot:
        solara.Warning("這是先前錄下的快照，不是現在的公車位置，請勿用來搭車。")
    if data["message"]:
        solara.Warning(f"無法更新即時資料：{data['message']}")

    # 快照要用錄製當時的時間計算，否則每一班都會變成已過站
    reference = fetched_at if is_snapshot else now
    items = live.find_arrivals(data["rows"], routes)
    for item in items:
        if item["arrival"]:
            with solara.Div(classes=["live-row"]):
                solara.Text(f"{item['sub_route_name']}（{item['operator']}）")
                solara.Text(format_arrival(item, reference, is_snapshot), style={"font-weight": "bold"})
    for status, names in group_by_status(item for item in items if not item["arrival"]).items():
        solara.Text(f"{status}：{'、'.join(names)}")

    solara.Text("每條路線只顯示最近的一班。沒有資料不代表沒有車，末班車請看下方的班表。", classes=["note"])
    solara.Text(
        f"資料種類：{kind}｜資料時間：{fetched_at:%Y-%m-%d %H:%M}｜"
        f"來源：交通部運輸資料流通服務平臺（TDX）{'與'.join(live.list_systems(routes))}預估到站",
        classes=["note"],
    )


@solara.component
def LiveSection(routes, now, use_snapshot, on_use_snapshot):
    """即時到站區塊。在背景取得資料，等候時不會卡住畫面。now 改變時會重新取得。"""
    systems = live.list_systems(routes)
    task = solara.lab.use_task(
        lambda: live.get_live_data(use_snapshot, systems),
        dependencies=[now, use_snapshot, systems],
        raise_error=False,
    )
    # 更新時先保留上一次的結果，畫面才不會每分鐘閃一下
    data = task.value or task.latest

    with solara.Column(gap="4px", classes=["bus-card", "live-card"]):
        solara.Text("即時到站：車多久會到您的出發站", style={"font-weight": "bold"})
        if task.error:
            solara.Text("即時資料發生錯誤，請參考下方的班表。")
        elif data is None:
            solara.Text("正在取得即時資料…")
        else:
            LivePanel(data, routes, now)
        if live.is_live_enabled():
            SnapshotChoice(use_snapshot, on_use_snapshot)


@solara.component
def SnapshotChoice(use_snapshot, on_use_snapshot):
    """改看快照的開關。打開後可選有班次或沒有班次，一開始是有班次。"""
    with solara.Column(gap="4px", classes=["snapshot-choice"]):
        solara.Switch(
            label="改看快照（展示用）", value=bool(use_snapshot),
            on_value=lambda value: on_use_snapshot(live.SNAPSHOT_RUNNING if value else False),
        )
        if use_snapshot:
            solara.ToggleButtonsSingle(
                value=use_snapshot, values=[live.SNAPSHOT_RUNNING, live.SNAPSHOT_ENDED], on_value=on_use_snapshot,
            )
            solara.Text("「沒有班次」是晚上錄的，多數路線已經收班，但少數站牌可能還有車。", classes=["note"])


@solara.component
def LiveArrivals(origin, home, now, use_snapshot, on_use_snapshot):
    """挑出有即時資料的直達路線。都不在查詢範圍內時不連網，節省 TDX 額度。"""
    routes = timetable.list_direct_routes(origin, home)
    covered = [route for route in routes if live.is_covered(route["sub_route_uid"])]
    others = sorted({route["sub_route_name"] for route in routes} - {route["sub_route_name"] for route in covered})
    if covered:
        LiveSection(covered, now, use_snapshot, on_use_snapshot)
    if others:
        solara.Text(f"尚未納入即時到站的路線：{'、'.join(others)}。可用下方的「官方即時動態」查詢。")


def format_duration(duration):
    """把時間長度換成文字，不足一分鐘的部分捨去。"""
    minutes = int(duration.total_seconds() // 60)
    if minutes < 1:
        return "不到 1 分鐘"
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    parts = [(days, "天"), (hours, "小時"), (minutes, "分")]
    return " ".join(f"{number} {unit}" for number, unit in parts if number)


@solara.component
def BigTime(title, time_text, notes):
    """深色底的大字時間，外觀和 components/countdown.vue 的倒數相同，但不會自己跳動。"""
    box_style = {"padding": "16px", "border-radius": "8px", "background": "#10151c", "color": "#f5f0e6"}
    time_style = {"font-size": "40px", "font-weight": "bold", "line-height": "1.4", "color": "#f2b544"}
    with solara.Column(gap="0px", style=box_style):
        solara.Text(title)
        solara.Text(time_text, style=time_style)
        for note in notes:
            solara.Text(note)


@solara.component
def SnapshotCountdown(result, now):
    """快照的時間不會前進，所以只寫錄製當時還有多久，不逐秒倒數。"""
    next_bus, last_bus = result["next_bus"], result["last_bus"]

    def describe(bus):
        prefix = "" if bus["departure_type"] == "表訂" else "約 "
        return prefix + format_duration(bus["departure"] - now)

    is_last = next_bus["trip_id"] == last_bus["trip_id"]
    note = "下一班就是末班車" if is_last else f"下一班車：{describe(next_bus)}"
    BigTime("錄製當時，距離斷線還有", describe(last_bus), [note])


@solara.component
def OutageNotice(outage, now):
    """斷線時段：末班車發車後，到下一班首班車發車前。"""
    last_bus, first_bus = outage["last_bus"], outage["first_bus"]
    today = now.date()
    # 頭尾有一個是推估時刻，長度就只是大約
    is_estimated = "推估" in (last_bus["departure_type"], first_bus["departure_type"])
    length = ("約 " if is_estimated else " ") + format_duration(first_bus["departure"] - last_bus["departure"])
    wait = ("約 " if first_bus["departure_type"] == "推估" else "") + format_duration(first_bus["departure"] - now)
    notes = [
        f"斷線時段：{format_time(last_bus['departure'], today)}（{last_bus['departure_type']}）"
        f"～{format_time(first_bus['departure'], today)}（{first_bus['departure_type']}），共{length}"
    ]
    if not outage["is_certain"]:
        notes.append("只依查得到時刻的班次計算，實際的斷線時段可能較短。")
    BigTime("距離首班車還有", wait, notes)


@solara.component
def BusResult(result, now, expired, on_refresh, is_snapshot=False):
    """依六種狀態顯示結果。expired 為真，或末班車無法確定時，不倒數。

    is_snapshot 為真時，now 是快照的錄製時間，不是現在。
    """
    today = now.date()
    status = result["status"]
    next_bus, last_bus = result["next_bus"], result["last_bus"]
    scheduled_bus, first_bus = result["last_scheduled_bus"], result["next_first_bus"]

    missing_trips = result["missing_trips"]
    outage = result["outage"]
    uncertain = is_uncertain(result)
    last_title = "目前查得到的最晚一班" if uncertain else "末班車"

    # 沒有車可倒數時也要放這個元件，跨到隔天才會自動更新
    can_count = status == timetable.STATUS_RUNNING and not expired and not uncertain
    # 瀏覽器用現在的時鐘倒數，快照模式不能用
    counting = can_count and not is_snapshot
    if is_snapshot:
        solara.Warning(
            f"以下依班表計算，並假設現在是快照的錄製時間 {now:%Y-%m-%d %H:%M}，請勿用來搭車。"
            "關閉「改看快照」就會回到現在的時間。"
        )
    Countdown(
        next_ms=to_milliseconds(next_bus["departure"]) if counting else None,
        next_estimated=counting and next_bus["departure_type"] != "表訂",
        last_ms=to_milliseconds(last_bus["departure"]) if counting else None,
        last_estimated=counting and last_bus["departure_type"] != "表訂",
        event_refresh=lambda *_: on_refresh(),
    )
    if can_count and is_snapshot:
        SnapshotCountdown(result, now)

    DetourNotice(result["detours"])

    if missing_trips:
        MissingNotice(missing_trips, has_result=status != timetable.STATUS_NO_TIME)

    if status == timetable.STATUS_ENDED and uncertain:
        solara.Info("查得到的班次都已開走。")
    elif status == timetable.STATUS_ENDED:
        solara.Info("斷線中，今晚已無車。末班車依班表已經開走。")
    elif status == timetable.STATUS_NOT_STARTED and outage and outage["is_certain"]:
        solara.Info("斷線中，今天的首班車還沒開。")
    elif status == timetable.STATUS_NOT_STARTED:
        solara.Info("查得到時刻的班次，今天都還沒開。")
    elif status == timetable.STATUS_NO_SERVICE and uncertain:
        solara.Info("查得到時刻的班次今天都不行駛。")
    elif status == timetable.STATUS_NO_SERVICE:
        solara.Info("當日無班次。這兩站之間今天沒有直達車。")
    elif status == timetable.STATUS_NO_DATA:
        solara.Warning("查無資料。班表中找不到這兩站之間的直達車，不代表當地沒有其他交通服務。")

    if needs_holiday_warning(result):
        solara.Warning("適逢國定假日或停駛日，班次可能與平常不同，請先向業者確認。")

    # 班表過期後時刻不可靠，不計算斷線時段
    if outage and not expired:
        OutageNotice(outage, now)

    if next_bus and next_bus["trip_id"] != last_bus["trip_id"]:
        BusCard("今天的首班車" if status == timetable.STATUS_NOT_STARTED else "下一班車", next_bus, today)
    if last_bus:
        BusCard(last_title, last_bus, today)
    if scheduled_bus and last_bus["departure_type"] != "表訂":
        BusCard("最後一班表訂車（時刻較可靠）", scheduled_bus, today)
    if first_bus:
        BusCard("下一個營運日的首班車", first_bus, today)

    buses = get_shown_buses(result) + missing_trips
    if buses:
        ContactLinks(buses)


def list_rides(origin, home, now):
    """列出現在可能正在搭的車。回傳 dict：選單文字 → 班次。

    過了午夜，前一天的車可能還在路上，所以兩天都要找。
    選單文字只寫時刻、不寫日期，跨過午夜時已選的班次才不會消失。
    """
    today = now.date()
    trips = timetable.get_departures(origin, home, today - timedelta(days=1))
    trips += timetable.get_departures(origin, home, today)
    rides = {}
    for trip in trips:
        if trip["departure"] <= now + RIDE_EARLY and trip["arrival"] >= now - RIDE_LATE:
            label = f"{trip['departure']:%H:%M} {trip['sub_route_name']} 往{trip['destination']}"
            rides[label] = trip
    return rides


def find_missed_bus(result, now, expired):
    """找出已經開走的末班車，用來請家人來接。不能確定沒有車時回傳 None。"""
    if expired or is_uncertain(result):
        return None
    if result["status"] == timetable.STATUS_ENDED:
        return result["last_bus"]
    # 過了午夜就算新的一天，要從斷線時段找前一班末班車
    outage = result["outage"]
    if not outage or not outage["is_certain"] or now.hour >= PICKUP_END_HOUR:
        return None
    yesterday = now.date() - timedelta(days=1)
    if outage["last_bus"]["departure"].date() < yesterday:
        return None
    return outage["last_bus"]


def make_first_bus_note(first_bus, now):
    """首班車就在今天時，告訴家人要等到幾點。"""
    if first_bus and first_bus["departure"].date() == now.date():
        return f"首班車要等到 {first_bus['departure']:%H:%M}。"
    return ""


def make_pickup_message(origin, home, last_bus, first_bus_note=""):
    """末班車已經開走，請家人來接。"""
    return (
        f"依班表，從{origin}往{home}的末班車（{last_bus['departure']:%H:%M}）已經開走了。"
        f"{first_bus_note}我在{origin}，可以來接我嗎？"
    )


def make_arrival_text(trip, now):
    """依班表的到站時刻。沒有班次，或時間已過（公車誤點）時不寫，免得家人誤會。"""
    if trip is None or trip["arrival"] < now:
        return ""
    return f"依班表約 {trip['arrival']:%H:%M} 到站。"


def make_card(kind, message, route="", clock="", clock_note=""):
    """整理卡片上的文字。沒有路線或時刻時留空，卡片就不顯示那一行。"""
    titles = {MESSAGE_PICKUP: "末班車已經開走了", MESSAGE_BOARDED: "我上車了", MESSAGE_ARRIVING: "快到站了"}
    return {
        "title": titles[kind],
        "color": CARD_COLORS[kind],
        "route": route,
        "clock": clock,
        "clock_note": clock_note,
        "message": message,
    }


def make_pickup_card(origin, home, last_bus, first_bus_note=""):
    """「請家人來接」的卡片。"""
    return make_card(
        MESSAGE_PICKUP, f"{first_bus_note}我在{origin}，可以來接我嗎？", f"{origin} → {home}",
        f"{last_bus['departure']:%H:%M}", "末班車發車時刻（依班表）",
    )


def make_ride_card(kind, home, trip, now):
    """「我上車了」與「快到站了」的卡片。不寫時刻的情況和文字訊息相同。"""
    message = f"我會在{home}下車。" if kind == MESSAGE_BOARDED else f"我搭的公車快到{home}了。"
    route = f"{trip['sub_route_name']} 往{trip['destination']}" if trip else ""
    if not make_arrival_text(trip, now):
        return make_card(kind, message, route)
    return make_card(kind, message, route, f"{trip['arrival']:%H:%M}", f"約到{home}的時刻（依班表）")


def make_flex_text(text, **style):
    """卡片裡的一行文字，太長時自動換行。"""
    return {"type": "text", "text": text, "wrap": True, **style}


def make_flex(card, text):
    """把卡片換成 LINE 的 Flex Message。text 會出現在通知與聊天室列表。

    LINE 不接受空白文字，所以沒有內容的那一行要整個略過。
    """
    body = []
    if card["route"]:
        body.append(make_flex_text(card["route"], size="sm", color="#5b6472"))
    if card["clock"]:
        body.append(make_flex_text(card["clock"], size="3xl", weight="bold", color="#111827"))
        body.append(make_flex_text(card["clock_note"], size="xs", color="#5b6472"))
    body.append(make_flex_text(card["message"], size="md", color="#111827", margin="lg" if body else "none"))

    title = make_flex_text(card["title"], size="lg", weight="bold", color="#ffffff")
    link = {"type": "uri", "label": "開啟末班車查詢", "uri": APP_URL}
    return {
        "type": "flex",
        "altText": text,
        "contents": {
            "type": "bubble",
            "header": {"type": "box", "layout": "vertical", "backgroundColor": card["color"], "contents": [title]},
            "body": {"type": "box", "layout": "vertical", "spacing": "sm", "contents": body},
            "footer": {
                "type": "box", "layout": "vertical",
                "contents": [{"type": "button", "style": "link", "height": "sm", "action": link}],
            },
        },
    }


def make_boarded_message(home, trip, now):
    """已經上車。trip 是 None 時不寫路線與時刻。"""
    bus = f" {trip['sub_route_name']} 往{trip['destination']}的公車" if trip else "公車"
    return f"我搭上{bus}了，會在{home}下車。{make_arrival_text(trip, now)}"


def make_arriving_message(home, trip, now):
    """快要到站。"""
    return f"我搭的公車快到{home}了。{make_arrival_text(trip, now)}"


@solara.component
def FamilyMessage(origin, home, result, now, expired):
    """傳 LINE 給家人。訊息與班次都由使用者自己選，不預選，避免傳錯。"""
    kind, set_kind = solara.use_state(None)
    ride, set_ride = solara.use_state(None)

    uncertain = is_uncertain(result)
    # 班表過期時，時刻不可靠，只留下不寫時刻的選項
    rides = {} if expired else list_rides(origin, home, now)
    missed_bus = find_missed_bus(result, now, expired)
    no_bus = result["status"] in (timetable.STATUS_NO_SERVICE, timetable.STATUS_NO_DATA) and not uncertain
    if no_bus and not rides and not missed_bus:
        return

    kinds = [MESSAGE_BOARDED, MESSAGE_ARRIVING]
    # 確定沒有車時，才能說末班車已經開走
    if missed_bus:
        kinds.insert(0, MESSAGE_PICKUP)
    chosen = kind if kind in kinds else None
    ride_labels = [*rides, OTHER_RIDE]
    chosen_ride = ride if ride in ride_labels else None
    trip = rides.get(chosen_ride)

    with solara.Column(gap="12px", classes=["bus-card"]):
        solara.Text("傳 LINE 給家人", style={"font-weight": "bold"})
        with solara.Div(style={"display": "flex", "flex-wrap": "wrap", "gap": "8px"}):
            for name in kinds:
                solara.Button(
                    name, on_click=lambda name=name: set_kind(name), outlined=name != chosen,
                    classes=["main-button"] if name == chosen else [],
                )
        if trip and now <= trip["arrival"] <= now + ARRIVING_SOON and chosen != MESSAGE_ARRIVING:
            solara.Info(f"依班表快到{home}了，可以傳「{MESSAGE_ARRIVING}」給家人。")

        text, card = "", None
        if chosen == MESSAGE_PICKUP:
            outage = result["outage"]
            first_bus_note = make_first_bus_note(outage and outage["first_bus"], now)
            text = make_pickup_message(origin, home, missed_bus, first_bus_note)
            card = make_pickup_card(origin, home, missed_bus, first_bus_note)
        elif chosen:
            solara.Select("您搭的是哪一班？", values=ride_labels, value=chosen_ride, on_value=set_ride)
            if chosen_ride and chosen == MESSAGE_BOARDED:
                text = make_boarded_message(home, trip, now)
            elif chosen_ride:
                text = make_arriving_message(home, trip, now)
            if chosen_ride:
                card = make_ride_card(chosen, home, trip, now)
        if text:
            LineShare(liff_ids=LIFF_IDS, text=text, card=card, flex=make_flex(card, text))
        solara.Text("訊息不會自動傳送，由您選擇聊天室後送出。本站不會儲存家人的資料。", classes=["note"])


def get_bus_label(bus):
    """選單上的文字。車牌放最前面，手機上才不會被截掉；不寫站數，更新後選好的車才不會消失。"""
    return f"{bus['plate']}｜{get_route_label(bus['sub_route_uid'])}"


def describe_distance(bus):
    """這輛車離家鄉站多遠。"""
    stops = f"還有 {bus['stops_left']} 站" if bus["stops_left"] > 0 else "正要進站"
    if bus["arrival"] is None:
        return stops
    return f"{stops}，約 {bus['arrival'].astimezone(timetable.TAIWAN_TIME):%H:%M} 到站"


def is_alert_due(bus, rule, now):
    """是否該提醒了。沒有預估時刻時，剩幾分鐘無法判斷。"""
    kind, limit = rule
    if kind == "stops":
        return bus["stops_left"] <= limit
    return bus["arrival"] is not None and bus["arrival"] - now <= timedelta(minutes=limit)


def get_alert_seconds(data, bus, rule, now):
    """幾秒後再檢查：等共用快取過期；剩幾分鐘的提醒若更早到，就提早檢查。"""
    seconds = get_refresh_seconds(data, now)
    if bus and bus["arrival"] and rule and rule[0] == "minutes":
        wait = (bus["arrival"] - timedelta(minutes=rule[1]) - now).total_seconds()
        if wait > 0:
            seconds = min(seconds, wait + REFRESH_MARGIN_SECONDS)
    return seconds


def is_usable_for_alert(data, now):
    """快照與太舊的資料不能用來提醒。"""
    if data is None or data["kind"] not in (live.KIND_LIVE, live.KIND_LAST_SUCCESS):
        return False
    return now - data["fetched_at"] <= MAX_ALERT_DATA_AGE


def make_near_message(home, bus, data):
    """依公車動態寫的「快到站了」文字與卡片。bus 是 None 時不寫站數與時刻。"""
    if bus is None:
        return f"我搭的公車快到{home}了。", make_card(MESSAGE_ARRIVING, f"我搭的公車快到{home}了。")
    source = f"{data['kind']}，資料時間 {data['fetched_at']:%H:%M}"
    route = get_route_label(bus["sub_route_uid"])
    stops = f"還有 {bus['stops_left']} 站" if bus["stops_left"] > 0 else "正要進站"
    text = f"我搭的公車快到{home}了：{route}，{describe_distance(bus)}（{source}）。"
    if bus["arrival"] is None:
        return text, make_card(MESSAGE_ARRIVING, f"我搭的公車快到{home}了，{stops}（{source}）。", route)
    clock = f"{bus['arrival'].astimezone(timetable.TAIWAN_TIME):%H:%M}"
    note = f"預估到{home}的時刻（{source}）"
    return text, make_card(MESSAGE_ARRIVING, f"我搭的公車快到{home}了，{stops}。", route, clock, note)


@solara.component
def ArrivalAlert(origin, home, use_snapshot):
    """快到站時提醒我。打開開關後才取得資料，關閉開關或頁面就停止。"""
    enabled, set_enabled = solara.use_state(False)
    ranges = solara.use_memo(
        lambda: [ride for ride in timetable.list_ride_ranges(origin, home) if live.is_covered(ride["sub_route_uid"])],
        [origin, home],
    )
    if not ranges:
        return
    with solara.Column(gap="12px", classes=["bus-card", "live-card"]):
        solara.Switch(label="快到站時提醒我", value=enabled, on_value=set_enabled)
        if enabled:
            AlertPanel(home, ranges, use_snapshot)


@solara.component
def AlertPanel(home, ranges, use_snapshot):
    """選擇車輛與提醒時機，並依即時到站資料判斷。資料來自全站共用的快取。"""
    label, set_label = solara.use_state(None)
    choice, set_choice = solara.use_state(None)
    alert, set_alert = solara.use_state(ALERT_WAITING)
    # 數字加 1 就會重新取得資料
    tick, set_tick = solara.use_state(0)
    systems = live.list_systems(ranges)
    task = solara.lab.use_task(
        lambda: live.get_live_data(use_snapshot, systems), dependencies=[tick, use_snapshot, systems], raise_error=False
    )
    data = task.value or task.latest
    now = timetable.get_taiwan_now()
    usable = is_usable_for_alert(data, now)
    buses = {get_bus_label(bus): bus for bus in live.find_approaching(data["rows"], ranges)} if usable else {}
    bus = buses.get(label)
    rule = ALERT_RULES.get(choice)

    def update_alert():
        """只往前改變狀態，同一次提醒才不會重複出現。"""
        if not usable or label is None or rule is None:
            return
        if bus and is_alert_due(bus, rule, now):
            set_alert(ALERT_DUE)
        elif bus is None and alert == ALERT_WAITING:
            set_alert(ALERT_LOST)

    def choose_bus(value):
        set_label(value)
        set_alert(ALERT_WAITING)

    def choose_rule(value):
        set_choice(value)
        set_alert(ALERT_WAITING)

    # 沒有指定相依的值，所以每次畫面更新後都會檢查一次
    solara.use_effect(update_alert)

    if task.error:
        solara.Warning("即時資料發生錯誤，暫時無法提醒，請自己留意到站。")
    elif data is None:
        solara.Text("正在取得即時資料…")
    elif data["kind"] == live.KIND_SNAPSHOT:
        solara.Warning("目前顯示的是快照，不是現在的公車位置，無法提醒。")
    elif not usable:
        solara.Warning("目前沒有夠新的即時資料，暫時無法提醒，請自己留意到站。")
    elif data["message"]:
        solara.Warning(f"無法更新即時資料：{data['message']}。先用 {data['fetched_at']:%H:%M} 的資料判斷。")

    # 選好的車從資料中消失時，仍要留在選單上
    labels = list(buses) + ([label] if label and label not in buses else [])
    if labels:
        solara.Select("您搭的是哪一輛？請核對車牌", values=labels, value=label, on_value=choose_bus)
        solara.Select("什麼時候提醒？", values=list(ALERT_RULES), value=choice, on_value=choose_rule)
    elif usable:
        solara.Text(f"目前查不到開往{home}的車。沒有資料不代表沒有車，上車後可以再看一次。")

    if usable and bus:
        solara.Text(f"離{home}{describe_distance(bus)}", style={"font-weight": "bold"})
        if rule and rule[0] == "minutes" and bus["arrival"] is None:
            solara.Info("這輛車前面還有別班車，暫時沒有預估時刻。建議改選「前幾站」。")
    if alert == ALERT_DUE:
        solara.Success(f"快到{home}了，請準備下車！")
        text, card = make_near_message(home, bus, data)
        LineShare(liff_ids=LIFF_IDS, text=text, card=card, flex=make_flex(card, text))
    elif usable and label and bus is None:
        solara.Warning(f"查不到這輛車了，可能已經過了{home}，或資料中斷。請自己留意到站。")

    # 資料還在取得時先不急著更新，取得後會重新計時
    seconds = live.CACHE_SECONDS if task.pending else get_alert_seconds(data, bus, rule, now)
    # 固定 key，上方的文字增減時才不會重建元件；重建後大字提醒會消失
    messages = {ALERT_DUE: f"快到{home}了，請準備下車！", ALERT_LOST: f"查不到這輛車了，可能已經過了{home}，請留意到站。"}
    AlertNotice(
        alert=alert,
        message=messages.get(alert, ""),
        timer={"id": tick, "ms": round(seconds * 1000)},
        event_refresh=lambda *_: set_tick(lambda count: count + 1),
    ).key("notice")
    if usable:
        solara.Text(
            f"資料種類：{data['kind']}｜資料時間：{data['fetched_at']:%Y-%m-%d %H:%M}｜來源：TDX",
            classes=["note"],
        )
    solara.Text("資料約每分鐘更新一次，提醒可能會晚一點，建議提早幾站。給家人的訊息要由您按下傳送。", classes=["note"])


def get_outline(geometry):
    """把多邊形的外框轉成 Plotly 的經度、緯度清單，圖形之間用 None 隔開。"""
    polygons = geometry["coordinates"]
    if geometry["type"] == "Polygon":
        polygons = [polygons]
    lons, lats = [], []
    for polygon in polygons:
        # 一個多邊形可能有外框與內部的洞，都要畫
        for ring in polygon:
            lons += [point[0] for point in ring] + [None]
            lats += [point[1] for point in ring] + [None]
    return lons, lats


def add_service_layer(figure, day_type, period):
    """畫出站牌 500 公尺內的範圍。"""
    lons, lats = [], []
    for feature in MAP_FEATURES:
        info = feature["properties"]
        if info["day_type"] == day_type and info["period"] == period:
            new_lons, new_lats = get_outline(feature["geometry"])
            lons += new_lons
            lats += new_lats
    figure.add_trace(
        go.Scatter(
            x=lons, y=lats, mode="lines", fill="toself", name="站牌 500 公尺內",
            line={"color": "#e8833a", "width": 1}, fillcolor="rgba(232, 131, 58, 0.35)",
            hoverinfo="skip",
        )
    )


def get_town_center(town):
    """鄉鎮市名稱在地圖上的位置：站牌的平均位置，避免沿海鄉鎮的名稱落在海上。"""
    stops = [stop for stop in MAP_STOPS if stop["town"] == town]
    lon = sum(stop["lon"] for stop in stops) / len(stops)
    lat = sum(stop["lat"] for stop in stops) / len(stops)
    return lon, lat


def add_town_layer(figure, focus):
    """畫出鄉鎮市的界線與名稱。看全縣時名稱省略最後的鄉、鎮、市，避免太擠。"""
    for feature in MAP_FEATURES:
        if feature["properties"]["layer"] != "鄉鎮界":
            continue
        town = feature["properties"]["town"]
        lons, lats = get_outline(feature["geometry"])
        figure.add_trace(
            go.Scatter(
                x=lons, y=lats, mode="lines", line={"color": "#555", "width": 1.5},
                hoverinfo="skip", showlegend=False,
            )
        )
        if focus not in (WHOLE_COUNTY, town):
            continue
        lon, lat = get_town_center(town)
        name = town[:-1] if focus == WHOLE_COUNTY else town
        figure.add_annotation(
            x=lon, y=lat, text=f"<b>{name}</b>", showarrow=False, font={"size": 12, "color": "#222"},
            bgcolor="rgba(255, 255, 255, 0.7)", borderpad=1,
        )


def get_town_bounds(town):
    """某個鄉鎮市的經緯度範圍，用來放大地圖。"""
    for feature in MAP_FEATURES:
        info = feature["properties"]
        if info["layer"] == "鄉鎮界" and info["town"] == town:
            lons, lats = get_outline(feature["geometry"])
            lons = [lon for lon in lons if lon is not None]
            lats = [lat for lat in lats if lat is not None]
            return [min(lons), max(lons)], [min(lats), max(lats)]
    raise ValueError(f"地圖中沒有 {town}")


def add_stop_layer(figure, stops, name, color, size):
    """畫出一組站牌，點選時顯示站名。"""
    figure.add_trace(
        go.Scatter(
            x=[stop["lon"] for stop in stops], y=[stop["lat"] for stop in stops],
            text=[stop["stop_name"] for stop in stops], mode="markers", name=name,
            marker={"color": color, "size": size}, hovertemplate="%{text}<extra>" + name + "</extra>",
        )
    )


def get_route_label(sub_route_uid):
    """公車的路線、方向與業者。"""
    route = SUB_ROUTES.get(sub_route_uid)
    if route is None:
        return "路線不明"
    return f"{route['sub_route_name']} 往{route['destination']}（{route['operator']}）"


def describe_vehicle(vehicle):
    """點選公車光標時顯示的文字。"""
    name = get_route_label(vehicle["sub_route_uid"])
    clock = vehicle["reported_at"].astimezone(timetable.TAIWAN_TIME).strftime("%H:%M:%S")
    return f"{name}<br>{clock} 回報的位置"


def get_map_bounds(focus):
    """地圖顯示的經緯度範圍。看全縣時，取 26 個鄉鎮市合起來的範圍。"""
    if focus != WHOLE_COUNTY:
        return get_town_bounds(focus)
    bounds = [get_town_bounds(town) for town in TOWNS]
    lons = [lon for lon_range, _ in bounds for lon in lon_range]
    lats = [lat for _, lat_range in bounds for lat in lat_range]
    return [min(lons), max(lons)], [min(lats), max(lats)]


def keep_in_map(vehicles, focus):
    """只留下在地圖範圍內的車。這些路線會開到臺中、臺北，全部畫出來地圖會縮得太小。"""
    (left, right), (bottom, top) = get_map_bounds(focus)
    return [
        vehicle for vehicle in vehicles
        if left <= vehicle["lon"] <= right and bottom <= vehicle["lat"] <= top
    ]


def add_bus_layer(figure, vehicles):
    """畫出行駛中的公車：箭頭指向行駛方向，停著或方向不明的畫成圓點。"""
    has_direction = [vehicle["azimuth"] is not None for vehicle in vehicles]
    figure.add_trace(
        go.Scatter(
            x=[vehicle["lon"] for vehicle in vehicles], y=[vehicle["lat"] for vehicle in vehicles],
            text=[describe_vehicle(vehicle) for vehicle in vehicles], mode="markers", name="行駛中的公車",
            marker={
                "symbol": ["arrow-wide" if known else "circle" for known in has_direction],
                # 方位角：0 是北方，順時針增加，和 Plotly 的角度相同
                "angle": [vehicle["azimuth"] or 0 for vehicle in vehicles],
                "size": [20 if known else 13 for known in has_direction],
                "color": BUS_COLOR, "opacity": 1, "line": {"color": "white", "width": 1.5},
            },
            hovertemplate="%{text}<extra></extra>",
        )
    )


def make_map(day_type, period, focus=WHOLE_COUNTY, vehicles=(), height=MAP_HEIGHT):
    """畫出某種日型、某個時段的服務範圍地圖。

    focus 是全縣或要放大的鄉鎮市，vehicles 是要畫在最上層的公車。
    """
    column = day_type + period
    figure = go.Figure()
    add_service_layer(figure, day_type, period)
    size = 2.5 if focus == WHOLE_COUNTY else 6
    add_stop_layer(figure, [stop for stop in MAP_STOPS if not stop[column]], "沒有車的站牌", "#a0a0a0", size)
    add_stop_layer(figure, [stop for stop in MAP_STOPS if stop[column]], "有車的站牌", "#b5480b", size)
    add_town_layer(figure, focus)
    if vehicles:
        add_bus_layer(figure, vehicles)
        # 鄉鎮市名稱一定疊在最上層，要拿掉白底才不會蓋住公車
        figure.update_annotations(bgcolor="rgba(255, 255, 255, 0)")

    # 在這個緯度，經度 1 度比緯度 1 度短，要調整比例，圓才不會變成橢圓
    middle_lat = sum(stop["lat"] for stop in MAP_STOPS) / len(MAP_STOPS)
    figure.update_xaxes(visible=False)
    figure.update_yaxes(visible=False, scaleanchor="x", scaleratio=1 / math.cos(math.radians(middle_lat)))
    figure.update_layout(
        autosize=True, height=height, margin={"l": 0, "r": 0, "t": 0, "b": 0},
        plot_bgcolor="white",
        # 關閉拖曳，手機上滑過地圖時才能繼續捲動頁面
        dragmode=False,
        legend={"orientation": "h", "x": 0, "y": 0, "yanchor": "top", "itemsizing": "constant"},
    )
    if focus != WHOLE_COUNTY:
        lon_range, lat_range = get_town_bounds(focus)
        figure.update_xaxes(range=lon_range)
        figure.update_yaxes(range=lat_range)
    return figure


def list_features(layer, day_type=None, period=None):
    """挑出一個圖層的圖形，組成 GeoJSON。鄉鎮界沒有日型與時段。"""
    features = []
    for feature in MAP_FEATURES:
        info = feature["properties"]
        if (info["layer"], info["day_type"], info["period"]) == (layer, day_type, period):
            features.append(feature)
    return {"type": "FeatureCollection", "features": features}


def list_stop_points(day_type, period):
    """列出站牌的位置、站名與這個時段是否有車，沒有車的先畫。"""
    column = day_type + period
    points = [[stop["lat"], stop["lon"], stop["stop_name"], bool(stop[column])] for stop in MAP_STOPS]
    return sorted(points, key=lambda point: point[3])


def list_town_names():
    """列出鄉鎮市名稱在地圖上的位置。名稱省略最後的鄉、鎮、市，避免太擠。"""
    names = []
    for town in TOWNS:
        lon, lat = get_town_center(town)
        names.append([lat, lon, town[:-1]])
    return names


def get_refresh_seconds(data, now):
    """幾秒後要再更新公車位置：等共用快取過期，太早更新只會拿到同一份資料。"""
    if data is None or data["kind"] != live.KIND_LIVE:
        return live.CACHE_SECONDS
    expires = data["fetched_at"] + timedelta(seconds=live.CACHE_SECONDS + REFRESH_MARGIN_SECONDS)
    return max((expires - now).total_seconds(), MIN_REFRESH_SECONDS)


def make_bus_data(data, now):
    """組成 components/bus_map.vue 需要的公車資料，時間一律換成毫秒。"""
    frames = data["frames"] if data else []
    is_snapshot = data is not None and data["kind"] == live.KIND_SNAPSHOT
    replay = None
    if is_snapshot:
        replay = {"start": to_milliseconds(frames[0]["fetched_at"]), "end": to_milliseconds(frames[-1]["fetched_at"])}

    tracks = []
    for plate, vehicles in live.find_tracks(frames, None if is_snapshot else now).items():
        samples = [
            {"time": to_milliseconds(item["reported_at"]), "lat": item["lat"], "lon": item["lon"],
             "azimuth": item["azimuth"]}
            for item in vehicles
        ]
        tracks.append({"plate": plate, "name": get_route_label(vehicles[-1]["sub_route_uid"]), "samples": samples})
    return {
        "tracks": tracks,
        "replay": replay,
        "server_now": to_milliseconds(now),
        "refresh_ms": round(get_refresh_seconds(data, now) * 1000),
        "delay_ms": BUS_DELAY_SECONDS * 1000,
    }


def split_area_table(table, screen_width):
    """電腦上把排好的比例表分成左右兩半，各自保留標題列；手機上維持一張。"""
    if screen_width < WIDE_SCREEN:
        return [table]
    lines = table.splitlines()
    header, body = lines[:2], lines[2:]
    half = math.ceil(len(body) / 2)
    return ["\n".join(header + part) for part in (body[:half], body[half:])]


def make_area_table(rows):
    """把各鄉鎮市全天與入夜後的比例排成 Markdown 表格，入夜後比例低的排前面。"""
    areas = {(row["town"], row["period"]): row for row in rows}
    towns = sorted({row["town"] for row in rows}, key=lambda town: areas[(town, PERIODS[1])]["covered_ratio"])
    lines = ["| 鄉鎮市 | 全天 | 入夜後 |", "|---|---:|---:|"]
    for town in towns:
        cells = []
        for period in PERIODS:
            row = areas[(town, period)]
            cells.append(f"{row['covered_ratio']:.1%}（{row['covered_km2']:.1f} km²）")
        lines.append(f"| {town} | {cells[0]} | {cells[1]} |")
    return "\n".join(lines)


def get_shown_vehicles(data, now):
    """從 live.get_vehicle_data() 的結果挑出要顯示的車。data 還沒取得時是 None。"""
    if data is None or data["kind"] == live.KIND_NONE:
        return []
    # 快照要用錄製當時的時間判斷新舊，否則每輛車都會過期
    reference = data["fetched_at"] if data["kind"] == live.KIND_SNAPSHOT else now
    return live.find_vehicles(data["rows"], reference)


@solara.component
def BusPanel(data, error, shown_count, total_count, is_moving):
    """說明公車位置的資料種類、時間、車輛數與來源。is_moving 是地圖上的車是否連續移動。"""
    if error:
        solara.Text("公車位置發生錯誤，暫時無法顯示。")
        return
    if data is None:
        solara.Text("正在取得公車位置…")
        return
    if data["kind"] == live.KIND_NONE:
        solara.Text("目前沒有公車位置資料。")
        if data["message"]:
            solara.Text(f"原因：{data['message']}")
        return

    is_snapshot = data["kind"] == live.KIND_SNAPSHOT
    with solara.Column(gap="4px", classes=["bus-card", "live-card"]):
        solara.Text(
            f"公車位置：地圖範圍內 {shown_count} 輛，範圍外 {total_count - shown_count} 輛", style={"font-weight": "bold"},
        )
        if is_snapshot:
            solara.Warning("這是先前錄下的快照，不是現在的公車位置，請勿用來搭車。")
        if data["message"]:
            solara.Warning(f"無法更新公車位置：{data['message']}")
        solara.Text("箭頭是行駛方向，圓點是停著或方向不明的車。點選可以看路線與回報時間。")
        if is_moving and not is_snapshot:
            solara.Text("剛打開時要等 1–2 分鐘，車子才會開始移動，放大地圖比較明顯。")

        notes = "沒有光標不代表沒有車。"
        if is_moving:
            notes += "兩次 GPS 回報之間的移動是推估。"
            if not is_snapshot:
                notes += f"畫面比實際慢約 {BUS_DELAY_SECONDS} 秒。"
        solara.Text(notes, classes=["note"])
        solara.Text(
            f"資料種類：{data['kind']}｜資料時間：{data['fetched_at']:%Y-%m-%d %H:%M}｜來源：TDX 動態定時資料",
            classes=["note"],
        )


@solara.component
def ServiceMap(now, use_snapshot, on_use_snapshot, on_refresh, screen_width=0):
    """服務範圍地圖：切換鄉鎮市、日型與時段，並列出各鄉鎮市的比例。可以加上行駛中的公車。"""
    focus, set_focus = solara.use_state(WHOLE_COUNTY)
    day_type, set_day_type = solara.use_state(DAY_TYPES[0])
    period, set_period = solara.use_state(PERIODS[0])
    rows = timetable.list_service_areas(day_type)
    show_buses, set_show_buses = solara.use_state(False)
    # 瀏覽器無法下載 Leaflet 時，改用 Plotly 地圖顯示公車，每分鐘更新一次
    map_failed, set_map_failed = solara.use_state(False)
    use_bus_map = show_buses and not map_failed
    show_base, set_show_base = solara.use_state(True)
    height = MAP_HEIGHT_WIDE if screen_width >= WIDE_SCREEN else MAP_HEIGHT

    # 開關關閉時不取得資料，節省 TDX 額度。now 每分鐘改變一次，才會重新取得
    task = solara.lab.use_task(
        lambda: live.get_vehicle_data(use_snapshot, tuple(live.ALL_ROUTE_IDS)) if show_buses else None,
        dependencies=[show_buses, use_snapshot, now if show_buses else None],
        raise_error=False,
    )
    # 更新時先保留上一次的結果，光標才不會每分鐘消失一下
    data = (task.value or task.latest) if show_buses else None
    vehicles = get_shown_vehicles(data, now)
    shown = keep_in_map(vehicles, focus)
    figure = solara.use_memo(
        lambda: make_map(day_type, period, focus, shown, height), [day_type, period, focus, shown, height]
    )
    areas = solara.use_memo(lambda: list_features("服務範圍", day_type, period), [day_type, period])
    towns = solara.use_memo(lambda: list_features("鄉鎮界"), [])
    names = solara.use_memo(list_town_names, [])
    stop_points = solara.use_memo(lambda: list_stop_points(day_type, period), [day_type, period])

    def switch_buses(value):
        set_map_failed(False)
        set_show_buses(value)
        # 頁面可能已經開了很久，要用現在的時間重新計算
        on_refresh()

    # 手機上由上往下是選項、地圖、公車說明；電腦上地圖在左，其他在右。比例表在下方整排
    with solara.Div(classes=["two-columns", "map-layout"]):
        with solara.Column(classes=["card", "area-controls"]):
            solara.Text("入夜後，還有多少土地在公車站附近？", classes=["card-title"])
            solara.Text("橘色是有車停靠的站牌周圍 500 公尺。入夜後指 19:00 以後。")
            solara.Select("顯示範圍", values=[WHOLE_COUNTY] + TOWNS, value=focus, on_value=set_focus)
            # 兩組按鈕放同一行，放不下時才換行
            with solara.Row(gap="12px", style={"flex-wrap": "wrap"}):
                solara.ToggleButtonsSingle(value=day_type, values=DAY_TYPES, on_value=set_day_type)
                solara.ToggleButtonsSingle(value=period, values=PERIODS, on_value=set_period)
        with solara.Column(classes=["card", "area-figure"]):
            if use_bus_map:
                (left, right), (bottom, top) = get_map_bounds(focus)
                BusMap(
                    areas=areas, towns=towns, stops=stop_points, names=names, show_base=show_base,
                    bounds=[[bottom, left], [top, right]], buses=make_bus_data(data, now), height=height, color=BUS_COLOR,
                    event_refresh=lambda *_: on_refresh(), event_failed=lambda *_: set_map_failed(True),
                )
            else:
                Chart(figure, dependencies=[day_type, period, focus, shown, height])

        with solara.Column(classes=["card", "area-details"]):
            # 開關集中在最上面，公車說明放在下方
            with solara.Column(gap="0px", classes=["map-switches"]):
                solara.Switch(label="顯示行駛中的公車", value=show_buses, on_value=switch_buses)
                if use_bus_map:
                    solara.Switch(label="顯示街道底圖", value=show_base, on_value=set_show_base)
                if show_buses and live.is_live_enabled():
                    solara.Switch(label="改看快照（展示用）", value=use_snapshot, on_value=on_use_snapshot)
            if show_buses:
                if map_failed:
                    solara.Warning("街道地圖無法載入，改用簡易地圖，公車每分鐘更新一次位置。")
                    # 沒有要倒數，只借用它每分鐘更新一次；關閉開關或頁面就停止
                    Countdown(
                        next_ms=None, next_estimated=False, last_ms=None, last_estimated=False,
                        event_refresh=lambda *_: on_refresh(),
                    )
                BusPanel(data, task.error, len(shown), len(vehicles), is_moving=use_bus_map)
    with solara.Column(classes=["card"]):
        solara.Text(f"{day_type}服務範圍占各鄉鎮市面積的比例", classes=["card-title"])
        solara.Text("入夜後比例低的排前面。", classes=["note"])
        with solara.Div(classes=["area-tables"]):
            for part in split_area_table(make_area_table(rows), screen_width):
                solara.Markdown(part)
    with solara.Column(classes=["card"]):
        solara.Text(
            f"服務範圍依班表計算，不是即時資料｜TDX｜班表日期：{rows[0]['data_date']}",
            classes=["note"],
        )


def make_heartbeat_line(minutes):
    """把各班車的時刻（當天第幾分鐘，已排序）轉成心電圖的折線座標。"""
    times = sorted(set(minutes))  # 同一分鐘的班次畫在同一個位置
    xs, ys = [0], [0]
    for index, time in enumerate(times):
        # 和前後班次各分一半的空間，相鄰的跳動才不會疊在一起
        left = min(BEAT_WIDTH, time)  # 不畫到 0:00 之前
        right = BEAT_WIDTH
        if index > 0:
            left = min(left, (time - times[index - 1]) / 2)
        if index < len(times) - 1:
            right = min(right, (times[index + 1] - time) / 2)
        xs += [time - left, time, time + right / 2, time + right]
        ys += [0, 1, -0.3, 0]
    xs.append(max(24 * 60, xs[-1]))
    ys.append(0)
    return xs, ys


def format_trip_time(trip):
    """車次的時刻，推估值前面加上「約」。"""
    prefix = "" if trip["time_type"] == "表訂" else "約 "
    return prefix + trip["time"].strftime("%H:%M")


def get_last_hour(trips_by_town):
    """時間軸最晚到幾點。通常是 24，有過了午夜的班次時會更晚。"""
    last = max((trip["departure_minutes"] for trips in trips_by_town.values() for trip in trips), default=0)
    return max(24, last // 60 + 1)


def make_time_ticks(hours):
    """時間軸的刻度（分鐘）與文字。hours 是（開始、結束）的小時，None 是全天。"""
    if hours is None:
        ticks = [0, 360, 720, 1080, 1440]
    else:
        start, end = hours
        step = 10 if end - start == 1 else 60  # 只看 1 小時的時候，每 10 分鐘一格
        ticks = list(range(start * 60, end * 60 + 1, step))
    return ticks, [f"{tick // 60}:{tick % 60:02d}" for tick in ticks]


def make_heartbeat_figure(trips_by_town, now_minutes, height=360, hours=None):
    """畫出各鄉的心電圖，由上往下排列，共用同一個時間軸。

    hours 是要放大的（開始、結束）小時；None 時畫全天。
    """
    figure = go.Figure()
    towns = list(trips_by_town)
    end = 24 * 60  # 時間軸的終點，有過了午夜的班次時會往後延長
    for index, town in enumerate(towns):
        trips = trips_by_town[town]
        base = (len(towns) - 1 - index) * 2  # 每一鄉往下移 2 格
        minutes = [trip["departure_minutes"] for trip in trips]
        xs, ys = make_heartbeat_line(minutes)
        end = max(end, xs[-1])
        figure.add_trace(
            go.Scatter(
                x=xs, y=[base + y for y in ys], mode="lines", name=town,
                line={"color": HEART_COLOR, "width": 1.5}, hoverinfo="skip",
            )
        )
        # 看不見的點，只用來在點選跳動時顯示班次
        figure.add_trace(
            go.Scatter(
                x=minutes, y=[base + 1] * len(trips), mode="markers", name=town,
                marker={"size": 14, "opacity": 0},
                text=[f"{format_trip_time(trip)} {trip['sub_route_name']} 往{trip['destination']}" for trip in trips],
                hovertemplate="%{text}<extra>" + town + "</extra>",
            )
        )
        figure.add_annotation(
            x=0, xref="paper", y=base + 1.35, text=f"<b>{town}</b>", showarrow=False, xanchor="left",
            font={"size": 14, "color": "#222"},
        )

    top = len(towns) * 2 - 0.3
    shown = [0, end] if hours is None else [hours[0] * 60, hours[1] * 60]
    if shown[0] <= now_minutes <= shown[1]:  # 放大到別的時段時，不畫「現在」
        figure.add_shape(
            type="line", x0=now_minutes, x1=now_minutes, y0=-0.5, y1=top,
            line={"color": "#555", "width": 1, "dash": "dot"},
        )
        figure.add_annotation(
            x=now_minutes, y=top, text="現在", showarrow=False, yanchor="bottom",
            font={"size": 12, "color": "#555"},
        )
    ticks, labels = make_time_ticks(hours)
    figure.update_xaxes(
        tickvals=ticks, ticktext=labels,
        gridcolor="#eee", zeroline=False, fixedrange=True, range=shown,
    )
    figure.update_yaxes(visible=False, fixedrange=True, range=[-0.5, top + 0.4])
    figure.update_layout(
        autosize=True, height=height, margin={"l": 16, "r": 20, "t": 0, "b": 30},
        plot_bgcolor="white", dragmode=False, showlegend=False,
    )
    return figure


@solara.component
def HeartbeatChart(trips_by_town, now, height=360):
    """心電圖，可以放大到 6 小時或 1 小時，再用滑桿選從幾點開始看。"""
    span_name, set_span_name = solara.use_state(WHOLE_DAY)
    start, set_start = solara.use_state(0)
    now_minutes = now.hour * 60 + now.minute
    span = HEART_SPANS[span_name]
    last_start = get_last_hour(trips_by_town) - span
    # 換了鄉鎮市或範圍之後，原本的開始時間可能太晚
    shown_start = min(start, last_start)
    hours = None if span_name == WHOLE_DAY else (shown_start, shown_start + span)

    def choose_span(name):
        if span_name == WHOLE_DAY:
            # 從全天放大時，先看現在的時段
            set_start(max(0, now.hour - HEART_SPANS[name] // 2))
        set_span_name(name)

    solara.Text("心電圖範圍（太密時可以放大）")
    solara.ToggleButtonsSingle(value=span_name, values=list(HEART_SPANS), on_value=choose_span)
    if hours:
        solara.SliderInt(
            f"顯示 {hours[0]}:00 到 {hours[1]}:00", value=shown_start, min=0, max=last_start,
            on_value=set_start, thumb_label=False,
        )
    figure = make_heartbeat_figure(trips_by_town, now_minutes, height, hours)
    Chart(figure, dependencies=[now.date(), now_minutes, list(trips_by_town), hours])


def get_rate(town, trip_count):
    """每千人班次。"""
    return trip_count / POPULATIONS[town] * 1000


def make_ranking_figure(counts, metric, selected):
    """畫出 26 個鄉鎮市的長條圖，由多到少排列，正在比較的鄉鎮市用橘色。"""
    values = {}
    for town in TOWNS:
        trip_count = counts[town]["trip_count"]
        values[town] = get_rate(town, trip_count) if metric == METRIC_RATE else trip_count
    towns = sorted(TOWNS, key=lambda town: values[town])  # Plotly 由下往上畫，所以由少到多
    labels = [f"{values[town]:.1f}" if metric == METRIC_RATE else str(values[town]) for town in towns]
    hovers = []
    for town in towns:
        text = f"{town}：{counts[town]['trip_count']} 班，每千人 {get_rate(town, counts[town]['trip_count']):.1f} 班"
        if counts[town]["untimed_count"]:
            text += f"<br>另有 {counts[town]['untimed_count']} 班缺少時刻，未計入"
        hovers.append(text)
    figure = go.Figure(
        go.Bar(
            x=[values[town] for town in towns], y=towns, orientation="h",
            text=labels, textposition="outside", cliponaxis=False,
            textfont={"color": "#222"}, hovertext=hovers, hoverinfo="text",
            marker={"color": [HEART_COLOR if town in selected else BAR_COLOR for town in towns]},
        )
    )
    figure.update_xaxes(visible=False, fixedrange=True)
    figure.update_yaxes(fixedrange=True, tickfont={"size": 13, "color": "#222"}, dtick=1)
    figure.update_layout(
        autosize=True, height=620, bargap=0.35, margin={"l": 60, "r": 36, "t": 0, "b": 0},
        plot_bgcolor="white", dragmode=False, showlegend=False,
    )
    return figure


def describe_untimed(counts):
    """列出有班次缺少時刻的鄉鎮市，班次多的排前面；都沒有時回傳空字串。"""
    rows = [row for row in counts.values() if row["untimed_count"]]
    rows.sort(key=lambda row: -row["untimed_count"])
    return "、".join(f"{row['town']} {row['untimed_count']} 班" for row in rows)


def get_heart_status(trips, next_trips, now, untimed_count=0):
    """依現在時間判斷心跳狀態，回傳（是否跳動, 說明文字）。"""
    if not trips:
        return False, "今天沒有班次"
    if now < trips[0]["time"]:
        return False, f"首班 {format_trip_time(trips[0])}"
    if now <= trips[-1]["time"]:
        return True, "還有車"
    if untimed_count:
        # 缺少時刻的班次可能更晚，不能說已經沒有車
        return False, "可能還有車"
    if next_trips:
        return False, f"明天 {format_trip_time(next_trips[0])}"
    return False, "今天已無車"


def get_heart_style(rate, beating):
    """愛心的顏色與跳動速度。rate 是每千人班次。"""
    style = {"color": HEART_COLOR if beating else REST_COLOR}
    if beating:
        style["animation"] = f"town-heartbeat {60 / (rate * BEATS_PER_RATE):.2f}s ease-in-out infinite"
    return style


@solara.component
def TownHeart(town, trips, beating, status):
    """一個鄉鎮市的愛心與數字。每千人班次越多，愛心跳得越快。"""
    rate = get_rate(town, len(trips))
    style = get_heart_style(rate, beating)
    with solara.Column(gap="0px", align="center", style={"flex": "1 1 0", "min-width": "0", "text-align": "center"}):
        solara.Div(children=["♥"], classes=["town-heart"], style=style)
        solara.Text(town, style={"font-weight": "bold"})
        solara.Text(f"{len(trips)} 班", style={"font-size": "24px", "font-weight": "bold"})
        solara.Text(f"每千人 {rate:.1f} 班")
        if trips:
            solara.Text(f"最晚 {format_trip_time(trips[-1])}")
        if status:
            solara.Text(status, style={"font-size": "14px"})


@solara.component
def HeartList(trips_by_town, counts, now, expired, layout):
    """依序放上各鄉鎮市的愛心。layout 是排列方式的 CSS 名稱：heart-row 或 heart-grid。"""
    tomorrow = now.date() + timedelta(days=1)
    # 容器要放在這個元件裡；放在外面的話，Solara 會再包一層，愛心就會排成一直行
    with solara.Div(classes=[layout]):
        for town, trips in trips_by_town.items():
            next_trips = timetable.list_town_trips(town, tomorrow)
            beating, status = get_heart_status(trips, next_trips, now, counts[town]["untimed_count"])
            if expired:
                # 班表過期後，不再判斷現在有沒有車
                beating, status = False, ""
            TownHeart(town, trips, beating, status)


@solara.component
def HeartOverview(trips_by_town, counts, now, expired):
    """還沒選擇鄉鎮市時，用格子列出全縣的愛心。"""
    solara.Text("下面是全縣 26 個鄉鎮市。選擇 1 到 3 個，可以看 24 小時心電圖。")
    HeartList(trips_by_town, counts, now, expired, layout="heart-grid")


@solara.component
def HeartComparison(trips_by_town, counts, now, expired):
    """並列選定鄉鎮市的愛心、心電圖與最晚一班。"""
    HeartList(trips_by_town, counts, now, expired, layout="heart-row")

    HeartbeatChart(trips_by_town, now)
    solara.Text("每一次跳動是一班車，平的地方就是沒有車。同一分鐘的班次會疊在一起。點選跳動可以看路線。")

    for town, trips in trips_by_town.items():
        if trips:
            last = trips[-1]
            solara.Text(f"{town}最晚一班：{format_trip_time(last)}，{last['sub_route_name']} 往{last['destination']}")
        untimed = counts[town]["untimed_count"]
        if untimed:
            solara.Text(f"{town}另有 {untimed} 班車缺少時刻，未計入；實際最晚一班可能更晚。")


@solara.component
def TownRanking(counts, metric, on_metric, selected, today):
    """26 個鄉鎮市的班次長條圖。"""
    solara.Text("全縣 26 個鄉鎮市比較", classes=["card-title"])
    solara.ToggleButtonsSingle(value=metric, values=[METRIC_RATE, METRIC_COUNT], on_value=on_metric)
    figure = make_ranking_figure(counts, metric, selected)
    Chart(figure, dependencies=[today, metric, selected])
    if selected:
        solara.Text("橘色是正在比較的鄉鎮市。")
    untimed = describe_untimed(counts)
    if untimed:
        solara.Text(f"有些班次缺少時刻，沒有計入，實際班次可能更多：{untimed}。")


@solara.component
def TownHeartbeats(now, data_date, expired, on_refresh):
    """鄉鎮心跳：列出全縣或比較選定鄉鎮市的班次，並畫出全縣排名的長條圖。"""
    towns, set_towns = solara.use_state([])
    metric, set_metric = solara.use_state(METRIC_RATE)
    today = now.date()
    trips_by_town = {town: timetable.list_town_trips(town, today) for town in towns or TOWNS}
    # 沒有任何班次的鄉鎮市不會出現在查詢結果，要補上 0
    counts = {town: {"town": town, "trip_count": 0, "untimed_count": 0} for town in TOWNS}
    counts.update({row["town"]: row for row in timetable.list_town_counts(today)})

    def choose_towns(values):
        # 超過上限時，保留最後選的幾個
        set_towns(values[-MAX_HEART_TOWNS:])

    # 沒有要倒數，只借用它每分鐘更新一次「現在」；頁面關閉就停止
    Countdown(
        next_ms=None, next_estimated=False, last_ms=None, last_estimated=False,
        event_refresh=lambda *_: on_refresh(),
    )
    solara.Style(HEART_CSS)
    # 手機上由上往下排；電腦上左邊是全縣或選定的鄉鎮市，右邊是全縣排名
    with solara.Div(classes=["two-columns", "heart-layout"]):
        with solara.Column(classes=["card"]):
            solara.Text("今天，每個鄉鎮市的心跳有多快？", classes=["card-title"])
            solara.Text(
                f"{today.month}/{today.day}（{WEEKDAYS[today.weekday()]}）停靠各鄉鎮市的班次。"
                "依人口換算，每千人的班次越多，心跳得越快。"
            )
            if timetable.has_suspension(today):
                solara.Warning("適逢國定假日或停駛日，已扣除停駛的班次，請以業者公告為準。")
            solara.SelectMultiple(
                f"選擇要比較的鄉鎮市（最多 {MAX_HEART_TOWNS} 個）", values=towns, all_values=TOWNS, on_value=choose_towns,
            )
            if towns:
                HeartComparison(trips_by_town, counts, now, expired)
            else:
                HeartOverview(trips_by_town, counts, now, expired)
        with solara.Column(classes=["card"]):
            TownRanking(counts, metric, set_metric, towns, today)

    with solara.Column(classes=["card"]):
        solara.Text(
            f"依班表計算，不是即時資料｜TDX｜班表日期：{data_date}｜人口為 2025 年 12 月底",
            classes=["note"],
        )


def get_town_values(today):
    """算出 26 個鄉鎮市要顯示與排名的數字，回傳 {鄉鎮市: {項目: 數字}}。"""
    counts = {row["town"]: row["trip_count"] for row in timetable.list_town_counts(today)}
    areas = {(row["town"], row["period"]): row["covered_ratio"] for row in timetable.list_service_areas(DAY_TYPES[0])}
    values = {}
    for town, profile in PROFILES.items():
        trip_count = counts.get(town, 0)  # 沒有任何班次的鄉鎮市不會出現在查詢結果
        values[town] = {
            **profile,
            "trips": trip_count,
            "trip_rate": get_rate(town, trip_count),
            "death_ratio": profile["deaths"] / profile["births"],
            "clinic_rate": profile["clinics"] / profile["population"] * 1000,
            "area_all_day": areas[(town, PERIODS[0])],
            "area_evening": areas[(town, PERIODS[1])],
        }
    return values


def describe_rank(values, town, name, words):
    """用白話寫出某個項目在全縣的位置，例如「全縣最低」「全縣第 4 低」。

    words 是比較用的一對字：「多少」「高低」「大小」。增減率用「增減」，
    只和同樣增加（或同樣減少）的鄉鎮市比較幅度。
    """
    number = values[town][name]
    others = [row[name] for row in values.values()]
    prefix = ""
    if words == "增減":
        prefix = "減幅" if number < 0 else "增幅"
        others = [abs(other) for other in others if (other < 0) == (number < 0)]
        number = abs(number)
        words = "大小"

    from_top = sum(other > number for other in others) + 1
    from_bottom = sum(other < number for other in others) + 1
    # 從比較近的一端數起，讀者不必自己換算。
    # 人口增加的鄉鎮市很少，寫「增幅最小」會讓人誤會，所以增幅一律從最大的數起
    if from_top <= from_bottom or prefix == "增幅":
        place, word = from_top, words[0]
    else:
        place, word = from_bottom, words[1]
    tied = "並列" if others.count(number) > 1 else ""
    if place == 1:
        return f"{prefix}全縣{tied}最{word}"
    # 前三分之一與後三分之一以外的，算是居中
    middle = "居中，" if place > len(others) / 3 and prefix != "增幅" else ""
    return f"{prefix}全縣{middle}{tied}第 {place} {word}"


def get_rank_class(rank):
    """名次小框的樣式，全縣最高或最低時用醒目的顏色。"""
    return "rank-badge rank-extreme" if "最" in rank else "rank-badge"


def format_change(change):
    """增減率，減少用負號，增加用加號。"""
    return f"{change:+.1%}".replace("-", "−")


def describe_weight(change):
    """把 5 年人口增減寫成體重變化。"""
    verb = "瘦了" if change < 0 else "胖了"
    return f"5 年{verb} {abs(change):.1%}"


def make_summary(values, town):
    """病歷摘要：用三句話寫出人口、新生兒與入夜後的公車。每個鄉鎮市都寫同樣三項，只陳述數字。"""
    row = values[town]
    change = row["population_change"]
    verb = "少了" if change < 0 else "多了"
    return [
        ("人口", f"5 年{verb} {abs(change):.1%}，{describe_rank(values, town, 'population_change', '增減')}。"),
        (
            "新生兒",
            f"每出生 1 人，有 {row['death_ratio']:.1f} 人過世，"
            f"比例{describe_rank(values, town, 'death_ratio', '高低')}。",
        ),
        (
            "天黑以後",
            f"平日晚上 7 點後，有 {row['area_evening']:.1%} 的土地在有車的站牌 500 公尺內，"
            f"{describe_rank(values, town, 'area_evening', '高低')}。",
        ),
    ]


# 鄉鎮病歷的各個段落。每一項是：名稱、把數字寫成文字的函式、比較用的欄位、比較用的一對字。
# 不和全縣比較的項目，後兩個寫 None
PROFILE_SECTIONS = {
    "天黑以後": [
        ("公車服務範圍，平日全天", lambda row: f"{row['area_all_day']:.1%}", None, None),
        ("公車服務範圍，平日 19:00 後", lambda row: f"{row['area_evening']:.1%}", "area_evening", "高低"),
        ("登記平日夜診的診所", lambda row: f"{row['evening_clinics']} 家", "evening_clinics", "多少"),
    ],
    "新生與告別": [
        ("一年出生", lambda row: f"{row['births']:,} 人", None, None),
        ("一年死亡", lambda row: f"{row['deaths']:,} 人", None, None),
        ("每迎來 1 個新生兒，送走", lambda row: f"{row['death_ratio']:.1f} 人", "death_ratio", "多少"),
    ],
    "童年": [
        ("0–5 歲人口 5 年增減", lambda row: format_change(row["young_change"]), "young_change", "增減"),
        ("國小學生 5 年增減", lambda row: format_change(row["student_change"]), "student_change", "增減"),
        ("有學生的國小", lambda row: f"{row['schools']} 所", None, None),
    ],
}
# 次要的資料，放在最後
BASIC_ROWS = [
    ("診所", lambda row: f"{row['clinics']} 家", None, None),
    ("每千人診所", lambda row: f"{row['clinic_rate']:.2f} 家", "clinic_rate", "多少"),
    ("牙醫診所", lambda row: f"{row['dental_clinics']} 家", None, None),
    ("消防分隊", lambda row: f"{row['fire_stations']} 個", None, None),
    ("派出所（含分駐所）", lambda row: f"{row['police_stations']} 個", None, None),
]
HEART_ROWS = [
    ("今天的班次", lambda row: f"{row['trips']} 班", None, None),
    ("每千人班次", lambda row: f"{row['trip_rate']:.1f} 班", "trip_rate", "多少"),
]


@solara.component
def ProfileSummary(values, town):
    """病歷摘要，放在最上面，讓讀者先看到重點。"""
    with solara.Div(classes=["profile-summary"]):
        solara.Text("病歷摘要", style={"font-weight": "bold"})
        for title, sentence in make_summary(values, town):
            with solara.Div():
                solara.Text(f"{title}：", style={"font-weight": "bold"})
                solara.Text(sentence)


@solara.component
def ProfileTable(rows, values, town, compare):
    """一個段落的表格：項目與全縣位置、選定的鄉鎮市、對照的鄉鎮市。"""
    # 數字欄固定寬度，各段落的表格才會對齊
    number_style = "width: 84px; text-align: right; white-space: nowrap; padding: 6px 0; vertical-align: top;"
    towns = [town] + ([compare] if compare else [])

    header = [solara.v.Html(tag="th", children=["項目"], style_="text-align: left; font-weight: normal;")]
    for name in towns:
        header.append(solara.v.Html(tag="th", children=[name], style_=number_style))
    lines = [solara.v.Html(tag="tr", children=header)]

    for label, format_value, rank_name, words in rows:
        title = [label]
        if rank_name:
            rank = describe_rank(values, town, rank_name, words)
            # 外面包一層 div，小框才會排在項目名稱的下一行
            badge = solara.v.Html(tag="span", children=[rank], class_=get_rank_class(rank))
            title.append(solara.v.Html(tag="div", children=[badge]))
        cells = [solara.v.Html(tag="td", children=title, style_="padding: 6px 0;")]
        for name in towns:
            weight = "font-weight: bold; font-size: 18px;" if name == town else "color: #555;"
            cells.append(solara.v.Html(tag="td", children=[format_value(values[name])], style_=number_style + weight))
        lines.append(solara.v.Html(tag="tr", children=cells, style_="border-top: 1px solid #ddd;"))
    solara.v.Html(tag="table", children=lines, style_="width: 100%; table-layout: fixed; border-collapse: collapse;")


@solara.component
def ProfileHeart(town, trips, untimed_count, now):
    """鄉鎮病歷的心電圖與最晚一班。"""
    HeartbeatChart({town: trips}, now, height=170)
    if trips:
        last = trips[-1]
        solara.Text(f"最晚一班：{format_trip_time(last)}，{last['sub_route_name']} 往{last['destination']}")
    else:
        solara.Text("今天沒有班次。")
    if untimed_count:
        solara.Text(f"另有 {untimed_count} 班車缺少時刻，未計入；實際最晚一班可能更晚。")


@solara.component
def TownProfile(now, data_date, expired, first_town, on_find_bus, on_refresh):
    """鄉鎮病歷：一個鄉鎮市的人口、班次、學校與夜間服務，可和另一個鄉鎮市對照。"""
    town, set_town = solara.use_state(first_town or DEFAULT_PROFILE_TOWN)
    chosen, set_chosen = solara.use_state(NO_COMPARE)
    # 選到同一個鄉鎮市時不對照
    compare = None if chosen in (NO_COMPARE, town) else chosen
    today = now.date()
    values = get_town_values(today)
    row = values[town]
    trips = timetable.list_town_trips(town, today)
    untimed = {item["town"]: item["untimed_count"] for item in timetable.list_town_counts(today)}.get(town, 0)
    beating, _ = get_heart_status(trips, [], now, untimed)

    # 沒有要倒數，只借用它每分鐘更新一次「現在」；頁面關閉就停止
    Countdown(
        next_ms=None, next_estimated=False, last_ms=None, last_estimated=False,
        event_refresh=lambda *_: on_refresh(),
    )
    solara.Style(HEART_CSS)
    # 手機上由上往下排；電腦上左邊是基本資料，右邊是各段落的表格
    with solara.Div(classes=["two-columns", "profile-layout"]):
        with solara.Column(classes=["card", "area-summary"]):
            solara.Text("這個鄉鎮市，過得怎麼樣？", classes=["card-title"])
            solara.Select("選擇鄉鎮市", values=TOWNS, value=town, on_value=set_town)
            solara.Select("和其他鄉鎮市對照（可不選）", values=[NO_COMPARE] + TOWNS, value=chosen, on_value=set_chosen)

            with solara.Div(style={"display": "flex", "gap": "12px", "align-items": "center"}):
                # 班表過期後，不再判斷現在有沒有車
                heart_style = get_heart_style(row["trip_rate"], beating and not expired)
                solara.Div(children=["♥"], classes=["town-heart"], style=heart_style)
                with solara.Column(gap="0px"):
                    solara.Text(f"{town}　{row['median_age']:.1f} 歲", style={"font-size": "24px", "font-weight": "bold"})
                    solara.Text(f"{row['population']:,} 人，{describe_weight(row['population_change'])}")
            weight_note = "「瘦了」指人口減少" if row["population_change"] < 0 else "「胖了」指人口增加"
            solara.Text(
                f"歲數是年齡中位數，{describe_rank(values, town, 'median_age', '高低')}；{weight_note}。",
                style={"font-size": "13px", "color": "#666"},
            )
            ProfileSummary(values, town)
            if compare:
                other = values[compare]
                solara.Text(
                    f"對照：{compare} {other['median_age']:.1f} 歲，{other['population']:,} 人，"
                    f"{describe_weight(other['population_change'])}"
                )
            solara.Button(f"查{town}的今晚末班車", classes=["main-button"], on_click=lambda: on_find_bus(town))
        with solara.Column(classes=["card", "area-heart"]):
            solara.Text("心跳", classes=["card-title"])
            if timetable.has_suspension(today):
                solara.Warning("適逢國定假日或停駛日，已扣除停駛的班次，請以業者公告為準。")
            ProfileHeart(town, trips, untimed, now)
            ProfileTable(HEART_ROWS, values, town, compare)
            solara.Text(f"班次與服務範圍依班表計算，不是即時資料｜班表日期：{data_date}")
        with solara.Div(classes=["sections", "area-sections"]):
            for title, rows in PROFILE_SECTIONS.items():
                with solara.Column(classes=["card"]):
                    solara.Text(title, classes=["card-title"])
                    ProfileTable(rows, values, town, compare)
                    if title == "童年":
                        if row["schools"] != row["schools_before"]:
                            solara.Text(f"{town}有學生的國小，5 年前是 {row['schools_before']} 所。")
                        if town in SCHOOL_NOTES:
                            solara.Text(SCHOOL_NOTES[town])
                    if title == "天黑以後" and town in POLICE_NOTES:
                        solara.Text(f"{POLICE_NOTES[town]}自 2026 年 8 月 1 日起，每日午夜至上午 8 時不駐警，仍可撥 110。")
            with solara.Column(classes=["card"]):
                solara.Text("基本資料", classes=["card-title"])
                ProfileTable(BASIC_ROWS, values, town, compare)

    with solara.Column(classes=["card"]):
        solara.Text(
            f"各機關公開資料｜人口為 2025 年 12 月底、學校為 114 學年、診所為 {row['clinic_date']} 下載",
            classes=["note"],
        )


def get_night_start(now):
    """現在這一晚從哪個時刻算起：最近一次的凌晨 3 點。"""
    start = now.replace(hour=NIGHT_END_HOUR, minute=0, second=0, microsecond=0)
    if now < start:
        start -= timedelta(days=1)
    return start


def list_night_trips(town, now):
    """列出現在這一晚的班次：從凌晨 3 點到隔天凌晨 3 點。"""
    start = get_night_start(now)
    end = start + timedelta(days=1)
    trips = timetable.list_town_trips(town, start.date()) + timetable.list_town_trips(town, end.date())
    return [trip for trip in trips if start <= trip["time"] < end]


def may_still_run(stop, night, now):
    """缺少時刻的班次現在是否可能還沒開完。stop 是 timetable.list_untimed_stops() 的一列。"""
    if stop["start_time"] is None:
        return True
    hour, minute = stop["start_time"].split(":")[:2]
    return now <= timetable.to_datetime(night, int(hour) * 60 + int(minute)) + LONGEST_TRIP


def find_live_buses(rows, stops_by_town, now):
    """從即時到站找出還有車要來的鄉鎮市，回傳 {鄉鎮市: 說明文字}。

    只用來確認「有車」；查不到時不能說沒有車，所以不會出現在結果裡。
    """
    found = {}
    for town, stops in stops_by_town.items():
        arrivals = [item for item in live.find_arrivals(rows, stops) if item["arrival"] and item["arrival"] >= now]
        if arrivals:
            clock = arrivals[0]["arrival"].astimezone(timetable.TAIWAN_TIME)
            found[town] = f"即時資料：{arrivals[0]['sub_route_name']} 約 {clock:%H:%M} 到站"
    return found


def describe_live_check(data, live_buses, now):
    """說明虛線框的即時查詢結果。data 是 None 時表示還在查。"""
    if data is None:
        return "正在用 TDX 即時到站確認虛線框的鄉鎮市…"
    if not is_usable_for_alert(data, now):
        return "目前沒有可用的即時資料，虛線框的鄉鎮市無法確認。"
    source = f"TDX 公路客運預估到站，{data['kind']}，資料時間 {data['fetched_at']:%H:%M}"
    if live_buses:
        return f"{'、'.join(live_buses)}依即時資料還有車（{source}）。"
    return f"即時資料沒有查到虛線框鄉鎮市的車，但不代表沒有車（{source}）。"


def get_town_light(trips, now, untimed=False):
    """判斷一個鄉鎮市的燈，回傳（狀態, 說明文字）。trips 是 list_night_trips() 的結果。

    untimed 表示有缺少時刻的班次可能還沒開完。
    """
    if trips and now < trips[0]["time"]:
        return LIGHT_OFF, f"首班 {format_trip_time(trips[0])}"
    if trips and now <= trips[-1]["time"]:
        return LIGHT_ON, f"最晚一班 {format_trip_time(trips[-1])}"
    if untimed:
        # 缺少時刻的班次可能更晚，不能說已經沒有車
        return LIGHT_UNSURE, "有班次缺少時刻"
    if trips:
        return LIGHT_OFF, f"最晚一班 {format_trip_time(trips[-1])} 已開走"
    return LIGHT_OFF, "沒有班次"


def make_night_map(lights, height):
    """畫出彰化縣的夜間地圖。lights 是各鄉鎮市的（狀態, 說明文字）。"""
    figure = go.Figure()
    for feature in list_features("鄉鎮界")["features"]:
        town = feature["properties"]["town"]
        light = lights[town][0]
        lons, lats = get_outline(feature["geometry"])
        line = {"color": "#5b6472", "width": 1}
        if light == LIGHT_UNSURE:
            line = {"color": "#f2b544", "width": 1.5, "dash": "dot"}
        figure.add_trace(
            go.Scatter(
                x=lons, y=lats, mode="lines", fill="toself", fillcolor=LIGHT_FILLS[light],
                line=line, name=town, hoverinfo="skip",
            )
        )
    centers = [get_town_center(town) for town in lights]
    figure.add_trace(
        go.Scatter(
            x=[lon for lon, _ in centers], y=[lat for _, lat in centers], mode="text",
            text=[f"<b>{town[:-1]}</b>" for town in lights],
            textfont={"size": 12, "color": [LIGHT_TEXTS[light] for light, _ in lights.values()]},
            customdata=[f"{town}：{light}<br>{note}" for town, (light, note) in lights.items()],
            hovertemplate="%{customdata}<extra></extra>", name="鄉鎮市名稱",
        )
    )
    middle_lat = sum(lat for _, lat in centers) / len(centers)
    figure.update_xaxes(visible=False)
    figure.update_yaxes(visible=False, scaleanchor="x", scaleratio=1 / math.cos(math.radians(middle_lat)))
    figure.update_layout(
        autosize=True, height=height, margin={"l": 8, "r": 8, "t": 8, "b": 8},
        plot_bgcolor=NIGHT_COLOR, paper_bgcolor=NIGHT_COLOR, showlegend=False,
        # 關閉拖曳，手機上滑過地圖時才能繼續捲動頁面
        dragmode=False,
    )
    return figure


@solara.component
def NightMap(now, is_snapshot, screen_width, on_refresh):
    """還沒選好站牌時顯示的地圖：還有車的鄉鎮市亮著，沒有車的暗掉。"""
    # 滑桿選的格數，None 是跟著現在時間走
    chosen_step, set_chosen_step = solara.use_state(None)
    start = get_night_start(now)
    night = start.date()
    # 同一晚的班次只查一次，拖動滑桿時不必重查
    trips_by_town = solara.use_memo(
        lambda: {town: list_night_trips(town, now) for town in TOWNS}, dependencies=[night],
    )
    untimed_stops = solara.use_memo(lambda: timetable.list_untimed_stops(night), dependencies=[night])
    now_step = int((now - start) / timedelta(minutes=SLIDER_MINUTES))
    shown_time = now
    if chosen_step is not None:
        shown_time = start + timedelta(minutes=chosen_step * SLIDER_MINUTES)
    possible_stops = [stop for stop in untimed_stops if may_still_run(stop, night, shown_time)]
    untimed_towns = {stop["town"] for stop in possible_stops}
    lights = {
        town: get_town_light(trips, shown_time, town in untimed_towns) for town, trips in trips_by_town.items()
    }
    scheduled_on = [town for town, (light, _) in lights.items() if light == LIGHT_ON]

    # 班表無法確定的鄉鎮市，才用即時資料確認。滑桿選的時刻與快照都不是現在，不查，節省 TDX 額度
    stops_to_check = {}
    if chosen_step is None and not is_snapshot and live.is_live_enabled():
        for stop in possible_stops:
            if lights[stop["town"]][0] == LIGHT_UNSURE and live.is_covered(stop["sub_route_uid"]):
                stops_to_check.setdefault(stop["town"], []).append(stop)
    systems = live.list_systems([stop for stops in stops_to_check.values() for stop in stops])
    task = solara.lab.use_task(
        lambda: live.get_live_data(False, systems) if systems else None,
        dependencies=[now, systems], raise_error=False,
    )
    # 更新時先保留上一次的結果，地圖才不會每分鐘閃一下
    data = task.value or task.latest
    live_buses = {}
    if stops_to_check and is_usable_for_alert(data, now):
        live_buses = find_live_buses(data["rows"], stops_to_check, now)
    lights.update({town: (LIGHT_ON, note) for town, note in live_buses.items()})
    towns_on = [town for town, (light, _) in lights.items() if light == LIGHT_ON]
    unsure_count = sum(light == LIGHT_UNSURE for light, _ in lights.values())

    # 沒有要倒數，只借用它每分鐘更新一次「現在」；頁面關閉就停止
    Countdown(
        next_ms=None, next_estimated=False, last_ms=None, last_estimated=False,
        event_refresh=lambda *_: on_refresh(),
    )
    if chosen_step is not None:
        day_name = "隔天" if shown_time.date() > night else "假設是"
        moment = f"{day_name} {shown_time:%H:%M}"
    elif is_snapshot:
        moment = f"快照錄製當時（{now:%m/%d %H:%M}）"
    else:
        moment = f"現在 {now:%H:%M}"
    solara.Text(f"{moment}，{len(towns_on)} 個鄉鎮市還亮著", classes=["card-title"])
    text = f"亮的還有車，暗的沒有車（{len(TOWNS) - len(towns_on)} 個）。"
    if len(towns_on) == len(TOWNS):
        text = "全縣都還有車，入夜後會一個一個暗下來。"
    if unsure_count:
        text += f"其中 {unsure_count} 個有虛線框，表示有班次缺少時刻，可能還有車。"
    # 滑桿上方的文字固定行數，拖動時滑桿才不會上下跳；行數會變的說明放在滑桿下面
    if scheduled_on:
        first = min(scheduled_on, key=lambda town: trips_by_town[town][-1]["time"])
        solara.Text(f"下一個熄燈：{first}，最晚一班 {format_trip_time(trips_by_town[first][-1])}")
    elif towns_on:
        solara.Text("依班表都已熄燈，亮著的是即時資料查到有車")
    else:
        solara.Text("沒有亮著的鄉鎮市")
    if timetable.has_suspension(night):
        solara.Warning("適逢國定假日或停駛日，已扣除停駛的班次，請以業者公告為準。")
    height = MAP_HEIGHT if screen_width >= WIDE_SCREEN else NIGHT_MAP_HEIGHT
    if screen_width:
        Chart(make_night_map(lights, height), dependencies=[lights, height])
    else:
        # 剛開網頁時版面還沒排好，太早畫會量到錯的寬度，地圖右邊會被切掉。先用同高度的色塊佔位
        solara.Div(style={"height": f"{height}px", "background": NIGHT_COLOR})
    solara.Text(f"拖動滑桿，看鄉鎮市幾點熄燈（凌晨 {NIGHT_END_HOUR} 點到隔天凌晨 {NIGHT_END_HOUR} 點）")
    solara.SliderInt(
        "時間", value=now_step if chosen_step is None else chosen_step, min=0, max=SLIDER_STEPS - 1,
        on_value=set_chosen_step, thumb_label=False,
    )
    if chosen_step is not None:
        back_label = "回到錄製時間" if is_snapshot else "回到現在"
        solara.Button(back_label, classes=["main-button"], on_click=lambda: set_chosen_step(None))
    solara.Text(text)
    if stops_to_check:
        if task.error:
            solara.Text("即時資料發生錯誤，虛線框的鄉鎮市無法確認。", classes=["note"])
        else:
            solara.Text(describe_live_check(data, live_buses, now), classes=["note"])
    solara.Text(
        "地圖依班表計算｜TDX。亮著只表示還有班次停靠，不一定能載您回家；"
        "選好鄉鎮市與站牌後，這裡會顯示您的下一班車與末班車。",
        classes=["note"],
    )


@solara.component
def ExpiredNotice(expired):
    """班表過期時提醒使用者。資料日期寫在「資料來源」頁。"""
    if expired:
        solara.Error(
            f"班表已過期（資料超過 {timetable.MAX_DATA_AGE_DAYS} 天），已停止倒數。"
            "以下時刻僅供參考，請向業者確認。"
        )


@solara.component
def SourcePage(data_date, back_to, on_back):
    """資料來源：各項資料的來源、時間與授權。back_to 是進來之前的頁面。"""
    # 各鄉鎮市的診所資料是同一天下載的，取第一筆的日期
    clinic_date = next(iter(PROFILES.values()))["clinic_date"]
    with solara.Row(classes=["clear"]):
        solara.Button(f"回到「{back_to}」", classes=["main-button"], on_click=on_back)
    with solara.Div(classes=["sections"]):
        for title, text in SOURCES.items():
            with solara.Column(classes=["card"]):
                solara.Text(title, classes=["card-title"])
                solara.Markdown(text.format(data_date=data_date, clinic_date=clinic_date))


@solara.component
def LimitsPage(back_to, on_back):
    """使用限制：每個頁面一張卡片，進來之前的頁面（back_to）排在最前面。"""
    views = [back_to] + [view for view in PAGE_LIMITS if view != back_to]
    with solara.Row(classes=["clear"]):
        solara.Button(f"回到「{back_to}」", classes=["main-button"], on_click=on_back)
    with solara.Div(classes=["sections"]):
        for view in views:
            with solara.Column(classes=["card"]):
                solara.Text(view, classes=["card-title"])
                solara.Markdown(PAGE_LIMITS[view])


@solara.component
def Page():
    town, set_town = solara.use_state(None)
    home, set_home = solara.use_state(None)
    origin, set_origin = solara.use_state(None)
    view, set_view = solara.use_state(VIEW_HOME)
    # 進入「資料來源」或「使用限制」之前的頁面，按「回到」時使用
    last_view, set_last_view = solara.use_state(VIEW_HOME)
    # False 是不看快照，其他是 live.SNAPSHOT_RUNNING 或 live.SNAPSHOT_ENDED
    use_snapshot, set_use_snapshot = solara.use_state(False)
    # 一打開網頁就取得寬度，切換到地圖時才能直接用正確的高度畫，不必重畫
    screen_width, set_screen_width = solara.use_state(0)
    # 數字加 1 就會重新執行 Page，用新的時間再算一次
    _, set_refresh_count = solara.use_state(0)

    def refresh():
        set_refresh_count(lambda count: count + 1)

    def choose_town(value):
        set_town(value)
        set_home(None)
        set_origin(None)

    def choose_home(value):
        set_home(value)
        set_origin(None)

    def open_extra_page(extra_view):
        """進入「資料來源」或「使用限制」，並記住現在的頁面。"""
        set_last_view(view)
        set_view(extra_view)

    def choose_map_snapshot(value):
        set_use_snapshot(live.SNAPSHOT_RUNNING if value else False)

    def find_bus(value):
        choose_town(value)
        set_view(VIEW_HOME)

    now = timetable.get_taiwan_now()
    data_date = timetable.get_data_date()
    expired = timetable.is_expired(data_date, now.date())

    solara.Title("你的家鄉，今晚幾點斷線？")
    solara.Style(THEME_CSS + LAYOUT_CSS)
    with solara.Column(gap="0px", classes=["page"]):
        with solara.Column(gap="8px", classes=["hero"]):
            solara.Text("你的家鄉，今晚幾點斷線？", classes=["hero-title"])
            solara.Text("查詢彰化縣 26 個鄉鎮市的回家末班車。")
            ExpiredNotice(expired)
            solara.ToggleButtonsSingle(
                value=view, values=[VIEW_HOME, VIEW_HEART, VIEW_PROFILE, VIEW_MAP], on_value=set_view,
                classes=["view-buttons"],
            )
        ScreenWidth(event_loaded=set_screen_width, event_resized=set_screen_width)
        with solara.Column(gap="16px", classes=["page-body", "clear"]):
            if view == VIEW_MAP:
                # 公車位置只有傍晚的快照，所以地圖只分開或關
                ServiceMap(now, bool(use_snapshot), choose_map_snapshot, on_refresh=refresh, screen_width=screen_width)
            elif view == VIEW_HEART:
                TownHeartbeats(now, data_date, expired, on_refresh=refresh)
            elif view == VIEW_PROFILE:
                TownProfile(now, data_date, expired, town, on_find_bus=find_bus, on_refresh=refresh)
            elif view == VIEW_SOURCES:
                SourcePage(data_date, last_view, on_back=lambda: set_view(last_view))
            elif view == VIEW_LIMITS:
                LimitsPage(last_view, on_back=lambda: set_view(last_view))
            else:
                # 只有手動改看快照時，班表才回到錄製時間。連線失敗而自動改用快照時，
                # 使用者可能真的在等車，仍要用現在的時間
                snapshot_time = live.get_snapshot_time(use_snapshot) if use_snapshot else None
                query_time = snapshot_time or now
                # 手機上由上往下是選單、結果、傳給家人與提醒；電腦上結果在右邊，其他在左邊
                with solara.Div(classes=["two-columns", "home-layout"]):
                    with solara.Column(classes=["card", "area-controls"]):
                        solara.Text("今晚要回哪裡？", classes=["card-title"])
                        solara.Select("1. 家鄉在哪個鄉鎮市？", values=TOWNS, value=town, on_value=choose_town)
                        if town:
                            StopSelect(
                                "2. 在哪一站下車？", timetable.list_home_stops(town),
                                timetable.list_home_routes(town), home, choose_home,
                            )
                        if home:
                            StopSelect(
                                "3. 從哪一站出發？", timetable.list_origin_stops(home),
                                timetable.list_origin_routes(home), origin, set_origin,
                            )
                    with solara.Column(classes=["card", "area-results"]):
                        if origin:
                            LiveArrivals(origin, home, now, use_snapshot, set_use_snapshot)
                            result = timetable.find_buses(origin, home, query_time)
                            BusResult(
                                result, query_time, expired, on_refresh=refresh,
                                is_snapshot=snapshot_time is not None,
                            )
                        elif not expired:
                            NightMap(query_time, snapshot_time is not None, screen_width, on_refresh=refresh)
                        else:
                            # 班表過期後，不再判斷現在有沒有車
                            solara.Text("選好鄉鎮市與站牌後，這裡會顯示下一班車與末班車。", classes=["note"])
                    with solara.Column(classes=["card", "area-details"]):
                        if origin:
                            if snapshot_time:
                                solara.Text("改看快照時不能傳 LINE 給家人，避免傳出過去的時刻。", classes=["note"])
                            else:
                                # 換了站牌就重新選擇訊息與班次
                                FamilyMessage(origin, home, result, now, expired).key(f"{origin}|{home}")
                            ArrivalAlert(origin, home, use_snapshot).key(f"alert|{origin}|{home}")
                        solara.Markdown(HOME_NOTICE)
            if view not in (VIEW_SOURCES, VIEW_LIMITS):
                with solara.Row(justify="center", classes=["clear"]):
                    solara.Button("使用限制", text=True, on_click=lambda: open_extra_page(VIEW_LIMITS))
                    solara.Button("資料來源與授權", text=True, on_click=lambda: open_extra_page(VIEW_SOURCES))
            # 一開啟頁面就先準備 LIFF，要傳送時才不必等
            LineShare(liff_ids=LIFF_IDS, text="")
