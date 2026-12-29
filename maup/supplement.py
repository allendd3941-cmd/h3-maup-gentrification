"""補充資料：村里戶數、公司與商業登記的設立和歇業，整理成和統計資料包相同的格式。

來源
- 2011 年戶數：SEGIS「100年12月行政區人口統計_村里_臺南市」。網站的 API 只回傳最新一期，要從網頁按
  「CSV下載」，解壓後的 csv 放在 下載暫存資料夾的「戶數_2011」裡
- 2021 年戶數：內政部戶政司 API（ODRP014，110 年 12 月）
- 公司、商業設立與歇業：經濟部商工行政服務入口網每月清冊（PDF，依縣市別）
- 門牌坐標：臺南市政府民政局「臺南市門牌坐標資料」108-114 年

清冊裡的負責人姓名用不到，解析時直接丟掉。
"""
from __future__ import annotations

import json
import re
import subprocess
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd

GCIS = {
    "商業": "https://serv.gcis.nat.gov.tw/moeadsBF/cmpy/reportAction.do?method=report&reportClass=bms&subPath={0}&fileName=376610000A{1}{0}.pdf",
    "公司": "https://serv.gcis.nat.gov.tw/pub/cmpy/reportAction.do?method=report&reportClass=cmpyCity&subPath={0}&fileName=376610000A{1}{0}.pdf",
}
ACTS = {"設立": "setup", "歇業": "rest"}      # 公司的 rest 是解散
# 清冊依產製日編，核准日會跨月，所以前後多抓幾個月，再用核准日期篩
MONTHS = [(99, 12)] + [(y, m) for y in range(100, 111) for m in range(1, 13)] + [(111, 1), (111, 2)]
RIS = "https://www.ris.gov.tw/rs-opendata/api/v1/datastore/ODRP014/11012?page={}"
DOORS = {      # 先用最接近 2021 年的版本，後面的只用來補找不到的門牌
    110: "3f65bff9-a7e0-4ccd-97f5-fd7e2ec6d68e", 109: "133a37b3-e55c-42c6-bc73-fe8f7d5776c6",
    108: "44a2d61a-c9bd-492e-9fd1-89896229c91f", 111: "5045ab86-7761-417b-b9b5-d5e379e2e47e",
    112: "4f331289-0570-4df1-84f6-6b64df245bf8", 113: "019a635b-a886-4d37-83fa-d67b753738c2",
    114: "af44f904-2f4c-49b2-aaf8-1a64dce09bd4",
}
TOWNS = {7: "麻豆區", 10: "官田區", 18: "新化區", 19: "善化區", 20: "新市區", 21: "安定區", 14: "西港區", 22: "山上區", 31: "永康區"}
PERIODS = {"2011至2015年": (2011, 2015), "2016至2021年": (2016, 2021)}


def fetch(url: str, path: Path, head: bytes) -> None:
    good = lambda: path.exists() and path.open("rb").read(len(head)) == head
    for _ in range(4):
        if good():
            return
        subprocess.run(["curl", "-sL", "-m", "120", "-o", str(path), url])
    if not good():
        raise SystemExit(f"下載失敗：{path.name}")


def download(tmp: Path) -> None:
    for d in ("清冊", "門牌", "戶數_2021"):
        (tmp / d).mkdir(parents=True, exist_ok=True)
    jobs = [(GCIS[k].format(f"{y:03d}{m:02d}", code), tmp / "清冊" / f"{k}_{act}_{y:03d}{m:02d}.pdf", b"%PDF-")
            for k in GCIS for act, code in ACTS.items() for y, m in MONTHS]
    jobs += [(f"https://data.tainan.gov.tw/File/ResourceCsvDownload/{i}", tmp / "門牌" / f"{y}.csv", b"\xef\xbb\xbf") for y, i in DOORS.items()]
    jobs += [(RIS.format(n), tmp / "戶數_2021" / f"{n}.json", b"{") for n in (1, 2, 3, 4)]
    with ThreadPoolExecutor(5) as pool:
        list(pool.map(lambda j: fetch(*j), jobs))


# ---------- 清冊 ----------
def parse(path: Path) -> list[tuple]:
    """一份清冊的 (種類, 類別, 統一編號, 核准日期, 地址)。"""
    import pymupdf

    kind, act, _ = path.stem.split("_")
    out, last = [], 0
    for page in pymupdf.open(path):
        words = []
        for x0, y0, x1, y1, t, *_ in page.get_text("words"):
            r = pymupdf.Rect(x0, y0, x1, y1) * page.rotation_matrix
            r.normalize()
            words.append((r.y0 + r.height / 2, r.x0, t))
        ids = sorted(w for w in words if re.fullmatch(r"[A-Z0-9]\d{7}", w[2]) and w[1] < 130)
        last = max([last] + [int(t) for _, x, t in words if x < 54 and re.fullmatch(r"\d{1,4}", t)])
        for k, (y, _, no) in enumerate(ids):
            up = (ids[k - 1][0] + y) / 2 if k else y - 9
            down = (ids[k + 1][0] + y) / 2 if k + 1 < len(ids) else y + min(11, y - up)
            row = sorted((w for w in words if up <= w[0] < down), key=lambda w: w[1])
            date = [t for *_, t in row if re.fullmatch(r"\d{2,3}/\d{2}/\d{2}", t)][-1]
            i = next((n for n, w in enumerate(row) if re.search("[臺台]南市", w[2]) and "政府" not in w[2][:9]), None)
            addr = ""
            if i is not None:
                x = row[i][1]
                addr = row[i][2][re.search("[臺台]南市", row[i][2]).start():]
                addr += "".join(w[2] for w in row[i + 1:] if w[1] < x + 215 and re.search("[號樓室里路街巷弄段鄰村]", w[2])
                                and not re.search("公司|商業|字第|獨資|合夥", w[2]))
            out.append((kind, act, no, date, addr))
    if len(out) != last:
        raise SystemExit(f"{path.name}：解析 {len(out)} 筆，但清冊流水號到 {last}")
    return out


# ---------- 地址 ----------
WIDE = str.maketrans("０１２３４５６７８９－–—︱臺○Ｏ塩", "0123456789----台〇〇鹽")
DIGIT = {c: i for i, c in enumerate("〇一二三四五六七八九")}


def number(s: str) -> str:
    """國字數字轉阿拉伯數字；已經是阿拉伯數字就不動。"""
    if s.isdigit():
        return str(int(s))
    if "十" in s or "百" in s:
        total = 0
        for unit, size in (("百", 100), ("十", 10)):
            if unit in s:
                a, s = s.split(unit, 1)
                total += size * (DIGIT.get(a[-1:], 1) if a else 1)
        return str(total + DIGIT.get(s[-1:], 0))
    return "".join(str(DIGIT.get(c, c)) for c in s)


NUM = r"[0-9〇一二三四五六七八九十百]+"


RARE = "?？\ue000-\uf8ff\U00020000-\U0002ffff"      # 清冊和門牌檔裡，罕用字會變成問號或造字


def clean(s: str) -> str:
    """統一全形半形，補回常見的缺字。"""
    s = re.sub(r"[?？]([行洲興])", r"鹽\1", s.translate(WIDE))
    s = re.sub(rf"(?<!渡)(?:\(那\)|那|[{RARE}])?拔(?=[里林])", "那拔", s)
    s = re.sub(rf"竹子[{RARE}脚]", "竹子腳", s)
    return re.sub(rf"([南寮])[{RARE}](?=里|\d|$)", r"\1廍", s)


def split_address(rest: str) -> tuple:
    """里以後的地址拆成 (路或地名含段, 巷, 弄, 號, 之)。"""
    s = re.sub(r"[\s　()（）?？]", "", clean(rest))
    s = re.sub(r"^\d+鄰", "", s)
    s = re.sub(rf"({NUM})段", lambda m: number(m[1]) + "段", s)
    lane = re.search(rf"({NUM})巷", s)
    alley = re.search(rf"({NUM})弄", s)
    no = re.search(rf"({NUM})(?:(?:之|-)({NUM}))?(?:[、,．.～~及]{NUM}(?:(?:之|-){NUM})?)*號(?:之({NUM}))?", s)
    first = min((m.start() for m in (lane, alley, no) if m), default=len(s))
    road = s[:first]
    if no and not lane and not alley and not re.search(r"[路街道段]$", road):      # 「復國一路」不會被切斷，地名後面的國字號碼才會
        road = road.rstrip("-")
    g = lambda m: number(m[1]) if m else ""
    return road, g(lane), g(alley), g(no), number(no[2] or no[3]) if no and (no[2] or no[3]) else ""


def door_table(tmp: Path) -> pd.DataFrame:
    def read(rank_year):
        rank, y = rank_year
        d = pd.read_csv(tmp / "門牌" / f"{y}.csv", dtype=str, encoding="utf-8-sig").fillna("")
        d.columns = ["city", "town", "vill", "nb", "road", "area", "lane", "alley", "no", "E", "N"]
        d["town"] = d.town.str[2:5].astype(int).map(TOWNS)
        return d[d.town.notna()].assign(rank=rank)

    with ThreadPoolExecutor(4) as pool:
        d = pd.concat(pool.map(read, enumerate(DOORS)), ignore_index=True)
    d = d.drop_duplicates(["town", "vill", "road", "area", "lane", "alley", "no"])      # 前面的年度優先
    d["vill"] = d.vill.map(clean)
    text = d.road + d.area + d.lane + d.alley + d.no
    parts = {t: split_address(t) for t in text.unique()}
    d[["r", "l", "a", "n", "s"]] = [parts[t] for t in text]
    d["E"], d["N"] = pd.to_numeric(d.E, errors="coerce"), pd.to_numeric(d.N, errors="coerce")
    return d[d.E.between(150000, 200000) & d.N.between(2530000, 2590000) & (d.n != "")]


def locate(reg: pd.DataFrame, doors: pd.DataFrame, villages: list) -> pd.DataFrame:
    """依序試：同門牌 → 同號（忽略之幾）→ 同路巷弄最近的號 → 同路最近的號。都沒有就只知道里。"""
    town = reg.addr.str.extract(rf"({'|'.join(TOWNS.values())})")[0]
    reg = reg.assign(town=town)[town.notna()].reset_index(drop=True)
    villages = {(t, clean(x)): x for t, x in villages}
    vill, rest = [], []
    for t, a in zip(reg.town, reg.addr):
        s = clean(a.split(t, 1)[1])
        m = re.match(r"(.{1,4}?里)", s)
        name = m[1] if m else ""
        if m and (t, name) not in villages:      # 其他缺字的里：同區只差那一個字的里
            near = [x for u, x in villages if u == t and len(x) == len(name) and re.fullmatch(re.sub(f"[{RARE}]", ".", name), x)]
            name = near[0] if len(near) == 1 else ""
        vill.append(name)
        rest.append(s[m.end():] if name else s)
    reg["vill"] = vill
    reg[["r", "l", "a", "n", "s"]] = [split_address(x) for x in rest]

    def index(keys):
        return {k: g[["vill", "n", "E", "N"]].to_numpy(object) for k, g in doors.groupby(keys)}

    exact, same = index(["town", "r", "l", "a", "n", "s"]), index(["town", "r", "l", "a", "n"])
    alley, road = index(["town", "r", "l", "a"]), index(["town", "r"])

    def choose(rows, vill, no=None, far=None):
        if rows is None:
            return None
        here = rows[rows[:, 0] == vill] if vill else rows
        rows = here if len(here) else rows
        if no is not None:
            gap = np.abs(rows[:, 1].astype(int) - no) + 0.5 * ((rows[:, 1].astype(int) - no) % 2)
            if gap.min() > far:
                return None
            rows = rows[gap == gap.min()]
        e, n = rows[:, 2].astype(float), rows[:, 3].astype(float)
        if np.hypot(np.ptp(e), np.ptp(n)) > 500:      # 同名路分在兩處，無法判斷是哪一個
            return None
        return e.mean(), n.mean()

    out = []
    for q in reg.itertuples():
        hit, how = None, "只知道里" if q.vill else "無法定位"
        if q.r and q.n:
            no = int(q.n)
            for name, rows, kw in (("門牌", exact.get((q.town, q.r, q.l, q.a, q.n, q.s)), {}),
                                   ("同號", same.get((q.town, q.r, q.l, q.a, q.n)), {}),
                                   ("鄰近門牌", alley.get((q.town, q.r, q.l, q.a)), {"no": no, "far": 40}),
                                   ("同路巷口", road.get((q.town, q.r)) if q.l else None, {"no": int(q.l or 0), "far": 20})):
                hit = choose(rows, q.vill, **kw)
                if hit:
                    how = name
                    break
        out.append((how, *(hit or (np.nan, np.nan))))
    reg[["定位方式", "E", "N"]] = out
    reg[["E", "N"]] = reg[["E", "N"]].astype(float)
    reg["vill"] = [villages.get(k, "") for k in zip(reg.town, reg.vill)]
    return reg


def households(tmp: Path) -> dict[int, pd.DataFrame]:
    a = pd.read_csv(next((tmp / "戶數_2011").glob("*.csv")), dtype=str, encoding="utf-8-sig", skiprows=[1])
    if set(a.INFO_TIME) != {"100Y12M"}:
        raise SystemExit("2011 年戶數檔的期別不對")
    a = pd.DataFrame({"村里代碼": a.V_ID.str.replace("-", ""), "戶數": a.H_CNT.astype(int), "核對人口數": a.P_CNT.astype(int)})
    rows = [r for n in (1, 2, 3, 4) for r in json.loads((tmp / "戶數_2021" / f"{n}.json").read_text(encoding="utf-8"))["responseData"]]
    b = pd.DataFrame(rows)
    b = pd.DataFrame({"村里代碼": b.district_code, "戶數": b.household_no.astype(int), "核對人口數": b.people_total.astype(int)})
    return {2011: a, 2021: b}


def save(g: gpd.GeoDataFrame, stem: Path) -> None:
    """和資料包一樣，csv 與 gpkg 各一份。沒有坐標的點只留在 csv。"""
    g.drop(columns="geometry").to_csv(f"{stem}.csv", index=False, encoding="utf-8-sig", float_format="%.2f")
    g[np.isfinite(g.geometry.bounds["minx"])].to_file(f"{stem}_TWD97.gpkg", driver="GPKG")


def main(pack: Path, tmp: Path, out: Path) -> None:
    download(tmp)
    v = {y: gpd.read_file(next((pack / "00_總覽").glob(f"總覽_村里_{y}年*.gpkg"))) for y in (2011, 2021)}
    age = {y: pd.read_csv(next((pack / "06_淨移入年齡中位數").glob(f"*_{y}年_*.csv")), dtype={"村里代碼": str}, encoding="utf-8-sig") for y in v}

    folder = out / "09_戶量與25至44歲人口"
    folder.mkdir(parents=True, exist_ok=True)
    for y, h in households(tmp).items():
        t = v[y][["村里代碼", "行政區", "村里名稱", "人口數"]].astype({"村里代碼": str}).merge(h, how="left", on="村里代碼", validate="1:1")
        if t["戶數"].isna().any() or (t["人口數"] != t["核對人口數"]).any():
            raise SystemExit(f"{y} 年戶數檔和資料包的人口數對不起來：\n{t[t['人口數'] != t['核對人口數']]}")
        cols = [f"人口_{k}至{k + 4}歲" for k in (25, 30, 35, 40)]
        t = t.merge(age[y][["村里代碼", *cols]], on="村里代碼", validate="1:1")
        t["25至44歲人口數"] = t[cols].sum(axis=1)
        t.insert(3, "資料年", y)
        t = t.drop(columns=["核對人口數", *cols]).rename(columns={"戶數": "戶籍戶數"})
        save(v[y][["村里代碼", "geometry"]].astype({"村里代碼": str}).merge(t, on="村里代碼"), folder / f"戶量與25至44歲人口_原始數量_{y}年_{len(t)}里")
        print(y, "戶數", t["戶籍戶數"].sum(), "25-44 歲", t["25至44歲人口數"].sum())

    with ProcessPoolExecutor(8) as pool:
        rows = [r for part in pool.map(parse, sorted((tmp / "清冊").glob("*.pdf")), chunksize=8) for r in part]
    reg = pd.DataFrame(rows, columns=["種類", "類別", "統一編號", "核准日期", "addr"])
    ymd = reg["核准日期"].str.split("/", expand=True).astype(int)
    reg["年"] = ymd[0] + 1911
    reg["核准日期"] = reg["年"].astype(str) + "-" + ymd[1].map("{:02d}".format) + "-" + ymd[2].map("{:02d}".format)
    reg = reg[reg["年"].between(2011, 2021)]
    n = len(reg)
    reg = reg.drop_duplicates(["種類", "類別", "統一編號", "核准日期"])
    print(f"全市 {len(reg)} 筆（去掉重複 {n - len(reg)} 筆），沒有行政區 {(~reg.addr.str.contains('區')).sum()} 筆")
    # 2011 年放後面：同一個里兩年寫法不同時（塩行里、鹽行里）固定採用 2011 年的寫法
    names = [(t, x) for y in (2021, 2011) for t, x in zip(v[y]["行政區"], v[y]["村里名稱"])]
    reg = locate(reg, door_table(tmp), names)
    # 門牌坐標是人工點的，少數會落到別區；這些不採用坐標，改成只知道里
    area = v[2021].dissolve("行政區").geometry
    at = gpd.GeoSeries(gpd.points_from_xy(reg.E, reg.N), index=reg.index, crs=v[2021].crs)
    bad = reg.E.notna() & ~np.array([area[t].covers(g) if ok else False for t, g, ok in zip(reg.town, at, reg.E.notna())])
    reg.loc[bad, ["E", "N"]] = np.nan
    reg.loc[bad, "定位方式"] = np.where(reg.loc[bad, "vill"] != "", "只知道里", "無法定位")
    reg["期間"] = [next(k for k, (a, b) in PERIODS.items() if a <= y <= b) for y in reg["年"]]
    folder = out / "10_公司與商業登記"
    folder.mkdir(parents=True, exist_ok=True)
    t = reg.rename(columns={"town": "行政區", "vill": "里", "E": "TWD97_E", "N": "TWD97_N"})[
        ["種類", "類別", "統一編號", "核准日期", "年", "期間", "行政區", "里", "定位方式", "TWD97_E", "TWD97_N"]
    ].sort_values(["核准日期", "種類", "統一編號"])
    save(gpd.GeoDataFrame(t, geometry=gpd.points_from_xy(t["TWD97_E"], t["TWD97_N"]), crs=v[2021].crs), folder / "公司與商業登記_設立與歇業_2011至2021年")
    print(reg.groupby("定位方式").size().to_dict())

