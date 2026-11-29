# platforms/ — 平台适配定义

每个平台的适配规则集中在一个 JSON 里，构建器（`build.py`）读它来渲染 `skills/` 下的单一源。

| 字段 | 说明 |
|---|---|
| `name` | 平台标识，必须与 `skills/` 里 `<!-- @if NAME -->` 用的名字一致 |
| `display_name` | 只在构建日志和 `dist/<平台>/BUILD.json` 里显示 |
| `install_dir` | `build.py --install` 的安装目标，支持 `~` |
| `vars` | 模板变量取值，对应源文件里的 `{{PY}}` |
| `patterns` | 带参占位符取值，对应源文件里的 `{{script:文件名}}` |
| `overlay` | 平台专属文件的目录名，内容按相对路径镜像进 `dist/<平台>/` |

## 现有平台

| 平台 | `name` | 安装目录 | 跑脚本的写法 |
|---|---|---|---|
| Claude Code | `claude` | `~/.claude/skills` | `"$PY" "$SK/xxx.py"`，`SK="${CLAUDE_SKILL_DIR}/scripts"` |
| WorkBuddy | `workbuddy` | `~/.workbuddy/skills` | `"$PY" "$SK/xxx.py"`，托管 Python 绝对路径 |
| Codex | `codex` | `~/.codex/skills` | `python scripts/xxx.py`（在技能目录下执行） |
| DeepSeek Harness | `dsh` | `~/.dsh/skills` | `python scripts/xxx.py`（在技能目录下执行） |

DSH 的默认用户技能目录是 `~/.dsh/skills`（另会扫描项目内的 `.dsh/skills` 与 `.agents/skills`）。
想装到别处，把目录直接拷进任意一个被扫描的根即可，不改 `platforms/dsh.json` 也能用。

## 占位符

源文件里不写死路径，只写占位符：

````markdown
```bash
{{PY}} {{script:review_export.py}} export.txt --jobs 6
```
````

| 占位符 | workbuddy / claude | codex / dsh |
|---|---|---|
| `{{PY}}` | `"$PY"`（配套 SKILL.md 里定义的托管 Python 绝对路径） | `python` |
| `{{script:<名>}}` | `"$SK/<名>"` | `scripts/<名>` |

渲染结果：

| 平台 | 结果 |
|---|---|
| workbuddy / claude | `"$PY" "$SK/review_export.py" export.txt --jobs 6` |
| codex / dsh | `python scripts/review_export.py export.txt --jobs 6` |

`script` 这个占位符带参数（文件名），所以前缀和后缀都能按平台各自定义——workbuddy 需要一整段
带引号的绝对路径，codex 只需要相对路径。用带参占位符而不是 `{{SK}}` 这类纯前缀变量，是为了避免
「前缀展开后忘记补右引号」这种只在一边爆掉的隐蔽错误。

新增占位符只需在 `patterns` 里加一项 `"名字": ["前缀", "后缀"]`，源文件里就能用 `{{名字:参数}}`。

## 条件段落

平台差异用 `<!-- @if 平台 -->` / `<!-- @else -->` / `<!-- @endif -->` 圈起来，可以嵌套、可以多平台并列：

```markdown
<!-- @if workbuddy,claude -->
只用在这两个平台的内容
<!-- @endif -->

<!-- @if dsh -->
只在 DSH 里成立的命令写法
<!-- @else -->
其它平台
<!-- @endif -->
```

当前只有三处用到条件段落，都在 `SKILL.md`：环境适配（workbuddy/claude 要定义 `SK`/`PY`）、
子 agent prompt 里的工具名（dsh 的工具名与别家不同）、并发调用示例（dsh 用 `subagent()`，
Claude Code 用 Task，其它平台顺序自审）。其余内容四平台共用。

## overlay

`platforms/<平台>/overlay/` 下的文件按相对路径拷进 `dist/<平台>/`，路径里要带 skill 名：

```
platforms/codex/overlay/schematic-reviewer/agents/openai.yaml
  -> dist/codex/schematic-reviewer/agents/openai.yaml
```

这样同一个平台可以给不同 skill 放不同文件，不需要为"每个 skill 都放"而做隐式约定。

## 新增一个平台

1. 新建 `platforms/<新平台>.json`，填好上表字段；
2. 在 `skills/**/*.md` 里用 `<!-- @if <新平台> -->` 标注差异段落（没有差异就不用加）；
3. 需要专属文件就加 `platforms/<新平台>/overlay/<skill>/...`；
4. 跑 `python build.py --platform <新平台> --check` 验证。

差异很小的平台也可以只靠 overlay 差异，源文件里不加任何 `@if`。