"""查詢 TDX 公路客運與彰化縣市區公車的即時資料，管理全站共用的快取與快照模式。

App 只能透過以下兩個函式取得即時資料，不要在其他地方呼叫 TDX：
    get_live_data()      預估到站（N1），再用 find_arrivals() 挑出某個出發站的到站時間，
                         或用 find_approaching() 找出每輛車離家鄉站還有幾站
    get_vehicle_data()   車輛位置（A1），再用 find_vehicles() 挑出行駛中的車，
                         或用 find_tracks() 取得每輛車前後幾次的位置，讓光標連續移動
公路客運與市區公車是不同的 API，用 systems 指定要查哪一種，只查用得到的，節省 TDX 額度。
這裡沒有背景輪詢：有頁面呼叫這兩個函式，而且快取過期時，才會連網。

環境變數：
    LIVE_MODE            設成 live 才會呼叫 TDX；沒有設定或其他值都只讀快照
    TDX_CLIENT_ID        TDX 金鑰
    TDX_CLIENT_SECRET    TDX 金鑰

注意：即時資料缺漏不代表沒有車，不可用來取代班表的末班車判斷。
"""

import gzip
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from timetable import get_taiwan_now

SNAPSHOT_DIR = Path(__file__).resolve().parent / "data" / "snapshot"
SNAPSHOT_PATH = SNAPSHOT_DIR / "live_n1.json"
# 車輛位置可以連續錄好幾份，檔名是 live_a1_日期_時間.json，依檔名順序就是時間順序
VEHICLE_SNAPSHOT_PATTERN = "live_a1_*.json"
CITY_SNAPSHOT_PATH = SNAPSHOT_DIR / "live_city_n1.json"
# 晚上多數路線收班後錄的到站，只有公路客運
NIGHT_SNAPSHOT_PATH = SNAPSHOT_DIR / "live_n1_night.json"
CITY_VEHICLE_SNAPSHOT_PATTERN = "live_city_a1_*.json"

TOKEN_URL = (
    "https://tdx.transportdata.tw/auth/realms/TDXConnect"
    "/protocol/openid-connect/token"
)
LIVE_URL = (
    "https://tdx.transportdata.tw/api/basic/v2/Bus/EstimatedTimeOfArrival/InterCity"
)
VEHICLE_URL = (
    "https://tdx.transportdata.tw/api/basic/v2/Bus/RealTimeByFrequency/InterCity"
)
CITY_LIVE_URL = (
    "https://tdx.transportdata.tw/api/basic/v2/Bus/EstimatedTimeOfArrival/City/ChanghuaCounty"
)
CITY_VEHICLE_URL = (
    "https://tdx.transportdata.tw/api/basic/v2/Bus/RealTimeByFrequency/City/ChanghuaCounty"
)

# 兩種公車的名稱，會顯示在頁面上
INTERCITY = "公路客運"
CITY = "市區公車"

# 班表中的全部公路客運路線（tests/test_live.py 會檢查）
ROUTE_IDS = [
    "THB1621", "THB1630", "THB1652", "THB1806", "THB1828", "THB1829",
    "THB1830", "THB6290", "THB6673", "THB6700", "THB6701", "THB6702",
    "THB6704", "THB6705", "THB6706", "THB6707", "THB6708", "THB6709",
    "THB6710", "THB6712", "THB6713", "THB6714", "THB6715", "THB6716",
    "THB6735", "THB6736", "THB6737", "THB6738", "THB6743", "THB6881",
    "THB6882", "THB6900", "THB6901", "THB6902", "THB6903", "THB6904",
    "THB6906", "THB6907", "THB6911", "THB6912", "THB6914", "THB6915",
    "THB6916", "THB6917", "THB6918", "THB6919", "THB6923", "THB6924",
    "THB6925", "THB6927", "THB6928", "THB6933", "THB6934", "THB6936",
]

# 班表中的全部市區公車路線（tests/test_live.py 會檢查）
CITY_ROUTE_IDS = [
    "CHA0016", "CHA0465", "CHA0466", "CHA0501", "CHA0502", "CHA0625",
    "CHA0702", "CHA0703", "CHA0704", "CHA0717", "CHA0754", "CHA0778",
    "CHA0779", "CHA0801", "CHA0957", "CHA0958",
]

ALL_ROUTE_IDS = {INTERCITY: ROUTE_IDS, CITY: CITY_ROUTE_IDS}

# 只取回頁面用得到的欄位（2026-12-26 實測後刪減）
LIVE_COLUMNS = (
    "SubRouteUID,StopUID,EstimateTime,StopStatus,SrcTransTime,"
    "PlateNumb,StopSequence,StopCountDown"
)
# 市區公車沒有 SrcTransTime，改用系統算出預估時間的時刻 DataTime（2026-12-29 實測）
CITY_LIVE_COLUMNS = LIVE_COLUMNS.replace("SrcTransTime", "DataTime")
VEHICLE_COLUMNS = (
    "PlateNumb,SubRouteUID,BusPosition,Speed,Azimuth,DutyStatus,BusStatus,GPSTime"
)

# 勤務狀態 0 是還沒正式執勤，1 是已開始，2 是已完成（依 TDX 使用注意事項）。
# 2026-12-27 實測，1630 與 1652 的車在行駛中也一律回報 0，所以只排除 2
DUTY_FINISHED = 2

# 這些行車狀況不是在載客：5 加油、99 非營運、101 包車（依 TDX 規格檔）
NOT_IN_SERVICE = {5, 99, 101}

# TDX 會保留每輛車 2 小時內的最後位置，超過這個時間沒有回報的不畫
MAX_POSITION_AGE = timedelta(minutes=5)

# StopStatus 的意思，依 TDX 規格檔
STOP_STATUS = {
    0: "正常",
    1: "尚未發車",
    2: "交管不停靠",
    3: "末班車已過",
    4: "今日未營運",
}
STATUS_UNKNOWN = "沒有資料"

# 規格檔寫 $top 預設為 30，因此要明確指定。筆數達到上限時視為不完整
MAX_ROWS = 10000

# 快取有效時間。依專案規則至少 60 秒
CACHE_SECONDS = 60

# 記住最近幾次成功的結果，用來畫出車輛從哪裡開到哪裡
HISTORY_SIZE = 5

# 失敗後隔多久才能再試，避免一直重複呼叫
RETRY_SECONDS = 60

# 連線最多等幾秒
TIMEOUT_SECONDS = 10

# token 到期前 5 分鐘就換新的，避免剛好在使用時過期
TOKEN_MARGIN_SECONDS = 300

# get_live_data() 會回傳的四種資料種類，頁面要照實顯示
KIND_LIVE = "即時"
KIND_LAST_SUCCESS = "最近一次成功的資料"
KIND_SNAPSHOT = "快照"
KIND_NONE = "無即時資料"

# 展示用的兩種到站快照，也是頁面上的選項
SNAPSHOT_RUNNING = "有班次"
SNAPSHOT_ENDED = "沒有班次"


class LiveError(Exception):
    """查詢失敗。訊息會顯示在頁面上，不可包含金鑰或 token。"""

    def __init__(self, message, status=None):
        super().__init__(message)
        self.status = status


def describe_http_error(status):
    """把 HTTP 狀態碼轉成看得懂的說明。"""
    if status == 429:
        return "TDX 呼叫次數過多（HTTP 429）"
    if status in (400, 401, 403):
        return f"TDX 不接受這次查詢，可能是金鑰或額度問題（HTTP {status}）"
    return f"TDX 回應錯誤（HTTP {status}）"


def send_request(request):
    """送出一次請求，回傳解析後的 JSON。"""
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            body = response.read()
            is_gzip = response.headers.get("Content-Encoding") == "gzip"
    except urllib.error.HTTPError as error:
        raise LiveError(describe_http_error(error.code), error.code) from error
    except (OSError, http.client.HTTPException) as error:
        raise LiveError("無法連線到 TDX，或等候逾時") from error

    try:
        if is_gzip:
            body = gzip.decompress(body)
        return json.loads(body)
    except (OSError, EOFError, ValueError, zlib.error) as error:
        raise LiveError("TDX 回傳的內容無法解析") from error


def request_token():
    """用環境變數中的金鑰登入，回傳 token 與有效秒數。"""
    client_id = os.environ.get("TDX_CLIENT_ID", "")
    client_secret = os.environ.get("TDX_CLIENT_SECRET", "")
    if client_id == "" or client_secret == "":
        raise LiveError("伺服器沒有設定 TDX 金鑰")

    form = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }
    data = urllib.parse.urlencode(form).encode("utf-8")
    headers = {"Accept-Encoding": "gzip"}
    result = send_request(urllib.request.Request(TOKEN_URL, data=data, headers=headers))
    try:
        return result["access_token"], int(result["expires_in"])
    except (KeyError, TypeError, ValueError) as error:
        raise LiveError("TDX 登入服務的回應格式不正確") from error


def request_rows(token, address, columns, route_ids=ROUTE_IDS):
    """呼叫一次 TDX，取回指定路線的資料列。"""
    conditions = [f"RouteUID eq '{route_id}'" for route_id in route_ids]
    params = {
        "$select": columns,
        "$filter": " or ".join(conditions),
        "$top": MAX_ROWS,
        "$format": "JSON",
    }
    url = address + "?" + urllib.parse.urlencode(params, safe="$,")
    headers = {
        "Authorization": "Bearer " + token,
        "Accept-Encoding": "gzip",
    }
    rows = send_request(urllib.request.Request(url, headers=headers))
    if not isinstance(rows, list):
        raise LiveError("TDX 回傳的格式不是清單")
    if len(rows) >= MAX_ROWS:
        raise LiveError("TDX 回傳筆數達到上限，資料可能不完整")
    return rows


def request_live_rows(token):
    """呼叫一次 N1，取回公路客運的預估到站。"""
    return request_rows(token, LIVE_URL, LIVE_COLUMNS)


def request_vehicle_rows(token):
    """呼叫一次 A1，取回公路客運的車輛位置。"""
    return request_rows(token, VEHICLE_URL, VEHICLE_COLUMNS)


def request_city_live_rows(token):
    """呼叫一次 N1，取回市區公車的預估到站。"""
    return request_rows(token, CITY_LIVE_URL, CITY_LIVE_COLUMNS, CITY_ROUTE_IDS)


def request_city_vehicle_rows(token):
    """呼叫一次 A1，取回市區公車的車輛位置。"""
    return request_rows(token, CITY_VEHICLE_URL, VEHICLE_COLUMNS, CITY_ROUTE_IDS)


def make_result(kind, rows, fetched_at, message="", frames=None):
    """組成給頁面使用的結果。

    frames 是最近幾次的結果，由舊到新，每個都有 rows 與 fetched_at；沒有指定時只有這一次。
    """
    if frames is None:
        frames = [] if fetched_at is None else [{"rows": rows, "fetched_at": fetched_at}]
    return {
        "kind": kind,
        "rows": rows,
        "fetched_at": fetched_at,
        "message": message,
        "frames": frames,
    }


def load_snapshot(path):
    """讀取快照檔。檔案不存在或損壞時回傳「無即時資料」，不讓 App 停止。"""
    if not path.exists():
        return make_result(KIND_NONE, [], None, "沒有快照檔")
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        rows = content["rows"]
        fetched_at = datetime.fromisoformat(content["requested_at"])
    except (OSError, ValueError, KeyError, TypeError):
        return make_result(KIND_NONE, [], None, "快照檔無法讀取")
    if not isinstance(rows, list):
        return make_result(KIND_NONE, [], None, "快照檔無法讀取")
    return make_result(KIND_SNAPSHOT, rows, fetched_at)


def load_vehicle_snapshot(folder, pattern=VEHICLE_SNAPSHOT_PATTERN):
    """讀取資料夾中連續錄製的車輛位置，合成一份快照。讀不到的檔案直接略過。"""
    results = [load_snapshot(path) for path in sorted(folder.glob(pattern))]
    frames = [frame for result in results for frame in result["frames"]]
    if not frames:
        message = "快照檔無法讀取" if results else "沒有快照檔"
        return make_result(KIND_NONE, [], None, message)
    last = frames[-1]
    return make_result(KIND_SNAPSHOT, last["rows"], last["fetched_at"], frames=frames)


class TokenStore:
    """保管登入 TDX 得到的 token。各種即時資料共用一個，不必各自登入。"""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.token = None
        self.expires = 0

    def get(self):
        """token 還有效就重用，快到期才重新登入。"""
        with self.lock:
            if self.token is None or self.clock() >= self.expires:
                token, seconds = request_token()
                self.token = token
                self.expires = self.clock() + seconds - TOKEN_MARGIN_SECONDS
            return self.token

    def clear(self):
        """token 失效時呼叫，下次會重新登入。"""
        with self.lock:
            self.token = None


class LiveCache:
    """全站共用的即時資料快取。整個 App 每種資料只建立一個。"""

    def __init__(self, snapshot, clock=time.monotonic, request=request_live_rows, tokens=None):
        self.snapshot = snapshot
        # 快取過期時，用這個函式向 TDX 取得資料
        self.request = request
        # 用只會往前走的時鐘計算經過秒數；測試時可以換成假時鐘
        self.clock = clock
        # 同一時間只讓一個人查詢，其他人等他查完後直接用快取
        self.lock = threading.Lock()
        self.tokens = tokens or TokenStore(clock)
        self.last_success = None
        self.error_message = ""
        # 到這個時間之前都不再呼叫 TDX
        self.next_call = None

    def get(self):
        """取得資料。快取過期時才呼叫 TDX，失敗時改用替代資料。"""
        with self.lock:
            if self.next_call is None or self.clock() >= self.next_call:
                self.refresh()
            return self.choose_result()

    def refresh(self):
        """呼叫 TDX 一次，並記下結果與下次可以呼叫的時間。"""
        try:
            rows = self.request(self.tokens.get())
        except LiveError as error:
            if error.status == 401:
                self.tokens.clear()
            self.error_message = str(error)
            self.next_call = self.clock() + RETRY_SECONDS
            return
        fetched_at = get_taiwan_now()
        old_frames = self.last_success["frames"] if self.last_success else []
        frames = old_frames + [{"rows": rows, "fetched_at": fetched_at}]
        self.last_success = make_result(KIND_LIVE, rows, fetched_at, frames=frames[-HISTORY_SIZE:])
        self.error_message = ""
        self.next_call = self.clock() + CACHE_SECONDS

    def choose_result(self):
        """依序選擇：即時資料、最近一次成功的資料、快照。"""
        if self.error_message == "":
            return dict(self.last_success)
        if self.last_success is not None:
            result = dict(self.last_success)
            result["kind"] = KIND_LAST_SUCCESS
        else:
            result = dict(self.snapshot)
        result["message"] = self.error_message
        return result


# 伺服器啟動時建立一次，所有使用者共用；這時只讀快照檔，不會連網
_tokens = TokenStore()
_snapshot = load_snapshot(SNAPSHOT_PATH)
_cache = LiveCache(_snapshot, tokens=_tokens)
_night_snapshot = load_snapshot(NIGHT_SNAPSHOT_PATH)
_vehicle_snapshot = load_vehicle_snapshot(SNAPSHOT_DIR)
_vehicle_cache = LiveCache(_vehicle_snapshot, request=request_vehicle_rows, tokens=_tokens)
_city_snapshot = load_snapshot(CITY_SNAPSHOT_PATH)
_city_cache = LiveCache(_city_snapshot, request=request_city_live_rows, tokens=_tokens)
_city_vehicle_snapshot = load_vehicle_snapshot(SNAPSHOT_DIR, CITY_VEHICLE_SNAPSHOT_PATTERN)
_city_vehicle_cache = LiveCache(_city_vehicle_snapshot, request=request_city_vehicle_rows, tokens=_tokens)


def is_live_enabled():
    """環境變數是否允許呼叫 TDX。沒有設定時不呼叫，避免開發時消耗額度。"""
    return os.environ.get("LIVE_MODE", "").strip().lower() == "live"


def is_current(result):
    """是不是現在的資料，也就是即時或最近一次成功的資料。"""
    return result["kind"] in (KIND_LIVE, KIND_LAST_SUCCESS)


def choose_usable(results):
    """挑出可以放在一起的結果。快照不和現在的資料混用，太舊的也不和新的混用。"""
    current = {system: result for system, result in results.items() if is_current(result)}
    if not current:
        return {system: result for system, result in results.items() if result["kind"] == KIND_SNAPSHOT}
    newest = max(result["fetched_at"] for result in current.values())
    return {
        system: result for system, result in current.items()
        if newest - result["fetched_at"] <= MAX_POSITION_AGE
    }


def combine_frames(results):
    """把各種公車最近幾次的結果合起來，從最新的一次開始往前配對。"""
    count = max(len(result["frames"]) for result in results)
    frames = []
    for index in range(count, 0, -1):
        group = [result["frames"][-index] for result in results if len(result["frames"]) >= index]
        frames.append({
            "rows": [row for frame in group for row in frame["rows"]],
            "fetched_at": max(frame["fetched_at"] for frame in group),
        })
    return frames


def combine_results(results):
    """合併公路客運與市區公車的結果。results 是公車種類對應到各自的結果。

    資料種類與時間都採保守的寫法：有一種不是即時，就不寫即時；時間寫比較舊的。
    沒有用上的那一種，會在 message 說明。
    """
    if len(results) == 1:
        return next(iter(results.values()))
    usable = choose_usable(results)
    notes = []
    for system, result in results.items():
        reason = result["message"] or ("" if system in usable else "目前沒有可用的資料")
        if reason:
            notes.append(f"{system}：{reason}")
    message = "；".join(notes)
    if not usable:
        return make_result(KIND_NONE, [], None, message)
    chosen = list(usable.values())
    kinds = {result["kind"] for result in chosen}
    kind = KIND_LAST_SUCCESS if KIND_LAST_SUCCESS in kinds else chosen[0]["kind"]
    rows = [row for result in chosen for row in result["rows"]]
    fetched_at = min(result["fetched_at"] for result in chosen)
    return make_result(kind, rows, fetched_at, message, combine_frames(chosen))


def get_live_data(use_snapshot=False, systems=(INTERCITY,)):
    """取得即時資料或快照，給頁面使用。

    use_snapshot 是頁面上的開關，設為 True 或 SNAPSHOT_RUNNING 時一定讀傍晚的快照，
    設為 SNAPSHOT_ENDED 時讀晚上收班後的快照。
    環境變數沒有允許時，頁面也不能切換成即時資料。
    systems 是要查的公車種類，用 list_systems() 取得；沒有列出的不會呼叫 TDX。

    回傳 dict：
        kind          資料種類（KIND_LIVE 等四種），要顯示在頁面上
        rows          TDX 原始資料列；所有人共用，只能讀取，不要修改
        fetched_at    取得資料的臺灣時間；沒有資料時是 None
        message       失敗原因；正常時是空字串
        frames        最近幾次的結果，由舊到新，給 find_tracks() 使用

    kind 是 KIND_NONE 時，頁面只顯示班表。連線時可能要等幾秒。
    """
    if use_snapshot or not is_live_enabled():
        results = {INTERCITY: _snapshot, CITY: _city_snapshot}
        if use_snapshot == SNAPSHOT_ENDED:
            no_city = make_result(KIND_NONE, [], None, "收班後的快照沒有錄市區公車")
            results = {INTERCITY: _night_snapshot, CITY: no_city}
        return dict(combine_results({system: results[system] for system in systems}))
    caches = {INTERCITY: _cache, CITY: _city_cache}
    return combine_results({system: caches[system].get() for system in systems})


def get_snapshot_time(choice):
    """展示用快照的錄製時間。choice 是 SNAPSHOT_RUNNING 或 SNAPSHOT_ENDED，沒有快照檔時回傳 None。"""
    snapshot = _night_snapshot if choice == SNAPSHOT_ENDED else _snapshot
    return snapshot["fetched_at"]


def get_vehicle_data(use_snapshot=False, systems=(INTERCITY,)):
    """取得車輛位置或快照，給地圖使用。參數與回傳格式和 get_live_data() 相同。"""
    if use_snapshot or not is_live_enabled():
        results = {INTERCITY: _vehicle_snapshot, CITY: _city_vehicle_snapshot}
        return dict(combine_results({system: results[system] for system in systems}))
    caches = {INTERCITY: _vehicle_cache, CITY: _city_vehicle_cache}
    return combine_results({system: caches[system].get() for system in systems})


def find_system(sub_route_uid):
    """這條路線屬於哪一種公車，不在查詢範圍內時回傳 None。例如 THB6738A1 屬於 THB6738。"""
    for system, route_ids in ALL_ROUTE_IDS.items():
        if any(sub_route_uid.startswith(route_id) for route_id in route_ids):
            return system
    return None


def is_covered(sub_route_uid):
    """這條路線是否在即時資料的查詢範圍內。"""
    return find_system(sub_route_uid) is not None


def list_systems(routes):
    """列出這些路線用到哪幾種公車。routes 的每一項都要有 sub_route_uid。"""
    used = {find_system(route["sub_route_uid"]) for route in routes}
    return tuple(system for system in ALL_ROUTE_IDS if system in used)


def get_arrival_time(row):
    """算出預估到站的時刻，沒有預估時回傳 None。

    EstimateTime 是從業者送出資料起算的秒數：公路客運是 SrcTransTime，市區公車是 DataTime。
    換成時刻後，就不必再扣掉資料在路上花的時間。
    """
    if row.get("EstimateTime") is None:
        return None
    try:
        sent_at = datetime.fromisoformat(row.get("SrcTransTime") or row["DataTime"])
        return sent_at + timedelta(seconds=row["EstimateTime"])
    except (KeyError, TypeError, ValueError):
        return None


def find_arrivals(rows, routes):
    """從即時資料挑出各路線到出發站的狀態，快到站的排前面。

    rows 是 get_live_data() 的資料列，routes 是 timetable.list_direct_routes() 的結果。
    回傳的每個 dict：sub_route_name、operator、status、arrival（沒有預估時是 None）。
    """
    live_rows = {(row.get("SubRouteUID"), row.get("StopUID")): row for row in rows}
    found = {}
    for route in routes:
        row = live_rows.get((route["sub_route_uid"], route["stop_uid"]), {})
        item = {
            "sub_route_name": route["sub_route_name"],
            "operator": route["operator"],
            "status": STOP_STATUS.get(row.get("StopStatus"), STATUS_UNKNOWN),
            "arrival": get_arrival_time(row),
        }
        # 同一條路線可能對到好幾個同名站，只留最有用的一筆
        old = found.get(route["sub_route_name"])
        if old is None or sort_key(item) < sort_key(old):
            found[route["sub_route_name"]] = item
    return sorted(found.values(), key=sort_key)


def sort_key(item):
    """排序用：有預估時刻的依時刻排，其次是有狀態的，沒有資料的放最後。"""
    if item["arrival"] is not None:
        return (0, item["arrival"].timestamp(), item["sub_route_name"])
    if item["status"] != STATUS_UNKNOWN:
        return (1, 0, item["sub_route_name"])
    return (2, 0, item["sub_route_name"])


def find_approaching(rows, ranges):
    """找出正開往家鄉站的車，以及還有幾站，快到的排前面。

    rows 是 get_live_data() 的資料列，ranges 是 timetable.list_ride_ranges() 的結果。
    回傳的每個 dict：plate、sub_route_uid、stops_left、arrival。

    每一站只有最近一輛車的資料，前面還有別輛車時，家鄉站那一筆就不是這輛車。
    所以要看出發站之後的每一站，再換算成離家鄉站還有幾站；這時 arrival 是 None。
    """
    found = {}
    for row in rows:
        plate, countdown = row.get("PlateNumb"), row.get("StopCountDown")
        sequence, arrival = row.get("StopSequence"), get_arrival_time(row)
        # 還沒發車的班次，車牌是 -1
        if plate in (None, "", "-1") or countdown is None or sequence is None or arrival is None:
            continue
        for ride in ranges:
            if ride["sub_route_uid"] != row.get("SubRouteUID"):
                continue
            if not ride["origin_sequence"] < sequence <= ride["home_sequence"]:
                continue
            bus = {
                "plate": plate,
                "sub_route_uid": ride["sub_route_uid"],
                "stops_left": ride["home_sequence"] - sequence + countdown,
                "arrival": arrival if sequence == ride["home_sequence"] else None,
            }
            old = found.get(plate)
            # 站數相同時，留下有預估到站時刻的那一筆
            if old is None or approach_key(bus) < approach_key(old):
                found[plate] = bus
    return sorted(found.values(), key=lambda bus: (bus["stops_left"], bus["plate"]))


def approach_key(bus):
    """比較同一輛車的兩筆資料：站數少的優先，其次是有預估時刻的。"""
    return (bus["stops_left"], bus["arrival"] is None)


def is_in_service(row):
    """這輛車是否可能在載客：排除已完成勤務，以及加油、非營運、包車的車。"""
    return row.get("DutyStatus") != DUTY_FINISHED and row.get("BusStatus") not in NOT_IN_SERVICE


def read_vehicle(row):
    """把一筆 A1 資料整理成畫地圖要用的內容。缺少位置或時間時回傳 None。"""
    try:
        vehicle = {
            "plate": row["PlateNumb"],
            "sub_route_uid": row["SubRouteUID"],
            "lon": float(row["BusPosition"]["PositionLon"]),
            "lat": float(row["BusPosition"]["PositionLat"]),
            "reported_at": datetime.fromisoformat(row["GPSTime"]),
        }
    except (KeyError, TypeError, ValueError):
        return None
    if vehicle["reported_at"].tzinfo is None:
        return None
    # 停著的車方位角沒有意義，當作沒有方向
    is_moving = (row.get("Speed") or 0) > 0
    vehicle["azimuth"] = row.get("Azimuth") if is_moving else None
    return vehicle


def find_vehicles(rows, reference):
    """從 A1 資料挑出行駛中、最近有回報位置的車，每輛車只留最新一筆。

    rows 是 get_vehicle_data() 的資料列，reference 是用來判斷位置新舊的時間。
    回傳的每個 dict：plate、sub_route_uid、lon、lat、reported_at、azimuth（沒有方向時是 None）。
    """
    latest = {}
    for row in rows:
        if not is_in_service(row):
            continue
        vehicle = read_vehicle(row)
        # 車機時鐘可能快一點，所以前後都容許同樣的誤差
        if vehicle is None or abs(reference - vehicle["reported_at"]) > MAX_POSITION_AGE:
            continue
        old = latest.get(vehicle["plate"])
        if old is None or vehicle["reported_at"] > old["reported_at"]:
            latest[vehicle["plate"]] = vehicle
    return sorted(latest.values(), key=lambda vehicle: vehicle["plate"])


def find_tracks(frames, reference=None):
    """整理每輛車依時間排列的位置，用來畫出連續移動。

    frames 是 get_vehicle_data() 結果中的 frames。reference 是現在時間：只留現在還會顯示的車，
    也不使用太久以前的結果。播放快照時不指定，每次結果都用當時的時間判斷。
    回傳 dict：車牌對應到 read_vehicle() 結果的清單，由舊到新。
    """
    if reference is not None:
        frames = [frame for frame in frames if reference - frame["fetched_at"] <= MAX_POSITION_AGE]
    tracks = {}
    for frame in frames:
        for vehicle in find_vehicles(frame["rows"], frame["fetched_at"]):
            track = tracks.setdefault(vehicle["plate"], [])
            # 還沒有回報新位置，或時間比上一筆舊的，都不加入
            if not track or vehicle["reported_at"] > track[-1]["reported_at"]:
                track.append(vehicle)
    if reference is None or not frames:
        return tracks
    shown = {vehicle["plate"] for vehicle in find_vehicles(frames[-1]["rows"], reference)}
    return {plate: track for plate, track in tracks.items() if plate in shown}
