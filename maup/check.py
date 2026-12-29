"""把重跑的結果和報告採用的數值逐格比對。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

KEYS = {"各尺度統計.csv": "單元", "Res7穩健性檢查.csv": "做法"}


def main(new: Path, reference: Path) -> None:
    bad = 0
    for name, key in KEYS.items():
        a, b = (pd.read_csv(d / name, encoding="utf-8-sig").set_index(key) for d in (new, reference))
        if list(a.index) != list(b.index) or list(a.columns) != list(b.columns):
            raise SystemExit(f"{name} 的列或欄和參考值不同")
        diff = [(i, c, a.at[i, c], b.at[i, c]) for i in b.index for c in b.columns if not same(a.at[i, c], b.at[i, c])]
        for i, c, x, y in diff:
            print(f"  {name}｜{i}｜{c}：重跑 {x}，報告 {y}")
        print(f"{name}：{b.size} 個數值，{len(diff)} 個不同")
        bad += len(diff)
    if bad:
        raise SystemExit("結果和報告不同。輸入檔版本不同時會這樣，請先核對資料。")
    print("和報告採用的數值相同")


def same(x, y) -> bool:
    """文字要相同，數字容許最後一位的進位差。"""
    return x == y if isinstance(y, str) else abs(x - y) <= 1.01e-4
