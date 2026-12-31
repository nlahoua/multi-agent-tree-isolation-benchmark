#!/usr/bin/env python3
"""Verify relative Markdown links and image paths across repository docs."""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
SKIP_PREFIXES = ("http://", "https://", "mailto:", "#")


def scan_markdown_file(md_path: Path) -> list[tuple[int, str, Path]]:
    broken: list[tuple[int, str, Path]] = []
    in_fence = False
    for line_no, raw_line in enumerate(md_path.read_text(encoding="utf-8").splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in LINK_RE.finditer(raw_line):
            target = match.group(1).strip()
            if not target or target.startswith(SKIP_PREFIXES):
                continue
            # Strip optional Markdown title: path "title"
            target_path = target.split()[0].strip("<>")
            target_path = target_path.split("#", 1)[0]
            if not target_path:
                continue
            resolved = (md_path.parent / target_path).resolve()
            if not resolved.exists():
                broken.append((line_no, target, resolved))
    return broken


def main() -> int:
    candidates: list[Path] = []
    for name in ("README.md", "README_DE.md"):
        p = REPO_ROOT / name
        if p.exists():
            candidates.append(p)
    for rel_dir in ("analysis", "specs", "prompts"):
        d = REPO_ROOT / rel_dir
        if d.is_dir():
            candidates.extend(sorted(d.glob("*.md")))

    total_broken = 0
    for md in candidates:
        broken = scan_markdown_file(md)
        rel_md = md.relative_to(REPO_ROOT).as_posix()
        if broken:
            for line_no, target, resolved in broken:
                print(f"BROKEN: {rel_md}:{line_no} -> {target} ({resolved})")
                total_broken += 1
        else:
            print(f"OK: {rel_md}")

    if total_broken:
        print(f"\nFAILED: {total_broken} broken relative link(s) found.")
        return 1
    print(f"\nALL_LINKS_VALID ({len(candidates)} markdown files checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
