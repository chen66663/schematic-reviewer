# 构建与安装

本仓库只维护**一份** skill 源（`skills/schematic-reviewer/`），由 `build.py` 渲染出
DeepSeek Harness、Claude Code、Codex、WorkBuddy 四套可直接安装的产物。

## 构建

需要 Python 3.8+，只用标准库。

```bash
python build.py                     # 构建全部平台到 dist/
python build.py --platform dsh      # 只构建指定平台
python build.py --check             # 只校验模板能否渲染，不写 dist/
python build.py --install dsh       # 构建并直接装到 ~/.dsh/skills
python build.py --install claude    # 构建并直接装到 ~/.claude/skills
python build.py --pack              # 构建并打成 packages/*.zip + SHA256SUMS
python build.py --clean             # 删除 dist/
```

`--install` 覆盖同名 skill 前会先把原目录改名成 `<skill>.backup-<时间戳>` 留档。

产物：

```
dist/dsh/schematic-reviewer/          # 拷到 ~/.dsh/skills/ 即可
dist/claude/schematic-reviewer/       # 拷到 ~/.claude/skills/ 即可
dist/codex/schematic-reviewer/        # 拷到 ~/.codex/skills/ 即可
dist/workbuddy/schematic-reviewer/    # 拷到 ~/.workbuddy/skills/ 即可
dist/<平台>/BUILD.json                # 本次构建的平台、变量与文件清单

packages/schematic-reviewer-<平台>.zip  # --pack 生成的安装包（入库，供直接下载）
packages/SHA256SUMS                     # 上述 zip 的校验和
```

zip 内顶层目录就是 `schematic-reviewer/`，解压到对应平台的 skills 目录即可安装。
压缩包条目时间和顺序固定，源码不变时重复打包产物稳定；**改了 `skills/` 之后必须重新
`--pack` 并提交**，否则 download 到的还是旧版。

构建后建议校验一次产物：

```bash
python build.py --check             # 残留标记或未定义占位符会直接报错退出
```

### 为什么要有构建这一步

四套产物 95% 的内容是一样的，差异只有这几处：

1. **跑脚本的方式**：WorkBuddy 用托管 Python 绝对路径，Claude Code 用 `${CLAUDE_SKILL_DIR}`
   定位脚本目录，两者都写成 `"$PY" "$SK/xxx.py"`；Codex 与 DSH 直接用相对路径
   `python scripts/xxx.py`（在技能目录下执行）。
2. **工具名**：子 agent prompt 里要求的工具名各平台不同，只有 `dsh` 分支写 DSH 的
   `read`/`read_image`/`pwsh`，其余平台写通用说法。
3. **并发写法**：DSH 用 `subagent()` + `send_message()`，Claude Code 用 Task 工具，
   Codex / WorkBuddy 没有子任务能力时顺序自审并在结论里注明。
4. **frontmatter 与专属文件**：WorkBuddy 多 `agent_created` / `metadata.short-description`
   （见 `platforms/workbuddy` 的条件段落）；Codex 多 `agents/openai.yaml`；Claude Code 与 DSH
   只用标准字段（`name` + `description`）。

把这几处抽出来之后，判据卡、长文、脚本、测试、eval 只留一份，不会再出现「改了一边忘了另一边」的漂移。
语法细节见 [../platforms/README.md](../platforms/README.md)。

## 安装

### DeepSeek Harness

```bash
python build.py --install dsh
```

或手动拷贝：

```bash
cp -r dist/dsh/schematic-reviewer ~/.dsh/skills/
```

DSH 会扫描三个技能根：`~/.dsh/skills`（用户级）、项目内 `.dsh/skills` 与 `.agents/skills`。
装到任意一个被扫描的根都能被发现。装好后重启会话，技能目录里会出现 `schematic-reviewer`。

如果在 DSH 里改用**插件 bundle** 分发（例如把技能打包成 `@local/xxx-bundle`），注意
`peerDependencies` 里的 `@deepseek-ai/dsh-skill` 要写**版本范围**而不是精确版本，
否则 DSH 升级后 bundle 会因版本不匹配被整体拦截，技能会「凭空消失」。

### Claude Code

```bash
python build.py --install claude
```

或手动拷贝（个人级 skill，所有项目可用）：

```bash
mkdir -p ~/.claude/skills
cp -r dist/claude/schematic-reviewer ~/.claude/skills/
```

装好后在会话里输入 `/skills` 应能看到 `schematic-reviewer`；直接说「检查这份原理图」也会按
description 自动触发。脚本路径由 Claude Code 注入的 `${CLAUDE_SKILL_DIR}` 解析，**不要**改成绝对路径。

只想在当前项目里用，就把目录放到项目的 `.claude/skills/` 下；团队共享则提交该目录。

### Codex

```bash
python build.py --install codex
```

或手动拷贝：

```bash
cp -r dist/codex/schematic-reviewer ~/.codex/skills/
```

### WorkBuddy

```bash
python build.py --install workbuddy
```

或手动拷贝：

```bash
cp -r dist/workbuddy/schematic-reviewer ~/.workbuddy/skills/
```

装好后 `SKILL.md` 会带一段「环境适配」，其中定义了脚本目录与托管 Python 解释器；
本技能会据此用 `"$PY" "$SK/xxx.py"` 的形式调用脚本。

## 规范符合性

产物按 Agent Skills 规范组织（参考 anthropics/skills 的 skill-creator 与官方 best-practices）：

| 要求 | 本仓库的做法 |
|---|---|
| `SKILL.md` 必填 `name` + `description` | 都有；`name` 为小写连字符，`description` 单行、第三人称、含「做什么 + 何时用 + 不用于」三要素 |
| `description` 不得含尖括号、≤1024 字符 | 是（222 字符，只用标准字段，不用 YAML `>-` 折叠标量——那个 `>` 会被朴素校验器判成尖括号） |
| `name` 只用小写字母/数字/连字符，≤64 字符 | 是（`schematic-reviewer`，18 字符） |
| `SKILL.md` 正文 ≤ 500 行 | 是（产物 131~142 行，四平台） |
| 渐进披露：正文只留判据与路由，细节按需加载 | 是；正文 2.7k token，14 张判据卡按电路类型加载，14 篇长文默认不读 |
| 引用深度 ≤ 1 层 | 是；全部 28 个 `references/` 文件都从 `SKILL.md` 直达列出，卡片里指到长文只是可选的第二跳（仅需推导时） |
| 长参考文件（>100 行）带目录 | 是；15 个超 100 行的文件都有 `## Contents` |
| 路径一律正斜杠 | 是；`build.py --check` 之后 CI 还会扫残留标记 |
| 确定的计算下沉到脚本，不让模型现推 | 是；类型识别、电源实算、载流、降额、解析、库存全部走 `scripts/` |
| 依赖写清、不假定已安装 | 是；`SKILL.md` §4 列了 Python 版本、`pymupdf`、联网要求与 `PYTHONUTF8` |
| 有可执行的验收方式 | 是；`tests/` 194 项离线单测 + `evals/evals.json` 3 条任务 eval 与 20 条触发边界 eval |

`description` 不用 `>-` 是一个容易踩的点：WorkBuddy 自带的 `quick_validate.py` 会报
`Description cannot contain angle brackets`，即使内容里根本没有尖括号——它把 YAML 折叠标量的
`>` 当成了尖括号。写成单行标量两边都干净。