"""指令列入口。用法：uv run python -m maup <步驟>，步驟說明見 README。"""
from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

STEPS = {
    "supplement": "下載並整理補充資料（戶籍戶數、公司與商業登記）",
    "table": "把原始數量轉進 H3，算出九項指標",
    "grids": "把統計表接回六角形，輸出網格圖層",
    "bivariate": "計算 GI、BCI、Lee's L 和尺度、分區比較",
    "qgis": "整理成 QGIS 檔案包",
    "check": "和 reference/ 的報告數值核對",
}


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m maup", formatter_class=argparse.RawDescriptionHelpFormatter,
                                 epilog="\n".join(f"  {k:<11}{v}" for k, v in STEPS.items()) + "\n  all        依序執行 table 到 check")
    ap.add_argument("step", choices=[*STEPS, "all"], metavar="步驟")
    ap.add_argument("--config", type=Path, default=Path("config/paths.toml"), help="輸入與輸出位置的設定檔")
    ap.add_argument("--fine", action="store_true", help="table 另外輸出 Res 10 和 11，分析用不到，比較花時間")
    a = ap.parse_args()
    p = {k: Path(v) for k, v in tomllib.loads(a.config.read_text(encoding="utf-8")).items()}
    out = p["output"]
    steps = [s for s in STEPS if s != "supplement"] if a.step == "all" else [a.step]

    need = {"supplement": ["stats_pack"], "table": ["stats_pack", "supplement"], "bivariate": ["stats_pack", "supplement", "builtup", "weights"]}
    missing = sorted({f"{k}：{p[k]}" for s in steps for k in need.get(s, []) if not p[k].exists()})
    if missing:
        sys.exit("找不到輸入檔，請對照 docs/資料需求.md 和 " + str(a.config) + "\n  " + "\n  ".join(missing))

    for step in steps:
        print(f"[{step}] {STEPS[step]}", flush=True)
        if step == "supplement":
            from . import supplement
            supplement.main(p["stats_pack"], p["downloads"], p["supplement"])
        elif step == "table":
            from . import table
            table.main(p["stats_pack"], p["supplement"], out / "1_統計表", a.fine)
        elif step == "grids":
            from . import grids
            grids.main(out / "1_統計表" / "sav", out / "2_網格")
        elif step == "bivariate":
            from . import bivariate
            bivariate.main(p["stats_pack"], p["supplement"], out / "1_統計表" / "sav", p["weights"], p["builtup"], out / "3_雙變量")
        elif step == "qgis":
            from . import qgis_package
            qgis_package.main(out / "3_雙變量", next((p["stats_pack"] / "00_總覽").glob("總覽_村里_2021年*.gpkg")), out / "4_QGIS")
        else:
            from . import check
            check.main(out / "4_QGIS", Path("reference"))


if __name__ == "__main__":
    main()
