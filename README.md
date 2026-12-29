# 仕紳化與建成地變遷的空間關聯：H3 網格與 MAUP 檢驗

南部科學園區周邊九區（善化、新市、安定、永康、新化、麻豆、官田、西港、山上）在 2011 到 2021 年之間，仕紳化程度高的地方，建成地是不是也增加得比較多？換一種空間單元來算，答案會不會變？

這個 repo 是 GIS 空間分析期末報告的計算程式，從里和最小統計區的原始數量開始，一路算到四種空間單元的比較。因素分析和原始資料的蒐集在別處完成，這裡只使用它們的結果。

## 結果

| 空間單元 | 單元數 | 全域 Lee's L | 一般置換 p | 保留聚集 p | 與 Res 7 同類型的面積 |
|---|---:|---:|---:|---:|---:|
| H3 Res 7 | 93 | 0.139 | 0.0008 | 0.041 | 基準 |
| H3 Res 8 | 646 | 0.062 | 0.0003 | 0.146 | 57.4% |
| H3 Res 9 | 4,544 | 0.044 | 0.0001 | 0.054 | 48.4% |
| 里（142 個共同單元） | 142 | 0.078 | 0.620 | 0.066 | 62.0% |

四種單元的 L 都是正的，數值都不大。考慮資料本身會成片聚集之後，只有 Res 7 的 p 低於 0.05，而且拿掉 GI 最高的 3 格就變成 0.25。局部檢定經 FDR 校正後，沒有任何單元顯著。

完整數字在 [reference/](reference)，每一步的算法在 [docs/方法說明.md](docs/方法說明.md)。

## 重現步驟

**1. 安裝。** 需要 [uv](https://docs.astral.sh/uv/getting-started/installation/)，Python 和套件由它處理。

```
uv sync
```

**2. 放資料。** 原始資料不在這個 repo 裡。要準備哪些檔案、去哪裡找、欄位怎麼命名，見 [docs/資料需求.md](docs/資料需求.md)。檔案位置寫在 [config/paths.toml](config/paths.toml)，可以改。

**3. 執行。** 在專案根目錄：

```
uv run python -m maup supplement
uv run python -m maup all
```

`supplement` 會下載公司與商業登記清冊和門牌坐標（約 570 MB），下載完還要整理四分鐘左右。已經有補充資料的話跳過，直接跑 `all`，一般筆電大約一到兩分鐘。

`all` 的最後一步 `check` 會拿重跑的數字和 `reference/` 逐格比對，全部相同才會通過。亂數種子固定，輸入檔一樣，結果就一樣。

也可以一步一步跑：

| 指令 | 做什麼 | 輸出 |
|---|---|---|
| `python -m maup supplement` | 下載並整理戶籍戶數、公司與商業登記 | `data/` 裡的補充資料 |
| `python -m maup table` | 統一兩年里界，把原始數量轉進 H3，算九項指標 | `output/1_統計表` |
| `python -m maup grids` | 把統計表接回六角形 | `output/2_網格` |
| `python -m maup bivariate` | 算 GI、BCI、Lee's L、尺度與分區比較、穩健性檢查 | `output/3_雙變量` |
| `python -m maup qgis` | 整理成一個 GeoPackage 和兩張統計表 | `output/4_QGIS` |
| `python -m maup check` | 和報告採用的數值核對 | |

指令前面都要加 `uv run`。

**4. 看地圖（選用）。** 用 QGIS 自己的 Python 加上樣式，會在 `output/4_QGIS` 產生可以直接打開的 `MAUP結果.qgz`。QGIS 的安裝路徑依版本調整：

```
"C:/Program Files/QGIS 4.2.3/bin/python-qgis.bat" maup/qgis_project.py output/4_QGIS
```

## 檔案

```
maup/
  supplement.py     補充資料：下載、解析清冊、門牌定位
  table.py          里界統一、轉進 H3、九項指標、總數核對
  grids.py          統計表轉成網格圖層
  bivariate.py      GI、BCI、兩種全域檢定、局部類型、穩健性檢查
  zones.py          H3 網格、面積加權分配、父子加總、鄰接關係
  lees_l.py         Lee's L、Moran's I、置換檢定、FDR 校正
  compare.py        兩套空間單元的類型一致程度
  qgis_package.py   QGIS 檔案包
  qgis_project.py   QGIS 樣式與專案檔
  check.py          和報告數值核對
config/             檔案位置、九項指標的權重
reference/          報告採用的數值
docs/               資料需求、方法說明
tests/              不需要原始資料就能跑的測試
```

## 測試

```
uv run pytest -q
```

測試用自己產生的小資料，檢查分配和加總前後總數不變、Lee's L 和 Moran's I 與 `esda` 套件算出來相同、無關聯的隨機資料不會常常被判成顯著等。
