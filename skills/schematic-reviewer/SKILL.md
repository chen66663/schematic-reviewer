---
name: schematic-reviewer
<!-- @if workbuddy -->
agent_created: true
metadata:
  short-description: 原理图审查与元器件核实（适配 WorkBuddy）
<!-- @endif -->
description: 审查原理图与电路设计：自动识别电路类型（DCDC/反激/LDO/MCU/接口/模拟/保护）后只加载对应判据卡，逐条给出「问题→改法→判据→出处→证据等级」，实算开关电源，经立创核实库存。当用户要求检查/审核原理图、核对 BOM 与选型、审查 .tel 网表或嘉立创 EDA 导出、核算 buck/boost/反激/LDO/晶振/I2C 参数、核算载流线宽与降额/ESD/TVS/电源树时使用。不用于 PCB DRC/阻抗/叠层、电路仿真、固件。
---

# 原理图审查

交付物是对话里的问题清单：**哪里错、改成什么、判据、出处、证据多硬**。

<!-- @if workbuddy,claude -->
## 0. 环境适配（先定这两个变量，再跑脚本）

<!-- @if workbuddy -->
WorkBuddy（Windows + Git Bash）：执行任何脚本前先跑一次。

```bash
SK="$HOME/.workbuddy/skills/schematic-reviewer/scripts"
PY=$(ls -1 "$HOME"/.workbuddy/binaries/python/versions/*/python.exe 2>/dev/null | sort -V | tail -n1)
: "${PY:?未找到 WorkBuddy 托管 Python，请把 PY 手动指定为绝对路径}"
```

不要用裸 `python`/`py`：PATH 里可能命中别的解释器。
<!-- @else -->
Claude Code：执行任何脚本前先定义。

```bash
SK="${CLAUDE_SKILL_DIR}/scripts"   # Claude Code 注入，指向本 skill 目录
PY="python"                        # 脚本只用标准库；不要用 py 启动器
```
<!-- @endif -->

- 后文命令都写成 `"$PY" "$SK/xxx.py"` 的形式；技能装在别处时把 `SK` 指向实际的 `scripts` 目录。
- 路径一律用正斜杠 `/`；含空格的路径整段加双引号。

<!-- @endif -->

<!-- @if dsh,codex -->
> 后文命令都写成 `python scripts/xxx.py` 的形式，**在本技能目录下执行**（技能工具会给出 Base directory；
> 当前工作目录不同时先 `cd` 过去）。Windows 上先设 `PYTHONUTF8=1`。路径一律用正斜杠 `/`。
<!-- @endif -->

## 1. 边界

**做**：引脚约束、去耦/上下拉/电平/驱动、时钟复位 BOOT、接口与电平转换、ESD/TVS、LDO 与输入保护、DCDC 与反激实算、降额与载流、选型库存、可测性/可制造性的原理图侧输入。
**不做**：PCB DRC 规则与阻抗、电路仿真、固件（→ `stm32-coding-standard`）、机械件。
**边界共享**：结温只做粗判（`min(0.8·Tj(max), 110°C)` 是否越线），铜箔/环境终裁与寿命交 `thermal-reviewer`。
**只给判据不给结论**：环路相位裕度、开关尖峰、交叉调整率等必须实测的量。
**不落盘**，不写概述与总结。

## 2. 硬约束（不可谈判；上下文压缩时最先丢，故置前）

1. 耐压/电流/功率/热阻/库存/价格必须来自手册或立创接口；失败写"未核实"，不编造。
2. 每条结论标 E1~E4（`00-core` §1）；**E4 单独支撑不得判 🔴**。
3. 手册引用标页码或章节，不写"根据经验"。
4. **仲裁顺序：手册原文 > 脚本输出 > 手算。** 脚本优先于手算，但脚本与手册冲突时以手册为准，并把冲突写进结论（脚本口径可能滞后）。不一致时复查单位（fSW kHz、电容 µF、电流 A）。
5. 立创只走 `lcsc_lookup.py`/`review_export.py`；不传 `componentLibraryType:"base"`；按 C 编号须比对 `componentCode`。
6. 导出先跑 `review_export.py --no-network`；只有参数的导出不是网表。
7. `.tel` 先跑 `parse_tel_netlist.py`，连接只认 `REF.PIN`；`{Value}`/`{Datasheet}` 是占位符。
8. DCDC 必算 D、ΔIL、L、IL,pk、Cin、Cout，**并核占空比可实现性**（`VOUT ≥ VIN(max)·tON(min)·fSW` 且 `VOUT ≤ VIN(min)·(1−tOFF(min)·fSW)`）；输入电容的 D 取 **VIN(min)**。
9. 反激必算 N、VOR、D、Lp、Ipri,pk、Vds,peak、Vr、RCD；漏感必须来自规格书，缺失占位 **≥5%·Lp（严禁 1%）** 并标 E4；DCM 不套 CCM 公式。
10. 降额系数**只认 `13-derating`**，不得自造。
11. 爬电/间隙/绕制量不到 → 只写"待安规复核"**不判级**，但必须冻结 5 个输入（工作电压/PD/CTI/OVC/绝缘等级）。
12. 隔离两侧地必须分开命名，混成一个 GND 单列严重问题。
13. 载流按 IPC-2221 公式 ×1.5（主路径 ×2），属**保守下界**；IPC-2152 已取代 2221 图表，未取得 2152 原表时禁止拟合数字、禁止自称符合现行标准。
14. 缺货必须给 ≥1 个有现货替代，并说明封装与稳定窗口（如 LDO 的 ESR）差异。
15. 不因子 agent 失败跳过其模块；连续两次失败自己接手并注明。
16. 未用引脚/通道**只认该器件手册的 Unused Pins 表**，无跨厂商通则；未取得该表写"未获取"，禁止凭记忆给接法。
17. 每条结论带 `SR-NN` 编号（`00-core` §3），便于用户逐条回话。

## 3. 第一步永远是识别类型

```powershell
{{PY}} {{script:classify.py}} <输入> --cards-only   # 只读它列出的卡，其余一律不读
{{PY}} {{script:classify.py}} <输入>                # 类型 + 证据 + 卡片 + 候选 + token 估算
```

`candidate_cards` 是证据偏弱、没自动加载的卡：确认那类电路确实存在才追加读——这是省 token 的关键。图片/PDF/口述输入按型号与网络名自判（表在 `00-core` §6），**不要先读卡再判断**。

| 类型 | 卡 |
|---|---|
| 恒加载 | `00-core`（判级/输出/噪音/阈值）、`13-derating`（降额唯一口径） |
| DCDC / 反激 / LDO 与电源树 | `01-dcdc` / `02-flyback` / `03-ldo-power` |
| MCU 时钟复位 / 接口 / 保护 ESD | `04-mcu-clock` / `05-interface` / `06-protection-esd` |
| 模拟前端 / 电源路径载流 / BOM 选型 | `07-analog-sensor` / `08-power-path` / `09-bom-sourcing` |
| 要正式评审记录、进里程碑、要签字 | `11-review-process`（八列格式与处置状态） |
| 有对外连接器、要过安规、要量产测试 | `12-dft-dfm`（测试点/DFM/安规输入冻结） |
| 自己的算与手册对不上 | `10-ti-worked-examples`（按需） |

`references/*.md` 长文只存推导与失效模式库，**默认不读**；卡里写"详见"且确需推导时才读。

## 4. 脚本与依赖

| 脚本 | 何时跑 | 命令 |
|---|---|---|
| `classify.py` | 第一步，永远 | `{{PY}} {{script:classify.py}} <输入> --cards-only` |
| `dcdc_calc.py` | buck/boost/反激/LDO/晶振/I2C | `{{PY}} {{script:dcdc_calc.py}} buck --vin-min 9 --vin-max 24 --vout 5 --iout 3 --fsw-khz 500 --ilim 4.5 --l 6.8` |
| `trace_width.py` | >1A 路径 | `{{PY}} {{script:trace_width.py}} width --current 2 --copper 1 --layer outer --dt 10` |
| `lcsc_lookup.py` | 要库存/价格 | `{{PY}} {{script:lcsc_lookup.py}} C12345` |
| `parse_tel_netlist.py` | 输入是 `.tel` | `{{PY}} {{script:parse_tel_netlist.py}} <file.tel>` |
| `review_export.py` | 输入是 EDA 导出 | `{{PY}} {{script:review_export.py}} <file> --no-network` |

**依赖**：Python 3.9+，脚本只用标准库；读 PDF 需 `pymupdf`；立创查询需联网。
**Windows 上先设 `$env:PYTHONUTF8="1"`**，否则脚本中文输出在 GBK 控制台会乱码、测试会假失败。
**路径一律用 `/`**，Windows 上也不用反斜杠。

## 5. 流程

1. 分类 → 只读对应卡 → 建 `位号|型号|模块|关键网络` 清单。
2. 主 agent 自己做全局项（不分发）：解析告警、载流线宽、批量立创核实 → 共享前提。
3. 并行：§6 拆分 → 同一条消息并列发起多个子 agent。
4. 合并：每个子 agent 抽检 ≥2 条（尤其"没问题"与所有 🔴），冲突以自己读到的 E1 为准，补看"谁都没管"的地方。
5. 按 `00-core` §3 输出，一次给完。

用户只要单项（仅载流、仅选型）时只做那一步；有开关电源或反激则必做实算（判据在对应卡 §1）。

## 6. 自动开启多 agent（默认，不问用户）

可独立模块（一路电源、一个接口域、一套功率路径、一组保护）**≥2 个且器件 ≥20 → 立即并行**。

| 模块数 | 子 agent 数 |
|---|---|
| 1 且器件 <20 | 不拆 |
| 2 | 2 |
| 3~6 | 每模块 1 个，上限 5 |
| >6 | 分 2 批，每批 ≤5 |

**prompt 模板（照抄，8 项缺一不可）**

```text
你是原理图模块审查子 agent，只做这一块，其余不碰。
【输入】<绝对路径>（只读）；手册 <路径或 URL>
【职责】只审 <模块/位号>：<必查项>。不要碰 <其它模块>（另有子 agent）。
【已确认事实】<主 agent 已核实的引脚/网络/参数> —— 不要重复核查，不要重新下载手册
【必读】references/cards/<本模块卡>.md 与 00-core.md、13-derating.md（只读这三张）
<!-- @if dsh -->
【工具】read/grep 读文本、read_image 看图、pwsh+python 跑 scripts；PDF 用 pymupdf 抽文本；
        联网 web_fetch / research（搜索只返回候选）
<!-- @else -->
【工具】读文本用文件读取工具、看图用图片查看能力、shell 跑 scripts；PDF 先抽文字或转图；
        联网用平台的抓取与检索工具（搜索只返回候选）
<!-- @endif -->
【必交付】<D、ΔIL、IL,pk、Isat 判定、Cin、Cout、外围缺项>，每项给数字与判定
【依据】每条带手册页码或章节；拿不到写"手册未获取，待确认"，禁止凭记忆补参数
【输出】SR-NN [🔴/🟡/🔵] 位号/引脚 | 问题 → 改法 | 判据 | 出处 | E1-E4
【禁止】不落盘、不改文件、不写套话、不重复主 agent 已确认事实
```

<!-- @if dsh -->
```text
# 并发：同一条消息里并列，不要等第一个回来
subagent({ name: "pwr", description: "审 U3 DCDC", prompt: "<上面模板>" })
subagent({ name: "mcu", description: "审最小系统",  prompt: "<上面模板>" })
# 中断续写（不要新起子 agent）：send_message({ agent: "pwr", message: "你刚才中断，从断点继续" })
```
<!-- @else -->
```text
# 并发：同一条消息里并列发起多个子任务，不要等第一个回来
# Claude Code 用 Task 工具（subagent_type 用 general-purpose），prompt 照抄上面模板
# 没有子任务能力的平台：顺序自审，并在结论里注明"未并行"
```
<!-- @endif -->

已实测的误判形态（抽检重点）：把 15A 芯片当 18A、把散热焊盘当电源脚、把已接对的检流脚判成错、只有 BOM 就断言接法、把"待确认"写成"不符合"。

## 7. 资源（从本文件直达，不许多跳）

卡的路由见 §3。以下都按需读，默认不加载：

| 需要什么 | 读哪里 |
|---|---|
| 手册算例对账（算与手册对不上时） | `references/cards/10-ti-worked-examples.md` |
| 长文·推导与失效模式库 | `references/dcdc-design.md`、`references/flyback-design.md`、`references/flyback-control.md`、`references/flyback-controllers.md`、`references/mcu-min-system.md`、`references/clock-reset-boot.md`、`references/interface-rules.md`、`references/peripheral-rules.md`、`references/module-pitfalls.md`、`references/ldo-and-protection.md` |
| 导出格式 / 立创接口 / 权威源 / 载流表 | `references/eda-export-format.md`、`references/lcsc-guide.md`、`references/external-resources.md`、`references/trace-current-table.md` |
