"""把 bivariate 的結果整理成一個 QGIS 檔案包：一個 GeoPackage、各尺度統計和穩健性檢查。

樣式和專案檔要用 QGIS 自己的 Python 另外產生，見 qgis_project.py。
"""
from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import pandas as pd
import shapely

from . import bivariate as b
from . import table as st
from .grids import add_aliases

UNITS = {"h3_7": ("res7", "Res 7"), "h3_8": ("res8", "Res 8"), "h3_9": ("res9", "Res 9"), "village": ("village", "里")}
RESULT = ["GI", "BCI", "GAIN_M2", "LOSS_M2", "KEEP_M2", "GI_LAG", "BCI_LAG", "LEE", "LEE_P", "LEE_PFDR", "TYPE", "TYPE_P05"]
GPKG = "MAUP結果.gpkg"


def main(folder: Path, villages: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    (out / GPKG).unlink(missing_ok=True)
    aliases.clear()
    labels = {**{c: st.LABELS[c] for c in st.MAIN}, **b.LABELS, "GI": "仕紳化指數（Z 分數加權，0 是 Res 7 全區平均）", "TYPE": "類型，全部單元（前仕紳化、後建成地）", "TYPE_P05": "類型，未校正 p 大於 0.05 記為 NS"}
    s = json.loads((folder / "summary.json").read_text(encoding="utf-8"))
    rows = []
    for u in s["units"]:
        layer, name = UNITS[u["key"]]
        g = gpd.read_file(folder / f"{b.FILES[u['key']]}.gpkg")
        cols = ["ID", "TOWN", "VILL", "AREA_KM2", *RESULT, *st.MAIN]
        g = g[cols + ["geometry"]]
        g.to_file(out / GPKG, layer=layer, driver="GPKG")
        add = {c: labels[c] for c in cols}
        rows.append({
            "單元": name, "圖層": layer, "單元數": u["n"], "平均面積_km2": round(u["mean_km2"], 3),
            "Lee_L": round(u["L"], 4), "一般置換_p": round(u["L_p"], 4), "保留聚集_p": round(u["L_p_autocorr"], 4),
            "Pearson_r": round(u["pearson"], 4), "Pearson_p": round(u["pearson_p"], 4), "Moran_I_GI": round(u["I_GI"], 4), "Moran_I_BCI": round(u["I_BCI"], 4),
            **{k: u["types"].get(k, 0) for k in ("HH", "HL", "LH", "LL")},
            **{f"{k}_p05": u["types_p05"].get(k, 0) for k in ("HH", "HL", "LH", "LL")},
            "FDR校正後顯著單元數": u["n"] - u["types_fdr"].get("NS", 0),
            "與Res7同類型面積比例": 1.0 if u["key"] == "h3_7" else round(s["agreement"][u["key"]]["方向"]["agree"], 4)})
        aliases.append((layer, add))
    v = gpd.read_file(villages)
    v["geometry"] = shapely.set_precision(v.geometry.values, 1)
    town = v.dissolve("行政區").reset_index()[["行政區", "geometry"]].rename(columns={"行政區": "TOWN"})
    # 里界細縫造成的小洞補起來
    town["geometry"] = [shapely.union_all([shapely.Polygon(p.exterior, [h for h in p.interiors if shapely.Polygon(h).area > 10000]) for p in shapely.get_parts(g)]) for g in town.geometry]
    town.to_file(out / GPKG, layer="town", driver="GPKG")
    aliases.append(("town", {"TOWN": "行政區"}))
    merge_aliases(out / GPKG)
    pd.DataFrame(rows).to_csv(out / "各尺度統計.csv", index=False, encoding="utf-8-sig")
    c = pd.DataFrame(s["units"][0]["checks"])
    c = c.rename(columns={"n": "格數", "pearson": "Pearson_r", "L": "Lee_L", "p": "一般置換_p", "p_autocorr": "保留聚集_p"}).round(4)
    c.to_csv(out / "Res7穩健性檢查.csv", index=False, encoding="utf-8-sig")


aliases = []


def merge_aliases(path: Path):
    """add_aliases 每個檔案只能建一次擴充表，所以第一個圖層用它，其餘直接補資料。"""
    import sqlite3

    first, *rest = aliases
    add_aliases(path, *first)
    db = sqlite3.connect(path)
    with db:
        db.executemany("INSERT INTO gpkg_data_columns (table_name, column_name, name) VALUES (?, ?, ?)", [(l, c, f"{c} {t}") for l, d in rest for c, t in d.items()])
    db.close()

