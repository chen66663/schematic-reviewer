#!/usr/bin/env python3
"""发布前本地校验（与 CI 的检查等价，跑一遍再提交）。

    python build.py --pack && python verify_release.py

检查项：
  1. 唯一一份源：frontmatter 合法、description 长度与字符集、SKILL.md ≤500 行、无残留模板标记
  2. dist/ 与 skills/ 逐文件、逐字节一致（dist 只多一个 BUILD.json）
  3. packages/schematic-reviewer.zip 与 dist 逐文件一致，SHA256SUMS 与 zip 哈希一致
  4. skills/schematic-reviewer/tests 全部通过

退出码 0 表示可以提交。需要先跑过 `python build.py --pack`。
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import build  # noqa: E402  （同仓库模块，复用同一套 frontmatter 校验）

problems: list[str] = []


def check_source() -> None:
    errors = build.validate()
    problems.extend(errors)


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def source_digest(path: Path) -> str:
    """源文件按打包时的口径比：文本先展开占位符，二进制原样。"""
    if path.suffix.lower() in build.TEXT_EXTS:
        return hashlib.sha256(build.expand_text(path.read_text(encoding="utf-8")).encode("utf-8")).hexdigest()
    return digest(path)


def check_dist() -> None:
    if not build.BUILD_ROOT.is_dir():
        problems.append("dist/ 为空，先跑 python build.py --pack")
        return
    source = {
        path.relative_to(build.SKILL_DIR).as_posix(): source_digest(path)
        for path in build.SKILL_DIR.rglob("*")
        if path.is_file() and "__pycache__" not in path.relative_to(build.SKILL_DIR).parts
        and path.suffix != ".pyc"
    }
    built = {
        path.relative_to(build.BUILD_ROOT).as_posix(): digest(path)
        for path in build.BUILD_ROOT.rglob("*")
        if path.is_file() and path.name != "BUILD.json"
    }
    missing = sorted(set(source) - set(built))
    extra = sorted(set(built) - set(source))
    changed = sorted(name for name in set(source) & set(built) if source[name] != built[name])
    if missing:
        problems.append(f"dist 缺少文件 {missing[:4]}")
    if extra:
        problems.append(f"dist 多出文件 {extra[:4]}")
    if changed:
        problems.append(f"dist 内容不一致 {changed[:4]}")
    print(f"  dist 与源一致：{len(source)} 个文件" if not (missing or extra or changed) else "  dist 已检查")


def check_package() -> None:
    if not build.ZIP_PATH.is_file():
        problems.append(f"缺少 {build.ZIP_PATH.relative_to(ROOT)}，先跑 python build.py --pack")
        return
    expected = {
        f"{build.SKILL_NAME}/{path.relative_to(build.BUILD_ROOT).as_posix()}": digest(path)
        for path in build.BUILD_ROOT.rglob("*")
        if path.is_file() and path.name != "BUILD.json"
    }
    with zipfile.ZipFile(build.ZIP_PATH) as zf:
        names = set(zf.namelist())
        diff = names ^ set(expected)
        if diff:
            problems.append(f"zip 文件清单与 dist 不一致 {sorted(diff)[:4]}")
        for name, value in expected.items():
            if name in names and hashlib.sha256(zf.read(name)).hexdigest() != value:
                problems.append(f"zip: {name} 内容与 dist 不一致")
    print(f"  {build.ZIP_PATH.name} 覆盖 {len(expected)} 个文件")


def check_checksums() -> None:
    if not build.SUMS_PATH.is_file():
        problems.append("缺少 packages/SHA256SUMS")
        return
    lines = [line.strip() for line in build.SUMS_PATH.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(lines) != 1:
        problems.append(f"SHA256SUMS 应只有一行，实际 {len(lines)} 行")
    for line in lines:
        value, _, name = line.partition("  ")
        target = build.PACKAGES_DIR / name
        if not target.is_file():
            problems.append(f"SHA256SUMS 引用了不存在的 {name}")
            continue
        if digest(target) != value:
            problems.append(f"SHA256SUMS: {name} 哈希不匹配")
    print(f"  SHA256SUMS 覆盖 {len(lines)} 个文件")


def check_tests() -> None:
    env = dict(os.environ, PYTHONUTF8="1")
    proc = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "skills/schematic-reviewer/tests"],
        cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env=env,
    )
    tail = [
        line for line in (proc.stderr or "").splitlines()
        if line.startswith(("Ran ", "OK", "FAILED"))
    ]
    print("  " + " / ".join(tail) if tail else "  测试无输出")
    if proc.returncode != 0:
        problems.append("回归测试失败")


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError):
        pass
    print("[1/4] 源与 frontmatter")
    check_source()
    print("[2/4] dist 与源一致性")
    check_dist()
    print("[3/4] 安装包与校验和")
    check_package()
    check_checksums()
    print("[4/4] 回归测试")
    check_tests()
    print()
    if problems:
        print("校验失败：")
        for item in problems:
            print("  -", item)
        return 1
    print("全部通过，可以提交。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
