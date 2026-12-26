"""等到白天有車的時間，自動實測一次車輛位置（A1），並判斷地圖的篩選條件是否正確。

這支程式只能手動執行，App 不會用到它。
它會呼叫 TDX 共 3 次（登入 1 次、A1 2 次），執行前要先取得使用者同意。

用法：
    python src/probe_daytime.py            等到下一個 14:00 再實測
    python src/probe_daytime.py 15:30      改成等到 15:30

等待時視窗要開著，電腦不能關機或闔上螢幕。按 Ctrl+C 可以取消。
只實測一次：失敗不重試，data/raw/ 已經有 A1 檔案時也不會再呼叫。
結果會顯示在畫面上，並存成 data/raw/probe_a1_report.txt。
"""

import contextlib
import ctypes
import io
import json
import sys
import time
from collections import Counter
from datetime import datetime, timedelta

from download_timetable import PROJECT_DIR, RAW_DIR, TAIWAN_TIME, DownloadError
from probe_live import probe

# live.py 在專案根目錄，要先加進搜尋路徑才能匯入
sys.path.insert(0, str(PROJECT_DIR))
import live  # noqa: E402

DEFAULT_TIME = "14:00"
REPORT_PATH = RAW_DIR / "probe_a1_report.txt"

# 每隔幾秒看一次時鐘
SECONDS_BETWEEN_CHECKS = 20

# 電腦睡著而錯過時間太久時，不要在沒有車的時段呼叫
MAX_DELAY = timedelta(minutes=30)

# Windows 的設定值：等待期間不要自動睡眠
KEEP_AWAKE = 0x80000001
ALLOW_SLEEP = 0x80000000


def get_next_time(text, now):
    """把「14:00」換成下一次到這個時間的日期與時間。今天已經過了就是明天。"""
    clock = datetime.strptime(text, "%H:%M")
    target = now.replace(hour=clock.hour, minute=clock.minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


def set_keep_awake(enabled):
    """等待期間避免 Windows 自動睡眠。其他作業系統不處理。"""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(KEEP_AWAKE if enabled else ALLOW_SLEEP)


def wait_until(target):
    """等到指定時間。回傳 False 表示錯過太久，不應該再實測。"""
    while datetime.now(TAIWAN_TIME) < target:
        time.sleep(SECONDS_BETWEEN_CHECKS)
    return datetime.now(TAIWAN_TIME) - target <= MAX_DELAY


def judge(rows, requested_at):
    """檢查正在移動的車有沒有都通過 App 的篩選。回傳（是否通過, 說明）。"""
    moving = {}
    for row in rows:
        vehicle = live.read_vehicle(row)
        # 有方向代表速度大於 0；太久沒回報、加油、包車的車本來就不該畫
        if vehicle is None or vehicle["azimuth"] is None:
            continue
        if abs(requested_at - vehicle["reported_at"]) > live.MAX_POSITION_AGE:
            continue
        if row.get("BusStatus") in live.NOT_IN_SERVICE:
            continue
        moving[vehicle["plate"]] = row.get("DutyStatus")

    if not moving:
        return False, "無法判斷：沒有正在移動的車，請換一個時段"
    shown = {vehicle["plate"] for vehicle in live.find_vehicles(rows, requested_at)}
    hidden = {plate: duty for plate, duty in moving.items() if plate not in shown}
    text = f"正在移動 {len(moving)} 輛，其中 {len(moving) - len(hidden)} 輛會畫在地圖上"
    if hidden:
        counts = Counter(hidden.values())
        reasons = "、".join(f"勤務狀態 {duty} 有 {count} 輛" for duty, count in counts.items())
        return False, f"需要檢查：{text}；沒畫出來的：{reasons}"
    return True, f"通過：{text}"


def print_judgement(paths):
    """判斷每次實測的結果。"""
    print("\n===== 自動判斷 =====")
    for path in paths:
        content = json.loads(path.read_text(encoding="utf-8"))
        _, text = judge(content["rows"], datetime.fromisoformat(content["requested_at"]))
        print(f"{path.name}：{text}")


def run_and_save_report():
    """實測並存下報告。失敗時也要存，才知道原因。"""
    output = io.StringIO()
    code = 0
    with contextlib.redirect_stdout(output):
        try:
            print_judgement(probe(2, "a1"))
        except DownloadError as error:
            print(f"實測失敗，沒有重試。\n原因：{error}")
            code = 1
    REPORT_PATH.write_text(output.getvalue(), encoding="utf-8")
    print(output.getvalue())
    print(f"報告已存成 {REPORT_PATH}")
    return code


def main():
    if list(RAW_DIR.glob("live_a1_*.json")):
        print("data/raw/ 已經有 A1 的實測檔案，沒有再呼叫 TDX。要重新實測，請先取得同意。")
        return 1
    try:
        target = get_next_time((sys.argv[1:] or [DEFAULT_TIME])[0], datetime.now(TAIWAN_TIME))
    except ValueError:
        print("時間格式不正確，請寫成 14:00 這種格式。")
        return 1

    print(f"會在 {target:%Y-%m-%d %H:%M} 呼叫 TDX 共 3 次。請不要關閉視窗，按 Ctrl+C 可取消。", flush=True)
    set_keep_awake(True)
    try:
        if not wait_until(target):
            print("電腦可能睡著了，已經錯過預定時間，沒有呼叫 TDX。請重新執行。")
            return 1
        print("開始實測，約需 1 分多鐘…", flush=True)
        return run_and_save_report()
    except KeyboardInterrupt:
        print("已取消。")
        return 1
    finally:
        set_keep_awake(False)


if __name__ == "__main__":
    sys.exit(main())
