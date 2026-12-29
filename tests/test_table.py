import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import pytest
import shapely

from maup import bivariate, compare, supplement, table
from maup.zones import CRS, ZoneSystem, allocate, h3_grid, h3_parent, neighbors

STUDY = shapely.box(172000, 2550000, 180000, 2557000)


def squares(size, box=STUDY):
    x0, y0, x1, y1 = box.bounds
    return gpd.GeoDataFrame(geometry=[shapely.box(x, y, min(x + size, x1), min(y + size, y1)) for x in np.arange(x0, x1, size) for y in np.arange(y0, y1, size)], crs=CRS)


@pytest.fixture(scope="module")
def fine():
    z = h3_grid(STUDY, 9)
    z.alloc = {"unit": allocate(z.gdf.geometry.values, squares(1300).geometry.values)}
    return z


def test_totals_survive_allocation_and_aggregation(fine):
    pop = np.random.default_rng(0).integers(10, 5000, fine.alloc["unit"].shape[1]).astype(float)
    for z in (fine, h3_parent(fine, 8), h3_parent(fine, 7)):
        assert z.gdf.area_in.sum() == pytest.approx(STUDY.area, rel=1e-6)
        assert (z.alloc["unit"] @ pop).sum() == pytest.approx(pop.sum(), rel=1e-9)


def test_parent_is_the_sum_of_its_children(fine):
    pop = np.arange(1.0, fine.alloc["unit"].shape[1] + 1)
    child = pd.Series(fine.alloc["unit"] @ pop, index=fine.ids).groupby([h3.cell_to_parent(c, 8) for c in fine.ids]).sum()
    z = h3_parent(fine, 8)
    assert np.allclose(z.alloc["unit"] @ pop, child.reindex(z.ids))


def test_allocation_by_hand():
    units = gpd.GeoSeries([shapely.box(0, 0, 10, 10), shapely.box(10, 0, 20, 10)])
    cells = gpd.GeoSeries([shapely.box(0, 0, 5, 10), shapely.box(5, 0, 20, 10)])
    assert (allocate(cells.values, units.values) @ np.array([100.0, 40])).tolist() == [50, 90]


def test_neighbors_share_an_edge(fine):
    W = neighbors(fine, np.ones(len(fine.gdf), bool))
    assert W.sum(axis=1).max() == 6 and abs(W - W.T).nnz == 0
    g = squares(100, shapely.box(0, 0, 200, 200))      # 2×2 方格，只碰角的不算鄰居
    assert neighbors(ZoneSystem("g", "", "unit", g), np.ones(4, bool)).sum(axis=1).A1.tolist() == [2, 2, 2, 2]


def test_common_units_join_changed_villages_only():
    old = gpd.GeoDataFrame(geometry=[shapely.box(0, 0, 100, 100), shapely.box(100, 0, 200, 100), shapely.box(200, 0, 300, 100)], crs=CRS)
    new = gpd.GeoDataFrame(geometry=[shapely.box(0, 0, 200, 100), shapely.box(199, 0, 300, 100)], crs=CRS)      # 前兩里合併，第三里邊界差 1 m
    a, b = table.common_units(old, new)
    assert a[0] == a[1] == b[0] and a[2] == b[1] != a[0]


def test_net_age_median():
    net = np.array([[10.0, -50, 30, 20]])       # 負的當 0，合計 60，一半 30 落在第三組
    total, age = table.net_age(net)
    assert total[0] == 60 and age[0] == pytest.approx(10 + 5 * (30 - 10) / 30)


def test_score_uses_base_mean_and_direction():
    base = pd.DataFrame({"a": [0.0, 2], "b": [1.0, 3]})
    t = pd.DataFrame({"a": [3.0], "b": [3.0]})
    w = {"a": (.6, 1), "b": (.4, -1)}
    assert bivariate.score(t, base, w)[0] == pytest.approx(.6 * 2 - .4)
    assert bivariate.score(t, base, w, skip=("b",))[0] == pytest.approx(2)


def test_weights_file():
    w = bivariate.read_weights("config/weights.csv")
    assert len(w) == 9 and w["HSIZE"][1] == -1 and sum(v for v, _ in w.values()) == pytest.approx(1)


def test_agreement_by_area():
    mk = lambda types: gpd.GeoDataFrame({"lee_type": types}, geometry=squares(100, shapely.box(0, 0, 200, 200)).geometry, crs=CRS)
    a, b = mk(["HH", "HH", "LL", "LL"]), mk(["HH", "LL", "LL", "LL"])
    r = compare.agreement(compare.overlap_table(a, b, shapely.box(0, 0, 200, 200)))
    assert r["agree"] == pytest.approx(.75) and r["kappa"] == pytest.approx(.5)


@pytest.mark.parametrize("text,want", [
    ("中山路一段12巷3弄45號之6", ("中山路1段", "12", "3", "45", "6")),
    ("5鄰大同街１２號", ("大同街", "", "", "12", "")),
    ("復國一路100號", ("復國一路", "", "", "100", "")),
])
def test_split_address(text, want):
    assert supplement.split_address(text) == want


def test_chinese_numbers():
    assert [supplement.number(s) for s in ("12", "十二", "二十", "一百零五", "三〇")] == ["12", "12", "20", "105", "30"]


def test_village_spelling_is_fixed():
    """同一個里兩年寫法不同時，採用清單裡後面的那個，每次執行都一樣。"""
    reg = pd.DataFrame({"addr": ["臺南市永康區塩行里1鄰", "臺南市永康區鹽行里2鄰"]})
    doors = pd.DataFrame(columns=["town", "vill", "r", "l", "a", "n", "s", "E", "N"])
    out = supplement.locate(reg, doors, [("永康區", "鹽行里"), ("永康區", "塩行里")])
    assert out["vill"].tolist() == ["塩行里", "塩行里"] and set(out["定位方式"]) == {"只知道里"}
