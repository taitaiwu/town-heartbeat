"""下載鄉鎮病歷要用的公開資料，存到 data/raw/profile/。

這支程式只能手動執行，App 不會用到它。資料都不需要金鑰，也不會呼叫 TDX。

用法：
    py -3.13 src/download_profile.py            下載還沒有的檔案
    py -3.13 src/download_profile.py --refresh  全部重新下載

資料來源（都採政府資料開放授權條款第 1 版）：
    內政部戶政司 ODRP014    村里戶數、單一年齡人口
    內政部戶政司 ODRP010    各村里出生與死亡數
    教育部統計處            國民小學校別資料
    中央健康保險署          健保特約醫事機構－診所
    彰化縣消防局            消防局據點
    內政部警政署            警察局、分局、分駐所與派出所地址（壓縮檔，只取出資料表）

戶政司的資料是全國的，這裡只留下彰化縣的村里；其他檔案照原樣存檔。
"""

import gzip
import io
import json
import ssl
import sys
import urllib.error
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_DIR / "data" / "raw" / "profile"

COUNTY = "彰化縣"

# 比較的兩個時間點，寫成民國年月。查不到更早的年底資料，所以比較 5 年
POPULATION_MONTHS = ["10912", "11412"]
# 連續 12 個月的出生與死亡。API 查不到 114 年 1 月，所以到 115 年 1 月
VITAL_MONTHS = [f"114{month:02d}" for month in range(2, 13)] + ["11501"]
SCHOOL_YEARS = ["109", "114"]

RIS_URL = "https://www.ris.gov.tw/rs-opendata/api/v1/datastore/{dataset}/{month}?page={page}"
FILE_URLS = {
    f"schools_{year}.csv": f"https://stats.moe.gov.tw/files/detail/{year}/{year}_basec.csv"
    for year in SCHOOL_YEARS
}
FILE_URLS["clinics.csv"] = "https://info.nhi.gov.tw/api/iode0000s01/Dataset?rId=A21030000I-D21004-009"
FILE_URLS["fire_stations.csv"] = (
    "https://www.chfd.gov.tw/df_ufiles/b/%E5%BD%B0%E5%8C%96%E7%B8%A3%E6%B6%88%E9%98%B2%E6%93%9A%E9%BB%9E.csv"
)
# 網址裡的 1151204 是資料日期。警政署更新後網址會變，要到 https://data.gov.tw/dataset/5958 查新的
FILE_URLS["police_stations.csv"] = (
    "https://www.tgos.tw/tgos/VirtualDir/Product/9927eb8a-efed-40c0-8bc4-83121ad6834a/1151204.zip"
)

TAIWAN_TIME = timezone(timedelta(hours=8))


class DownloadError(Exception):
    """下載失敗，訊息會直接顯示給使用者。"""


def make_ssl_context():
    """建立連線用的憑證檢查。

    Python 3.13 多檢查了一些憑證格式，部分政府網站的憑證不符合。
    這裡只關掉那項格式檢查，仍然會確認憑證有效、網址相符。
    """
    context = ssl.create_default_context()
    context.verify_flags &= ~ssl.VERIFY_X509_STRICT
    return context


def fetch(url):
    """下載一個網址，回傳解壓縮後的內容。"""
    headers = {"Accept-Encoding": "gzip", "User-Agent": "Mozilla/5.0"}
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=60, context=make_ssl_context()) as response:
            content = response.read()
            is_gzip = response.headers.get("Content-Encoding") == "gzip"
    except (urllib.error.URLError, TimeoutError) as error:
        raise DownloadError(f"無法下載 {url}：{error}") from error
    return gzip.decompress(content) if is_gzip else content


def fetch_county_rows(dataset, month):
    """取得某個月份的全國資料，只留下彰化縣的村里。"""
    rows = []
    total_rows = 0
    page = 1
    total_pages = 1
    while page <= total_pages:
        result = json.loads(fetch(RIS_URL.format(dataset=dataset, month=month, page=page)))
        if "responseData" not in result:
            raise DownloadError(f"{dataset} {month} 沒有資料：{result.get('responseMessage')}")
        total_pages = int(result["totalPage"])
        expected = int(result["totalDataSize"])
        total_rows += len(result["responseData"])
        rows += [row for row in result["responseData"] if row["site_id"].startswith(COUNTY)]
        page += 1
    if total_rows != expected:
        raise DownloadError(f"{dataset} {month} 應有 {expected} 筆，只收到 {total_rows} 筆")
    return rows


def save(file_name, content):
    """先寫到暫存檔，成功後才取代舊檔，並記錄下載日期。"""
    temporary = RAW_DIR / (file_name + ".tmp")
    temporary.write_bytes(content)
    temporary.replace(RAW_DIR / file_name)

    dates_path = RAW_DIR / "download_dates.json"
    dates = json.loads(dates_path.read_text(encoding="utf-8")) if dates_path.exists() else {}
    dates[file_name] = datetime.now(TAIWAN_TIME).date().isoformat()
    dates_path.write_text(json.dumps(dates, indent=2), encoding="utf-8")
    print(f"已存檔：{file_name}（{len(content) / 1024:.0f} KB）")


def extract_csv(content):
    """從壓縮檔取出資料表。manifest.csv 只是檔案清單，要略過。"""
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            names = [name for name in archive.namelist() if name.endswith(".csv") and name != "manifest.csv"]
            if len(names) != 1:
                raise DownloadError(f"壓縮檔裡應有 1 個資料表，實際有 {len(names)} 個")
            return archive.read(names[0])
    except zipfile.BadZipFile as error:
        raise DownloadError("下載的內容不是壓縮檔") from error


def check_file(file_name, content):
    """網站出錯時可能傳回網頁，要擋下來，避免覆蓋可用的舊檔。"""
    if content.lstrip()[:1] == b"<" or content.count(b"\n") < 10:
        raise DownloadError(f"{file_name} 的內容不是預期的資料表")


def download_all(refresh):
    """下載所有檔案。refresh 是 False 時，略過已經有的檔案。"""
    RAW_DIR.mkdir(parents=True, exist_ok=True)

    def is_needed(file_name):
        return refresh or not (RAW_DIR / file_name).exists()

    jobs = [("population", "ODRP014", month) for month in POPULATION_MONTHS]
    jobs += [("vital", "ODRP010", month) for month in VITAL_MONTHS]
    for name, dataset, month in jobs:
        file_name = f"{name}_{month}.json"
        if is_needed(file_name):
            rows = fetch_county_rows(dataset, month)
            save(file_name, json.dumps(rows, ensure_ascii=False).encode("utf-8"))

    for file_name, url in FILE_URLS.items():
        if is_needed(file_name):
            content = fetch(url)
            if url.endswith(".zip"):
                content = extract_csv(content)
            check_file(file_name, content)
            save(file_name, content)


def main():
    try:
        download_all(refresh="--refresh" in sys.argv[1:])
    except DownloadError as error:
        print(f"下載失敗，已停止，原有的檔案沒有更動。原因：{error}")
        return 1
    print("全部檔案都已就緒，接著執行 src/build_profile.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
