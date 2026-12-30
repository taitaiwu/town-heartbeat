"""把 data/raw/profile/ 的公開資料整理成鄉鎮病歷，一個鄉鎮市一列。

這支程式只能手動執行，不會連網，App 也不會用到它。

用法：
    py -3.13 src/build_profile.py

要先執行 src/download_profile.py。

輸出（data/profile/）：
    town_profile.parquet    26 個鄉鎮市的人口、學校、診所、消防分隊與派出所

計算方式：
    年齡中位數      把單一年齡人口由小到大累計，在中位數所在的年齡內按人數比例內插
    5 年增減        （2025 年 12 月底 − 2020 年 12 月底）÷ 2020 年 12 月底
    診所            健保特約、合約未到期，不含牙醫與中醫；包含衛生所
    有平日夜診      登記星期一至五至少一天晚上看診
    學校            有學生的國小。民靖國小 2025 年 8 月併為竹塘國小的分校，學生計入竹塘國小
    派出所          包含分駐所，不含警察局與分局
"""

import csv
import io
import json
import sys
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

PROJECT_DIR = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_DIR / "data" / "raw" / "profile"
OUTPUT_DIR = PROJECT_DIR / "data" / "profile"

COUNTY = "彰化縣"
OLD_MONTH = "10912"
NEW_MONTH = "11412"
VITAL_MONTH_COUNT = 12
OLD_SCHOOL_YEAR = "109"
NEW_SCHOOL_YEAR = "114"

# 戶政司的年齡欄位：0 到 99 歲各一欄，100 歲以上合併成一欄
AGE_NAMES = [f"{age:03d}" for age in range(100)] + ["100up"]
YOUNG_AGES = AGE_NAMES[:6]  # 0 到 5 歲

WEEKDAY_EVENINGS = [f"星期{day}晚上看診" for day in "一二三四五"]

# 核對用的總數
TOWN_COUNT = 26
COUNTY_POPULATION = 1210206  # 彰化縣政府主計處人口速報，2025 年 12 月底
FIRE_STATION_COUNT = 32  # 2026-12-27 與消防局網站核對
POLICE_STATION_COUNT = 73  # 2026-12-30 與縣警察局的服務據點地圖核對


class BuildError(Exception):
    """資料不符合預期，訊息會直接顯示給使用者。"""


def get_raw_path(file_name):
    path = RAW_DIR / file_name
    if not path.exists():
        raise BuildError(f"找不到 {path}，請先執行 src/download_profile.py")
    return path


def read_json(file_name):
    return json.loads(get_raw_path(file_name).read_text(encoding="utf-8"))


def read_csv(file_name, encoding="utf-8-sig"):
    text = get_raw_path(file_name).read_bytes().decode(encoding)
    return list(csv.DictReader(io.StringIO(text)))


def find_town(address, towns):
    """從地址找出鄉鎮市，不在彰化縣時回傳 None。"""
    for town in towns:
        if address.strip().startswith(COUNTY + town):
            return town
    return None


def sum_ages(rows):
    """把村里的單一年齡人口加總成鄉鎮市，回傳 {鄉鎮市: [0 歲, 1 歲, …]}。"""
    ages_by_town = {}
    for row in rows:
        town = row["site_id"].removeprefix(COUNTY)
        ages = ages_by_town.setdefault(town, [0] * len(AGE_NAMES))
        for index, name in enumerate(AGE_NAMES):
            ages[index] += int(row[f"people_age_{name}_m"]) + int(row[f"people_age_{name}_f"])
    return ages_by_town


def get_median_age(ages):
    """計算年齡中位數。ages 是各年齡的人數，從 0 歲開始。"""
    half = sum(ages) / 2
    counted = 0
    for age, people in enumerate(ages):
        if people > 0 and counted + people >= half:
            return age + (half - counted) / people
        counted += people
    raise BuildError("沒有人口，無法計算年齡中位數")


def sum_vitals():
    """加總連續 12 個月的出生與死亡數。"""
    paths = sorted(RAW_DIR.glob("vital_*.json"))
    if len(paths) != VITAL_MONTH_COUNT:
        raise BuildError(f"出生與死亡應有 {VITAL_MONTH_COUNT} 個月，實際有 {len(paths)} 個月")
    totals = {}
    for path in paths:
        for row in read_json(path.name):
            town = row["site_id"].removeprefix(COUNTY)
            total = totals.setdefault(town, {"births": 0, "deaths": 0})
            total["births"] += int(row["birth_total"])
            total["deaths"] += int(row["death_total"])
    return totals


def count_students(rows):
    """加總各鄉鎮市的國小學生數，並計算有學生的學校數。"""
    totals = {}
    for row in rows:
        if row["縣市名稱"] != COUNTY:
            continue
        students = sum(int(value) for name, value in row.items() if name[1:].startswith("年級") and "學生數" in name)
        total = totals.setdefault(row["鄉鎮市區"], {"students": 0, "schools": 0})
        total["students"] += students
        total["schools"] += students > 0
    return totals


def is_open(clinic, today):
    """健保合約是否有效。日期欄位是合約結束日，沒有合約的診所視為已停業。"""
    end_date = clinic["終止合約或歇業日期"].strip()
    return end_date == "" or end_date >= today.strftime("%Y%m%d")


def count_clinics(clinics, towns, today):
    """計算各鄉鎮市的診所數。中醫只排除，不另外計算。"""
    totals = {town: {"clinics": 0, "evening_clinics": 0, "dental_clinics": 0} for town in towns}
    for clinic in clinics:
        town = find_town(clinic["地址"], towns)
        kind = clinic["醫事機構種類"]
        if town is None or "診所" not in kind or not is_open(clinic, today):
            continue
        if kind.startswith("牙醫"):
            totals[town]["dental_clinics"] += 1
        elif not kind.startswith("中醫"):
            totals[town]["clinics"] += 1
            has_evening = any(text in clinic["固定看診時段"] for text in WEEKDAY_EVENINGS)
            totals[town]["evening_clinics"] += has_evening
    return totals


def count_fire_stations(rows, towns):
    """計算各鄉鎮市的消防分隊數，不計局本部、大隊部與物流中心。"""
    totals = dict.fromkeys(towns, 0)
    for row in rows:
        if row["firestrongholds"].strip().endswith("分隊"):
            totals[find_town(row["address"], towns)] += 1
    return totals


def count_police_stations(rows, towns):
    """計算各鄉鎮市的派出所數，包含分駐所，不計警察局與分局。"""
    totals = dict.fromkeys(towns, 0)
    for row in rows:
        town = find_town(row["地址"], towns)
        if town and row["中文單位名稱"].strip().endswith(("派出所", "分駐所")):
            totals[town] += 1
    return totals


def get_change(old, new):
    """增減率，例如 -0.12 表示減少 12%。"""
    return round((new - old) / old, 4)


def build_table():
    """整理出一個鄉鎮市一列的資料表。"""
    old_ages = sum_ages(read_json(f"population_{OLD_MONTH}.json"))
    new_ages = sum_ages(read_json(f"population_{NEW_MONTH}.json"))
    towns = sorted(new_ages)
    vitals = sum_vitals()
    old_schools = count_students(read_csv(f"schools_{OLD_SCHOOL_YEAR}.csv"))
    new_schools = count_students(read_csv(f"schools_{NEW_SCHOOL_YEAR}.csv"))
    clinic_date = date.fromisoformat(read_json("download_dates.json")["clinics.csv"])
    clinics = count_clinics(read_csv("clinics.csv"), towns, clinic_date)
    # 消防局的檔案是 Big5 編碼
    fire_stations = count_fire_stations(read_csv("fire_stations.csv", "cp950"), towns)
    police_stations = count_police_stations(read_csv("police_stations.csv"), towns)

    rows = []
    for town in towns:
        population = sum(new_ages[town])
        young_count = len(YOUNG_AGES)
        rows.append(
            {
                "town": town,
                "population": population,
                "population_change": get_change(sum(old_ages[town]), population),
                "median_age": round(get_median_age(new_ages[town]), 2),
                "births": vitals[town]["births"],
                "deaths": vitals[town]["deaths"],
                "young_change": get_change(sum(old_ages[town][:young_count]), sum(new_ages[town][:young_count])),
                "students": new_schools[town]["students"],
                "student_change": get_change(old_schools[town]["students"], new_schools[town]["students"]),
                "schools": new_schools[town]["schools"],
                "schools_before": old_schools[town]["schools"],
                **clinics[town],
                "fire_stations": fire_stations[town],
                "police_stations": police_stations[town],
                "clinic_date": clinic_date,
            }
        )
    return pd.DataFrame(rows)


def check_table(table):
    """存檔前檢查，不符合就停止，避免覆蓋可用的舊檔。"""
    if len(table) != TOWN_COUNT:
        raise BuildError(f"應有 {TOWN_COUNT} 個鄉鎮市，實際有 {len(table)} 個")
    if table["population"].sum() != COUNTY_POPULATION:
        raise BuildError(f"人口合計 {table['population'].sum()}，和主計處的 {COUNTY_POPULATION} 不同")
    if table["fire_stations"].sum() != FIRE_STATION_COUNT or table["fire_stations"].min() < 1:
        raise BuildError("消防分隊的數量和 2026-12-27 核對的結果不同，請確認後再更新")
    if table["police_stations"].sum() != POLICE_STATION_COUNT or table["police_stations"].min() < 1:
        raise BuildError("派出所的數量和 2026-12-30 核對的結果不同，請確認後再更新")
    for name in ("births", "deaths", "students", "schools", "clinics"):
        if table[name].min() < 1:
            raise BuildError(f"有鄉鎮市的 {name} 是 0，請先確認原始資料")
    if (table["evening_clinics"] > table["clinics"]).any():
        raise BuildError("有夜診的診所比全部診所還多，計算有誤")


def save_parquet(table, file_name):
    """先寫到暫存檔，成功後才取代舊檔。"""
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    temporary = OUTPUT_DIR / (file_name + ".tmp")
    with duckdb.connect() as connection:
        relation = connection.from_df(table)
        relation = relation.project("* REPLACE (clinic_date::DATE AS clinic_date)")
        relation.write_parquet(str(temporary))
    temporary.replace(OUTPUT_DIR / file_name)


def main():
    try:
        table = build_table()
        check_table(table)
        save_parquet(table, "town_profile.parquet")
    except BuildError as error:
        print(f"整理失敗，已停止，原有的檔案沒有更動。原因：{error}")
        return 1
    print(table.drop(columns="clinic_date").to_string(index=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
