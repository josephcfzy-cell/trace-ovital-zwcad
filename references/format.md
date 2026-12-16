# 数据格式与核查

prepare 默认分块 1024 像素、重叠 96。可设 --tile 768 --overlap 80。每个作业目录有 map.json（只读的变换、四角、分块范围）和待填的 trace.json。只在工作副本修改 trace.json。示例坐标仅说明结构。

```json
{
  "handle":"32",
  "features":[
    {"id":"F01","kind":"house","points":[[20,42],[85,42],[85,76],[20,76]],"review":true,"note":"檐口可见，墙脚遮挡"},
    {"id":"L01","kind":"road","tile":"x0_y0.png","points":[[10,110],[68,113],[129,140]]},
    {"id":"Q01","kind":"review","closed":false,"points":[[0,10],[62,20]],"note":"疑似沟边，水面不清"}
  ],
  "unresolved":[{"location":"原图像素 110,180 附近","reason":"田块被云遮挡，界线待补"}]
}
```

- points 是 [列,行]，坐标原点为左上外角，右为正、下为正。第一个像素中心是 [0.5,0.5]。指定 tile 时按未缩放切块局部坐标，填不含 grid_ 的文件名。不指定时按整幅原图坐标。局部转全图只加一次左上偏移。显示器缩放或截图坐标不能直接使用。
- 原图插入点 P、每像素的右向 U 和上向 V 取自 CAD 的 IMAGE。原图高 H，点 (x,y) 的 CAD 平面位置是 P + xU + (H−y)V。检查四角依次为左上、右上、右下、左下。直接保留 CAD 的 X、Y 顺序和完整数值，勿交换测量坐标轴或再做经纬度、带号、偏移转换。单位代码 0 未指定、4 毫米、6 米，单位不明时不报米制精度或亩数。
- kind 用配置中的英文键。布尔值为 JSON true / false。除 review 类外，闭合方式由配置决定。闭合环省略重复首点。任一类设 review=true 并填 note 就改入待核层，清单保留推测类别。轮廓残缺用 review 类开线。没有可绘边界的直接进 unresolved。不要把示例坐标作为实际成果。
- 配置每行依次为图层名、是否闭合、ACI 颜色、线宽（百分之一毫米）和线型。线型 CONTINUOUS 为连续，OV_BOUNDARY 为工作点线。可在配置顶层增加 "patterns":{"DL_DASH":[4,-2]} 并在对应层引用，实段正、间隙负、点为零，长度为模型单位。复杂符号须依据已有 CAD 模板另行落实。默认线型比例按 1 检查，注意原图 LTSCALE 和出图样式表。
- 脚本拦截像素越界、重复顶点、自交、零面积、完全重复的正反线或环，提示部分地类及房屋面重叠。不能穷尽邻接错误、局部重线、缺口、跨图冲突或识别错误。面积按二维投影计算。原图影像的插入高程不等于地表高程，输出二维多段线 Z=0。
- 若任务需要直接操作 DWG 且当前环境具备可信 CAD 工具，先在副本导入、回读实体及比对关键点，保留原始参照和已有图层。无需为独立 DXF 附带原底图。出图前逐项说明是工作样式还是经项目样图核对的样式。

参考 [IMAGE 组码](https://help.autodesk.com/cloudhelp/2024/ENU/AutoCAD-DXF/files/GUID-3A2FF847-BE14-4AC5-9BD4-BD3DCAEF2281.htm)、[中望图像参照](https://www.zwsoft.cn/support/298-14961.html)、[电子传递](https://www.zwsoft.cn/support/68-1658.html)、[粘贴到原坐标](https://www.zwsoft.cn/support/298-11783.html)。
