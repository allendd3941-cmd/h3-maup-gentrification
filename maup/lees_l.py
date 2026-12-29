"""Lee's L 雙變量空間關聯（Lee, 2001）與 Moran's I。

鄰接矩陣一律列標準化、不含自己。呼叫前要先排除缺值與沒有鄰居的單元。
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import sparse

TYPES = ("HH", "LL", "HL", "LH")


@dataclass
class Result:
    stat: float
    expected: float        # 置換分布的平均
    p: float
    local: np.ndarray
    local_p: np.ndarray
    local_p_fdr: np.ndarray
    types: np.ndarray      # 不考慮顯著性的類型
    types_sig: np.ndarray  # FDR 校正後未達顯著者為 NS


def row_standardize(W) -> sparse.csr_matrix:
    d = np.asarray(W.sum(axis=1)).ravel()
    if (d == 0).any():
        raise ValueError("有單元沒有鄰居，請先排除")
    return (sparse.diags(1 / d) @ W).tocsr()


def zscore(x) -> np.ndarray:
    x = np.asarray(x, float)
    sd = x.std()
    if sd < 1e-12:
        raise ValueError("變數沒有變異")
    return (x - x.mean()) / sd


def fdr_bh(p) -> np.ndarray:
    """Benjamini–Hochberg 校正後 p 值。"""
    p = np.asarray(p)
    order = np.argsort(p)
    adj = p[order] * len(p) / np.arange(1, len(p) + 1)
    out = np.empty(len(p))
    out[order] = np.minimum(np.minimum.accumulate(adj[::-1])[::-1], 1)
    return out


def _draws(n, k, m, rng) -> np.ndarray:
    """m 組、每組 k 個不重複的 0..n-1 整數。"""
    if n < 400:
        return np.argsort(rng.random((m, n)), axis=1)[:, :k]
    r = rng.integers(0, n, (m, k))
    while True:
        s = np.sort(r, axis=1)
        bad = (s[:, 1:] == s[:, :-1]).any(axis=1)
        if not bad.any():
            return r
        r[bad] = rng.integers(0, n, (int(bad.sum()), k))


def _conditional_p(zx, zy, W, local, m, rng, own: bool) -> np.ndarray:
    """條件置換：固定單元 i，鄰居從其他單元隨機抽，(x, y) 成對抽。雙尾 p 值。"""
    n = len(zx)
    deg = np.diff(W.indptr)
    R = _draws(n - 1, deg.max(), m, rng)
    p = np.empty(n)
    for i in range(n):
        idx = R[:, :deg[i]]
        idx = idx + (idx >= i)  # 跳過自己
        ly = zy[idx].mean(axis=1)
        sim = zx[i] * ly if own else zx[idx].mean(axis=1) * ly
        hi, lo = (sim >= local[i]).sum(), (sim <= local[i]).sum()
        p[i] = min(1.0, 2 * (min(hi, lo) + 1) / (m + 1))
    return p


def _run(x, y, W, m, alpha, seed, own) -> Result:
    W = row_standardize(W)
    n = W.shape[0]
    zx, zy = zscore(x), zscore(y)
    lx, ly = W @ zx, W @ zy
    left = zx if own else lx  # Moran 用自己的值，Lee's L 用鄰域平均
    local = left * ly
    stat = local.mean()
    rng = np.random.default_rng(seed)

    sims = np.empty(m)
    for s in range(0, m, 250):
        b = min(250, m - s)
        order = np.argsort(rng.random((n, b)), axis=0)
        px, py = zx[order], zy[order]  # 同一組排列，(x, y) 保持成對
        sims[s:s + b] = ((px if own else W @ px) * (W @ py)).mean(axis=0)
    mu = sims.mean()
    p = ((np.abs(sims - mu) >= abs(stat - mu) - 1e-12).sum() + 1) / (m + 1)

    lp = _conditional_p(zx, zy, W, local, m, rng, own)
    adj = fdr_bh(lp)
    types = np.char.add(np.where(left > 0, "H", "L"), np.where(ly > 0, "H", "L"))
    return Result(float(stat), float(mu), float(p), local, lp, adj, types, np.where(adj <= alpha, types, "NS"))


def lees_l(x, y, W, permutations=9999, alpha=0.05, seed=0) -> Result:
    """L_i = (W z_x)_i (W z_y)_i，全域 L 是 L_i 的平均。類型第一個字母是 x（GI），第二個是 y（BCI）。"""
    return _run(x, y, W, permutations, alpha, seed, own=False)


def moran(x, W, permutations=9999, alpha=0.05, seed=0) -> Result:
    """單變量 Moran's I 與 LISA。類型第一個字母是自己，第二個是鄰居平均。"""
    return _run(x, x, W, permutations, alpha, seed, own=True)
