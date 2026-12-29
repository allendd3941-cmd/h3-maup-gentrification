"""仕紳化指數（GI）和建成地變遷指數（BCI）的空間雙變量相關，並比較不同空間單元。

GI 是九項指標 Z 分數的加權和。Z 分數一律用 Res 7 的平均與標準差，所以各種單元的 GI 可以互相比較。
"""
from __future__ import annotations

import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import pyreadstat
import shapely
from scipy import stats

from . import compare, lees_l
from . import table as st
from .grids import add_aliases
from .zones import ZoneSystem, allocate, hexagons, neighbors

GAIN, LOSS = 3, 1            # 建成地變化圖資的 gridcode：3 新增、2 維持、1 消失、0 非建成地
PERM, SEED, ALPHA = 9999, 20261228, 0.05
HEX = (7, 8, 9)
FILES = {"h3_7": "雙變量_H3_Res07", "h3_8": "雙變量_H3_Res08", "h3_9": "雙變量_H3_Res09", "village": "雙變量_里"}
LABELS = {
    "ID": "單元編號（H3 編號或里的代號）", "TOWN": "行政區", "VILL": "里", "AREA_KM2": "面積（km²）",
    "GI": "仕紳化指數（Z 分數加權，0 為 93 個 Res 7 格子的平均）", "BCI": "建成地變遷指數（%）",
    "GAIN_M2": "新增建成地（m²）", "LOSS_M2": "消失建成地（m²）", "KEEP_M2": "維持建成地（m²）",
    "GI_LAG": "鄰居的仕紳化指數平均", "BCI_LAG": "鄰居的建成地變遷指數平均",
    "LEE": "局部 Lee's L", "LEE_P": "局部 p 值（未校正）", "LEE_PFDR": "局部 p 值（FDR 校正）",
    "TYPE": "類型，不考慮顯著性（前仕紳化、後建成地）", "TYPE_P05": "類型，未校正 p 大於 0.05 記為 NS", "TYPE_SIG": "類型，校正後不顯著記為 NS",
}


def read_weights(path: Path) -> dict:
    """權重表：指標代碼對應 (占總指數的權重, 方向)。"""
    t = pd.read_csv(path, encoding="utf-8-sig")
    if set(t["代碼"]) != set(st.MAIN) or abs(t["權重"].sum() - 1) > 1e-9 or not t["方向"].isin([1, -1]).all():
        raise SystemExit("權重表要有九項指標，權重合計為 1，方向是 1 或 -1")
    return {k: (w, d) for k, w, d in zip(t["代碼"], t["權重"], t["方向"])}


def score(t: pd.DataFrame, base: pd.DataFrame, weight: dict, skip=()) -> pd.Series:
    """Z 分數乘上權重後相加。skip 的指標不算，其餘權重按比例放大到合計為 1。"""
    use = {k: v for k, v in weight.items() if k not in skip}
    total = sum(w for w, _ in use.values())
    return sum(sign * (t[k] - base[k].mean()) / base[k].std(ddof=0) * w / total for k, (w, sign) in use.items())


def areas_by(change: gpd.GeoDataFrame, polys: np.ndarray, ids) -> pd.DataFrame:
    """每個單元內新增、消失、維持的建成地面積（m²）。"""
    s, t = shapely.STRtree(polys).query(change.geometry.values, predicate="intersects")
    a = shapely.area(shapely.intersection(change.geometry.values[s], polys[t]))
    d = pd.DataFrame({"zone": np.asarray(ids)[t], "code": change["gridcode"].to_numpy()[s], "a": a})
    d = d.pivot_table(index="zone", columns="code", values="a", aggfunc="sum", fill_value=0)
    return d.rename(columns={GAIN: "GAIN_M2", LOSS: "LOSS_M2", 2: "KEEP_M2"})[["GAIN_M2", "LOSS_M2", "KEEP_M2"]]


def village_table(root: Path, extra: Path):
    """142 個共同單元（兩年里界統一後）的指標。"""
    v0, v1, shops, study, l0, l1, units, counts, ter, biz = st.prepare(root, extra)
    q = counts.copy()
    polys = units.geometry.values
    q[["TER11", "TER21"]] = allocate(polys, shapely.intersection(shops[2011].geometry.values, study)) @ ter
    where = {(a, b): k for v, lab in ((v0, l0), (v1, l1)) for a, b, k in zip(v["行政區"], v["村里名稱"], lab)}
    has = biz["TWD97_E"].notna().to_numpy()
    pts = shapely.points(biz["TWD97_E"][has], biz["TWD97_N"][has])
    near = shapely.STRtree(polys).nearest(pts)          # 落在里內的距離是 0，只有里界細縫上的點會用到最近
    unit = np.empty(len(biz), int)
    unit[has] = near
    unit[~has] = [where[k] for k in zip(biz["行政區"][~has], biz["里"][~has])]
    flags = st.biz_counts(biz)
    q[list(flags)] = flags.groupby(unit).sum().reindex(range(len(units)), fill_value=0).to_numpy()
    q["NETSRC"] = 0.0
    km2 = units.area.to_numpy() / 1e6
    t = st.indicators(q, km2)
    t["AREA_KM2"] = km2
    first = pd.DataFrame({"k": l1, "TOWN": v1["行政區"].to_numpy(), "VILL": v1["村里名稱"].to_numpy()}).groupby("k").agg({"TOWN": "first", "VILL": "、".join})
    t["TOWN"], t["VILL"] = first["TOWN"], first["VILL"]
    t.index = [f"U{k:03d}" for k in t.index]
    return gpd.GeoDataFrame(t, geometry=polys, crs=3826), study


def autocorrelated_p(x, y, W, seed=SEED):
    """假設兩個指數無關、但各自的空間聚集程度不變時的雙尾 p 值（Moran spectral randomization，Wagner & Dray 2015）。

    一般的置換檢定會把聚集也打散，兩個各自會聚集的變數容易被判成有關。這裡只打散 BCI 的位置型態，保留它的 Moran's I。
    """
    n = len(x)
    C = np.eye(n) - 1 / n
    B = C @ W.toarray() @ C
    _, v = np.linalg.eigh((B + B.T) / 2)
    Wr, zx, zy = lees_l.row_standardize(W), lees_l.zscore(x), lees_l.zscore(y)
    a, lx, rng, sims = v.T @ zy, Wr @ zx, np.random.default_rng(seed), []
    for s in range(0, PERM, 500):
        fake = v @ (a[:, None] * rng.choice([-1.0, 1.0], (n, min(500, PERM - s))))
        sims.append(lx @ (Wr @ fake) / n)
    sims, stat = np.concatenate(sims), (lx * (Wr @ zy)).mean()
    return float(((np.abs(sims) >= abs(stat) - 1e-12).sum() + 1) / (PERM + 1))


def analyse(job):
    """一套空間單元的全部統計。"""
    key, g, extra_runs = job
    kind = "unit" if key == "village" else "h3"
    z = ZoneSystem(key, key, kind, g)
    W = neighbors(z, np.ones(len(g), bool))
    alone = np.asarray(W.sum(axis=1)).ravel() == 0
    g, W = g[~alone].copy(), W[~alone][:, ~alone]
    x, y = g["GI"].to_numpy(float), g["BCI"].to_numpy(float)
    kw = dict(permutations=PERM, alpha=ALPHA, seed=SEED)
    L = lees_l.lees_l(x, y, W, **kw)
    mx, my = lees_l.moran(x, W, **kw), lees_l.moran(y, W, **kw)
    Wr = lees_l.row_standardize(W)
    g["GI_LAG"], g["BCI_LAG"] = Wr @ x, Wr @ y
    g["LEE"], g["LEE_P"], g["LEE_PFDR"], g["TYPE"], g["TYPE_SIG"] = L.local, L.local_p, L.local_p_fdr, L.types, L.types_sig
    g["TYPE_P05"] = np.where(L.local_p <= ALPHA, L.types, "NS")
    r, rho = stats.pearsonr(x, y), stats.spearmanr(x, y)
    s = {
        "key": key, "n": len(g), "isolated": int(alone.sum()), "mean_km2": float(g["AREA_KM2"].mean()),
        "GI": [float(f(x)) for f in (np.mean, np.std, np.min, np.max)], "BCI": [float(f(y)) for f in (np.mean, np.std, np.min, np.max)],
        "pearson": float(r[0]), "pearson_p": float(r[1]), "spearman": float(rho[0]), "spearman_p": float(rho[1]),
        "L": L.stat, "L_expected": L.expected, "L_p": L.p, "L_p_autocorr": autocorrelated_p(x, y, W), "I_GI": mx.stat, "I_GI_p": mx.p, "I_BCI": my.stat, "I_BCI_p": my.p,
        "types": g["TYPE"].value_counts().to_dict(), "types_p05": g["TYPE_P05"].value_counts().to_dict(), "types_fdr": g["TYPE_SIG"].value_counts().to_dict(),
    }
    if extra_runs:
        s["checks"] = checks(g, W)
    return key, g, s


def checks(g, W) -> list:
    """Res 7 換一種做法，看結論會不會變。"""
    from scipy import sparse

    x, y = g["GI"].to_numpy(float), g["BCI"].to_numpy(float)
    rank = lambda v: stats.rankdata(v)
    out = []

    def add(name, a, b, w):
        r = lees_l.lees_l(a, b, w, permutations=PERM, alpha=ALPHA, seed=SEED)
        out.append({"做法": name, "n": len(a), "pearson": float(np.corrcoef(a, b)[0, 1]), "L": r.stat, "p": r.p, "p_autocorr": autocorrelated_p(a, b, w)})

    add("主要結果", x, y, W)
    add("鄰居平均把自己也算進去", x, y, W + sparse.identity(len(x)))
    add("兩個指數都改用排名", rank(x), rank(y), W)
    add("GI 拿掉新增住宅樓地板", g["GI_NOFLOOR"].to_numpy(), y, W)
    add("建成地只算超過 300 m² 的圖塊", x, g["BCI_BIG"].to_numpy(), W)
    for label, v, k in (("BCI", y, 1), ("BCI", y, 3), ("GI", x, 1), ("GI", x, 3)):
        keep = np.ones(len(x), bool)
        keep[np.argsort(-v)[:k]] = False
        w = W[keep][:, keep]
        ok = np.asarray(w.sum(axis=1)).ravel() > 0
        add(f"拿掉 {label} 最高的 {k} 格", x[keep][ok], y[keep][ok], w[ok][:, ok])
    return out


def write_layer(path: Path, name: str, g: gpd.GeoDataFrame):
    path.unlink(missing_ok=True)
    names = LABELS | {c: st.LABELS[c] for c in st.MAIN}
    t = g[[c for c in names if c in g and c != "ID"] + ["geometry"]].copy()
    t.insert(0, "ID", g.index)
    t.to_file(path, layer=name, driver="GPKG")
    add_aliases(path, name, {c: names[c] for c in t if c in names})


def main(root, extra, savs, weights, shp, out):
    out.mkdir(parents=True, exist_ok=True)
    weight = read_weights(weights)
    tables = {r: pyreadstat.read_sav(str(savs / f"H3_Res{r:02d}.sav"))[0].set_index("H3") for r in HEX}
    base = tables[7]

    change = gpd.read_file(shp).set_crs(3826, allow_override=True)
    change = change[change["gridcode"] > 0].reset_index(drop=True)
    change["geometry"] = shapely.make_valid(change.geometry.values)
    village, study = village_table(root, extra)
    # 和統計表一樣：先分到 Res 9，再用父子編號往上加總
    ring = gpd.GeoSeries([study.buffer(600)], crs=3826).to_crs(4326).iloc[0]
    fine = hexagons(sorted(h3.geo_to_cells(ring, 9)))
    built = {9: areas_by(change, fine.values, fine.index)}
    big = areas_by(change[change.area > 300], fine.values, fine.index)
    built[9]["NET_BIG_M2"] = (big["GAIN_M2"] - big["LOSS_M2"]).reindex(built[9].index).fillna(0)
    for r in (8, 7):
        built[r] = built[9].groupby([h3.cell_to_parent(c, r) for c in built[9].index]).sum()
    totals = {"圖資": change.assign(a=change.area).groupby("gridcode")["a"].sum().to_dict(), "Res 9 全部格子": built[9].sum().to_dict()}

    jobs = []
    for r, t in tables.items():
        g = gpd.GeoDataFrame(t.copy(), geometry=hexagons(t.index).to_numpy(), crs=3826)
        jobs.append((f"h3_{r}", g, built[r].reindex(g.index).fillna(0)))
    jobs.append(("village", village, areas_by(change, village.geometry.values, village.index).reindex(village.index).fillna(0)))
    ready = []
    for key, g, b in jobs:
        g = g.join(b)
        g["GI"] = score(g, base, weight)
        g["GI_NOFLOOR"] = score(g, base, weight, skip=("FLOOR",))
        g["BCI"] = (g["GAIN_M2"] - g["LOSS_M2"]) / (g["AREA_KM2"] * 1e6) * 100
        if "NET_BIG_M2" in g:
            g["BCI_BIG"] = g["NET_BIG_M2"] / (g["AREA_KM2"] * 1e6) * 100
        g.index.name = "zone_id"
        ready.append((key, g, key == "h3_7"))
    with ProcessPoolExecutor(len(ready)) as pool:
        done = list(pool.map(analyse, ready))

    summary = {"建成地面積核對_m2": totals, "units": [s for *_, s in done], "agreement": {}}
    typed = {k: g.assign(lee_type=g["TYPE"]) for k, g, _ in done}
    sig = {k: g.assign(lee_type=g["TYPE_SIG"]) for k, g, _ in done}
    for k in ("h3_8", "h3_9", "village"):
        summary["agreement"][k] = {"方向": compare.agreement(compare.overlap_table(typed["h3_7"], typed[k], study)),
                                   "顯著類型": compare.agreement(compare.overlap_table(sig["h3_7"], sig[k], study))}
    for k, g, _ in done:
        write_layer(out / f"{FILES[k]}.gpkg", FILES[k], g)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    for s in summary["units"]:
        print(f"{s['key']}: {s['n']} 個單元，L = {s['L']:.4f}，一般置換 p = {s['L_p']:.4f}，保留聚集 p = {s['L_p_autocorr']:.4f}")

