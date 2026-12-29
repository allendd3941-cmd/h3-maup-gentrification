"""用 QGIS 自己的 Python 執行：替 qgis_package 產生的 GeoPackage 加樣式，並存成專案檔。

    "C:/Program Files/QGIS 4.2.3/bin/python-qgis.bat" maup/qgis_project.py <檔案包資料夾>
"""
import os
import sys

from qgis.core import (  # noqa: E402
    Qgis, QgsApplication, QgsCategorizedSymbolRenderer, QgsCoordinateReferenceSystem, QgsFillSymbol, QgsGraduatedSymbolRenderer,
    QgsPalLayerSettings, QgsProject, QgsRendererCategory, QgsRendererRange, QgsReferencedRectangle, QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer,
    QgsVectorLayerSimpleLabeling)
from qgis.PyQt.QtGui import QColor, QFont  # noqa: E402

folder = os.path.abspath(sys.argv[1])
gpkg = os.path.join(folder, "MAUP結果.gpkg")
TYPES = [("HH", "#B2182B", "HH 仕紳化高、建成地增加多"), ("HL", "#E08A00", "HL 仕紳化高、建成地增加少"), ("LH", "#1B9E8F", "LH 仕紳化低、建成地增加多"), ("LL", "#2166AC", "LL 仕紳化低、建成地增加少")]
NS = ("NS", "#EDEDED", "NS 未校正 p 大於 0.05")
GI = [(-1e9, -.4, "#E3EBE8", "低於 −0.4"), (-.4, -.15, "#BCCDC8", "−0.4 至 −0.15"), (-.15, .1, "#8FAAA3", "−0.15 至 0.1"), (.1, .6, "#5C7D75", "0.1 至 0.6"), (.6, 1e9, "#2B4A43", "0.6 以上")]
BCI = [(-1e9, -.5, "#4B87C0", "減少超過 0.5"), (-.5, .5, "#F4F2EF", "−0.5 至 0.5"), (.5, 1.5, "#F2CDBF", "0.5 至 1.5"), (1.5, 3, "#D98C72", "1.5 至 3"), (3, 1e9, "#A03A22", "3 以上")]
UNITS = [("res7", "Res 7（93 格）", .3), ("res8", "Res 8（646 格）", .15), ("res9", "Res 9（4,544 格）", 0), ("village", "里（142 個單元）", .25)]
THEMES = [("局部類型", "TYPE", TYPES), ("局部類型（未校正 p ≤ 0.05）", "TYPE_P05", TYPES + [NS]), ("仕紳化指數 GI", "GI", GI), ("建成地變遷指數 BCI（%）", "BCI", BCI)]


def fill(color, edge):
    style = {"color": color, "outline_color": "#FFFFFF", "outline_width": str(edge), "outline_width_unit": "MM"}
    if not edge:
        style = {"color": color, "outline_color": color, "outline_width": "0.05"}
    return QgsFillSymbol.createSimple(style)


def renderer(field, items, edge):
    if field.startswith("TYPE"):
        return QgsCategorizedSymbolRenderer(field, [QgsRendererCategory(v, fill(c, edge), t) for v, c, t in items])
    return QgsGraduatedSymbolRenderer(field, [QgsRendererRange(lo, hi, fill(c, edge), t) for lo, hi, c, t in items])


def load(layer, title):
    v = QgsVectorLayer(f"{gpkg}|layername={layer}", title, "ogr")
    if not v.isValid():
        raise SystemExit(f"打不開 {layer}")
    return v


app = QgsApplication([], False)
app.initQgis()
project = QgsProject.instance()
project.setCrs(QgsCoordinateReferenceSystem("EPSG:3826"))
project.setTitle("仕紳化與建成地變遷：MAUP 各尺度結果")
project.setFilePathStorage(Qgis.FilePathType.Relative)
root = project.layerTreeRoot()

town = load("town", "行政區界")
town.renderer().setSymbol(QgsFillSymbol.createSimple({"style": "no", "outline_color": "#333333", "outline_width": "0.4"}))
fmt = QgsTextFormat()
fmt.setFont(QFont("Microsoft JhengHei"))
fmt.setSize(10)
buf = QgsTextBufferSettings()
buf.setEnabled(True)
buf.setSize(.8)
buf.setColor(QColor("white"))
fmt.setBuffer(buf)
lab = QgsPalLayerSettings()
lab.fieldName = "TOWN"
lab.setFormat(fmt)
town.setLabeling(QgsVectorLayerSimpleLabeling(lab))
town.setLabelsEnabled(True)
town.saveStyleToDatabaseV2("行政區界", "", True, "")
project.addMapLayer(town, False)
root.addLayer(town)

for layer, unit, edge in UNITS:
    group = root.addGroup(unit)
    group.setExpanded(layer == "res7")
    group.setIsMutuallyExclusive(True, 0)
    for i, (title, field, items) in enumerate(THEMES):
        v = load(layer, f"{unit.split('（')[0]} {title}")
        v.setRenderer(renderer(field, items, edge))
        v.setDisplayExpression("\"TOWN\" || \"VILL\"")
        v.saveStyleToDatabaseV2(title, "", i == 0, "")
        project.addMapLayer(v, False)
        node = group.addLayer(v)
        node.setExpanded(i == 0)
        node.setItemVisibilityChecked(i == 0)
    group.setItemVisibilityChecked(layer == "res7")
for name in ("各尺度統計", "Res7穩健性檢查"):
    uri = "file:///" + os.path.join(folder, f"{name}.csv").replace("\\", "/") + "?type=csv&detectTypes=yes&geomType=none&encoding=UTF-8"
    t = QgsVectorLayer(uri, name, "delimitedtext")
    if not t.isValid():
        raise SystemExit(f"打不開 {name}")
    project.addMapLayer(t, False)
    root.addLayer(t)
box = town.extent()
box.scale(1.05)
project.viewSettings().setDefaultViewExtent(QgsReferencedRectangle(box, project.crs()))
print("專案儲存", project.write(os.path.join(folder, "MAUP結果.qgz")))
project.clear()
app.exitQgis()
