#!/usr/bin/env python3
"""
Build a heuristic inventory for comparing documentation with code.

This script is intentionally conservative: it surfaces candidate identifiers,
headings, and code symbols to accelerate manual review. The output is not a
final discrepancy report.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path

DOC_SUFFIXES = {".md", ".markdown", ".rst", ".txt", ".adoc"}
CODE_SUFFIXES = {
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".h",
    ".hh",
    ".hpp",
    ".hxx",
    ".ipp",
    ".py",
    ".go",
    ".rs",
    ".java",
    ".kt",
    ".kts",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".cs",
    ".php",
    ".swift",
}

IGNORED_DIR_NAMES = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    "node_modules",
    "vendor",
    "third_party",
    "third-party",
    "build",
    "dist",
    "out",
    "bin",
    "obj",
    "__pycache__",
}

STOPWORDS = {
    "a",
    "an",
    "and",
    "args",
    "bool",
    "char",
    "class",
    "const",
    "ctx",
    "data",
    "def",
    "enum",
    "false",
    "float",
    "fn",
    "for",
    "from",
    "func",
    "function",
    "if",
    "in",
    "int",
    "interface",
    "into",
    "new",
    "nil",
    "none",
    "null",
    "ok",
    "or",
    "out",
    "pub",
    "readme",
    "return",
    "self",
    "static",
    "str",
    "string",
    "struct",
    "super",
    "this",
    "trait",
    "true",
    "type",
    "uint",
    "var",
    "void",
}

CODE_PATTERNS = [
    ("type", re.compile(r"^\s*(?:export\s+)?(?:class|struct|interface|enum|trait)\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("type", re.compile(r"^\s*type\s+([A-Za-z_][A-Za-z0-9_]*)\s+(?:struct|interface|enum)\b")),
    ("type", re.compile(r"^\s*(?:public\s+|private\s+|protected\s+)?(?:sealed\s+|abstract\s+)?(?:class|interface|enum)\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("macro", re.compile(r"^\s*#define\s+([A-Za-z_][A-Za-z0-9_]*)")),
    ("function", re.compile(r"^\s*(?:async\s+)?def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")),
    ("function", re.compile(r"^\s*(?:pub\s+)?fn\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")),
    ("function", re.compile(r"^\s*func\s+(?:\([^)]+\)\s*)?([A-Za-z_][A-Za-z0-9_]*)\s*\(")),
    ("function", re.compile(r"^\s*(?:export\s+)?function\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(")),
    ("function", re.compile(r"^\s*(?:export\s+)?const\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(?:async\s*)?\(")),
    ("function", re.compile(r"^\s*(?:[\w:<>,~*&\[\]\s]+)\s+([A-Za-z_~][A-Za-z0-9_:~]*)\s*\([^;]*\)\s*(?:const)?\s*(?:\{|$)")),
]

CONTROL_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "sizeof"}

DOC_TOKEN_PATTERNS = [
    re.compile(r"\b([A-Za-z_][A-Za-z0-9_:]*)\s*\("),
    re.compile(r"\b([A-Z][A-Za-z0-9]+(?:[A-Z][A-Za-z0-9]+)+)\b"),
    re.compile(r"\b([a-z][a-z0-9]+(?:_[a-z0-9]+)+)\b"),
    re.compile(r"\b([A-Z][A-Z0-9_]{2,})\b"),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a heuristic inventory of documentation identifiers and code symbols.",
    )
    parser.add_argument(
        "--docs",
        nargs="+",
        required=True,
        help="Documentation files or directories to scan",
    )
    parser.add_argument(
        "--code",
        nargs="+",
        required=True,
        help="Code files or directories to scan",
    )
    parser.add_argument(
        "--format",
        choices=("markdown", "json"),
        default="markdown",
        help="Output format",
    )
    parser.add_argument(
        "--output",
        help="Write the report to a file instead of stdout",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=50,
        help="Maximum entries to show in markdown summaries; use 0 for no limit",
    )
    parser.add_argument(
        "--include-macros",
        action="store_true",
        help="Include C/C++-style macro definitions in the code symbol inventory",
    )
    return parser.parse_args()


def iter_files(raw_paths: list[str], allowed_suffixes: set[str]) -> list[Path]:
    results: list[Path] = []
    seen: set[Path] = set()
    for raw_path in raw_paths:
        path = Path(raw_path).resolve()
        if not path.exists():
            print(f"[WARN] Path not found: {path}", file=sys.stderr)
            continue
        if path.is_file():
            if path.suffix.lower() in allowed_suffixes and path not in seen:
                seen.add(path)
                results.append(path)
            continue
        for child in sorted(path.rglob("*")):
            if not child.is_file():
                continue
            if any(part in IGNORED_DIR_NAMES for part in child.parts):
                continue
            if child.suffix.lower() not in allowed_suffixes:
                continue
            if child not in seen:
                seen.add(child)
                results.append(child)
    return results


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        return path.read_text(encoding="utf-8", errors="replace")


def normalize_identifier(token: str) -> str | None:
    token = token.strip().strip("`").strip()
    if not token:
        return None

    func_match = re.search(r"([A-Za-z_][A-Za-z0-9_:]*)\s*\(", token)
    if func_match:
        token = func_match.group(1)

    if "::" in token:
        token = token.split("::")[-1]
    if "." in token and "/" not in token:
        token = token.split(".")[-1]

    token = token.strip("~*&[]<>:,")
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", token):
        return None
    if token.lower() in STOPWORDS:
        return None
    if len(token) == 1 and not token.isupper():
        return None
    return token


def extract_doc_identifiers(text: str) -> list[tuple[int, str]]:
    identifiers: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        seen_on_line: set[str] = set()
        for match in re.finditer(r"`([^`\n]{1,160})`", line):
            normalized = normalize_identifier(match.group(1))
            if normalized and normalized not in seen_on_line:
                identifiers.append((lineno, normalized))
                seen_on_line.add(normalized)
        for pattern in DOC_TOKEN_PATTERNS:
            for match in pattern.finditer(line):
                normalized = normalize_identifier(match.group(1))
                if normalized and normalized not in seen_on_line:
                    identifiers.append((lineno, normalized))
                    seen_on_line.add(normalized)
    return identifiers


def extract_headings(text: str) -> list[tuple[int, str]]:
    headings: list[tuple[int, str]] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if match:
            headings.append((lineno, match.group(2)))
    return headings


def extract_code_symbols(text: str, include_macros: bool = False) -> list[tuple[int, str, str]]:
    lines = text.splitlines()
    symbols: list[tuple[int, str, str]] = []
    for index, line in enumerate(lines, start=1):
        candidate = line.rstrip()
        if index < len(lines):
            joined = f"{candidate} {lines[index].strip()}"
        else:
            joined = candidate
        for kind, pattern in CODE_PATTERNS:
            match = pattern.match(candidate) or pattern.match(joined)
            if not match:
                continue
            if kind == "macro" and not include_macros:
                continue
            name = match.group(1).split("::")[-1]
            if name in CONTROL_KEYWORDS or name.lower() in STOPWORDS:
                continue
            symbols.append((index, kind, name))
            break
    return symbols


def build_index(entries: list[dict], key: str) -> list[dict]:
    grouped: dict[str, list[dict]] = defaultdict(list)
    for entry in entries:
        grouped[entry[key]].append(entry)
    return [
        {
            "name": name,
            "count": len(items),
            "locations": [
                {
                    "path": item["path"],
                    "line": item["line"],
                    **({"kind": item["kind"]} if "kind" in item else {}),
                }
                for item in items
            ],
        }
        for name, items in sorted(grouped.items())
    ]


def truncate(items: list[dict], limit: int) -> list[dict]:
    if limit <= 0 or len(items) <= limit:
        return items
    return items[:limit]


def render_markdown(report: dict, limit: int) -> str:
    summary = report["summary"]
    doc_headings = truncate(report["docs"]["headings"], limit)
    doc_identifiers = truncate(report["docs"]["identifier_index"], limit)
    code_symbols = truncate(report["code"]["symbol_index"], limit)
    shared = truncate(report["comparison"]["shared_identifiers"], limit)
    doc_only = truncate(report["comparison"]["doc_only"], limit)
    code_only = truncate(report["comparison"]["code_only"], limit)

    lines = [
        "# Doc/Code Inventory",
        "",
        "## Scope",
        f"- documentation files: {summary['doc_file_count']}",
        f"- code files: {summary['code_file_count']}",
        f"- documented identifiers: {summary['doc_identifier_count']}",
        f"- code symbols: {summary['code_symbol_count']}",
        "",
        "## Documentation Headings",
    ]

    if doc_headings:
        for heading in doc_headings:
            lines.append(f"- `{heading['path']}:{heading['line']}` {heading['title']}")
    else:
        lines.append("- none")

    lines.extend(["", "## Documented Identifiers"])
    if doc_identifiers:
        for entry in doc_identifiers:
            locations = ", ".join(
                f"{item['path']}:{item['line']}" for item in entry["locations"][:3]
            )
            if entry["count"] > 3:
                locations += ", ..."
            lines.append(f"- `{entry['name']}` ({entry['count']}): {locations}")
    else:
        lines.append("- none")

    lines.extend(["", "## Code Symbols"])
    if code_symbols:
        for entry in code_symbols:
            first = entry["locations"][0]
            lines.append(
                f"- `{entry['name']}` ({entry['count']}, {first['kind']}): "
                f"{first['path']}:{first['line']}"
            )
    else:
        lines.append("- none")

    lines.extend(["", "## Shared Identifiers"])
    if shared:
        for entry in shared:
            lines.append(f"- `{entry['name']}`")
    else:
        lines.append("- none")

    lines.extend(["", "## Mentioned In Docs But Not Seen In Code"])
    if doc_only:
        for entry in doc_only:
            locations = ", ".join(
                f"{item['path']}:{item['line']}" for item in entry["locations"][:3]
            )
            if entry["count"] > 3:
                locations += ", ..."
            lines.append(f"- `{entry['name']}`: {locations}")
    else:
        lines.append("- none")

    lines.extend(["", "## Present In Code But Not Mentioned In Docs"])
    if code_only:
        for entry in code_only:
            first = entry["locations"][0]
            lines.append(
                f"- `{entry['name']}` ({first['kind']}): {first['path']}:{first['line']}"
            )
    else:
        lines.append("- none")

    if limit > 0:
        lines.extend(
            [
                "",
                f"_Lists are truncated to {limit} entries per section. Use `--limit 0` or `--format json` for full output._",
            ]
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    args = parse_args()

    doc_files = iter_files(args.docs, DOC_SUFFIXES)
    code_files = iter_files(args.code, CODE_SUFFIXES)

    doc_heading_entries: list[dict] = []
    doc_identifier_entries: list[dict] = []
    code_symbol_entries: list[dict] = []

    for path in doc_files:
        text = read_text(path)
        rel_path = str(path)
        for line, title in extract_headings(text):
            doc_heading_entries.append({"path": rel_path, "line": line, "title": title})
        for line, identifier in extract_doc_identifiers(text):
            doc_identifier_entries.append({"path": rel_path, "line": line, "name": identifier})

    for path in code_files:
        text = read_text(path)
        rel_path = str(path)
        for line, kind, name in extract_code_symbols(text, include_macros=args.include_macros):
            code_symbol_entries.append(
                {"path": rel_path, "line": line, "kind": kind, "name": name}
            )

    doc_index = build_index(doc_identifier_entries, "name")
    code_index = build_index(code_symbol_entries, "name")

    doc_names = {entry["name"] for entry in doc_index}
    code_names = {entry["name"] for entry in code_index}

    doc_index_by_name = {entry["name"]: entry for entry in doc_index}
    code_index_by_name = {entry["name"]: entry for entry in code_index}

    report = {
        "summary": {
            "doc_file_count": len(doc_files),
            "code_file_count": len(code_files),
            "doc_identifier_count": len(doc_identifier_entries),
            "code_symbol_count": len(code_symbol_entries),
        },
        "docs": {
            "files": [str(path) for path in doc_files],
            "headings": doc_heading_entries,
            "identifier_index": doc_index,
        },
        "code": {
            "files": [str(path) for path in code_files],
            "symbol_index": code_index,
        },
        "comparison": {
            "shared_identifiers": [
                {
                    "name": name,
                    "doc_count": doc_index_by_name[name]["count"],
                    "code_count": code_index_by_name[name]["count"],
                }
                for name in sorted(doc_names & code_names)
            ],
            "doc_only": [doc_index_by_name[name] for name in sorted(doc_names - code_names)],
            "code_only": [code_index_by_name[name] for name in sorted(code_names - doc_names)],
        },
    }

    if args.format == "json":
        output = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    else:
        output = render_markdown(report, args.limit)

    if args.output:
        Path(args.output).write_text(output, encoding="utf-8")
    else:
        sys.stdout.write(output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
