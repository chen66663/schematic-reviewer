#!/usr/bin/env python3
"""发布前本地校验（与 CI 的检查等价，跑一遍再提交）。

    python verify_release.py

检查项：
  1. 四平台产物的 frontmatter 合法、description 长度与字符集、SKILL.md ≤500 行、无残留模板标记
  2. packages/*.zip 与 dist/ 逐文件、逐字节一致
  3. SHA256SUMS 与 zip 实际哈希一致
  4. skills/schematic-reviewer/tests 全部通过

退出码 0 表示可以提交。需要先跑过 `python build.py --pack`。
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
problems: list[str] = []


def check_frontmatter() -> None:
    skills = sorted((ROOT / "dist").glob("*/schematic-reviewer/SKILL.md"))
    if not skills:
        problems.append("dist/ 为空，先跑 python build.py --pack")
        return
    for path in skills:
        platform = path.parent.parent.name
        text = path.read_text(encoding="utf-8")
        match = re.match(r"^---\n(.*?)\n---\n", text, re.S)
        if not match:
            problems.append(f"{platform}: SKILL.md 没有 frontmatter")
            continue
        body = match.group(1)
        keys = [line.split(":")[0] for line in body.splitlines() if line and not line.startswith(" ")]
        desc = re.search(r"^description: (.+)$", body, re.M)
        value = desc.group(1) if desc else ""
        lines = len(text.splitlines())
        print(f"  {platform:10s} keys={keys} description={len(value)}字 SKILL.md={lines}行")
        if "name" not in keys or "description" not in keys:
            problems.append(f"{platform}: frontmatter 缺 name 或 description")
        if not 20 <= len(value) <= 1024:
            problems.append(f"{platform}: description 长度 {len(value)} 不在 20~1024")
        if "<" in value or ">" in value:
            problems.append(f"{platform}: description 含尖括号")
        if lines > 500:
            problems.append(f"{platform}: SKILL.md {lines} 行超过 500")
        if "<!-- @" in text or "{{" in text:
            problems.append(f"{platform}: 残留模板标记或未定义占位符")


def check_packages() -> None:
    zips = sorted((ROOT / "packages").glob("*.zip"))
    if not zips:
        problems.append("packages/ 下没有 zip")
        return
    for archive in zips:
        platform = archive.stem.rsplit("-", 1)[-1]
        src = ROOT / "dist" / platform
        if not src.is_dir():
            problems.append(f"{archive.name}: 缺少 dist/{platform}")
            continue
        with zipfile.ZipFile(archive) as zf:
            names = set(zf.namelist())
            expect = {
                path.relative_to(src).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
                for path in src.rglob("*")
                if path.is_file() and not (path.parent == src and path.name == "BUILD.json")
            }
            diff = names ^ set(expect)
            if diff:
                problems.append(f"{archive.name}: 文件清单与 dist 不一致 {sorted(diff)[:4]}")
            for name, digest in expect.items():
                if name in names and hashlib.sha256(zf.read(name)).hexdigest() != digest:
                    problems.append(f"{archive.name}: {name} 内容与 dist 不一致")
    print(f"  {len(zips)} 个 zip 与 dist 一致" if not problems else f"  {len(zips)} 个 zip 已检查")


def check_checksums() -> None:
    sums = ROOT / "packages" / "SHA256SUMS"
    if not sums.is_file():
        problems.append("缺少 packages/SHA256SUMS")
        return
    count = 0
    for line in sums.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        digest, _, name = line.partition("  ")
        target = ROOT / "packages" / name
        if not target.is_file():
            problems.append(f"SHA256SUMS 引用了不存在的 {name}")
            continue
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            problems.append(f"SHA256SUMS: {name} 哈希不匹配")
        count += 1
    print(f"  SHA256SUMS 覆盖 {count} 个文件")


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
    print("[1/4] frontmatter 与产物")
    check_frontmatter()
    print("[2/4] 安装包与 dist 一致性")
    check_packages()
    print("[3/4] 校验和")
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