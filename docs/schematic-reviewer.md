# schematic-reviewer（原理图审查）

原理图审查 skill。**先识别电路类型，再只加载对应判据卡**，逐条给出「问题 → 改法 → 判据 → 出处 → 证据等级」，
开关电源做实测级算术，立创核实参数与库存。

本仓库只维护一份源（`skills/schematic-reviewer/`），由 `build.py` 渲染出 DSH / Claude Code / Codex /
WorkBuddy 四套产物，差异见 [build-and-install.md](build-and-install.md)。

> 这份文档是给人看的，不随 skill 安装。skill 目录里只有 `SKILL.md`、`scripts/`、`references/`、
> `tests/`、`evals/` —— 按 Agent Skills 官方约定，skill 包里不放 README 之类的附属文档。

## 为什么这样组织

老做法是把一整套判据塞进 `SKILL.md`，每次审查都全量加载 30k~57k token，其中大半与这次审查无关。
现在的做法是两层：

1. `SKILL.md`（131 行 / 约 2.7k token）只写：边界、17 条硬约束、类型识别与路由、脚本清单、流程、并行模板。
2. 判据下沉到 `references/cards/` 的 14 张卡，按 `classify.py` 的判定结果加载。

实测每块板的读取成本（含 SKILL.md 与两张恒加载卡共 3.4k）：

| 板型 | 读几张卡 | token |
|---|---|---|
| 纯反激电源 | 3 | ~9.7k |
| MCU + 电源 + 接口 | 7 | ~16.7k |
| 全读 14 张卡（最坏情况） | 14 | ~33.4k |

## 类型识别（第一步，永远先跑）

```bash
python scripts/classify.py <输入> --cards-only   # 只输出该读的卡名，一行一个
python scripts/classify.py <输入>                # 类型 + 证据 + 卡片 + 候选卡 + token 估算
python scripts/classify.py <输入> --json         # 结构化输出
```

- 输入可以是 `.tel` 网表、BOM/CSV、或直接 `--text "…"` 的口述文本。
- 认 **15 类模块**：`dcdc_buck` `dcdc_boost` `flyback` `ldo` `mcu` `clock` `i2c` `can` `rs485` `usb`
  `protection_esd` `power_path` `motor_relay` `analog_sensor` `charger`。
- 每条判定都附带**真的出现在输入里的证据字符串**（型号或网络名），不编造；测试里有一条专门断言这点。
- 只有弱证据（例如只看到 `VIN`/`FB` 网络名）时置信度封顶 0.70、优先级压到 `medium`。
- **卡片装载门控**：型号级证据 + 置信度 ≥0.50 才自动读卡；弱证据进 `candidate_cards` 不自动加载。
  安全类模块（`protection_esd`）强制加载，不吃门控——漏检的代价远大于那 1.9k token。
- 认不出的输入不报错，退化成只读 `00-core` + `13-derating`，退出码 0。

## 判据卡

| 卡 | 内容 |
|---|---|
| `00-core` | **恒加载**：证据分级 E1~E4、判级口径、输出格式、噪音控制、跨卡阈值 |
| `13-derating` | **恒加载**：降额唯一口径（NASA EEE-INST-002 / ECSS-Q-ST-30-11C） |
| `01-dcdc` | 占空比可实现性、功率级实算、Cout 三算法、输入电容最恶劣点、高频误判 |
| `02-flyback` | RCD/RC 钳位、钳位管 `VR>BVdss`、变压器饱和、环路、多路输出、Y/X 电容 |
| `03-ldo-power` | 结温双读、ESR 稳定窗、最小负载、电源树 |
| `04-mcu-clock` | 去耦、晶振负载电容与增益裕度、复位、BOOT、未用引脚 |
| `05-interface` | I2C/SPI/UART/CAN/RS-485/USB、电平转换、终端匹配 |
| `06-protection-esd` | TVS/ESD 选型、保险丝、上电时序、隔离屏障 |
| `07-analog-sensor` | ADC 架构分流（SAR vs ΔΣ）、源阻抗、基准、Kelvin 取样 |
| `08-power-path` | 保险丝、反接、载流、连接器、电池 |
| `09-bom-sourcing` | BOM 一致性、生命周期、替代料 |
| `10-ti-worked-examples` | 按需：11 组手册算例对账表 |
| `11-review-process` | 按需：八列评审记录（ID/严重度/处置） |
| `12-dft-dfm` | 按需：测试点、DFM、安规输入冻结、IPC-2152 边界 |

每张卡固定四节：必算/必查项（判据+阈值+出处+判级）→ 图上逐项核对 → **高频误判（别把对的判成错）**
→ 缺料话术。全技能约 470 条判据。

`references/*.md` 是长文（推导与失效模式库），默认不读，卡里写「详见」且确实需要推导时才跳。

## 脚本

| 脚本 | 用途 |
|---|---|
| `classify.py` | 类型识别 + 卡片门控 + token 估算（第一步，永远跑） |
| `dcdc_calc.py` | buck/boost/flyback/cin/cout/divider/ldo/iout-max/crystal/i2c/esr-window，`--json` 带 `basis` 自证口径 |
| `trace_width.py` | IPC-2221 载流：线宽/过孔/查表 |
| `lcsc_lookup.py` | 立创/JLC 库存、价格、封装 |
| `parse_tel_netlist.py` | `.tel` 网表 → `REF.PIN` 连接证据 |
| `parse_schematic_export.py` | BOM 卡片 / CSV / TSV 元件表解析 |
| `review_export.py` | 导出预检：解析、去重、并发核验、问题筛选 |

四平台命令写法不同，语义一样：

| | DSH / Codex | Claude Code / WorkBuddy |
|---|---|---|
| 解释器 | `python` | `"$PY"`（WorkBuddy 用托管 Python 绝对路径） |
| 脚本位置 | `scripts/xxx.py` | `"$SK/xxx.py"` |
| 例 | `python scripts/dcdc_calc.py buck --vin-min 9 --vin-max 24 --vout 5 --iout 3 --fsw-khz 500 --ilim 4.5 --l 6.8` | `"$PY" "$SK/dcdc_calc.py" buck --vin-min 9 …` |

## 输出格式

```
🔴 N 项（会烧器件/不工作/有安全隐患）
SR-01 U3(BST) | 自举电容未装 → SW-BST 间补 0.01µF/16V X7R | BOOT–PH 耐压 ≥10V | TPS5430 DS §7.2.1.2.6 | E1

🟡 N 项（影响稳定性/EMC/寿命）
SR-02 U1(BOOT0) | 网表中 BOOT0 无网络 → 加 10k 下拉 | 上电电平必须确定 | STM32F103 DS §5.3.2 | E2

🔵 N 项（优化）
SR-03 R14 | C1/C2 直接取了 CL 值 → 应为 2(CL−Cs) | AN2867 §3.3 | E2
```

每条带 `SR-NN` 编号（用户能逐条回话）、判据、出处、证据等级。证据分级：

| 级 | 证据 | 能说什么 |
|---|---|---|
| E1 | 手册/标准原文、脚本实算 | 可直接判 🔴 |
| E2 | 图上导线、`.tel` 的 `REF.PIN` | 「图上此脚接 X」，可判缺失/错接 |
| E3 | BOM 参数、立创返回 | 参数/耐压/封装/库存，**不能断言接法** |
| E4 | 惯例、占位估算 | 只能 🟡/🔵，**不得作为 🔴 的唯一依据** |

只有 BOM 时，禁止断言去耦接哪个脚、上拉接哪个信号、UART 是否交叉——一律「待网表确认」。

## 并行审查

可独立模块（一路电源、一个接口域、一套功率路径、一组保护）**≥2 个且器件 ≥20** 时自动拆子 agent，
不用问用户。每个子 agent 只读自己模块的卡 + `00-core` + `13-derating`，prompt 模板 8 项写死在
`SKILL.md` §6。合并时每条抽检 ≥2 条（尤其「没问题」与所有 🔴），冲突以自己读到的 E1 为准。

## 验证

```bash
python -m unittest discover -s skills/schematic-reviewer/tests    # 194 项，离线全绿
```

测试覆盖：类型识别的证据不编造、弱证据置信度封顶、垃圾输入退化、卡片门控与 token 估算、
`dcdc_calc.py` 各子命令的数值（含 Cin 取最恶劣点、Tj 双读、电容耐压 0.60）、载流计算、解析器。

`evals/evals.json` 另存 3 条任务 eval（DCDC 板 / 反激板 / MCU 板，含 `expected_behavior` 与 `must_not`）
和 20 条触发边界 eval——负例取自同族技能 `thermal-reviewer`、`stm32-coding-standard` 的典型请求，
用来测「该不该触发」。

本机实测：194 项全过；`lcsc_lookup.py get C8734` 返回真实库存。

## 效率设计

- 卡片按类型加载；弱证据进候选不自动读；长文默认不读。
- `review_export.py` 按型号去重后 6 路并发查立创，结果缓存 24 小时，重复审查同一导出不再请求。
- `dcdc_calc.py --json` 带 `basis` 字段，记录本次用的占空比取点、耐压降额、偏压降额、Tj 上限，
  任何一次实算都能自证用的是哪套口径。
- 参数比较支持单位换算（`0.1uF = 100nF`）与 `NP0 = C0G` 等常见等价写法。

## 环境要求

- Python 3.9+，脚本只用标准库；读 PDF 需 `pymupdf`
- Windows 上先设 `PYTHONUTF8=1`，否则中文输出乱码
- 可访问 `jlcpcb.com`（元器件接口）与厂商数据手册站点

## 已知限制

- 无浏览器自动化：立创商城网页是 JS 单页应用，抓 HTML 拿不到商品数据，必须走接口。
- 嘉立创 EDA/BOM 导出通常只有器件参数，没有网络连接；带 `$NETS` 的 `.tel` 才能核对
  `位号.引脚号`，但仍没有坐标和封装引脚名，判断不了去耦是否靠近引脚、走线多宽。
- 元器件接口为第三方公开接口，无鉴权但可能变更；失效时脚本会明确报错。
- 立创手册链接是在线阅读页而非 PDF 直链，数据手册优先从厂商官网取。
- 环路相位裕度、开关尖峰、交叉调整率必须实测，skill 只给判据与风险。
- 结温只做粗判（`min(0.8·Tj(max), 110°C)` 是否越线），铜箔与环境终裁要配合 thermal-reviewer。
- 爬电距离/电气间隙在原理图上量不到，只冻结输入（工作电压/PD/CTI/OVC/绝缘等级）不判级。