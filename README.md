# 奥维影像勾绘与中望 CAD 分层

通过视觉 Agent 判读奥维影像，按中望 CAD 现有光栅参照的世界坐标输出可编辑的二维多段线和地类符号块。默认出图比例尺为 1∶2000，模型空间保留 1∶1。工作图层涵盖房屋、其他构筑物、道路、街道、小路、河流、沟渠、单线水系、堰塘、菜地、林地、旱地、水田和待核实要素。

## CAD 表达

|类别|ACI|多段线全局宽度|
|---|---|---|
|河流、水系、沟渠、堰塘|5|0|
|道路、街道|4|0.4|
|房屋|6|0|

全局宽度沿用图形单位，独立于打印线宽。菜地、林地、水田、旱地统一采用 ACI 3（绿色）、线宽 0.00 mm，待核地类符号同样保留此样式。四类地块只均匀插入各自的 CAD 符号块，不输出地类边线。布符间距默认图上 10 mm，可用 symbol_spacing_mm 调整。支持内部排除区，放不下完整符号时在 QA.json 中提示。旧图层表请按新版配置合并。

## 在 Agent 中使用

本仓库根目录为一个完整的 Skill。将其作为 `trace-ovital-zwcad` 目录放入支持 SKILL.md 的 Agent 技能目录。保留目录结构。安装 [Python 依赖](requirements.txt)，向 Agent 提供保留 IMAGE 参照的 DXF 和对应的原始影像。

> 请用 $trace-ovital-zwcad 读取 CAD 里已有的奥维底图，按 1∶2000 原坐标勾绘地物，输出分层 DXF 和待核清单。

[SKILL.md](SKILL.md) 描述完整流程。[图式说明](references/cartography.md) 列出判读依据和复核项。可复制 [图层配置](assets/layers.json)，根据项目样图修改副本。

## 命令行流程

使用 Python 3.10 或更高版本。从项目根目录执行，以下示例假定输入在 work 目录中。将 32 替换为扫描返回的影像句柄，将 map.png 替换为对应原图。

```bash
python -m pip install -r requirements.txt
python scripts/trace.py scan work/base.dxf
python scripts/trace.py prepare work/base.dxf 32 work/map.png work/job32 --grid
```

由视觉 Agent 或作业人员查看分块，按 [数据格式](references/format.md) 填写 work/job32/trace.json 中的地物类别和像素顶点。然后执行导出。

```bash
python scripts/trace.py build work/base.dxf work/result01 work/job32
```

输出包括分层 DXF、图层表、要素清单、QA.json 和叠图。重复导出请换用新目录。在中望 CAD 中将成果复制并粘贴到原图副本的原坐标，复核图层和接边。

## 适用范围

脚本读取模型空间中直接挂接、水平、未裁剪的 IMAGE。DWG 需先转换为保留参照的 DXF。视觉判读由 Agent 完成，Python 脚本负责分块、坐标转换、建层和几何检查。默认图式为工作样式，正式交付需按项目要求核对符号、注记、精度及遮挡区域。影像判读不能代替实测。

## 验证

```bash
python -m unittest discover -s tests -v
```

测试在临时目录中生成模拟数据，检查旋转影像的坐标、开闭状态、颜色、全局宽度、地类符号、待核层、原件保护和自交拦截。请将实际作业数据放在 work 目录中，避免随代码提交。
