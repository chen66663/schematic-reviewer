# 构建与安装

本仓库只维护**一份** skill 源（`skills/schematic-reviewer/`），`build.py` 把它打包成
`packages/schematic-reviewer.zip`。四个平台的差异只有「装到哪」和「脚本怎么写」，都写在
`SKILL.md` §0 的平台表里，因此构建不再做模板渲染。

## 构建

需要 Python 3.9+，只用标准库。

```bash
python build.py                     # 构建到 dist/schematic-reviewer/
python build.py --check             # 只校验源，不写 dist/
python build.py --pack              # 构建并打 packages/schematic-reviewer.zip + SHA256SUMS
python build.py --install claude    # 构建并装到该目标（见下表）
python build.py --clean             # 删除 dist/
```

`--install` 收别名，也可直接写路径（支持 `~`）。覆盖同名 skill 前会把原目录改名成
`<skill>.backup-<时间戳>` 留档。

| 别名 | 目录 | 说明 |
|---|---|---|
| `agents` | `~/.agents/skills` | Codex 与 DSH 共用这一份 |
| `codex` | `~/.codex/skills` | Codex 旧约定，仍被读取 |
| `dsh` | `~/.dsh/skills` | |
| `claude` | `~/.claude/skills` | 个人级；项目级放 `.claude/skills/` |
| `workbuddy` | `~/.workbuddy/skills` | Windows 上是 `C:\Users\<用户名>\.workbuddy\skills` |

产物：

```
dist/schematic-reviewer/            # 可直接拷进任意 skills 目录
dist/schematic-reviewer/BUILD.json  # 本次构建的时间与文件数
packages/schematic-reviewer.zip     # --pack 生成的安装包（不入库，发 Release）
packages/SHA256SUMS                 # 上述 zip 的校验和
```

zip 内顶层目录就是 `schematic-reviewer/`，解压到任一 skills 目录即可安装。压缩包条目时间和
顺序固定，源码不变时重复打包产物稳定，避免无意义 diff。**改了 `skills/` 之后要重新
`--pack` 再发版**，否则下载到的还是旧版；`verify_release.py` 会拦住这种不一致。

打包前建议校验一次源：

```bash
python build.py --check             # frontmatter、行数、残留模板标记都会直接报错退出
```

## 为什么不再分平台产物

`SKILL.md` 是 Agent Skills 开放标准（agentskills.io），30+ 个 agent 读的是同一套
`name` + `description` + 正文；纯 markdown 指令不需要按平台改写。这个技能也没有用任何平台专有
字段（`context: fork`、`allowed-tools`、`hooks` 等），所以四份产物 95% 是同一串字节，差异只有两处：

1. **跑脚本的方式**：Claude Code 有 `${CLAUDE_SKILL_DIR}`，WorkBuddy 用托管 Python 绝对路径，
   Codex / DSH 直接用相对路径。
2. **子 agent 调用**：DSH 是 `subagent()` / `send_message()`，Claude Code 是 Task，
   Codex 内置 `default`/`worker`/`explorer`，其他环境顺序自审。

这两处都收敛成 `SKILL.md` §0 与 §6 的两张表，模型按所在环境取一行即可，不再需要四份正文。
判据卡、长文、脚本、测试、eval 因此只有一份，也不会再出现「改了一边忘了另一边」。

`agents/openai.yaml` 是 Codex 的可选界面元数据（显示名、默认 prompt），放在 skill 根目录，
其他平台忽略这个文件。

## 安装

### Claude Code

```bash
python build.py --install claude
```

或手动拷贝（个人级 skill，所有项目可用）：

```bash
cp -r dist/schematic-reviewer ~/.claude/skills/
```

装好后在会话里输入 `/skills` 应能看到 `schematic-reviewer`；直接说「检查这份原理图」也会按
description 自动触发。脚本路径由平台注入的 `${CLAUDE_SKILL_DIR}` 解析，**不要**改成写死的绝对路径。

只在当前项目里用，就把目录放到项目的 `.claude/skills/` 下；团队共享则提交该目录。

### Codex

```bash
python build.py --install agents     # 推荐：~/.agents/skills
python build.py --install codex      # 旧约定：~/.codex/skills
```

Codex 两个目录都读，`~/.agents/skills` 才是可以和其他 agent 共用的那个。

### DeepSeek Harness

```bash
python build.py --install dsh        # 或 --install agents 与 Codex 共用
```

DSH 扫描 `~/.dsh/skills`、`~/.agents/skills`，以及项目内 `.dsh/skills`、`.agents/skills`，
装到任意一个被扫描的根都能被发现。装好后重启会话。

如果在 DSH 里改用**插件 bundle** 分发（例如把技能打包成 `@local/xxx-bundle`），注意
`peerDependencies` 里的 `@deepseek-ai/dsh-skill` 要写**版本范围**而不是精确版本，
否则 DSH 升级后 bundle 会因版本不匹配被整体拦截，技能会「凭空消失」。

### WorkBuddy

```bash
python build.py --install workbuddy
```

或把 `schematic-reviewer.zip` 拖进「技能」页的「上传技能」；手动拷贝则是解压到
`~/.workbuddy/skills/`（Windows：`C:\Users\<用户名>\.workbuddy\skills\`）。

启动后按 `SKILL.md` §0 的表格取一行，用 `PY`（托管解释器）与 `SK`（脚本目录）调脚本。

## 规范符合性

产物按 Agent Skills 规范组织（参考 anthropics/skills 的 skill-creator 与官方 best-practices）：

| 要求 | 本仓库的做法 |
|---|---|
| `SKILL.md` 必填 `name` + `description` | 都有；`name` 为小写连字符，`description` 单行、第三人称、含「做什么 + 何时用 + 不用于」三要素 |
| `description` 不得含尖括号、≤1024 字符 | 是（222 字符，只用标准字段，不用 YAML `>-` 折叠标量——那个 `>` 会被朴素校验器判成尖括号） |
| `name` 只用小写字母/数字/连字符，≤64 字符 | 是（`schematic-reviewer`，18 字符） |
| `SKILL.md` 正文 ≤ 500 行 | 是（161 行） |
| 渐进披露：正文只留判据与路由，细节按需加载 | 是；正文约 2.9k token，14 张判据卡按电路类型加载，14 篇长文默认不读 |
| 引用深度 ≤ 1 层 | 是；全部 `references/` 文件都从 `SKILL.md` 直达列出，卡片里指到长文只是可选的第二跳（仅需推导时） |
| 长参考文件（>100 行）带目录 | 是；15 个超 100 行的文件都有 `## Contents` |
| 路径一律正斜杠 | 是；`build.py --check` 与 CI 会扫残留模板标记 |
| 确定的计算下沉到脚本，不让模型现推 | 是；类型识别、电源实算、载流、降额、解析、库存全部走 `scripts/` |
| 依赖写清、不假定已安装 | 是；`SKILL.md` §0/§4 列了 Python 版本、`pymupdf`、联网要求与 `PYTHONUTF8` |
| 有可执行的验收方式 | 是；`tests/` 194 项离线单测 + `evals/evals.json` 3 条任务 eval 与 20 条触发边界 eval |

`description` 不用 `>-` 是一个容易踩的点：WorkBuddy 自带的 `quick_validate.py` 会报
`Description cannot contain angle brackets`，即使内容里根本没有尖括号——它把 YAML 折叠标量的
`>` 当成了尖括号。写成单行标量两边都干净。
