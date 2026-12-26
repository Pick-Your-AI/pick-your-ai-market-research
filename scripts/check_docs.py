#!/usr/bin/env python3
"""Check the Markdown and llms.txt files of this repository.

Checks:
- every relative link resolves to a file or folder in the repository;
- every link to this repository on github.com (blob/tree/main) resolves locally;
- every #anchor to a Markdown heading exists in the target file;
- no line has trailing whitespace and no merge-conflict marker is left.

Links to other hosts and other repositories are not fetched.
Uses only the Python standard library. Exit 0 when clean, 1 when not.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
import urllib.parse
from pathlib import Path

LINK = re.compile(r"!?\[[^\]]*\]\(\s*(?:<([^<>\n]+)>|([^)\s]+))(?:\s+\"[^\"]*\")?\s*\)")
HREF = re.compile(r"""(?:href|src)=["']([^"']+)["']""")
SKIP = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.I)
LINE_ANCHOR = re.compile(r"^L\d+(?:C\d+)?(?:-L\d+(?:C\d+)?)?$")
HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
FENCE_OPEN = re.compile(r"^([ \t]*)(`{3,}|~{3,})(.*)$")
FENCE_CLOSE = re.compile(r"^([ \t]*)(`{3,}|~{3,})[ \t]*$")
LIST_ITEM = re.compile(r"^[ \t]*(?:[-+*]|\d{1,9}[.)])(?:[ \t]|$)")
TABLE_ROW = re.compile(r"^[ \t]*\|.*\|[ \t]*$")
THEMATIC_BREAK = re.compile(r"^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$")
ANCHOR_TAG = re.compile(r"""<a\s((?:[^>"']|"[^"]*"|'[^']*')*)>""", re.I)
HTML_ATTR = re.compile(
    r"""([a-zA-Z_:][\w:.-]*)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'<>`]+)))?"""
)
CONFLICT = re.compile(r"^(?:<{7}|>{7})(?: |$)")


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "ls-files"], check=True,
                         capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def strip_fences(text: str) -> str:
    """Replace CommonMark fenced code block lines with empty lines."""
    out: list[str] = []
    fence: tuple[str, int, int] | None = None
    for line in text.splitlines():
        if fence is not None:
            fence_char, fence_len, max_close_indent = fence
            m = FENCE_CLOSE.match(line)
            if (m and m.group(2)[0] == fence_char
                    and len(m.group(2)) >= fence_len
                    and len(m.group(1).expandtabs(4)) <= max_close_indent):
                fence = None
            out.append("")
            continue
        m = FENCE_OPEN.match(line)
        if m:
            indent, marker, info = m.group(1), m.group(2), m.group(3)
            if marker[0] != "`" or "`" not in info:
                open_indent = len(indent.expandtabs(4))
                fence = (marker[0], len(marker), max(3, open_indent))
                out.append("")
                continue
        out.append(line)
    return "\n".join(out)


def strip_inline_code(text: str) -> str:
    """Replace CommonMark inline code spans with spaces while preserving newlines."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and i + 1 < n and text[i + 1] in ("\\", "`"):
            out.append(text[i : i + 2])
            i += 2
            continue
        if ch != "`":
            out.append(ch)
            i += 1
            continue
        end = i
        while end < n and text[end] == "`":
            end += 1
        tick_len = end - i
        j = end
        close_end = -1
        while j < n:
            if text[j] == "`":
                k = j
                while k < n and text[k] == "`":
                    k += 1
                if k - j == tick_len:
                    close_end = k
                    break
                j = k
            else:
                j += 1
        if close_end != -1:
            newlines = text.count("\n", i, close_end)
            out.append("\n".join(" " for _ in range(newlines + 1)))
            i = close_end
        else:
            out.append(text[i:end])
            i = end
    return "".join(out)


def strip_inline_code_blocks(text: str) -> str:
    """Strip inline code spans per block, preserving 1-based line numbers."""
    out: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if buf:
            out.append(strip_inline_code("\n".join(buf)))
            buf.clear()

    for line in text.splitlines():
        if not line.strip():
            flush()
            out.append(line)
        elif HEADING.match(line) or TABLE_ROW.match(line) or THEMATIC_BREAK.match(line):
            flush()
            out.append(strip_inline_code(line))
        elif LIST_ITEM.match(line):
            flush()
            buf.append(line)
        else:
            buf.append(line)
    flush()
    return "\n".join(out)


def slug(text: str) -> str:
    """GitHub heading anchor: lower case, drop punctuation, spaces to '-'."""
    text = re.sub(r"<[^>]+>", "", text)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = text.replace("`", "").strip().lower()
    text = re.sub(r"[^\w\- ]", "", text)
    return text.replace(" ", "-")


def anchors(path: Path) -> set[str]:
    found: set[str] = set()
    seen: dict[str, int] = {}
    unfenced = strip_fences(path.read_text(encoding="utf-8"))
    for line in unfenced.splitlines():
        m = HEADING.match(line)
        if not m:
            continue
        base = slug(m.group(2))
        n = seen.get(base, 0)
        seen[base] = n + 1
        found.add(base if n == 0 else f"{base}-{n}")
    stripped = strip_inline_code_blocks(unfenced)
    for block in re.split(r"\n[ \t]*\n", stripped):
        for tag in ANCHOR_TAG.finditer(block):
            for attr in HTML_ATTR.finditer(tag.group(1)):
                if attr.group(1).lower() in ("id", "name"):
                    val = attr.group(2) or attr.group(3) or attr.group(4) or ""
                    if val:
                        found.add(val.lower())
    return found


def link_targets(text: str):
    stripped = strip_inline_code_blocks(strip_fences(text))
    for number, line in enumerate(stripped.splitlines(), 1):
        for m in LINK.finditer(line):
            yield number, m.group(1) or m.group(2)
        for m in HREF.finditer(line):
            yield number, m.group(1)


def check(root: Path, repo: str) -> list[str]:
    root = root.resolve()
    files = tracked_files(root)
    tracked = set(files)
    own = re.compile(r"^https://github\.com/" + re.escape(repo)
                     + r"/(?:blob|tree)/main/([^?#]*)(?:\?[^#]*)?(#.*)?$", re.I)
    errors: list[str] = []
    cache: dict[Path, set[str]] = {}

    def exists(target: Path) -> bool:
        rel = target.relative_to(root).as_posix() if target != root else ""
        return (rel == "" or rel in tracked
                or any(f.startswith(rel.rstrip("/") + "/") for f in files))

    for name in files:
        if not (name.endswith(".md") or name == "llms.txt"):
            continue
        path = root / name
        text = path.read_text(encoding="utf-8")
        for number, line in enumerate(text.splitlines(), 1):
            if line != line.rstrip():
                errors.append(f"{name}:{number}: trailing whitespace")
            if CONFLICT.match(line):
                errors.append(f"{name}:{number}: merge-conflict marker")
        for number, url in link_targets(text):
            fragment = ""
            m = own.match(url)
            if m:
                rel, fragment = m.group(1), (m.group(2) or "")
                target = (root / urllib.parse.unquote(rel)).resolve()
            elif SKIP.match(url):
                continue
            else:
                rel, _, fragment = url.partition("#")
                fragment = "#" + fragment if fragment else ""
                rel = urllib.parse.unquote(rel.split("?")[0])
                if not rel:
                    target = path
                elif rel.startswith("/"):
                    target = (root / rel.lstrip("/")).resolve()
                else:
                    target = (path.parent / rel).resolve()
            try:
                target.relative_to(root)
            except ValueError:
                errors.append(f"{name}:{number}: link leaves the repository: {url}")
                continue
            if not exists(target):
                errors.append(f"{name}:{number}: missing link target: {url}")
                continue
            anchor = urllib.parse.unquote(fragment[1:]) if fragment else ""
            if (anchor and target.suffix.lower() == ".md" and target.is_file()
                    and not LINE_ANCHOR.match(anchor)):
                if target not in cache:
                    cache[target] = anchors(target)
                if anchor.lower() not in cache[target]:
                    errors.append(f"{name}:{number}: missing heading anchor: {url}")
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".", type=Path)
    parser.add_argument("--repo", required=True,
                        help="owner/name of this repository on github.com")
    args = parser.parse_args(argv)
    errors = check(args.root, args.repo)
    for line in errors:
        print(line)
    print(f"{len(errors)} problem(s)", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
