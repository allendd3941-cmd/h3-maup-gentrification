import numpy as np
import pytest
from scipy import sparse

from maup import lees_l as ll
from maup.bivariate import autocorrelated_p


def grid_w(r, c):
    n = r * c
    W = sparse.lil_matrix((n, n))
    for i in range(r):
        for j in range(c):
            for a, b in ((i + 1, j), (i, j + 1)):
                if a < r and b < c:
                    W[i * c + j, a * c + b] = W[a * c + b, i * c + j] = 1
    return W.tocsr()


def test_lee_hand_example():
    # 一直線四個單元 a-b-c-d；z 分數標準差為 1 的簡單數值
    W = sparse.csr_matrix(np.array([[0, 1, 0, 0], [1, 0, 1, 0], [0, 1, 0, 1], [0, 0, 1, 0]], float))
    x = np.array([-1.0, -1, 1, 1])
    y = np.array([-1.0, 1, -1, 1])
    r = ll.lees_l(x, y, W, permutations=99)
    # 鄰域平均：x → [-1, 0, 0, 1]；y → [1, -1, 1, -1]
    assert np.allclose(r.local, [-1, 0, 0, -1])
    assert r.stat == pytest.approx(-0.5)
    assert r.types[0] == "LH" and r.types[3] == "HL"


def test_lee_matches_esda():
    from esda.lee import Spatial_Pearson, Spatial_Pearson_Local

    rng = np.random.default_rng(1)
    W = grid_w(9, 11)
    x = rng.normal(size=99)
    y = .5 * x + rng.normal(size=99)
    mine = ll.lees_l(x, y, W, permutations=99)
    Ws = ll.row_standardize(W)
    g = Spatial_Pearson(connectivity=Ws, permutations=0).fit(x[:, None], y[:, None])
    assert mine.stat == pytest.approx(g.association_[0, 1])
    loc = Spatial_Pearson_Local(connectivity=W, permutations=0).fit(x[:, None], y[:, None])
    assert np.allclose(mine.local, np.asarray(loc.associations_).ravel())


def test_moran_matches_esda():
    from esda.moran import Moran
    from libpysal.weights import WSP

    W = grid_w(9, 11)
    x = np.random.default_rng(2).normal(size=99)
    w = WSP(W).to_W(silence_warnings=True)
    assert ll.moran(x, W, permutations=99).stat == pytest.approx(Moran(x, w, permutations=0).I)


def test_false_positive_rate():
    W = grid_w(12, 12)
    rng = np.random.default_rng(3)
    glob, raw, fdr = [], [], []
    for s in range(120):
        r = ll.lees_l(rng.normal(size=144), rng.normal(size=144), W, permutations=499, seed=s)
        glob.append(r.p <= .05)
        raw.append((r.local_p <= .05).mean())
        fdr.append((r.types_sig != "NS").any())
    assert np.mean(glob) < .11
    assert .03 < np.mean(raw) < .07
    assert np.mean(fdr) < .15


def test_detects_association_and_is_reproducible():
    W = grid_w(15, 15)
    g = np.add.outer(np.arange(15), np.arange(15)).ravel().astype(float)
    e = np.random.default_rng(4).normal(size=(2, 225))
    a, b = (ll.lees_l(g + e[0], g + e[1], W, permutations=999, seed=7) for _ in range(2))
    assert a.stat > .5 and a.p < .01 and {"HH", "LL"} <= set(a.types_sig)
    assert np.array_equal(a.local_p, b.local_p) and a.p == b.p


def test_fdr():
    assert np.allclose(ll.fdr_bh([.01, .04, .03, .5]), [.04, .04 * 4 / 3, .04 * 4 / 3, .5])


def test_draws_have_no_duplicates():
    for n in (50, 1000):
        d = ll._draws(n, 6, 2000, np.random.default_rng(0))
        assert d.shape == (2000, 6) and d.max() < n
        assert all(len(set(r)) == 6 for r in d)


def test_autocorrelated_p_is_stricter_for_clustered_variables():
    """兩個各自成片、彼此無關的變數，一般置換常誤判成顯著，保留聚集的檢定不應該。"""
    W = grid_w(10, 10)
    S = ll.row_standardize(W)
    rng = np.random.default_rng(8)

    def smooth():
        x = rng.normal(size=100)
        for _ in range(6):
            x = .5 * x + .5 * (S @ x)
        return x

    plain, keep = [], []
    for s in range(60):
        x, y = smooth(), smooth()
        plain.append(ll.lees_l(x, y, W, permutations=199, seed=s).p <= .05)
        keep.append(autocorrelated_p(x, y, W, seed=s) <= .05)
    assert np.mean(plain) > .25
    assert np.mean(keep) < .15
