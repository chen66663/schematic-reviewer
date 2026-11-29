# schematic-reviewer — 原理图审查 skill（DSH / Claude Code / Codex / WorkBuddy）

仓库里只维护**一份** skill 源（`skills/schematic-reviewer/`），渲染出四个平台可直接安装的产物。

**核心设计：先识别电路类型，只加载对应判据卡。** 一块普通板子读 3 张卡（约 9.7k token），
全读 14 张要 33k —— 摊到每次审查上，省下来的就是能多审几块板。

构建、安装与规范符合性见 [docs/build-and-install.md](docs/build-and-install.md)。
skill 本身的用法见 [docs/schematic-reviewer.md](docs/schematic-reviewer.md)。

```bash
python build.py --check              # 校验四平台模板能否渲染
python build.py --pack               # 构建并打包 packages/*.zip + SHA256SUMS
python build.py --install dsh        # 装到 ~/.dsh/skills
python build.py --install claude     # 装到 ~/.claude/skills
```

## 下载安装包

不想跑构建就用现成的 zip。**从 [Releases](https://github.com/chen66663/schematic-reviewer/releases/latest) 下载**，
解压后得到 `schematic-reviewer/` 目录，整个放进对应平台的 skills 目录即可。

| 平台 | 安装包 | 解压到 |
|---|---|---|
| DeepSeek Harness | [schematic-reviewer-dsh.zip](https://github.com/chen66663/schematic-reviewer/releases/latest/download/schematic-reviewer-dsh.zip) | `~/.dsh/skills/` |
| Claude Code | [schematic-reviewer-claude.zip](https://github.com/chen66663/schematic-reviewer/releases/latest/download/schematic-reviewer-claude.zip) | `~/.claude/skills/` |
| Codex | [schematic-reviewer-codex.zip](https://github.com/chen66663/schematic-reviewer/releases/latest/download/schematic-reviewer-codex.zip) | `~/.codex/skills/` |
| WorkBuddy | [schematic-reviewer-workbuddy.zip](https://github.com/chen66663/schematic-reviewer/releases/latest/download/schematic-reviewer-workbuddy.zip) | `~/.workbuddy/skills/` |

同样的文件也放在仓库的 [`packages/`](packages/) 目录（`/packages` 这个 URL 是 GitHub 包注册表，
不是这个目录，别点错）。校验和见
[Releases 里的 SHA256SUMS](https://github.com/chen66663/schematic-reviewer/releases/latest/download/SHA256SUMS)：

```bash
sha256sum -c SHA256SUMS                                             # Linux / Git Bash
Get-FileHash .\schematic-reviewer-dsh.zip -Algorithm SHA256         # PowerShell
```

安装包由 `python build.py --pack` 从同一份源生成；改了 `skills/` 之后要重新打包再提交。

## 这个 skill 做什么

| 能力 | 怎么实现的 |
|---|---|
| 自动识别电路类型 | `scripts/classify.py` 按型号/网络名/位号判 15 类模块，输出该读哪几张卡 + token 估算 |
| 逐条给判据 | 14 张判据卡，每条都是「检查动作 → 判据阈值 → 出处 → 判级」，全技能约 470 条 |
| 开关电源实算 | `scripts/dcdc_calc.py`：buck/boost/反激/LDO/Cin/Cout/分压/晶振/I2C/ESR 窗，输出带 `basis` 自证口径 |
| 载流与降额 | `scripts/trace_width.py`（IPC-2221）+ 降额唯一口径卡（NASA EEE-INST-002 / ECSS-Q-ST-30-11C） |
| 立创核实 | `scripts/lcsc_lookup.py` / `review_export.py` 查参数与现货，缺货给替代 |
| 解析导出 | `parse_tel_netlist.py`（`.tel` 网表）、`parse_schematic_export.py`（BOM/CSV） |
| 供应商手册对账 | `references/cards/10-ti-worked-examples.md` 收 11 组 TI/onsemi/MPS/Ridley 原算例 |

## 仓库结构

```
.
|-- README.md                      本文件：总览、下载、结构
|-- LICENSE                        MIT
|-- build.py                       构建器：单一源 -> dist/<平台>/（--check/--pack/--install）
|-- verify_release.py              发布前校验：产物、安装包、校验和、测试
|-- packages/                      四平台 zip 安装包 + SHA256SUMS（由 --pack 生成，入库）
|-- platforms/                     平台适配定义
|   |-- README.md                  模板语法、占位符、条件段落
|   |-- dsh.json                   DeepSeek Harness：~/.dsh/skills
|   |-- claude.json                Claude Code：~/.claude/skills
|   |-- codex.json                 Codex：~/.codex/skills
|   |-- workbuddy.json             WorkBuddy：~/.workbuddy/skills
|   `-- codex/overlay/             Codex 专属文件（agents/openai.yaml）
|-- skills/                        唯一需要维护的源码
|   `-- schematic-reviewer/
|       |-- SKILL.md               技能正文（131 行）：边界、17 条硬约束、类型识别、并行模板
|       |-- references/
|       |   |-- cards/             14 张判据卡（按电路类型路由）
|       |   `-- *.md               14 篇长文（推导与失效模式库，默认不读）
|       |-- scripts/               7 个纯标准库脚本
|       |-- tests/                 194 项回归测试
|       `-- evals/evals.json       3 条任务 eval + 20 条触发边界 eval
|-- docs/
|   |-- build-and-install.md       构建、安装与规范符合性
|   |-- schematic-reviewer.md      skill 使用说明（不随 skill 安装）
|   `-- images/                    嘉立创 EDA 导出操作截图
`-- dist/                          构建产物，不入库（见 .gitignore）
```

## 从嘉立创 EDA 导出网表

### 第 1 步：在原理图界面点击导出

打开嘉立创 EDA 的原理图，点击顶部菜单「导出(R)」→「网表文件...」。

![第1步：导出菜单中选择网表文件](docs/images/step1-export-netlist.png)

### 第 2 步：选择需要的信息

- 网表类型：Allegro(.tel)
- 范围：选择要检查的原理图（如 `电源板 : Schematic2`）
- 器件：建议**只保留「器件 {Device}」「描述 {Description}」「数据手册 {Datasheet}」三项**，
  即 `{Device}{Description}{Datasheet}`；封装、附加属性（Value/Tolerance）等无需勾选

![第2步：器件字段只选器件、描述、数据手册](docs/images/step2-select-fields.png)

确认器件栏显示为「(器件)(描述)(数据手册)」后，点击「导出」，保存生成的 `.tel` 网表文件。
**要判连接就必须有 `$NETS` 段**，否则只有器件参数。

![第2步：确认选项后点击导出](docs/images/step3-export.png)

### 第 3 步：把文件地址发给 AI

将导出的网表文件完整路径发给 AI，说一句「审一下这块板」。

### 第 4 步：先分类，再审查

AI 会先跑 `classify.py` 判断板上有什么电路、该读哪几张卡，然后按
`🔴 会烧器件 / 🟡 影响稳定性 / 🔵 优化` 三级给问题清单，每条带 `SR-NN` 编号、判据、出处、证据等级。

## 验证

```bash
python build.py --check                                            # 四平台模板渲染
python -m unittest discover -s skills/schematic-reviewer/tests     # 194 项，离线全绿
```

`test_lcsc_lookup.py` 与 `review_export.py` 的批量核验需要访问 `jlcpcb.com`；离线环境下这部分
用例会自动跳过或报网络错误，其余用例不受影响。Windows 上先设 `PYTHONUTF8=1`，否则中文输出乱码。

## 环境要求

- Python 3.9+（脚本只用标准库；仓库构建器兼容 3.8+）
- 可访问 `jlcpcb.com`（元器件接口）与厂商数据手册站点
- 四个平台任一环境；四套产物互不影响

## 已知限制

- 无浏览器自动化：立创商城网页是 JS 单页应用，抓 HTML 拿不到商品数据，必须走接口。
- 嘉立创 EDA/BOM 导出通常只有器件参数，没有网络连接；不能据此判断具体引脚接线。
  带 `$NETS` 的 `.tel` 可以核对 `位号.引脚号`，但仍没有坐标和封装引脚名。
- 元器件接口为第三方公开接口，无鉴权但可能变更；失效时脚本会明确报错，需重新探查接口。
- 立创手册链接是在线阅读页而非 PDF 直链，数据手册优先从厂商官网取。
- 环路相位裕度、开关尖峰、交叉调整率必须实测，skill 只给判据与风险。
- 结温只做粗判，铜箔与环境终裁要配合 thermal-reviewer 一类的专项技能。

## 许可

本仓库的代码与文档以 [MIT](LICENSE) 发布，可自由使用、修改、再分发，保留版权声明即可。

技能里的判据来自厂商公开应用笔记与标准（TI / onsemi / MPS / Ridley / ST / NXP / NASA / ECSS / IPC 等），
只引用文档号、章节号与数值结论用于工程判断；这些文档本身的著作权归各自权利人所有。
按本 skill 做设计决策前，请以对应器件与你所用版本的手册原文为准。