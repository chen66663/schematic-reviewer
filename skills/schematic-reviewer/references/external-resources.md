# 外部权威资源索引

## Contents

- [一、原理图检查-Checklist（抓来当检查骨架）](#一、原理图检查-Checklist（抓来当检查骨架）)
- [二、DCDC-电源设计一手资料（计算依据）](#二、DCDC-电源设计一手资料（计算依据）)
- [三、数据手册获取](#三、数据手册获取)
- [四、反激（Flyback）一手资料](#四、反激（Flyback）一手资料)
- [五、接口-/-时钟-/-安规一手资料](#五、接口-/-时钟-/-安规一手资料)
- [六、PCB-设计标准](#六、PCB-设计标准)
- [七、元器件供应链](#七、元器件供应链)
- [八、使用方式](#八、使用方式)


> 执行检查时按需抓取，**不要凭记忆执行检查**。取网页用平台的抓取工具，检索用平台的搜索工具，
> 下载 PDF 用 `curl -L -o <file> "<URL>"`（Windows 也可用 `Invoke-WebRequest`）。
> 抓取失败时的兜底：`curl -sL "https://r.jina.ai/<原始 URL 去掉 https://>"`（限 20 RPM）。
> 拿不到就如实写"该来源被拦截，此项待确认"，**不要用记忆补参数**。

## 一、原理图检查 Checklist（抓来当检查骨架）

| 编号 | 名称 | 用法 | 状态 |
|---|---|---|---|
| 1.1 | **embd.cc Agentic Schematics and PCB Review Checklist**<br>`http://embd.cc/agentic-schematics-and-pcb-review-checklist` | 10 章、约 70 条，条目化，最适合逐条核对。含"从 MPN 读耐压而不是 BOM 的 Voltage 字段""高容值引脚不能假设 0.1µF 通用""DDR ZQ 必须是 1%""HS 线上不许随便串阻"等实战条目 | 2026-11 实测可抓（HTTP 200） |
| 1.2 | Schemalyzer 100+ 项清单（中文）<br>`https://www.schemalyzer.com/zh/blog/schematic-review/checklists/schematic-review-checklist` | 覆盖原理图设置/电源/信号完整性/元件验证/保护/可测试性/EMC | 2026-11 实测 `fetch failed`，改用 Jina 或跳过 |
| 1.3 | GitHub argenox/hardware-design-checklist | ESD、无源降额、BOM 可用性 | 静态页，可抓 |
| 1.4 | GitHub azonenberg/pcb-checklist | ERC 清洁、引脚编号、封装匹配、散热焊盘 | 静态页，可抓 |

**时间紧迫时的十项底线**（1.1 与 1.2 的共同交集）：

1. 每个 IC 电源引脚按手册要求去耦（不是一律 0.1µF）
2. 符号引脚编号与数据手册逐一核对（含 NC 脚）
3. 开漏/开集输出有上拉，未用输入接定值
4. 稳压器反馈网络与稳定性（L×C 稳定域 / ESR 窗口）已核
5. 复位脚有上拉与 RC，复位阈值与下游器件匹配
6. BOOT/strapping 引脚上电电平正确
7. 所有对外接口有 ESD 保护
8. 极性元件方向正确（电容、二极管、TVS）
9. UART TX/RX、SPI MOSI/MISO 正确交叉，连接器两端序一致
10. 电感、磁珠按直流电流与饱和电流选型

## 二、DCDC 电源设计一手资料（计算依据）

> 这四份是 DCDC 电感/电容计算的权威出处，审查时按需抓原文核对公式。
> PDF 下载后先用 `head -c 5` 或 Python 校验文件头为 `%PDF-`，再用 `pymupdf` 提文字。

| 文档 | 覆盖内容 | URL |
|---|---|---|
| TI SLVA477（Buck 功率级基础计算，注意版本 b/c 页码不同，引用写章节不写页码） | 占空比、纹波电流、电感选择、反馈分压、输入/输出电容 | `https://www.ti.com/lit/an/slva477b/slva477b.pdf` |
| TI SLVA372（Boost 功率级基础计算） | D 用 VIN(min)、ISW(max)=IOUT/(1−D)+ΔIL/2、RHPZ | `https://www.ti.com/lit/an/slva372c/slva372c.pdf` |
| TI SLTA055《Input and Output Capacitor Selection》 | 输入陶瓷容值 Eq(1)（**系数 1000 + fSW[kHz] + VPmax[V]**；等价 1e6 + VPmax[mV]）、Vpp→Vrms 换算、bulk 电容、输出电容阻抗上限 | `https://www.ti.com/lit/an/slta055/slta055.pdf` |
| TI SLVA057《Understanding Buck Power Stages》 | 拓扑原理与损耗分解 | `https://www.ti.com/lit/an/slva057/slva057.pdf` |

> 中文二手文章（CSDN 等）只用于印证工程取值，**公式一律以 TI 应用笔记为准**，不得作为唯一依据。

## 三、数据手册获取

1. **厂商官网 PDF**（优先）：ST `https://www.st.com/resource/en/datasheet/<型号>.pdf`，TI `https://www.ti.com/lit/ds/symlink/<型号>.pdf`，onsemi `https://www.onsemi.com/pub/Collateral/<文档号>.pdf`。
2. **LCSC 手册链接**：`lcsc_lookup.py` 返回的 `dataManualUrl` 是 LCSC 在线阅读页，不是 PDF 直链，抓下来通常是 HTML。
3. **分销商站点**：Digi-Key、Mouser、Octopart 作为兜底。

校验与读取：

- 文件头为 `%PDF-` 才是真 PDF；`<!doctype html>` 说明被反爬或链接失效。
- 读 PDF 优先用 `pymupdf` 提文字，再按需看图；直接读 PDF 在有原生支持时也可行。
- **必须读到**：Pin Configuration、Recommended Operating Conditions、Electrical Characteristics、
  Absolute Maximum Ratings、Application Information/Typical Application、Layout Guidelines、Errata（有则必读）。
- 手册长时按关键词定位（"pin description"、"decoupling"、"layout"、"application circuit"），不要逐页通读。

## 四、反激（Flyback）一手资料

| 文档 | 覆盖内容 |
|---|---|
| onsemi/Fairchild **AN-4150** `https://www.onsemi.com/pub/Collateral/AN-4150.pdf` | 反激功率级全流程：匝比、Lp、KRF、RCD、器件应力（EQ21/23/24/30/31）、Step-6 的 `Np,min = Lm·Ilim/(Bsat·Ae)` |
| Fairchild **AN-4147** `https://www.onsemi.com/pub/Collateral/AN-4147.pdf` | 钳位电路与 Vds 应力口径（稳态 ≤80%、瞬态 ≤90% BVdss） |
| Fairchild **AN-4141** `https://www.onsemi.com/pub/Collateral/an-4141.pdf` | 通用输入 650 V 设计经验、Y 电容接法 |
| Fairchild **AN-4140** | KRF 取值（通用 0.3~0.5） |
| onsemi **AN-9750**（钳位损耗 EQ22） | RCD 损耗核算的交叉校验 |
| TI **SLVA559** `https://www.ti.com/lit/an/slva559/slva559.pdf` | 反激功率级；RIP% 口径（60~90%）与 KRF 的换算（KRF=RIP%/2） |
| Power Integrations **AN-82 / DG-101** | 小功率反激完整设计流程；钳位二极管用慢管的另一派观点（与 AN-4150 相反，报告里要注明） |
| **TL431** TI SLVS543 / onsemi | 阴极电流下限（onsemi 1mA max、TI 0.4~0.7mA），按 1mA 设计留裕 |
| **PC817 / EL357** datasheet | CTR 分档（A 80~160%、B 130~260%、C 200~400%、D 300~600%）与老化 |
| onsemi **TND352** / Würth **ANO006** | 光耦偏置与 CTR 老化（Arrhenius，Ea≈0.7eV） |

## 五、接口 / 时钟 / 安规一手资料

| 主题 | 文档 |
|---|---|
| I2C 时序与上拉 | NXP **UM10204** `https://www.nxp.com/docs/en/user-guide/UM10204.pdf`（§7.1、表 5）；TI SLVA689 |
| I2C 电平转换 | NXP **AN97055**、**AN10441** |
| CAN 终端 | ISO 11898-2；TI SN65HVD251 / TCAN4550-Q1 datasheet 的 termination 说明 |
| RS-485 偏置 | TI **SLLA112**、SLLA070 |
| USB 2.0 | USB 2.0 规范 §7（驱动阻抗、VBUS droop、hub 下游端口电容） |
| ESD 等级 | IEC 61000-4-2（接触 2/4/6/8 kV ↔ 空气 2/4/8/15 kV） |
| TVS 选型 | TI SSZT891；AVX TransGuard 应用笔记 |
| 晶振 | ST **AN2867**（CL/Cs、gmcrit、驱动电平） |
| 安规间距 | IEC 62368-1 表 18（间隙）/ 表 20（爬电，PD2、材料组 IIIa：250 V 基本 2.5 mm、加强 5.0 mm）；旧标准 60950-1 表 2L |
| 漏电流 | IEC 62368-1 ES1 可触及件 ≤0.5 mA rms；Class II 0.25 mA、手持 Class I 0.75 mA、其他 Class I 3.5 mA |
| X 电容放电 | 60950-1 §2.1.1.7（时间常数 ≤1 s / 10 s）；62368-1 §5.5.2.2（拔电 2 s 后 ≤ES1） |
| 保险丝 I²t | Littelfuse Fuseology |

## 六、PCB 设计标准

- IPC-2221：印制板设计通用标准（载流计算依据：`I = k·ΔT^0.44·A^0.725`，k=0.048 外层 / 0.024 内层）
- IPC-2612：原理图文档要求；IEEE 315：图形符号标准
- 载流数据表见 [trace-current-table.md](trace-current-table.md)，计算用 `scripts/trace_width.py`（含过孔子命令）

## 七、元器件供应链

- 立创商城（国内）：`https://www.szlcsc.com/`；LCSC（国际）：`https://www.lcsc.com/`
- 查询方式、接口字段与坑见 [lcsc-guide.md](lcsc-guide.md)

## 八、使用方式

1. 按电路类型选 1~2 个 checklist 抓取相关章节，把它当**检查骨架**。
2. 结合数据手册逐项核对，结论标注到条目（如 "embd.cc §2.2"、"UM10204 §7.1"）。
3. 涉及 DCDC / 反激计算时，依据写"文档编号 + 章节/公式号"，不写页码（不同版本页码不一致）。
4. 抓不到的来源必须显式写"未获取，此项待确认"，**不得凭记忆补参数**。
