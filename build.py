#!/usr/bin/env python3
"""schematic-reviewer 构建器：一份源 → 一个可安装包。

    python build.py                    # 构建到 dist/schematic-reviewer/
    python build.py --check            # 只校验源，不写 dist/
    python build.py --pack             # 构建并打 packages/schematic-reviewer.zip + SHA256SUMS
    python build.py --install claude   # 构建并装到该目标的 skills 目录（也可直接给路径）
    python build.py --clean            # 删除 dist/

平台差异只剩「装在哪」和「脚本怎么写」两件事，两者都写在 `SKILL.md` §0 的平台表里，
内容只有一份，因此这里不再做模板渲染，只做拷贝、打包与安装。

安装目标（`--install` 收别名，也可直接写目录）：

    agents      ~/.agents/skills       Codex 与 DSH 共用这一份
    codex       ~/.codex/skills        Codex 旧约定，仍被读取
    dsh         ~/.dsh/skills
    claude      ~/.claude/skills
    workbuddy   ~/.workbuddy/skills

打包条目时间固定为 1980-01-01、顺序固定，源码不变时重复打包产物稳定，避免无意义 diff。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SKILL_NAME = "schematic-reviewer"
SKILL_DIR = ROOT / "skills" / SKILL_NAME
SKILL_MD = SKILL_DIR / "SKILL.md"
DIST_DIR = ROOT / "dist"
BUILD_ROOT = DIST_DIR / SKILL_NAME
PACKAGES_DIR = ROOT / "packages"
ZIP_PATH = PACKAGES_DIR / f"{SKILL_NAME}.zip"
SUMS_PATH = PACKAGES_DIR / "SHA256SUMS"

TARGETS = {
    "agents": "~/.agents/skills",
    "codex": "~/.codex/skills",
    "dsh": "~/.dsh/skills",
    "claude": "~/.claude/skills",
    "workbuddy": "~/.workbuddy/skills",
}

# 校验时视为「文本」的扩展名；其余按二进制处理
TEXT_EXTS = {".md", ".txt", ".py", ".json", ".yaml", ".yml", ".sh", ".cfg", ".ini", ".toml"}
# 仅剩的两个固定占位符：`{{PY}} {{script:x.py}}` -> `python scripts/x.py`
PLACEHOLDER_RE = re.compile(r"\{\{PY\}\}\s+\{\{script:([^{}]+)\}\}")
SCRIPT_RE = re.compile(r"\{\{script:([^{}]+)\}\}")


class BuildError(Exception):
    pass


def expand_text(text: str) -> str:
    """展开源文件里的固定占位符（不再有平台分支，只此一种写法）。"""
    text = PLACEHOLDER_RE.sub(lambda m: f"python scripts/{m.group(1)}", text)
    text = SCRIPT_RE.sub(lambda m: f"scripts/{m.group(1)}", text)
    return text.replace("{{PY}}", "python")


def purge(path: Path) -> None:
    """递归删除目录树。

    刻意不用 `shutil.rmtree`：某些受管运行环境会把它劫持成「移入回收站」，
    在无桌面会话时反而失败，导致构建中断。
    """
    if not path.exists():
        return
    for entry in os.scandir(path):
        child = Path(entry.path)
        if entry.is_dir(follow_symlinks=False):
            purge(child)
        else:
            child.unlink()
    path.rmdir()


def validate() -> list[str]:
    """校验唯一一份源，返回错误列表（空表示通过）。"""
    errors: list[str] = []
    if not SKILL_MD.is_file():
        return [f"缺少 {SKILL_MD.relative_to(ROOT)}"]
    text = SKILL_MD.read_text(encoding="utf-8")
    match = re.match(r"^\ufeff?---\n(.*?)\n---\n", text, re.S)
    if not match:
        return ["SKILL.md 没有 frontmatter"]
    body = match.group(1)
    keys = [line.split(":")[0].strip() for line in body.splitlines() if line and not line.startswith((" ", "\t"))]
    desc = re.search(r"^description: (.+)$", body, re.M)
    value = desc.group(1).strip() if desc else ""
    lines = len(text.splitlines())
    print(f"  SKILL.md keys={keys} description={len(value)}字 lines={lines}行")
    if "name" not in keys or "description" not in keys:
        errors.append("frontmatter 缺 name 或 description")
    if not re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", SKILL_NAME):
        errors.append(f"目录名 {SKILL_NAME} 不是小写连字符形式")
    if not 20 <= len(value) <= 1024:
        errors.append(f"description 长度 {len(value)} 不在 20~1024")
    if "<" in value or ">" in value:
        errors.append("description 含尖括号")
    if lines > 500:
        errors.append(f"SKILL.md {lines} 行超过 500")

    for need in ("scripts", "references/cards", "evals/evals.json"):
        if not (SKILL_DIR / need).exists():
            errors.append(f"缺少 {need}")

    # 残留的模板标记 / 展开后仍存在的占位符：出现即说明改动漏了
    for path in sorted(SKILL_DIR.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in TEXT_EXTS:
            continue
        rel = path.relative_to(SKILL_DIR).as_posix()
        content = path.read_text(encoding="utf-8", errors="ignore")
        if "<!-- @" in content:
            errors.append(f"{rel}: 残留模板标记 <!-- @")
            continue
        if "{{" in expand_text(content):
            errors.append(f"{rel}: 占位符无法展开")
    return errors


def copy_tree(src: Path, dst: Path) -> int:
    count = 0
    for path in sorted(src.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(src)
        if "__pycache__" in rel.parts or path.suffix == ".pyc":
            continue
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() in TEXT_EXTS:
            target.write_bytes(expand_text(path.read_text(encoding="utf-8")).encode("utf-8"))
        else:
            target.write_bytes(path.read_bytes())
        count += 1
    return count


def build() -> int:
    purge(BUILD_ROOT)
    BUILD_ROOT.mkdir(parents=True, exist_ok=True)
    count = copy_tree(SKILL_DIR, BUILD_ROOT)
    manifest = (
        "{\n"
        f'  "skill": "{SKILL_NAME}",\n'
        f'  "built_at": "{datetime.now().isoformat(timespec="seconds")}",\n'
        f'  "files": {count}\n'
        "}\n"
    )
    (BUILD_ROOT / "BUILD.json").write_text(manifest, encoding="utf-8")
    print(f"[build] {SKILL_NAME} -> {BUILD_ROOT.relative_to(ROOT)}  共 {count} 个文件")
    return count


def pack() -> Path:
    if not BUILD_ROOT.is_dir():
        raise BuildError("缺少 dist 产物，先运行 python build.py")
    PACKAGES_DIR.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for path in sorted(BUILD_ROOT.rglob("*")):
            if not path.is_file():
                continue
            if path.parent == BUILD_ROOT and path.name == "BUILD.json":
                continue
            info = zipfile.ZipInfo(f"{SKILL_NAME}/{path.relative_to(BUILD_ROOT).as_posix()}",
                                   date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            zf.writestr(info, path.read_bytes())
    print(f"[pack] {ZIP_PATH.relative_to(ROOT)}  {ZIP_PATH.stat().st_size} 字节")
    return ZIP_PATH


def write_checksums() -> Path:
    import hashlib

    digest = hashlib.sha256(ZIP_PATH.read_bytes()).hexdigest()
    SUMS_PATH.write_bytes(f"{digest}  {ZIP_PATH.name}\n".encode("utf-8"))
    print(f"[pack] {SUMS_PATH.relative_to(ROOT)}")
    return SUMS_PATH


def expand(value: str) -> Path:
    value = value.strip()
    if value.startswith("~"):
        return Path(value.replace("~", str(Path.home()), 1))
    return Path(value)


def install(target: str) -> None:
    raw = TARGETS.get(target, target)
    root = expand(raw)
    root.mkdir(parents=True, exist_ok=True)
    dst = root / SKILL_NAME
    if dst.exists():
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        backup = root / f"{SKILL_NAME}.backup-{stamp}"
        dst.rename(backup)
        print(f"  已备份原目录 -> {backup}")
    shutil.copytree(BUILD_ROOT, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "BUILD.json"))
    print(f"  已安装 {SKILL_NAME} -> {dst}")


def main(argv: list[str] | None = None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(
        description="构建 schematic-reviewer：一份源，打包成一个可安装的 skill",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--check", action="store_true", help="只校验源，不写 dist/")
    parser.add_argument("--pack", action="store_true", help="构建并打成 packages/*.zip + SHA256SUMS")
    parser.add_argument("--install", metavar="TARGET", help="构建并安装；TARGET 见模块说明，也可直接写目录")
    parser.add_argument("--clean", action="store_true", help="删除 dist/ 后退出")
    args = parser.parse_args(argv)

    if args.clean:
        purge(DIST_DIR)
        print(f"已删除 {DIST_DIR}")
        return 0
    try:
        if args.check:
            errors = validate()
            if errors:
                raise BuildError("；".join(errors))
            print("[check] 校验通过")
            return 0
        errors = validate()
        if errors:
            raise BuildError("；".join(errors))
        build()
        if args.pack:
            pack()
            write_checksums()
        if args.install:
            install(args.install)
        return 0
    except BuildError as exc:
        print(f"构建失败：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
