# BOM / 选型 / 库存核实审查卡

> 触发：手上有 BOM、CSV/TSV 元件表、嘉立创 EDA 导出、或需要判断"选型够不够、有没有货"｜前置证据：位号 + 型号 + 封装 + 参数值（容值/阻值/感值/耐压/精度）｜配套脚本：`{{PY}} {{script:review_export.py}} <file> --jobs 6`（离线用 `--no-network`）、`{{PY}} {{script:lcsc_lookup.py}} get C8734`

## 1. 必查项

| 项 | 判据 | 出处 | 判级 |
|---|---|---|---|
| 先跑预检 | `review_export.py` 一次完成解析/去重/并发核实/问题筛选，不逐件手工查 | 本技能约定 | — |
| 型号精确匹配 | 接口返回的 `componentModelEn` 必须与 BOM 型号逐字符一致（大小写、后缀、封装代码） | 本技能约定 | 🔴 未匹配 |
| 按 C 编号查 | 必须比对 `componentCode`，不能取第一条模糊结果 | `references/lcsc-guide.md` | 🔴 |
| 不传 `componentLibraryType:"base"` | 传了会把扩展库型号过滤成 0 条 | `references/lcsc-guide.md` | 🔴 |
| 现货库存 | `stockCount > 0`；为 0 必须标注并给 ≥1 个有现货替代 | 接口返回 | 🔴 缺货无替代 |
| 封装一致 | 导出封装 vs 接口封装，兼容表判定（0402≠0603） | `review_export.py` | 🔴 冲突 |
| 参数一致 | 容值/阻值/感值/耐压/精度 按量纲比对，导出值与接口值不一致要给两边数值 | `review_export.py` | 🟡 冲突 |
| 关键参数可核实 | 电容介质、电感 Isat/DCR、MOS RDS(on)/VDS、TVS VRWM/VC 必须拿到 | `references/lcsc-guide.md` 第三节「各类器件必须核实的参数」 | 🟡 未提供 |
| 降额 | **一律按 `13-derating` 判**，代数和速算：电容 `施加电压(DC+峰值纹波) ≤0.60×额定`；电阻 `功率 ≤0.50×额定` **且** `V ≤ min(0.80·Vrated, √(P·R))`；MOS `VDS ≤0.80·BVdss`（重复瞬态与稳态同判）、`VGS ≤0.60×VGS(max)`；二极管 `VR ≤0.70`、`IF ≤0.50`；连接器 `I ≤0.50/针`、`V ≤ min(0.25·DWV, 0.75·Vrated)`；电感 `Isat ≥ max(1.2×IL,pk, ILIM(min))` | `13-derating` | 🔴 任一项越线 |
| 替代型号 | 封装、参数、稳定窗口（LDO 的 ESR）都要说清，不能只给型号 | 本技能约定 | 🟡 |

**标准命令链**

```powershell
{{PY}} {{script:review_export.py}} export.csv --jobs 6            # 联网：解析+去重+批量核实
{{PY}} {{script:review_export.py}} export.csv --no-network        # 离线：只做本地参数自检
{{PY}} {{script:parse_schematic_export.py}} export.csv --format lcsc > mpn.txt
{{PY}} {{script:lcsc_lookup.py}} bom mpn.txt --jobs 6
{{PY}} {{script:lcsc_lookup.py}} get C8734                        # 按立创编号精确查
{{PY}} {{script:lcsc_lookup.py}} search "0603 100nF 50V X7R" --in-stock   # 找替代料
```

## 2. 高频误判

| 现象 | 为什么不是错 | 什么时候才是错 |
|---|---|---|
| 预检报"导出未提供温度系数" | 导出表本来就没有该字段，是信息缺失不是设计错误 | 该电容用途需要 C0G/NP0（基准、晶振、PLL）却没核实介质 |
| 预检报"封装冲突：6x6mm vs SMD,6x6mm" | 导出写的是尺寸描述，接口写的是完整封装串 | 真实尺寸不符（如 0603 导出、0402 实物） |
| 库存 0 但型号常见 | 可能是该 C 编号下架，同型号其它编号有货 | 该型号确实停产且无 pin-to-pin 替代 |
| 某型号价格突高 | 优选料/基础库标识影响上料费，不代表不能用 | 单价与库存都不可接受且无替代 |
| 只看到 BOM 就判"去耦没接对" | BOM 没有网络信息（E3） | 有网表 `REF.PIN` 仍缺该网络 |

## 3. 缺料时怎么说话

| 缺什么 | 结论怎么写 | 禁止怎么写 |
|---|---|---|
| 接口不通/超时 | "立创接口未响应，本次库存未核实（不是 0 库存），需重试" | "该型号无货" |
| 型号拼写不确定 | "BOM 写 `CC0603KRX7R9BB104`，接口返回 `CC0603KRX7R9BB104`（一致）；若为 `...BB103` 则是另一种容值，请确认" | 直接按猜测型号给库存 |
| 参数只写了标称 | "C7 标称 22µF/25V X7R，5V 偏压下有效值待厂家曲线（E4 按 **−80%** 占位折 **4.4µF**）" | "容值够/不够"；按 −50% 折 |
| 无替代型号信息 | "原型号无现货，同参数候选：<具体型号 + 库存 + 差异>" | "建议换一个现货的" |

> 接口字段、坑位与替代流程：`references/lcsc-guide.md`；导出格式与证据边界：`references/eda-export-format.md`。
