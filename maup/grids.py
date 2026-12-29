"""把 H3 統計表（.sav）接回六角形，輸出 GIS 可以直接開的網格圖層。

讀 .sav 是為了讓網格和交給 SPSS 的數字完全相同。之後 SPSS 存回來的檔案多了欄位（例如因素分數），
只要還留著 H3 欄，用同一支程式就能更新網格。
"""
from __future__ import annotations

import sqlite3
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import geopandas as gpd
import pyreadstat

from .zones import hexagons


def add_aliases(path: Path, layer: str, labels: dict):
    """把中文說明寫成欄位別名（GeoPackage 的 schema 擴充），QGIS 會顯示。"""
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS gpkg_data_columns (table_name TEXT NOT NULL, column_name TEXT NOT NULL, name TEXT, title TEXT, "
            "description TEXT, mime_type TEXT, constraint_name TEXT, CONSTRAINT pk_gdc PRIMARY KEY (table_name, column_name), "
            "CONSTRAINT gdc_tn UNIQUE (table_name, name))")
        db.execute(
            "CREATE TABLE IF NOT EXISTS gpkg_data_column_constraints (constraint_name TEXT NOT NULL, constraint_type TEXT NOT NULL, value TEXT, "
            "min NUMERIC, min_is_inclusive BOOLEAN, max NUMERIC, max_is_inclusive BOOLEAN, description TEXT, "
            "CONSTRAINT gdcc_ntv UNIQUE (constraint_name, constraint_type, value))")
        db.execute("CREATE TABLE IF NOT EXISTS gpkg_extensions (table_name TEXT, column_name TEXT, extension_name TEXT NOT NULL, "
                   "definition TEXT NOT NULL, scope TEXT NOT NULL, CONSTRAINT ge_tce UNIQUE (table_name, column_name, extension_name))")
        for t in ("gpkg_data_columns", "gpkg_data_column_constraints"):
            db.execute("INSERT INTO gpkg_extensions VALUES (?, NULL, 'gpkg_schema', 'http://www.geopackage.org/spec121/#extension_schema', 'read-write')", (t,))
        db.executemany("INSERT INTO gpkg_data_columns (table_name, column_name, name) VALUES (?, ?, ?)",
                       [(layer, c, f"{c} {label}") for c, label in labels.items()])
    db.close()


def convert(sav: Path, out: Path) -> str:
    table, meta = pyreadstat.read_sav(str(sav))
    if table["H3"].duplicated().any():
        raise SystemExit(f"{sav.name} 有重複的 H3 編號")
    grid = gpd.GeoDataFrame(table, geometry=hexagons(table["H3"]).to_numpy(), crs=3826)
    path = out / f"{sav.stem}.gpkg"
    path.unlink(missing_ok=True)
    grid.to_file(path, layer=sav.stem, driver="GPKG")
    add_aliases(path, sav.stem, {k: v for k, v in meta.column_names_to_labels.items() if v})
    return f"{path.name}: {len(grid):,} 格、{len(table.columns)} 欄、{path.stat().st_size / 1e6:.1f} MB"


def main(folder: Path, out: Path):
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(folder.glob("*.sav"), reverse=True)
    if not files:
        raise SystemExit(f"{folder} 裡沒有 .sav")
    with ProcessPoolExecutor(min(3, len(files))) as pool:
        for line in pool.map(convert, files, [out] * len(files)):
            print(line)

