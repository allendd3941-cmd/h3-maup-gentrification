"""把統計資料包轉進 H3，輸出給 SPSS 做因素分析的表格（.sav 與 .xlsx）。

補充資料（戶籍戶數、25 至 44 歲人口、公司與商業登記）由 supplement.py 產生。

兩年的里界不同（168 里、152 里）。合併、拆分或調整過里界的里先併成「共同單元」，兩年用同一組
範圍分配，否則里界變動會變成假的人口、教育和所得變化。
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import shapely
from scipy import sparse
from scipy.sparse.csgraph import connected_components

from .zones import CRS, ZoneSystem, allocate, h3_grid, h3_parent

# 每組的第一個直接由面積分配，其餘用父子編號往上加總。分析只用到 Res 7-9。
GROUPS = ((9, 8, 7, 6),)
FINE = ((10,), (11,))        # 只有看圖才用得到的細格，要另外指定才輸出
SAV = "sav"
EXCEL_RES = (6, 7, 8, 9)     # 更細的格子太多，只給 .sav
MIN_COVERAGE = 0.5      # 在研究範圍內的面積不到一半的格子不列入
MIN_NET_IN = 100        # 資料包說明：淨移入不到 100 人的網格不要解讀
MIN_SHOPS = 1           # 2011 年不到 1 家時不算變化率

# 資料包「總覽說明」列的核對用總數（2011、2021）
CONTROL = {
    "POP": ("人口數", 474541, 492248),
    "P15": ("15歲以上人口數", 406166, 430707), "UNI": ("大學以上人口數", 101939, 159406),
    "MIN": ("遷入人口數_跨區", 21151, 17197), "MOUT": ("遷出人口數_跨區", 17463, 19074),
    "FLR": ("新增住宅樓地板面積_m2", 368965, 549153), "HH": ("申報戶數", 107091, 130533),
    "TER": ("第三級產業家數", 16714, 22348),
    # 以下兩項是補充資料，核對用總數由各里相加
    "HHR": ("戶籍戶數", 159656, 183081), "Y25": ("25至44歲人口數", 155198, 155229),
}
BIZ_YEARS = {"11": ("2011至2015年", 5), "21": ("2016至2021年", 6)}      # 兩期年數不同，要換成每年才能比
LABELS = {
    "H3": "H3 網格編號", "TOWN": "占格子面積最大的行政區", "VILL": "占格子面積最大的里（2021 年里名）",
    "LNG": "格子中心經度（WGS84）", "LAT": "格子中心緯度（WGS84）",
    "AREA_KM2": "格子在研究範圍內的面積（km²）", "COVER": "格子在研究範圍內的面積比例（0-1）",
    "F1_POP": "F1 人口變化率（%）", "F2_MIG": "F2 淨遷移率變化，2021 減 2011（百分點，跨區遷移）",
    "F4_UNI": "F4 大學以上人口比例變化（百分點）",
    "F5_INC": "F5 所得中位數變化率（%，2021 年已加回 20 萬）", "F9_TER": "F9 第三級產業家數變化（家/km²）",
    "FLOOR": "新增住宅樓地板面積變化（m²/km²，2021 減 2011）",
    "HSIZE": "戶量變化，2021 減 2011（人/戶，戶籍）", "YOUNG": "25至44歲人口占比變化，2021 減 2011（百分點）",
    "NETAGE": "淨移入人口年齡中位數（歲，淨移入不到 100 人為遺漏值）",
    "BIZ": "商業與公司登記每年淨增加密度變化，2016-2021 減 2011-2015（家/km²/年）",
    "BIZ11": "2011-2015 年商業與公司登記每年淨增加密度（家/km²/年）", "BIZ21": "2016-2021 年商業與公司登記每年淨增加密度（家/km²/年）",
    "NETAGE_V": "備用：淨移入人口年齡中位數（歲，改用來源里的淨移入人數判斷是否滿 100 人）",
    "F4_RATE": "備用：F4 大學以上人口比例變化率（%）",
    "F9_RATE": "備用：F9 第三級產業家數變化率（%，2011 年不到 1 家為遺漏值）",
    "MIG11": "2011 年淨遷移率（%，跨區）", "MIG21": "2021 年淨遷移率（%，跨區）",
    "HSIZE11": "2011 年戶量（人/戶）", "HSIZE21": "2021 年戶量（人/戶）",
    "YOUNG11": "2011 年 25至44歲人口占比（%）", "YOUNG21": "2021 年 25至44歲人口占比（%）",
    "UNIP11": "2011 年大學以上人口比例（%）", "UNIP21": "2021 年大學以上人口比例（%）",
    "INC11": "2011 年所得中位數，戶數加權平均（千元）", "INC21": "2021 年所得中位數，戶數加權平均（千元，已加回 200）",
    "NETIN": "2011-2021 年淨移入人數（只計淨移入的年齡組）",
    "POP11": "2011 年人口數", "POP21": "2021 年人口數",
    "HHR11": "2011 年戶籍戶數", "HHR21": "2021 年戶籍戶數", "Y2511": "2011 年 25至44歲人口數", "Y2521": "2021 年 25至44歲人口數",
    "NEW11": "2011-2015 年設立家數（商業＋公司）", "NEW21": "2016-2021 年設立家數（商業＋公司）",
    "CLS11": "2011-2015 年歇業與解散家數（商業＋公司）", "CLS21": "2016-2021 年歇業與解散家數（商業＋公司）",
    "NETB11": "2011-2015 年淨增加家數（設立減歇業）", "NETB21": "2016-2021 年淨增加家數（設立減歇業）",
    "P1511": "2011 年 15 歲以上人口數", "P1521": "2021 年 15 歲以上人口數",
    "UNI11": "2011 年大學以上人口數", "UNI21": "2021 年大學以上人口數",
    "MIN11": "2011 年遷入人口數（跨區）", "MIN21": "2021 年遷入人口數（跨區）",
    "MOUT11": "2011 年遷出人口數（跨區）", "MOUT21": "2021 年遷出人口數（跨區）",
    "HH11": "2011 年所得稅申報戶數", "HH21": "2021 年所得稅申報戶數",
    "TER11": "2011 年第三級產業家數", "TER21": "2021 年第三級產業家數",
    "FLR11": "2011 年新增住宅樓地板面積（m²）", "FLR21": "2021 年新增住宅樓地板面積（m²）",
}
IDS = ["H3", "TOWN", "VILL", "LNG", "LAT", "AREA_KM2", "COVER"]
MAIN = ["F1_POP", "F2_MIG", "F4_UNI", "F5_INC", "F9_TER", "FLOOR", "HSIZE", "YOUNG", "BIZ"]


def group_of(name: str) -> str:
    if name in IDS:
        return "識別與位置"
    if name in MAIN:
        return "主要指標（放進因素分析）"
    if name == "NETAGE":
        return "指標，但缺值多，不要和其他欄位一起放進因素分析"
    if name in ("NETAGE_V", "BIZ11", "BIZ21", "F4_RATE", "F9_RATE"):
        return "備用指標"
    return "計算用的原始數量與比例"


def load(root: Path, extra: Path):
    def layer(folder, stem, year, n):
        g = gpd.read_file(next((root / folder).glob(f"{stem}*_{year}年_{n}*.gpkg")))
        return g.set_index(g.columns[0])

    villages = {}
    for year, n in ((2011, 168), (2021, 152)):
        v = layer("00_總覽", "總覽_村里", year, n)
        for folder in ("06_淨移入年齡中位數", "08_所得中位數_F5"):
            more = layer(folder, "", year, n).drop(columns="geometry")
            v = v.join(more[[c for c in more if c not in v]], validate="1:1")
        add = pd.read_csv(next(extra.glob(f"09_*/*_{year}年_{n}里.csv")), dtype={"村里代碼": str}, encoding="utf-8-sig")
        v.index = v.index.astype(str)
        villages[year] = v.join(add.set_index("村里代碼")[["戶籍戶數", "25至44歲人口數"]], validate="1:1")
    shops = {y: layer("00_總覽", "總覽_工商家數", y, 2834) for y in (2011, 2021)}
    if not shops[2011].index.equals(shops[2021].index):
        raise SystemExit("兩年的最小統計區不一致")
    for g in (*villages.values(), *shops.values()):
        if g.isna().any(axis=None):
            raise SystemExit("資料有缺值，請先確認")
    biz = pd.read_csv(next(extra.glob("10_*/*.csv")), encoding="utf-8-sig", dtype={"統一編號": str, "里": str})
    return villages, shops, biz[biz["定位方式"] != "無法定位"].reset_index(drop=True)


def outline(*layers):
    """研究範圍。里界之間有肉眼看不到的細縫，不清掉的話 GEOS 會把整塊面算成沒有重疊。"""
    g = shapely.unary_union(np.concatenate([shapely.set_precision(x.geometry.values, 0.001) for x in layers]))
    parts = [shapely.Polygon(q.exterior, [h for h in q.interiors if shapely.Polygon(h).area > 1000]) for q in shapely.get_parts(g)]
    return shapely.unary_union(parts)


def common_units(v0, v1):
    """兩年重疊超過較小那個里 2% 的里相連成一組；低於 2% 視為圖資細縫。"""
    i, j = shapely.STRtree(v1.geometry.values).query(v0.geometry.values, predicate="intersects")
    share = shapely.area(shapely.intersection(v0.geometry.values[i], v1.geometry.values[j]))
    share = share / np.minimum(v0.area.to_numpy()[i], v1.area.to_numpy()[j])
    i, j = i[share > 0.02], j[share > 0.02]
    n = len(v0) + len(v1)
    _, lab = connected_components(sparse.coo_matrix((np.ones(len(i)), (i, len(v0) + j)), shape=(n, n)), directed=False)
    return lab[: len(v0)], lab[len(v0):]


def unit_counts(villages, survival, l0, l1) -> pd.DataFrame:
    """每個共同單元可以相加的量。"""
    v0, v1 = villages[2011], villages[2021]
    out = {}
    for yy, v, lab in (("11", v0, l0), ("21", v1, l1)):
        add = lambda x: pd.Series(np.asarray(x, float)).groupby(lab).sum()
        for k, (col, *_) in CONTROL.items():
            if k != "TER":
                out[k + yy] = add(v[col])
        out["INCHH" + yy] = add(v["所得中位數_可比較_千元"] * v["申報戶數"])
    births = {"2012": pd.Series(v0["出生數_2012至2016年"].to_numpy(float)).groupby(l0).sum(),
              "2017": pd.Series(v0["出生數_2017至2021年_舊里部分"].to_numpy(float)).groupby(l0).sum()
              + pd.Series(v1["出生數_2017至2021年_新里部分"].to_numpy(float)).groupby(l1).sum()}
    ages = [c for c in v1 if c.startswith("人口_")]
    if len(ages) != len(survival):
        raise SystemExit("存活率的年齡組和人口欄位對不起來")
    for n, (col, rate) in enumerate(zip(ages, survival["存活率"])):
        now = pd.Series(v1[col].to_numpy(float)).groupby(l1).sum()
        start = {0: births["2017"], 1: births["2012"]}.get(n)
        if start is None:
            start = pd.Series(v0[ages[n - 2]].to_numpy(float)).groupby(l0).sum()
        out[f"NET{n:02d}"] = now - start * rate
    return pd.DataFrame(out)


def place(fine: ZoneSystem, biz: pd.DataFrame, v0, v1) -> sparse.csr_matrix:
    """每筆登記落在哪一格。有坐標的放進所在格子；只知道里的依里的面積分攤。"""
    cells = fine.gdf.geometry.values
    A = {n: allocate(cells, v.geometry.values).tocsc() for n, v in (("v0", v0), ("v1", v1))}
    name = {n: {k: i for i, k in enumerate(zip(v["行政區"], v["村里名稱"]))} for n, v in (("v0", v0), ("v1", v1))}
    has = biz["TWD97_E"].notna().to_numpy()
    pt = gpd.GeoSeries(gpd.points_from_xy(biz["TWD97_E"][has], biz["TWD97_N"][has]), crs=CRS).to_crs(4326)
    pos = {c: i for i, c in enumerate(fine.ids)}
    rows = [pos[h3.latlng_to_cell(q.y, q.x, fine.resolution)] for q in pt]
    M = [sparse.coo_matrix((np.ones(len(rows)), (rows, np.flatnonzero(has))), shape=(len(cells), len(biz)))]
    r, c, d = [], [], []
    for k in np.flatnonzero(~has):
        key = (biz["行政區"][k], biz["里"][k])
        n = "v1" if key in name["v1"] else "v0"
        col = A[n][:, name[n][key]].tocoo()
        r.append(col.row), c.append(np.full(col.nnz, k)), d.append(col.data)
    M.append(sparse.coo_matrix((np.concatenate(d), (np.concatenate(r), np.concatenate(c))), shape=M[0].shape))
    return (M[0] + M[1]).tocsr()


def biz_counts(biz: pd.DataFrame) -> pd.DataFrame:
    out = {}
    for yy, (period, _) in BIZ_YEARS.items():
        for k, act in (("NEW", "設立"), ("CLS", "歇業")):
            out[k + yy] = ((biz["期間"] == period) & (biz["類別"] == act)).to_numpy(float)
    return pd.DataFrame(out)


def net_age(net: np.ndarray):
    """淨移入年齡中位數。負的年齡組當 0。"""
    pos = np.clip(net, 0, None)
    total, cum = pos.sum(axis=1), pos.cumsum(axis=1)
    k = (cum > total[:, None] / 2).argmax(axis=1)
    r = np.arange(len(pos))
    age = 5 * k + 5 * np.divide(total / 2 - (cum[r, k] - pos[r, k]), pos[r, k], out=np.zeros(len(pos)), where=pos[r, k] > 0)
    return total, age


def indicators(q: pd.DataFrame, km2: np.ndarray) -> pd.DataFrame:
    """q 是每個空間單元的總量。先加總才相除。"""
    div = lambda a, b, least=1e-6: np.where(b > least, a / np.where(b > least, b, 1), np.nan)
    d = pd.DataFrame(index=q.index)
    for yy in ("11", "21"):
        d["MIG" + yy] = 100 * div(q["MIN" + yy] - q["MOUT" + yy], q["POP" + yy])
        d["HSIZE" + yy] = div(q["POP" + yy], q["HHR" + yy])
        d["YOUNG" + yy] = 100 * div(q["Y25" + yy], q["POP" + yy])
        d["NETB" + yy] = q["NEW" + yy] - q["CLS" + yy]
        d["BIZ" + yy] = d["NETB" + yy] / BIZ_YEARS[yy][1] / km2
        d["UNIP" + yy] = 100 * div(q["UNI" + yy], q["P15" + yy])
        d["INC" + yy] = div(q["INCHH" + yy], q["HH" + yy])
    d["F1_POP"] = 100 * div(q.POP21 - q.POP11, q.POP11)
    d["F2_MIG"] = d.MIG21 - d.MIG11
    d["HSIZE"] = d.HSIZE21 - d.HSIZE11
    d["YOUNG"] = d.YOUNG21 - d.YOUNG11
    d["BIZ"] = d.BIZ21 - d.BIZ11
    d["F4_UNI"] = d.UNIP21 - d.UNIP11
    d["F5_INC"] = 100 * div(d.INC21 - d.INC11, d.INC11)
    d["F9_TER"] = (q.TER21 - q.TER11) / km2
    d["FLOOR"] = (q.FLR21 - q.FLR11) / km2
    d["F4_RATE"] = 100 * div(d.F4_UNI, d.UNIP11)
    d["F9_RATE"] = 100 * div(q.TER21 - q.TER11, q.TER11, MIN_SHOPS - 1e-9)
    d["NETIN"], age = net_age(q.filter(regex=r"^NET\d").to_numpy())
    d["NETAGE"] = np.where(d.NETIN >= MIN_NET_IN, age, np.nan)
    d["NETAGE_V"] = np.where(q.NETSRC >= MIN_NET_IN, age, np.nan)
    return d


def prepare(root: Path, extra: Path):
    villages, shops, biz = load(root, extra)
    v0, v1 = villages[2011], villages[2021]
    survival = pd.read_csv(root / "06_淨移入年齡中位數" / "存活率.csv", encoding="utf-8-sig")
    study = outline(v0, v1)
    if abs(study.area / v1.area.sum() - 1) > 1e-6:
        raise SystemExit("研究範圍和里的面積加總對不起來")
    l0, l1 = common_units(v0, v1)
    units = gpd.GeoDataFrame(geometry=v1.geometry.values, crs=v1.crs).dissolve(l1)
    counts = unit_counts(villages, survival, l0, l1)
    ter = np.column_stack([shops[y]["第三級產業家數"].to_numpy(float) for y in (2011, 2021)])
    return v0, v1, shops, study, l0, l1, units, counts, ter, biz


def build(root: Path, extra: Path, group):
    """算出一組解析度的完整表格（含範圍邊緣的格子）。"""
    v0, v1, shops, study, _, _, units, counts, ter, biz = prepare(root, extra)
    fine = h3_grid(study, group[0])
    if abs(fine.gdf.area_in.sum() / study.area - 1) > 1e-6:
        raise SystemExit("格子面積加總和研究範圍對不起來")
    cells = fine.gdf.geometry.values
    clipped = shapely.intersection(shops[2011].geometry.values, study)
    fine.alloc = {"unit": allocate(cells, units.geometry.values), "shop": allocate(cells, clipped),
                  "v1": allocate(cells, v1.geometry.values), "biz": place(fine, biz, v0, v1)}
    source = np.clip(counts.filter(regex=r"^NET\d").to_numpy(), 0, None).sum(axis=1)      # 每個來源單元的淨移入人數
    flags = biz_counts(biz)
    full = {}
    for r in group:
        z = fine if r == fine.resolution else h3_parent(fine, r)
        q = pd.DataFrame(z.alloc["unit"] @ counts.to_numpy(), index=z.gdf.index, columns=counts.columns)
        q[["TER11", "TER21"]] = z.alloc["shop"] @ ter
        q[list(flags)] = z.alloc["biz"] @ flags.to_numpy()
        w = z.alloc["unit"] @ source
        q["NETSRC"] = np.divide(z.alloc["unit"] @ source**2, w, out=np.zeros_like(w), where=w > 0)
        km2 = z.gdf.area_in.to_numpy() / 1e6
        t = pd.concat([q, indicators(q, km2)], axis=1)
        big = v1.iloc[np.asarray(z.alloc["v1"].multiply(v1.area.to_numpy()).tocsr().argmax(axis=1)).ravel()]
        pt = z.gdf.geometry.centroid.to_crs(4326)
        t["H3"], t["TOWN"], t["VILL"] = t.index, big["行政區"].to_numpy(), big["村里名稱"].to_numpy()
        t["LNG"], t["LAT"], t["AREA_KM2"], t["COVER"] = pt.x, pt.y, km2, z.gdf.coverage
        full[r] = t[list(LABELS)]
    return full


def merged_villages(root: Path, extra: Path) -> pd.DataFrame:
    v0, v1, _, _, l0, l1, units, *_ = prepare(root, extra)
    merged = []
    for k in range(len(units)):
        a, b = v0[l0 == k], v1[l1 == k]
        if len(a) > 1 or len(b) > 1:
            merged.append({"行政區": b["行政區"].iloc[0], "2011 年的里": "、".join(a["村里名稱"]), "2021 年的里": "、".join(b["村里名稱"]),
                           "2011 年人口": a["人口數"].sum(), "2021 年人口": b["人口數"].sum()})
    return pd.DataFrame(merged)


def check_table(full, biz) -> pd.DataFrame:
    rows, flags = [], biz_counts(biz).sum()
    control = {k: ((f"2011 {n}", a), (f"2021 {n}", b)) for k, (n, a, b) in CONTROL.items()}
    for k, n in (("NEW", "設立家數"), ("CLS", "歇業與解散家數")):
        control[k] = tuple((f"{BIZ_YEARS[yy][0]} {n}", flags[k + yy]) for yy in BIZ_YEARS)
    for k, pair in control.items():
        for yy, (name, want) in zip(BIZ_YEARS, pair):
            row = {"項目": name, "原始資料總數": want}
            for r, t in full.items():
                row[f"Res {r} 全部格子"] = t[k + yy].sum()
            for r, t in full.items():
                row[f"Res {r} 表內格子占比"] = t.loc[t.COVER >= MIN_COVERAGE, k + yy].sum() / t[k + yy].sum()
            rows.append(row)
    return pd.DataFrame(rows)


def used(t: pd.DataFrame) -> pd.DataFrame:
    return t[t.COVER >= MIN_COVERAGE].reset_index(drop=True)


def write_sav(folder: Path, full):
    import pyreadstat

    folder.mkdir(parents=True, exist_ok=True)
    for r, t in full.items():
        t = used(t)
        pyreadstat.write_sav(
            t, str(folder / f"H3_Res{r:02d}.sav"), column_labels=LABELS, file_label=f"H3 Res {r}, 2011-2021",
            compress=True,
            variable_measure={c: "nominal" if c in ("H3", "TOWN", "VILL") else "scale" for c in t},
            variable_format={c: "F12.3" for c in t if c not in ("H3", "TOWN", "VILL", "LNG", "LAT")} | {"LNG": "F12.6", "LAT": "F12.6"},
        )


def write_excel(path: Path, full, merged, biz):
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    path.parent.mkdir(parents=True, exist_ok=True)
    tables = {r: used(t) for r, t in full.items()}
    info = pd.DataFrame([{"變數名稱": k, "分類": group_of(k), "意思": v,
                          **{f"Res {r} 有效格數": int(t[k].notna().sum()) for r, t in tables.items()}} for k, v in LABELS.items()])
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        info.to_excel(w, sheet_name="欄位說明", index=False)
        for r, t in ((r, tables[r]) for r in EXCEL_RES):
            t.to_excel(w, sheet_name=f"H3_Res{r}", index=False)
        merged.to_excel(w, sheet_name="里界合併對照", index=False)
        check_table(full, biz).to_excel(w, sheet_name="總數核對", index=False)
        for ws in w.book.worksheets:
            ws.freeze_panes = "B2"
            ws.auto_filter.ref = ws.dimensions
            for c in ws[1]:
                c.font, c.fill, c.alignment = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="4D5B57"), Alignment(vertical="center")
            data = ws.title.startswith("H3_")
            for n, col in enumerate(ws.iter_cols(), 1):
                wide = lambda v: sum(2 if ord(ch) > 255 else 1 for ch in str(v))
                ws.column_dimensions[get_column_letter(n)].width = (18 if n == 1 else 12) if data else min(60, max(wide(c.value) for c in col) + 3)
                pct = str(col[0].value).endswith("占比")
                for c in col[1:]:
                    if isinstance(c.value, float):
                        c.number_format = "0.0%" if pct else "0.000000" if col[0].value in ("LNG", "LAT") else "#,##0.00" if data else "#,##0"


def main(root: Path, extra: Path, out: Path, fine: bool = False):
    groups = GROUPS + FINE if fine else GROUPS
    with ProcessPoolExecutor(len(groups)) as pool:
        parts = list(pool.map(build, [root] * len(groups), [extra] * len(groups), groups))
    full = dict(sorted((r, t) for part in parts for r, t in part.items()))
    write_sav(out / SAV, full)
    write_excel(out / "H3統計表.xlsx", full, merged_villages(root, extra), load(root, extra)[2])
    for r, t in full.items():
        print(f"Res {r}: {len(used(t))} 格")

