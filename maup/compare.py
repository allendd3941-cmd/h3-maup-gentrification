"""分區效應：比較兩套空間單元的局部關聯類型是否落在同樣的地方。"""
from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

CATS = ["HH", "HL", "LH", "LL", "NS"]


def overlap_table(a: gpd.GeoDataFrame, b: gpd.GeoDataFrame, study) -> pd.DataFrame:
    """兩套單元的類型在空間上重疊的面積。列是 a 的類型，欄是 b 的類型。只算兩邊都有結果的地方。"""
    a, b = a[a.lee_type.isin(CATS)], b[b.lee_type.isin(CATS)]
    ga = shapely.intersection(a.geometry.values, study)
    gb = b.geometry.values
    i, j = shapely.STRtree(gb).query(ga, predicate="intersects")
    area = shapely.area(shapely.intersection(ga[i], gb[j]))
    t = pd.DataFrame({"a": a.lee_type.to_numpy()[i], "b": b.lee_type.to_numpy()[j], "area": area})
    return t.pivot_table(index="a", columns="b", values="area", aggfunc="sum").reindex(index=CATS, columns=CATS).fillna(0.0)


def agreement(t: pd.DataFrame) -> dict:
    """面積一致率、Cohen's kappa，以及出入格子（HL、LH）的 Jaccard 重疊度。"""
    m = t.to_numpy()
    tot = m.sum()
    if tot == 0:
        return {"agree": None, "kappa": None, "jaccard": None, "mismatch_a": None, "mismatch_b": None}
    po = np.trace(m) / tot
    pe = (m.sum(axis=0) @ m.sum(axis=1)) / tot**2
    mm = [CATS.index("HL"), CATS.index("LH")]
    same = sum(m[k, k] for k in mm)
    sa, sb = m[mm].sum(), m[:, mm].sum()
    cross = m[np.ix_(mm, mm)].sum()  # 兩邊都是出入格子，但類型可能不同
    union = sa + sb - cross
    return {
        "agree": float(po),
        "kappa": float((po - pe) / (1 - pe)) if pe < 1 - 1e-12 else None,
        "jaccard": float(same / union) if union > 0 else None,
        "mismatch_a": float(sa / tot),
        "mismatch_b": float(sb / tot),
    }
