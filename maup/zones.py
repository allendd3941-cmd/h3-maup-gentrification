"""空間單元：建立 H3 網格、面積加權分配、依父子編號加總、鄰接關係。"""
from __future__ import annotations

from dataclasses import dataclass, field

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import shapely
from scipy import sparse

CRS = "EPSG:3826"  # TWD97 / TM2 121 分帶，面積都用這個坐標系計算


@dataclass
class ZoneSystem:
    """一套空間單元，可能是某個 H3 解析度，也可能是里。"""

    key: str                      # h3_8、village
    label: str
    kind: str                     # "h3" 或 "unit"
    gdf: gpd.GeoDataFrame         # index 是單元代碼；欄位 geometry、area_in、coverage
    resolution: int | None = None
    alloc: dict[str, sparse.csr_matrix] = field(default_factory=dict)
    # alloc[來源圖層]：列是本單元，欄是來源單元，值是「來源單元分給本單元的比例」

    @property
    def ids(self) -> np.ndarray:
        return self.gdf.index.to_numpy()


def hexagons(cells) -> gpd.GeoSeries:
    polys = [shapely.Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(c)]) for c in cells]
    return gpd.GeoSeries(polys, index=pd.Index(cells, name="zone_id"), crs=4326).to_crs(CRS)


def overlap(cells: np.ndarray, polys: np.ndarray) -> sparse.csr_matrix:
    """重疊面積，列是格子、欄是面。整格都在面裡的直接用格子面積，只有邊界上的才算交集。"""
    tree = shapely.STRtree(cells)
    p, c = tree.query(polys, predicate="intersects")
    pi, ci = tree.query(polys, predicate="contains")
    n = len(polys)
    whole = np.isin(c.astype(np.int64) * n + p, ci.astype(np.int64) * n + pi)
    area = shapely.area(cells[c])
    area[~whole] = shapely.area(shapely.intersection(cells[c[~whole]], polys[p[~whole]]))
    A = sparse.coo_matrix((area, (c, p)), shape=(len(cells), n)).tocsr()
    A.eliminate_zeros()
    return A


def allocate(cells: np.ndarray, polys: np.ndarray) -> sparse.csr_matrix:
    """面積加權，每個來源單元都全數分完。"""
    A = overlap(cells, polys)
    total = np.asarray(A.sum(axis=0)).ravel()
    if (total <= 0).any():
        raise ValueError("有來源單元完全在研究範圍外")
    return (A @ sparse.diags(1 / total)).tocsr()


def h3_grid(study, res: int) -> ZoneSystem:
    """涵蓋研究範圍的格子（含只壓到邊緣的格子）。"""
    ring = study.buffer(h3.average_hexagon_edge_length(res, unit="m") * 2.5)
    hexes = hexagons(sorted(h3.geo_to_cells(gpd.GeoSeries([ring], crs=CRS).to_crs(4326).iloc[0], res)))
    area = overlap(hexes.values, np.array([study])).toarray().ravel()
    gdf = gpd.GeoDataFrame({"area_in": area}, index=hexes.index, geometry=hexes)
    gdf["coverage"] = gdf.area_in / gdf.area
    return ZoneSystem(f"h3_{res}", f"H3 res {res}", "h3", gdf[gdf.area_in > 0], res)


def h3_parent(fine: ZoneSystem, res: int) -> ZoneSystem:
    """用父子索引把細格彙總到較粗的解析度。

    H3 父子格的邊界沒有完全嵌套，所以父格的面積與數值都取「子格加總」，
    地圖上畫的是父格自己的六邊形。
    """
    parent = np.array([h3.cell_to_parent(c, res) for c in fine.ids])
    ids, pos = np.unique(parent, return_inverse=True)
    P = sparse.csr_matrix((np.ones(len(pos)), (pos, np.arange(len(pos)))), shape=(len(ids), len(pos)))
    hexes = hexagons(list(ids))
    area_in = P @ fine.gdf.area_in.to_numpy()
    gdf = gpd.GeoDataFrame({"area_in": area_in}, index=hexes.index, geometry=hexes)
    gdf["coverage"] = np.minimum(gdf.area_in / gdf.area, 1.0)
    z = ZoneSystem(f"h3_{res}", f"H3 res {res}", "h3", gdf, res)
    z.alloc = {k: (P @ A).tocsr() for k, A in fine.alloc.items()}
    return z


def neighbors(z: ZoneSystem, mask: np.ndarray) -> sparse.csr_matrix:
    """一階共邊鄰接（rook），只在 mask 為真的單元之間建立。回傳 0/1 矩陣。"""
    ids = z.ids[mask]
    n = len(ids)
    if z.kind == "h3":  # 六邊形只有共邊鄰居，沒有只碰角的鄰居
        pos = {c: i for i, c in enumerate(ids)}
        pairs = [(i, pos[b]) for c, i in pos.items() for b in h3.grid_disk(c, 1) if b != c and b in pos]
    else:
        # 各自外擴 1 m 再取交集，容許圖資間的細縫；只碰角的交集面積很小，用門檻排除
        g = shapely.buffer(z.gdf.geometry.values[mask], 1.0)
        i, j = shapely.STRtree(g).query(g, predicate="intersects")
        up = i < j
        i, j = i[up], j[up]
        shared = shapely.area(shapely.intersection(g[i], g[j]))
        i, j = i[shared > 12], j[shared > 12]
        pairs = list(zip(np.r_[i, j], np.r_[j, i]))
    if not pairs:
        return sparse.csr_matrix((n, n))
    r, c = np.array(pairs).T
    return sparse.csr_matrix((np.ones(len(r)), (r, c)), shape=(n, n))
