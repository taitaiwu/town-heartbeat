"""從 TDX 下載彰化縣市區公車與公路客運班表，存到 data/raw/。

這支程式只能手動執行，App 不會用到它。

用法：
    python src/download_timetable.py 1            下載第 1 批（市區公車、公路客運站序）
    python src/download_timetable.py 2            下載第 2 批（經過三鄉的公路客運班表）
    python src/download_timetable.py 1 --refresh  已經有檔案也重新下載

每個檔案呼叫 TDX 一次。失敗時顯示原因並停止，不自動重試，也不覆蓋舊檔。
"""

import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

# 這支程式在 src/ 裡，專案根目錄是上一層
PROJECT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_DIR / "data" / "raw"

TOKEN_URL = (
    "https://tdx.transportdata.tw/auth/realms/TDXConnect"
    "/protocol/openid-connect/token"
)
API_URL = "https://tdx.transportdata.tw/api/basic/v2/Bus/"

# 臺灣沒有日光節約時間，固定比 UTC 快 8 小時
TAIWAN_TIME = timezone(timedelta(hours=8))

# 基礎會員每分鐘最多 5 次，所以每次呼叫至少間隔 13 秒
SECONDS_BETWEEN_CALLS = 13

# 規格檔寫 $top 預設為 30，因此要明確指定。回傳筆數達到上限時視為不完整
MAX_ROWS = 10000

# 涵蓋大城、芳苑、竹塘的矩形範圍，只用來粗略篩選，會包含部分鄰近鄉鎮
LAT_MIN, LAT_MAX = 23.80, 24.06
LON_MIN, LON_MAX = 120.21, 120.48

STOP_COLUMNS = (
    "RouteUID,RouteName,SubRouteUID,SubRouteName,"
    "Direction,Operators,Stops,UpdateTime"
)
SCHEDULE_COLUMNS = (
    "RouteUID,RouteName,SubRouteUID,SubRouteName,"
    "Direction,OperatorID,Timetables,Frequencys,UpdateTime"
)
DAILY_COLUMNS = (
    "BusDate,RouteUID,RouteName,SubRouteUID,SubRouteName,"
    "Direction,OperatorID,Timetables,UpdateTime"
)


class DownloadError(Exception):
    """下載失敗，訊息會直接顯示給使用者。"""


def load_env_file():
    """把 .env 的內容放進環境變數。已經設定的環境變數不會被覆蓋。"""
    env_path = PROJECT_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line == "" or line.startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        value = value.strip().strip("\"'")
        os.environ.setdefault(name.strip(), value)


def send_request(request):
    """送出一次請求，回傳解析後的 JSON 與實際傳輸的位元組數。"""
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            body = response.read()
            is_gzip = response.headers.get("Content-Encoding") == "gzip"
    except urllib.error.HTTPError as error:
        detail = error.read()
        if error.headers.get("Content-Encoding") == "gzip":
            detail = gzip.decompress(detail)
        message = detail.decode("utf-8", errors="replace")[:500]
        raise DownloadError(f"HTTP {error.code}：{message}") from error
    except OSError as error:
        raise DownloadError(f"連線失敗：{error}") from error

    size = len(body)
    try:
        if is_gzip:
            body = gzip.decompress(body)
        return json.loads(body), size
    except (OSError, EOFError, ValueError) as error:
        raise DownloadError(f"回傳內容無法解析：{error}") from error


def get_token():
    """用環境變數中的金鑰換取 token。"""
    client_id = os.environ.get("TDX_CLIENT_ID", "")
    client_secret = os.environ.get("TDX_CLIENT_SECRET", "")
    if client_id == "" or client_secret == "":
        raise DownloadError("找不到 TDX_CLIENT_ID 或 TDX_CLIENT_SECRET")

    form = {
        "grant_type": "client_credentials",
        "client_id": client_id,
        "client_secret": client_secret,
    }
    data = urllib.parse.urlencode(form).encode("utf-8")
    result, _ = send_request(urllib.request.Request(TOKEN_URL, data=data))
    if "access_token" not in result:
        raise DownloadError("登入服務沒有回傳 token")
    return result["access_token"]


def call_tdx(token, path, columns, row_filter):
    """呼叫一次 TDX，回傳資料列與傳輸位元組數。"""
    params = {"$select": columns, "$top": MAX_ROWS, "$format": "JSON"}
    if row_filter:
        params["$filter"] = row_filter
    url = API_URL + path + "?" + urllib.parse.urlencode(params, safe="$,")
    headers = {
        "Authorization": "Bearer " + token,
        "Accept-Encoding": "gzip",
    }
    return send_request(urllib.request.Request(url, headers=headers))


def check_rows(rows):
    """確認回傳的資料可以存檔，避免用空的或不完整的資料覆蓋舊檔。"""
    if not isinstance(rows, list):
        raise DownloadError("回傳格式不是清單")
    if len(rows) == 0:
        raise DownloadError("回傳 0 筆資料")
    if len(rows) >= MAX_ROWS:
        raise DownloadError(f"回傳筆數達到上限 {MAX_ROWS}，資料可能不完整")


def save_rows(file_name, path, row_filter, rows):
    """先寫到暫存檔，成功後才取代舊檔。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    content = {
        "source": "TDX " + path,
        "filter": row_filter,
        "downloaded_at": datetime.now(TAIWAN_TIME).isoformat(timespec="seconds"),
        "rows": rows,
    }
    target = RAW_DIR / file_name
    temporary = RAW_DIR / (file_name + ".tmp")
    text = json.dumps(content, ensure_ascii=False)
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(target)


def area_filter():
    """篩選至少有一站位於三鄉附近的路線。"""
    return (
        "Stops/any(s:"
        f" s/StopPosition/PositionLat ge {LAT_MIN}"
        f" and s/StopPosition/PositionLat le {LAT_MAX}"
        f" and s/StopPosition/PositionLon ge {LON_MIN}"
        f" and s/StopPosition/PositionLon le {LON_MAX})"
    )


def intercity_route_filter():
    """從第 1 批的公路客運站序取出路線代碼，組成第 2 批的篩選條件。"""
    path = RAW_DIR / "intercity_stops.json"
    if not path.exists():
        raise DownloadError("找不到 intercity_stops.json，請先執行第 1 批")
    rows = json.loads(path.read_text(encoding="utf-8"))["rows"]
    route_ids = sorted({row["RouteUID"] for row in rows})
    conditions = [f"RouteUID eq '{route_id}'" for route_id in route_ids]
    return " or ".join(conditions)


def get_jobs(batch):
    """回傳這一批要下載的項目：檔名、API 路徑、欄位、篩選條件。"""
    if batch == "1":
        city = "City/ChanghuaCounty"
        return [
            ("city_stops.json", "StopOfRoute/" + city, STOP_COLUMNS, ""),
            ("city_schedule.json", "Schedule/" + city, SCHEDULE_COLUMNS, ""),
            ("city_daily.json", "DailyTimeTable/" + city, DAILY_COLUMNS, ""),
            (
                "intercity_stops.json",
                "StopOfRoute/InterCity",
                STOP_COLUMNS,
                area_filter(),
            ),
        ]
    routes = intercity_route_filter()
    return [
        ("intercity_schedule.json", "Schedule/InterCity", SCHEDULE_COLUMNS, routes),
        ("intercity_daily.json", "DailyTimeTable/InterCity", DAILY_COLUMNS, routes),
    ]


def run_batch(batch, refresh):
    """依序下載一批資料。"""
    jobs = get_jobs(batch)
    if not refresh:
        jobs = [job for job in jobs if not (RAW_DIR / job[0]).exists()]
    if len(jobs) == 0:
        print("檔案都已存在，沒有呼叫 TDX。要重新下載請加上 --refresh")
        return

    print(f"預計呼叫 TDX {len(jobs)} 次")
    token = get_token()
    for index, (file_name, path, columns, row_filter) in enumerate(jobs):
        if index > 0:
            time.sleep(SECONDS_BETWEEN_CALLS)
        print(f"第 {index + 1} 次：{path}", flush=True)
        rows, size = call_tdx(token, path, columns, row_filter)
        check_rows(rows)
        save_rows(file_name, path, row_filter, rows)
        print(f"  已存成 {file_name}：{len(rows)} 筆，傳輸 {size / 1024:.0f} KB")


def main():
    arguments = sys.argv[1:]
    refresh = "--refresh" in arguments
    batches = [item for item in arguments if item != "--refresh"]
    if batches not in (["1"], ["2"]):
        print(__doc__)
        return 1

    load_env_file()
    try:
        run_batch(batches[0], refresh)
    except DownloadError as error:
        print(f"下載失敗，已停止。原有檔案保留不變。\n原因：{error}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
