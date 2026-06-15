#!/usr/bin/env python3
"""Generate PlantUML class/sequence diagrams and markdown analysis from C/C++ code."""

from __future__ import annotations

import argparse
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

CPP_EXTS = {".h", ".hh", ".hpp", ".hxx", ".c", ".cc", ".cpp", ".cxx", ".ipp"}
EXCLUDE_DIRS = {
    ".git",
    ".svn",
    "build",
    "cmake-build-debug",
    "cmake-build-release",
    "cmake-build-relwithdebinfo",
    "out",
    "dist",
    "bin",
    "obj",
    "objs",
    "generated",
    "third_party",
    "3rdparty",
    "third-party",
    "external",
    "extern",
    "vendor",
    "deps",
    "dependency",
}
VISIBILITY_MARKERS = ("public:", "protected:", "private:")
INCLUDE_PAT = re.compile(r"^\s*#\s*include\s*[<\"]([^>\"]+)[>\"]", flags=re.M)


@dataclass
class CppClass:
    name: str
    kind: str
    bases: List[str] = field(default_factory=list)
    methods: List[str] = field(default_factory=list)
    public_methods: List[str] = field(default_factory=list)
    members: List[str] = field(default_factory=list)
    file: str = ""


@dataclass
class FunctionDef:
    name: str
    qname: str
    owner: str
    file: str
    start_line: int
    return_type: str
    args: str
    signature: str
    decl_signature: str = ""
    calls: List[str] = field(default_factory=list)
    call_sites: List[Tuple[str, str]] = field(default_factory=list)
    var_types: Dict[str, str] = field(default_factory=dict)


@dataclass
class CallbackTypeDef:
    name: str
    definition: str
    file: str
    line: int


def should_skip_path(path: Path, include_third_party: bool, extra_excludes: Set[str]) -> bool:
    for part in path.parts:
        key = part.lower()
        if key in extra_excludes:
            return True
        if not include_third_party and key in EXCLUDE_DIRS:
            return True
    return False


def iter_cpp_files(target: Path, include_third_party: bool, extra_excludes: Set[str]) -> Iterable[Path]:
    if target.is_file():
        if target.suffix.lower() in CPP_EXTS and not should_skip_path(target, include_third_party, extra_excludes):
            yield target
        return

    for path in target.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in CPP_EXTS:
            continue
        if should_skip_path(path, include_third_party, extra_excludes):
            continue
        yield path


def strip_comments(text: str) -> str:
    # Preserve line structure for stable line-number mapping.
    text = re.sub(r"//.*", lambda m: " " * len(m.group(0)), text)
    text = re.sub(
        r"/\*.*?\*/",
        lambda m: "".join("\n" if ch == "\n" else " " for ch in m.group(0)),
        text,
        flags=re.S,
    )
    return text


def clean_comment_block(lines: Sequence[str]) -> str:
    cleaned: List[str] = []
    for raw in lines:
        line = raw.strip()
        line = re.sub(r"^\s*//\s?", "", line)
        line = re.sub(r"^\s*/\*\s?", "", line)
        line = re.sub(r"\s*\*/\s*$", "", line)
        line = re.sub(r"^\s*\*\s?", "", line)
        line = line.strip()
        if line:
            cleaned.append(line)
    return " ".join(cleaned).strip()


def build_leading_comment_map(raw_text: str) -> Dict[int, str]:
    lines = raw_text.splitlines()
    out: Dict[int, str] = {}

    def is_code_line(s: str) -> bool:
        t = s.strip()
        if not t:
            return False
        if t.startswith("//") or t.startswith("/*") or t.startswith("*") or t.endswith("*/"):
            return False
        return True

    n = len(lines)
    for i in range(1, n + 1):
        if not is_code_line(lines[i - 1]):
            continue

        j = i - 1
        while j >= 1 and not lines[j - 1].strip():
            j -= 1
        if j <= 0:
            continue

        block: List[str] = []
        if lines[j - 1].strip().startswith("//"):
            while j >= 1 and lines[j - 1].strip().startswith("//"):
                block.insert(0, lines[j - 1])
                j -= 1
        elif "*/" in lines[j - 1]:
            while j >= 1:
                block.insert(0, lines[j - 1])
                if "/*" in lines[j - 1]:
                    break
                j -= 1

        if block:
            text = clean_comment_block(block)
            if text:
                out[i] = text
    return out


def find_symbol_line(raw_text: str, symbol: str, prefer_no_scope: bool = True) -> Optional[int]:
    lines = raw_text.splitlines()
    best_line = None
    best_score = -10**9

    pat = re.compile(rf"\b{re.escape(symbol)}\s*\(")
    for m in pat.finditer(raw_text):
        line_no = raw_text.count("\n", 0, m.start()) + 1
        if line_no < 1 or line_no > len(lines):
            continue

        line = lines[line_no - 1]
        window = " ".join(lines[max(0, line_no - 2) : min(len(lines), line_no + 1)])
        score = 0
        if prefer_no_scope and "::" not in window:
            score += 3
        if any(x in window for x in [";", "override", "final", "= default", "= delete"]):
            score += 3
        if "{" in window:
            score += 1
        if re.search(r"\b(if|for|while|switch)\b", line):
            score -= 4
        if line.lstrip().startswith("#"):
            score -= 4

        if score > best_score:
            best_score = score
            best_line = line_no

    return best_line


def extract_block(text: str, start_idx: int) -> Tuple[str, int]:
    depth = 0
    idx = start_idx
    while idx < len(text):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return text[start_idx + 1 : idx], idx
        idx += 1
    return "", len(text)


def clean_type_name(raw: str) -> str:
    t = raw.strip()
    t = re.sub(r"\b(const|volatile|static|mutable|unsigned|signed|long|short)\b", "", t)
    t = t.replace("&", " ").replace("*", " ")
    t = re.sub(r"\s+", " ", t).strip()
    t = t.split("<", 1)[0].strip()
    return t


def simplify_signature(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip().rstrip(";")


def split_statements(body: str) -> List[str]:
    out: List[str] = []
    buf: List[str] = []
    depth = 0
    for ch in body:
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth = max(0, depth - 1)
        buf.append(ch)
        if depth == 0 and ch in ";}":
            stmt = "".join(buf).strip()
            if stmt:
                out.append(stmt)
            buf = []
    tail = "".join(buf).strip()
    if tail:
        out.append(tail)
    return out


def find_param_span(sig: str) -> Tuple[int, int]:
    start = sig.find("(")
    if start == -1:
        return -1, -1

    depth = 0
    for idx in range(start, len(sig)):
        ch = sig[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return start, idx
    return start, -1


def normalize_method_decl(stmt: str, strip_assignments: bool = False) -> str:
    sig = simplify_signature(stmt)
    if "{" in sig:
        sig = sig.split("{", 1)[0].strip()
    sig = re.sub(r"^template\s*<[^>]*>\s*", "", sig).strip()
    open_idx, close_idx = find_param_span(sig)
    if open_idx != -1 and close_idx != -1:
        before = sig[:open_idx].strip()
        args = sig[open_idx + 1 : close_idx].strip()
        after = sig[close_idx + 1 :].strip()
        if after.startswith(":"):
            sig = f"{before}({args})"
        else:
            sig = f"{before}({args}) {after}".strip()
    if strip_assignments:
        sig = re.sub(r"\s*=\s*(default|delete|0)\b", "", sig)
    return simplify_signature(sig)


def parse_class_body(body: str, max_methods: int, kind: str) -> Tuple[List[str], List[str], List[str]]:
    methods: List[str] = []
    public_methods: List[str] = []
    members: List[str] = []

    normalized = body.replace("\n", " ")
    normalized = re.sub(r"\s+", " ", normalized)
    normalized = re.sub(r"\b(public|protected|private)\s*:", r"\1:;", normalized)

    visibility = "public" if kind == "struct" else "private"

    for stmt in split_statements(normalized):
        stmt = stmt.strip()
        if stmt.endswith(";"):
            stmt = stmt[:-1].strip()
        if not stmt:
            continue
        if stmt in VISIBILITY_MARKERS:
            visibility = stmt[:-1]
            continue
        if stmt.startswith("typedef") or stmt.startswith("using "):
            continue

        if "(" in stmt and ")" in stmt:
            if len(methods) < max_methods:
                sig = normalize_method_decl(stmt, strip_assignments=False)
                if not sig:
                    continue
                methods.append(sig)
                if visibility == "public" and len(public_methods) < max_methods:
                    public_methods.append(sig)
        else:
            if len(members) < max_methods:
                members.append(simplify_signature(stmt))
    return methods, members, public_methods


def parse_classes(path: Path, text: str, max_methods: int) -> Dict[str, CppClass]:
    classes: Dict[str, CppClass] = {}
    pat = re.compile(r"\b(class|struct)\s+([A-Za-z_]\w*)\s*(?:\:\s*([^\{;]+))?\s*\{", flags=re.M)

    idx = 0
    while True:
        m = pat.search(text, idx)
        if not m:
            break

        kind, name = m.group(1), m.group(2)
        base_part = m.group(3) or ""
        body, end_idx = extract_block(text, m.end() - 1)

        bases: List[str] = []
        if base_part:
            for base in base_part.split(","):
                base = re.sub(r"\b(public|private|protected|virtual)\b", "", base)
                base = clean_type_name(base)
                if base:
                    bases.append(base)

        methods, members, public_methods = parse_class_body(body, max_methods, kind)
        classes[name] = CppClass(
            name=name,
            kind=kind,
            bases=bases,
            methods=methods,
            public_methods=public_methods,
            members=members,
            file=str(path),
        )
        idx = end_idx + 1

    return classes


def parse_function_definitions(path: Path, text: str) -> List[FunctionDef]:
    defs: List[FunctionDef] = []
    pat = re.compile(
        r"(?:^|\n)\s*([~A-Za-z_][\w:\<\>\s\*&]*?)\s+((?:[A-Za-z_]\w*::)*)"
        r"([A-Za-z_]\w*)\s*\(([^;{}]*)\)\s*(?:const\s*)?(?:noexcept\s*)?\{",
        flags=re.M,
    )

    idx = 0
    while True:
        m = pat.search(text, idx)
        if not m:
            break

        return_type = simplify_signature(m.group(1))
        return_type = re.sub(r"^(public|private|protected)\s*:\s*", "", return_type).strip()
        scope = m.group(2).rstrip(":")
        func = m.group(3)
        args = simplify_signature(m.group(4) or "")

        owner = scope.split("::")[-1] if scope else "Global"
        qname = f"{scope}::{func}" if scope else func
        signature = f"{return_type} {qname}({args})"
        start_line = text.count("\n", 0, m.start()) + 1

        decl_fragment = text[m.start() : m.end()].strip()
        if decl_fragment.endswith("{"):
            decl_fragment = decl_fragment[:-1].strip()
        decl_signature = simplify_signature(decl_fragment)
        decl_signature = re.sub(r"^(public|private|protected)\s*:\s*", "", decl_signature)

        body, end_idx = extract_block(text, m.end() - 1)
        call_sites = extract_call_sites(body)
        defs.append(
            FunctionDef(
                name=func,
                qname=qname,
                owner=owner,
                file=str(path),
                start_line=start_line,
                return_type=return_type,
                args=args,
                signature=simplify_signature(signature),
                decl_signature=decl_signature,
                calls=[f"{obj}.{callee}" if obj else callee for obj, callee in call_sites],
                call_sites=call_sites,
                var_types=extract_var_types(args, body),
            )
        )
        idx = end_idx + 1

    return defs


def extract_declared_function_names(text: str) -> List[str]:
    out: List[str] = []
    seen: Set[str] = set()
    pat = re.compile(
        r"(?:^|\n)\s*(?:extern\s+)?(?:[~A-Za-z_][\w:\<\>\s\*&]*?)\s+([A-Za-z_]\w*)\s*\([^;{}]*\)\s*;",
        flags=re.M,
    )
    skip = {"if", "for", "while", "switch", "return", "sizeof", "new", "delete"}
    for m in pat.finditer(text):
        name = m.group(1)
        if not name or name in skip:
            continue
        if name in seen:
            continue
        seen.add(name)
        out.append(name)
    return out


def extract_call_sites(body: str) -> List[Tuple[str, str]]:
    pat = re.compile(r"\b(?:([A-Za-z_]\w*)\s*(?:\.|->)\s*)?([A-Za-z_]\w*(?:::[A-Za-z_]\w*)?)\s*\(")
    control = {"if", "for", "while", "switch", "catch", "return", "sizeof", "new", "delete"}

    calls: List[Tuple[str, str]] = []
    for m in pat.finditer(body):
        obj, callee = m.group(1), m.group(2)
        if callee in control or callee.startswith("std::"):
            continue
        calls.append((obj or "", callee))
    return calls


def extract_calls(body: str) -> List[str]:
    return [f"{obj}.{callee}" if obj else callee for obj, callee in extract_call_sites(body)]


def normalize_type_name(raw: str) -> str:
    t = simplify_signature(raw)
    t = re.sub(r"\b(const|volatile|static|register|struct|class)\b", "", t)
    t = t.replace("*", " ").replace("&", " ")
    t = re.sub(r"\s+", " ", t).strip()
    return t


def type_to_owner_label(raw: str) -> str:
    t = normalize_type_name(raw)
    if "::" in t:
        t = t.split("::")[-1]
    return t


INTERFACE_HINT = "__interface__"


def is_interface_like_owner(owner: str) -> bool:
    if not owner:
        return False
    if owner.startswith("I") and len(owner) > 1 and owner[1].isupper():
        return True
    low = owner.lower()
    return low.endswith("interface") or low.endswith("iface") or "interface" in low


def is_impl_like_owner(owner: str) -> bool:
    if not owner:
        return False
    low = owner.lower()
    return "impl" in low or low.endswith("implementation")


def prefers_interface_owner(owner_hint: str) -> bool:
    return owner_hint == INTERFACE_HINT or is_interface_like_owner(owner_hint)


def extract_var_types(args: str, body: str) -> Dict[str, str]:
    var_types: Dict[str, str] = {}

    for i, param in enumerate(split_params(args), 1):
        name, ptype = parse_param_decl(param, i)
        if name:
            var_types[name] = normalize_type_name(ptype)

    # Handle explicit static_cast inference, e.g.:
    # hccl::hcclComm *hcclComm = static_cast<hccl::hcclComm *>(comm);
    cast_pat = re.compile(
        r"\b(?:auto|[A-Za-z_][\w:<>]*)\s*[*&]*\s+([A-Za-z_]\w*)\s*=\s*static_cast<\s*([^>]+)\s*>",
        flags=re.M,
    )
    for m in cast_pat.finditer(body):
        var, ctype = m.group(1), m.group(2)
        var_types[var] = normalize_type_name(ctype)

    decl_pat = re.compile(
        r"\b([A-Za-z_][\w:<>]*)\s*[*&]*\s+([A-Za-z_]\w*)\s*(?==|;|,)",
        flags=re.M,
    )
    skip = {
        "if",
        "for",
        "while",
        "switch",
        "return",
        "else",
        "case",
        "default",
        "do",
        "goto",
        "sizeof",
    }
    for m in decl_pat.finditer(body):
        tname, var = m.group(1), m.group(2)
        if tname in skip or var in skip:
            continue
        if var not in var_types:
            var_types[var] = normalize_type_name(tname)

    return var_types


def extract_includes(text: str) -> List[str]:
    return [m.group(1).strip().replace("\\", "/") for m in INCLUDE_PAT.finditer(text)]


def build_composition_edges(classes: Dict[str, CppClass]) -> Set[Tuple[str, str]]:
    names = set(classes)
    edges: Set[Tuple[str, str]] = set()
    for cls in classes.values():
        for member in cls.members:
            left = member.split("=", 1)[0].strip()
            tokens = [clean_type_name(t) for t in left.split()]
            for token in tokens:
                if token in names and token != cls.name:
                    edges.add((cls.name, token))
    return edges


def resolve_call_targets(defs: Sequence[FunctionDef]) -> Dict[str, List[str]]:
    by_name: Dict[str, List[str]] = defaultdict(list)
    for f in defs:
        by_name[f.name].append(f.qname)
        by_name[f.qname].append(f.qname)

    graph: Dict[str, List[str]] = defaultdict(list)
    for f in defs:
        targets: List[str] = []
        for obj, callee in (f.call_sites or []):
            raw = f"{obj}.{callee}" if obj else callee
            raw_short = callee.split("::")[-1]
            cand = by_name.get(raw, []) + by_name.get(raw_short, [])
            is_member_obj_call = bool(obj and obj not in {"this", "*this"})
            cand_pool = [q for q in cand if q != f.qname] if is_member_obj_call else list(cand)

            # Prefer owner-matched symbol when call site has object type info.
            if obj and obj in f.var_types and cand_pool:
                expected_owner = type_to_owner_label(f.var_types[obj])
                owner_matched = [q for q in cand_pool if owner_from_qname(q) == expected_owner]
                if owner_matched:
                    targets.append(owner_matched[0])
                    continue

                # Fallback for base-typed pointers (e.g., RankGraph*): prefer derived implementations.
                owner_derived = [q for q in cand_pool if owner_from_qname(q).startswith(expected_owner)]
                if owner_derived:
                    owner_derived_v2 = [q for q in owner_derived if "V2" in owner_from_qname(q)]
                    targets.append((owner_derived_v2 or owner_derived)[0])
                    continue

            if obj and cand_pool:
                obj_low = obj.lower()
                cur_owner = f.owner

                if "impl" in obj_low:
                    impl_like = [
                        q
                        for q in cand_pool
                        if is_interface_like_owner(owner_from_qname(q)) or is_impl_like_owner(owner_from_qname(q))
                    ]
                    if impl_like:
                        impl_like = sorted(
                            set(impl_like),
                            key=lambda q: (
                                not is_interface_like_owner(owner_from_qname(q)),
                                not is_impl_like_owner(owner_from_qname(q)),
                                owner_from_qname(q),
                                q,
                            ),
                        )
                        targets.append(impl_like[0])
                        continue
                    # Keep unresolved for cross-file drill-down instead of binding to wrong implementation.
                    targets.append(raw)
                    continue

                def cand_score(qname: str) -> Tuple[int, int]:
                    owner = owner_from_qname(qname)
                    score = 0
                    # Avoid mapping member-object calls back to same function owner by default.
                    if owner != cur_owner:
                        score += 2
                    if obj_low in owner.lower() or owner.lower() in obj_low:
                        score += 4
                    if "v2" in owner.lower():
                        score += 3
                    # pImpl/impl-style objects should prefer implementation/interface layers.
                    if "impl" in obj_low and (is_impl_like_owner(owner) or is_interface_like_owner(owner)):
                        score += 5
                    if owner == "Global":
                        score -= 3
                    return (score, -len(owner))

                best = sorted(cand_pool, key=cand_score, reverse=True)
                if best:
                    targets.append(best[0])
                    continue

            if cand_pool:
                targets.append(cand_pool[0])
            else:
                targets.append(raw)

        deduped: List[str] = []
        seen: Set[str] = set()
        for t in targets:
            if t not in seen and t != f.qname:
                seen.add(t)
                deduped.append(t)
        graph[f.qname] = deduped
    return graph


def choose_entry(graph: Dict[str, List[str]]) -> str:
    if not graph:
        return ""
    preferred = ["main", "run", "start", "init", "process", "handle"]
    for key in graph:
        low = key.lower()
        if any(low.endswith(p) or low == p for p in preferred):
            return key
    return max(graph, key=lambda k: len(graph.get(k, [])))


def estimate_reachability(
    graph: Dict[str, List[str]],
    start: str,
    max_depth: int = 4,
    max_nodes: int = 200,
) -> int:
    seen: Set[str] = set()
    stack: List[Tuple[str, int]] = [(start, 0)]

    while stack and len(seen) < max_nodes:
        node, depth = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        if depth >= max_depth:
            continue
        for nxt in graph.get(node, []):
            if nxt in graph and nxt not in seen:
                stack.append((nxt, depth + 1))

    return len(seen)


def auto_detect_entries(
    defs: Sequence[FunctionDef],
    graph: Dict[str, List[str]],
    target: Path,
    max_entries: int = 3,
) -> List[str]:
    if not graph:
        return []

    known_nodes = set(graph)
    indegree: Dict[str, int] = {k: 0 for k in known_nodes}
    for targets in graph.values():
        for t in targets:
            if t in indegree:
                indegree[t] += 1

    target_nodes: List[str]
    if target.is_file():
        target_abs = target.resolve()
        target_nodes = [f.qname for f in defs if Path(f.file).resolve() == target_abs and f.qname in known_nodes]
    else:
        target_nodes = list(known_nodes)

    if not target_nodes:
        target_nodes = list(known_nodes)

    roots = [q for q in target_nodes if indegree.get(q, 0) == 0 and len(graph.get(q, [])) > 0]
    if not roots:
        roots = [q for q in target_nodes if len(graph.get(q, [])) > 0]
    if not roots:
        roots = list(target_nodes)

    preferred_names = {
        "main",
        "run",
        "start",
        "init",
        "process",
        "handle",
        "dispatch",
        "execute",
        "entry",
        "request",
        "create",
        "open",
        "connect",
        "send",
        "recv",
    }
    owner_hint_re = re.compile(r"(app|service|manager|controller|handler|entry|engine)")

    def score_entry(qname: str) -> Tuple[int, int, int, str]:
        short = short_func(qname).lower()
        owner = owner_from_qname(qname).lower()
        out_degree = len(graph.get(qname, []))
        reach = estimate_reachability(graph, qname, max_depth=4, max_nodes=200)
        in_degree = indegree.get(qname, 0)

        name_score = 0
        if short == "main":
            name_score += 120
        if any(short == p or short.startswith(p) or short.endswith(p) for p in preferred_names):
            name_score += 40
        if "api" in short or "entry" in short:
            name_score += 20
        if owner_hint_re.search(owner):
            name_score += 10

        score = name_score + out_degree * 5 + reach * 3 - in_degree * 2
        return (score, out_degree, reach, qname)

    ranked = sorted(roots, key=score_entry, reverse=True)

    picked: List[str] = []
    for qname in ranked:
        if qname not in picked:
            picked.append(qname)
        if len(picked) >= max_entries:
            break
    return picked


def resolve_focus_entries(defs: Sequence[FunctionDef], focus: str) -> List[str]:
    if not focus:
        return []

    tokens = [t.strip() for t in focus.split(",") if t.strip()]
    if not tokens:
        return []

    entries: List[str] = []
    for token in tokens:
        token_low = token.lower()
        exact_q = [f.qname for f in defs if f.qname == token]
        exact_n = [f.qname for f in defs if f.name == token]
        if exact_q or exact_n:
            matched = exact_q + exact_n
        else:
            fuzzy_q = [f.qname for f in defs if token_low in f.qname.lower()]
            fuzzy_n = [f.qname for f in defs if token_low in f.name.lower()]
            matched = fuzzy_q + fuzzy_n
        for q in matched:
            if q not in entries:
                entries.append(q)
    return entries


def build_recursive_sequence_edges(
    graph: Dict[str, List[str]],
    entries: Sequence[str],
    max_steps: int,
    max_depth: int,
) -> Tuple[List[Tuple[str, str]], List[Tuple[str, List[Tuple[str, str]]]]]:
    edges: List[Tuple[str, str]] = []
    entry_blocks: List[Tuple[str, List[Tuple[str, str]]]] = []
    seen_edges: Set[Tuple[str, str]] = set()
    filtered_entries = [e for e in entries if e in graph]
    if not filtered_entries:
        return edges, entry_blocks

    # Avoid macro/log/string-print/STL helper noise consuming recursion budget.
    noise_pat = re.compile(
        r"^(HCCL_|RPT_|CHECK_|CHK_|LOG_|UNLIKELY|LIKELY|ASSERT|TRACE|printf|fprintf|snprintf|memcpy|memset|strcpy|strlen|memcmp|memmove)\w*$",
        flags=re.I,
    )
    noisy_short_names = {
        "describe",
        "c_str",
        "size",
        "empty",
        "begin",
        "end",
        "cbegin",
        "cend",
        "data",
        "find",
        "at",
        "count",
        "insert",
        "erase",
        "clear",
        "push_back",
        "emplace_back",
        "emplace",
        "push",
        "pop",
        "reserve",
        "resize",
        "front",
        "back",
        "lock",
        "unlock",
        "str",
        "getidentifier",
        "stringformat",
        "endpointdescinit",
    }

    def is_noise_target(name: str) -> bool:
        n = name.strip()
        if not n:
            return True
        if n.startswith("std::"):
            return True

        short = short_func(n)
        short_low = short.lower()
        if noise_pat.match(short):
            return True
        if short_low in noisy_short_names:
            return True
        if "." in n:
            right = n.rsplit(".", 1)[-1].lower()
            if right in noisy_short_names:
                return True
        return False

    def dfs(node: str, depth: int, path: Set[str], hard_limit: int, per_node_external_limit: int) -> None:
        if len(edges) >= max_steps or depth > max_depth or node not in graph:
            return
        if len(edges) >= hard_limit:
            return

        targets = graph.get(node, [])
        internal_targets = [t for t in targets if t in graph and t not in path and not is_noise_target(t)]
        # Prioritize same-owner calls first to keep class-level critical flow (e.g. Build -> BuildRankGraph).
        node_owner = owner_from_qname(node)
        same_owner_targets = [t for t in internal_targets if owner_from_qname(t) == node_owner]
        cross_owner_targets = [t for t in internal_targets if owner_from_qname(t) != node_owner]
        internal_targets = same_owner_targets + cross_owner_targets

        external_targets = [t for t in targets if t not in graph and not is_noise_target(t)]
        if per_node_external_limit >= 0:
            external_targets = external_targets[:per_node_external_limit]

        ordered_targets = internal_targets + external_targets
        recurse_targets: List[str] = []
        # Phase 1: record all direct calls first so same-level key dependencies are not dropped.
        for target in ordered_targets:
            if len(edges) >= max_steps or len(edges) >= hard_limit:
                return
            edge = (node, target)
            if edge not in seen_edges:
                seen_edges.add(edge)
                edges.append(edge)
            if target in graph and target not in recurse_targets:
                recurse_targets.append(target)

        # Phase 2: recurse after direct edges are fully captured.
        for target in recurse_targets:
            if len(edges) >= max_steps or len(edges) >= hard_limit:
                return
            dfs(
                target,
                depth + 1,
                path | {target},
                hard_limit=hard_limit,
                per_node_external_limit=per_node_external_limit,
            )

    # Reserve budget for each entry so recursion expands from all selected entry points.
    entry_count = max(1, len(filtered_entries))
    min_per_entry = max(12, max_steps // (entry_count + 1))
    for i, entry in enumerate(filtered_entries):
        block_start = len(edges)
        remaining = max_steps - len(edges)
        if remaining <= 0:
            break
        is_last = i == entry_count - 1
        entry_budget = remaining if is_last else min(remaining, max(min_per_entry, remaining // (entry_count - i)))
        hard_limit = len(edges) + entry_budget
        dfs(entry, 0, {entry}, hard_limit=hard_limit, per_node_external_limit=8)
        block_edges = edges[block_start:]
        if block_edges:
            entry_blocks.append((entry, block_edges))
        if len(edges) >= max_steps:
            break
    return edges, entry_blocks


def owner_from_qname(name: str) -> str:
    if "." in name and "::" not in name:
        return name.split(".", 1)[0]
    return name.split("::")[-2] if "::" in name else "Global"


def short_func(name: str) -> str:
    return name.split("::")[-1]


def short_call_name(name: str) -> str:
    if "." in name and "::" not in name:
        return name.split(".", 1)[-1]
    if "." in name and "::" in name:
        return name.rsplit(".", 1)[-1].split("::")[-1]
    return short_func(name)


def index_functions(defs: Sequence[FunctionDef]) -> Dict[str, FunctionDef]:
    return {f.qname: f for f in defs}


def resolve_source_owner(src_qname: str) -> str:
    owner = owner_from_qname(src_qname)
    return "GlobalAPI" if owner == "Global" else owner


def resolve_target_owner(dst: str, src_qname: str, defs_by_qname: Dict[str, FunctionDef]) -> str:
    if "::" in dst:
        owner = owner_from_qname(dst)
        return "GlobalAPI" if owner == "Global" else owner

    if "." in dst:
        obj = dst.split(".", 1)[0]
        callee = dst.split(".", 1)[1].split("::")[-1]
        src_def = defs_by_qname.get(src_qname)
        if src_def:
            t = src_def.var_types.get(obj, "")
            t = type_to_owner_label(t)
            if t:
                return t
        if "impl" in obj.lower():
            iface_owners: List[str] = []
            for qname, fdef in defs_by_qname.items():
                owner = owner_from_qname(qname)
                if fdef.name == callee and (is_interface_like_owner(owner) or is_impl_like_owner(owner)):
                    iface_owners.append(owner)
            if iface_owners:
                iface_owners = sorted(
                    set(iface_owners),
                    key=lambda x: (
                        not is_interface_like_owner(x),
                        not is_impl_like_owner(x),
                        x,
                    ),
                )
                return iface_owners[0]
        if obj and obj[0].isupper():
            return obj
        return resolve_source_owner(src_qname)

    return "GlobalAPI"


def split_params(args: str) -> List[str]:
    text = simplify_signature(args)
    if not text or text == "void":
        return []

    parts: List[str] = []
    buf: List[str] = []
    angle = 0
    paren = 0
    square = 0
    brace = 0
    for ch in text:
        if ch == "<":
            angle += 1
        elif ch == ">":
            angle = max(0, angle - 1)
        elif ch == "(":
            paren += 1
        elif ch == ")":
            paren = max(0, paren - 1)
        elif ch == "[":
            square += 1
        elif ch == "]":
            square = max(0, square - 1)
        elif ch == "{":
            brace += 1
        elif ch == "}":
            brace = max(0, brace - 1)

        if ch == "," and angle == 0 and paren == 0 and square == 0 and brace == 0:
            item = "".join(buf).strip()
            if item:
                parts.append(item)
            buf = []
            continue
        buf.append(ch)

    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def parse_param_decl(param: str, index: int) -> Tuple[str, str]:
    raw = param.split("=", 1)[0].strip()
    if not raw:
        return f"param{index}", "unknown"

    id_tokens = re.findall(r"[A-Za-z_]\w*", raw)
    if len(id_tokens) <= 1:
        return f"param{index}", raw

    m = re.search(r"([A-Za-z_]\w*)\s*(\[[^\]]*\])?$", raw)
    if not m:
        return f"param{index}", raw

    name = m.group(1)
    suffix = m.group(2) or ""
    ptype = f"{raw[: m.start(1)].strip()} {suffix}".strip()
    ptype = re.sub(r"\s+", " ", ptype).strip()
    return name, ptype if ptype else raw


def infer_param_purpose(name: str, ptype: str, lang: str) -> str:
    n = name.lower()
    t = ptype.lower()
    if "path" in n:
        return "文件/目录路径输入参数" if lang == "zh" else "Input path parameter."
    if "rank" in n:
        return "表示参与通信的 rank 标识" if lang == "zh" else "Rank identifier parameter."
    if "id" in n:
        return "标识符参数" if lang == "zh" else "Identifier parameter."
    if "tag" in n:
        return "任务/消息标签参数" if lang == "zh" else "Task/message tag parameter."
    if n in {"cb", "callback"} or "callback" in n or "callback" in t:
        return "回调函数参数" if lang == "zh" else "Callback parameter."
    if "json" in n or "json" in t:
        return "JSON 配置/数据输入" if lang == "zh" else "JSON input payload."
    if "size" in n or "count" in n or "num" in n:
        return "数量或长度控制参数" if lang == "zh" else "Count/size control parameter."
    if "flag" in n or "enable" in n or "disable" in n or "bool" in t:
        return "开关或状态控制参数" if lang == "zh" else "Boolean/status control parameter."
    if "map" in t:
        return "映射关系输入参数" if lang == "zh" else "Mapping input parameter."
    if "vector" in t or "list" in t or "set" in t:
        return "集合输入参数" if lang == "zh" else "Collection input parameter."
    if "&" in ptype:
        return "引用参数，用于避免拷贝或回填结果" if lang == "zh" else "Reference parameter for efficiency or output."
    if "*" in ptype:
        return "指针参数，通常用于输出或可空输入" if lang == "zh" else "Pointer parameter, often optional/output."
    return "业务输入参数" if lang == "zh" else "Business input parameter."


def infer_param_direction(name: str, ptype: str, lang: str) -> str:
    n = name.lower()
    t = ptype.lower()
    if "*" in ptype:
        if "const" in t:
            return "输入" if lang == "zh" else "input"
        if n.startswith(("out", "output")) or n.endswith(("out", "output", "result")):
            return "输出" if lang == "zh" else "output"
        return "输入/输出" if lang == "zh" else "input/output"
    if "&" in ptype:
        if "const" in t:
            return "输入" if lang == "zh" else "input"
        return "输入/输出" if lang == "zh" else "input/output"
    return "输入" if lang == "zh" else "input"


def is_status_like_return_type(return_type: str) -> bool:
    rt = simplify_signature(return_type).lower()
    return any(token in rt for token in ("hcclresult", "int32_t", "int", "aclerror", "rterror_t"))


def infer_status_code_desc(code: str, lang: str) -> str:
    mapping_zh = {
        "HCCL_SUCCESS": "执行成功",
        "HCCL_E_PTR": "参数指针为空或无效",
        "HCCL_E_NOT_FOUND": "未找到目标对象或内部服务",
        "HCCL_E_NOT_SUPPORT": "当前场景不支持该接口",
        "HCCL_E_PARA": "参数非法",
        "HCCL_E_INTERNAL": "内部执行失败",
        "HCCL_E_MEMORY": "内存申请或访问失败",
    }
    mapping_en = {
        "HCCL_SUCCESS": "Operation completed successfully.",
        "HCCL_E_PTR": "A required pointer parameter is null or invalid.",
        "HCCL_E_NOT_FOUND": "The target object or internal service was not found.",
        "HCCL_E_NOT_SUPPORT": "This interface is not supported in the current context.",
        "HCCL_E_PARA": "Invalid parameter.",
        "HCCL_E_INTERNAL": "Internal execution failed.",
        "HCCL_E_MEMORY": "Memory allocation or access failed.",
    }
    if lang == "en":
        return mapping_en.get(code, "Status code returned by the implementation.")
    return mapping_zh.get(code, "实现过程中返回的状态码。")


def extract_return_codes_from_source(fdef: Optional[FunctionDef], raw_text: str) -> List[str]:
    if not fdef or not raw_text:
        return []
    source_lines = extract_function_source_lines(raw_text, fdef.start_line, max_scan_lines=260)
    if not source_lines:
        return []

    joined = "\n".join(source_lines)
    codes: List[str] = []

    def add(code: str) -> None:
        if code and code not in codes:
            codes.append(code)

    for m in re.finditer(r"\breturn\s+([A-Z][A-Z0-9_]+)\s*;", joined):
        add(m.group(1))
    for m in re.finditer(r"\breturn\s+static_cast<[^>]+>\(\s*([A-Z][A-Z0-9_]+)\s*\)\s*;", joined):
        add(m.group(1))

    if "CHK_PTR_NULL(" in joined or "CHK_SMART_PTR_NULL(" in joined:
        add("HCCL_E_PTR")

    return codes


def render_param_table(args: str, lang: str) -> str:
    params = split_params(args)
    header = (
        "参数名 | 类型 | 输入/输出 | 说明\n--- | --- | --- | ---"
        if lang == "zh"
        else "Name | Type | In/Out | Description\n--- | --- | --- | ---"
    )
    if not params:
        empty = (
            "（无） | - | - | 无参数"
            if lang == "zh"
            else "(none) | - | - | No parameters"
        )
        return header + "\n" + empty

    rows: List[str] = [header]
    for i, param in enumerate(params, 1):
        name, ptype = parse_param_decl(param, i)
        direction = infer_param_direction(name, ptype, lang)
        purpose = infer_param_purpose(name, ptype, lang)
        rows.append(f"{name} | {ptype} | {direction} | {purpose}")
    return "\n".join(rows)


def render_return_table(
    return_type: str,
    method_name: str,
    class_name: str,
    lang: str,
    status_codes: Optional[Sequence[str]] = None,
) -> str:
    if is_status_like_return_type(return_type):
        header = (
            "返回值 | 说明\n--- | ---"
            if lang == "zh"
            else "Return Value | Description\n--- | ---"
        )
        codes: List[str] = []
        if status_codes:
            for code in status_codes:
                if code not in codes:
                    codes.append(code)
        if "HCCL_SUCCESS" not in codes and any(code.startswith("HCCL_") for code in codes):
            codes.insert(0, "HCCL_SUCCESS")
        if not codes:
            codes = [simplify_signature(return_type)]
        rows = [header]
        for code in codes:
            desc = infer_status_code_desc(code, lang) if code.startswith("HCCL_") else infer_return_desc(code, method_name, class_name, lang)
            rows.append(f"{code} | {desc}")
        return "\n".join(rows)

    header = (
        "返回值 | 说明\n--- | ---"
        if lang == "zh"
        else "Return Value | Description\n--- | ---"
    )
    desc = infer_return_desc(return_type, method_name, class_name, lang)
    return header + f"\n{return_type} | {desc}"


def build_callback_typedef_map(raw_by_file: Dict[str, str]) -> Dict[str, CallbackTypeDef]:
    typedefs: Dict[str, CallbackTypeDef] = {}
    pat_function_typedef = re.compile(
        r"typedef\s+([^;]+?)\s+([A-Za-z_]\w*)\s*\((.*?)\)\s*;",
        flags=re.S,
    )
    pat_pointer_typedef = re.compile(
        r"typedef\s+([^;]+?)\(\s*\*\s*([A-Za-z_]\w*)\s*\)\s*\((.*?)\)\s*;",
        flags=re.S,
    )
    pat_using = re.compile(r"using\s+([A-Za-z_]\w*)\s*=\s*([^;]+);", flags=re.S)

    def add(alias: str, definition: str, file_key: str, start: int) -> None:
        if alias in typedefs:
            return
        line = raw_by_file[file_key].count("\n", 0, start) + 1
        typedefs[alias] = CallbackTypeDef(
            name=alias,
            definition=simplify_signature(definition),
            file=file_key,
            line=line,
        )

    for file_key, raw in raw_by_file.items():
        for m in pat_pointer_typedef.finditer(raw):
            ret_type = simplify_signature(m.group(1))
            alias = m.group(2)
            args = simplify_signature(m.group(3))
            add(alias, f"typedef {ret_type} (*{alias})({args});", file_key, m.start())
        for m in pat_function_typedef.finditer(raw):
            alias = m.group(2)
            args = simplify_signature(m.group(3))
            if alias in typedefs:
                continue
            ret_type = simplify_signature(m.group(1))
            add(alias, f"typedef {ret_type} {alias}({args});", file_key, m.start())
        for m in pat_using.finditer(raw):
            alias = m.group(1)
            add(alias, m.group(0), file_key, m.start())

    return typedefs


def is_callback_param(raw_param: str, name: str, ptype: str) -> bool:
    raw = raw_param.lower()
    if "std::function" in raw:
        return True
    if "callback" in raw or name.lower() in {"cb", "callback"}:
        return True
    if re.search(r"\b[A-Za-z_]\w*Callback\b", raw_param):
        return True
    return "(*" in raw_param and ")" in raw_param


def extract_callback_alias(raw_param: str, ptype: str) -> str:
    raw = simplify_signature(raw_param)
    if "std::function" in raw:
        return "std::function"
    m = re.search(r"\b([A-Za-z_]\w*Callback|Callback)\b", raw)
    if m:
        return m.group(1)
    t = simplify_signature(ptype)
    if re.fullmatch(r"[A-Za-z_]\w*(?:::\w+)?", t):
        return t.split("::")[-1]
    return ""


def parse_callback_signature(definition: str, alias: str) -> Tuple[str, List[str]]:
    text = simplify_signature(definition)
    pat_pointer = re.compile(rf"typedef\s+(.+?)\(\s*\*\s*{re.escape(alias)}\s*\)\s*\((.*)\)\s*;?$")
    pat_function = re.compile(rf"typedef\s+(.+?)\s+{re.escape(alias)}\s*\((.*)\)\s*;?$")
    pat_using = re.compile(rf"using\s+{re.escape(alias)}\s*=\s*(.+)$")

    m = pat_pointer.match(text)
    if m:
        return simplify_signature(m.group(1)), split_params(m.group(2))
    m = pat_function.match(text)
    if m:
        return simplify_signature(m.group(1)), split_params(m.group(2))
    m = pat_using.match(text)
    if m:
        target = m.group(1)
        sf = re.search(r"std::function\s*<\s*([^()<>]+)\((.*)\)\s*>", target)
        if sf:
            return simplify_signature(sf.group(1)), split_params(sf.group(2))
    return "int32_t", []


def infer_callback_param_name(index: int, ptype: str) -> str:
    t = ptype.lower()
    if index == 1 and any(x in t for x in ("uint64", "uintptr", "void *", "void*", "char *", "char*")):
        return "dataPtr"
    if index == 2 and any(x in t for x in ("int32", "uint32", "size_t", "ssize_t", "long", "short")):
        return "dataSize"
    if "stream" in t:
        return "streamId"
    if "taskparam" in t:
        return "taskParam"
    if "args" in t or "void *" in t or "void*" in t:
        return "args"
    return f"arg{index}"


def infer_callback_param_desc(name: str, ptype: str, lang: str) -> str:
    low_name = name.lower()
    low_type = ptype.lower()
    if low_name == "dataptr":
        return "请求数据指针" if lang == "zh" else "Pointer to request data."
    if low_name == "datasize":
        return "请求数据大小（字节）" if lang == "zh" else "Request data size in bytes."
    if "stream" in low_name or "stream" in low_type:
        return "回调关联的流标识" if lang == "zh" else "Stream identifier for the callback."
    if "taskparam" in low_name or "taskparam" in low_type:
        return "任务参数对象" if lang == "zh" else "Task parameter object."
    if "args" in low_name:
        return "用户自定义附加参数" if lang == "zh" else "User-provided extra argument."
    return infer_param_purpose(name, ptype, lang)


def render_callback_section(
    args: str,
    callback_typedefs: Dict[str, CallbackTypeDef],
    lang: str,
) -> str:
    callback_params: List[Tuple[str, str, str]] = []
    for raw_param in split_params(args):
        name, ptype = parse_param_decl(raw_param, len(callback_params) + 1)
        if is_callback_param(raw_param, name, ptype):
            callback_params.append((raw_param, name, ptype))

    if not callback_params:
        return ""

    blocks: List[str] = []
    for raw_param, name, ptype in callback_params:
        alias = extract_callback_alias(raw_param, ptype)
        cb_type = callback_typedefs.get(alias)
        if lang == "zh":
            blocks.append("Callback类型定义")
        else:
            blocks.append("Callback Type Definition")
        if cb_type:
            blocks.append(f"```cpp\n{cb_type.definition}\n```")
            ret_type, cb_params = parse_callback_signature(cb_type.definition, cb_type.name)
        else:
            blocks.append(f"```cpp\n// unresolved callback type for {name}\n```")
            ret_type, cb_params = "int32_t", []

        if lang == "zh":
            blocks.append("回调函数说明")
            blocks.append("参数名 | 类型 | 说明")
            blocks.append("--- | --- | ---")
        else:
            blocks.append("Callback Description")
            blocks.append("Name | Type | Description")
            blocks.append("--- | --- | ---")

        if cb_params:
            for idx, param in enumerate(cb_params, 1):
                cb_name, cb_ptype = parse_param_decl(param, idx)
                if cb_name.startswith("param"):
                    cb_name = infer_callback_param_name(idx, cb_ptype)
                blocks.append(f"{cb_name} | {cb_ptype} | {infer_callback_param_desc(cb_name, cb_ptype, lang)}")
        else:
            blocks.append("（无） | - | 无显式回调参数" if lang == "zh" else "(none) | - | No explicit callback parameter")

        if lang == "zh":
            blocks.append("")
            blocks.append("返回值 | 说明")
            blocks.append("--- | ---")
            blocks.append(f"{ret_type} | {infer_callback_return_desc(ret_type, lang)}")
        else:
            blocks.append("")
            blocks.append("Return Value | Description")
            blocks.append("--- | ---")
            blocks.append(f"{ret_type} | {infer_callback_return_desc(ret_type, lang)}")
        blocks.append("")

    return "\n".join(blocks).rstrip()


def infer_callback_return_desc(return_type: str, lang: str) -> str:
    rt = simplify_signature(return_type).strip().lower()
    if lang == "en":
        if rt == "void":
            return "Callback does not return a value."
        if any(token in rt for token in ("int", "size_t", "uint", "long", "short")):
            return "Callback return status code or processing result."
        if rt in {"bool", "boolean"}:
            return "Whether the callback handled the request successfully."
        return "Result returned by the callback."

    if rt == "void":
        return "回调函数无返回值。"
    if any(token in rt for token in ("int", "size_t", "uint", "long", "short")):
        return "回调返回状态码或处理结果。"
    if rt in {"bool", "boolean"}:
        return "表示回调处理是否成功。"
    return "回调函数返回的处理结果。"


def format_function_location(
    fdef: Optional[FunctionDef],
    raw_by_file: Dict[str, str],
    base: Path,
) -> str:
    if not fdef:
        return ""
    raw = raw_by_file.get(fdef.file, "")
    if raw:
        line_no = find_symbol_line(raw, short_func(fdef.qname), prefer_no_scope=False)
        if line_no:
            return format_rel_location(fdef.file, line_no, base)
    return format_rel_location(fdef.file, fdef.start_line, base)


def infer_internal_impl_location(
    fdef: Optional[FunctionDef],
    graph: Dict[str, List[str]],
    defs_by_qname: Dict[str, FunctionDef],
    raw_by_file: Dict[str, str],
    base: Path,
) -> str:
    if not fdef:
        return ""
    short_name = short_func(fdef.qname)
    candidates: List[Tuple[int, FunctionDef]] = []
    for callee in graph.get(fdef.qname, []):
        callee_def = defs_by_qname.get(callee)
        if not callee_def:
            continue
        callee_short = short_func(callee_def.qname)
        score = 0
        if callee_short == short_name:
            score += 5
        if callee_short == f"{short_name}V2":
            score += 4
        if callee_short in {f"{short_name}Impl", f"{short_name}Inner"}:
            score += 4
        if callee_short.startswith(short_name):
            score += 2
        if any(tag in callee_short for tag in ("V2", "Impl", "Inner")):
            score += 1
        if score > 0:
            candidates.append((score, callee_def))
    if not candidates:
        return ""
    candidates.sort(key=lambda item: (-item[0], item[1].start_line))
    chosen = candidates[0][1]
    return format_function_location(chosen, raw_by_file, base)


def parse_method_signature(method_sig: str, class_name: str) -> Tuple[str, str, str]:
    sig = normalize_method_decl(method_sig, strip_assignments=True)
    sig = re.sub(r"\s+", " ", sig).strip()

    open_idx, close_idx = find_param_span(sig)
    if open_idx == -1 or close_idx == -1:
        return "void", sig, ""

    before = sig[:open_idx].strip()
    args = sig[open_idx + 1 : close_idx].strip()

    # Keep only cv/ref/override-like trailing qualifiers and drop constructor init-lists.
    after = sig[close_idx + 1 :].strip()
    if after.startswith(":"):
        after = ""
    elif after:
        tokens = [t for t in after.split() if t in {"const", "noexcept", "override", "final"}]
        after = " ".join(tokens)
    if after:
        sig = f"{before}({args}) {after}"
    else:
        sig = f"{before}({args})"

    name_match = re.search(r"(~?[A-Za-z_]\w*|operator\s*[^\s]+)\s*$", before)
    if not name_match:
        return "void", sig, args

    method_name = name_match.group(1).strip()
    return_type = before[: name_match.start()].strip()
    return_type = re.sub(r"\b(virtual|inline|constexpr|friend|explicit|static)\b", "", return_type)
    return_type = re.sub(r"\s+", " ", return_type).strip()

    if not return_type:
        if method_name == class_name or method_name == f"~{class_name}":
            return_type = "void"
        else:
            return_type = "auto"
    return return_type, method_name, args


def pick_function_def(defs: Sequence[FunctionDef], class_name: str, method_name: str) -> Optional[FunctionDef]:
    candidates = [f for f in defs if f.owner == class_name and f.name == method_name]
    if candidates:
        return candidates[0]

    qname = f"{class_name}::{method_name}"
    for f in defs:
        if f.qname == qname:
            return f
    return None


def render_param_desc(args: str, lang: str) -> str:
    params = split_params(args)
    if not params:
        return "- (none)" if lang == "en" else "- （无）"

    lines: List[str] = []
    for i, param in enumerate(params, 1):
        name, ptype = parse_param_decl(param, i)
        if lang == "en":
            lines.append(f"- `{name}`: [{ptype}] - {infer_param_purpose(name, ptype, lang)}")
        else:
            lines.append(f"- `{name}`: [{ptype}] - {infer_param_purpose(name, ptype, lang)}")
    return "\n".join(lines)


def infer_method_description(
    class_name: str,
    method_name: str,
    fdef: Optional[FunctionDef],
    lang: str,
) -> str:
    lname = method_name.lower()
    is_ctor = method_name == class_name
    is_dtor = method_name == f"~{class_name}"

    if lang == "en":
        if is_ctor:
            base = f"Constructs and initializes an instance of `{class_name}`."
        elif is_dtor:
            base = f"Releases resources owned by `{class_name}`."
        elif lname.startswith("get"):
            base = f"Gets `{method_name[3:] or method_name}` related state from `{class_name}`."
        elif lname.startswith(("set", "update")):
            base = f"Updates `{class_name}` state through `{method_name}`."
        elif lname.startswith(("is", "has", "can")):
            base = f"Checks a condition in `{class_name}` through `{method_name}`."
        elif lname.startswith(("deserialize", "parse", "load")):
            base = f"Parses input data and restores `{class_name}` state."
        elif lname.startswith(("serialize", "dump")):
            base = f"Serializes `{class_name}` state to output data."
        elif lname.startswith(("build", "create", "init")):
            base = f"Builds or initializes core data for `{class_name}`."
        else:
            base = f"Executes `{class_name}::{method_name}` business logic."
    else:
        if is_ctor:
            base = f"构造并初始化 `{class_name}` 实例。"
        elif is_dtor:
            base = f"释放 `{class_name}` 管理的资源。"
        elif lname.startswith("get"):
            base = f"获取 `{class_name}` 的 `{method_name[3:] or method_name}` 相关状态。"
        elif lname.startswith(("set", "update")):
            base = f"通过 `{method_name}` 更新 `{class_name}` 内部状态。"
        elif lname.startswith(("is", "has", "can")):
            base = f"通过 `{method_name}` 判断 `{class_name}` 的条件状态。"
        elif lname.startswith(("deserialize", "parse", "load")):
            base = f"解析输入数据并恢复 `{class_name}` 状态。"
        elif lname.startswith(("serialize", "dump")):
            base = f"将 `{class_name}` 状态序列化输出。"
        elif lname.startswith(("build", "create", "init")):
            base = f"构建或初始化 `{class_name}` 关键数据结构。"
        else:
            base = f"执行 `{class_name}::{method_name}` 相关业务逻辑。"

    if fdef and fdef.calls:
        preview = ", ".join(short_func(x) for x in fdef.calls[:3])
        if lang == "en":
            return f"{base} Key internal calls: `{preview}`."
        return f"{base} 关键内部调用：`{preview}`。"
    return base


def infer_return_desc(return_type: str, method_name: str, class_name: str, lang: str) -> str:
    rt = simplify_signature(return_type).strip()
    rt_low = rt.lower()
    is_ctor = method_name == class_name
    is_dtor = method_name == f"~{class_name}"

    if lang == "en":
        if is_ctor:
            return "Constructor: no explicit return value."
        if is_dtor:
            return "Destructor: no explicit return value."
        if rt_low in {"void"}:
            return "No return value."
        if rt_low in {"bool", "boolean"}:
            return "Returns whether the operation/condition is successful or true."
        if "string" in rt_low:
            return "Returns a string-form result."
        if "*" in rt or "ptr" in rt_low:
            return "Returns a pointer/reference-like result."
        if any(x in rt_low for x in ["int", "size_t", "uint", "long", "short", "float", "double"]):
            return "Returns a numeric result or status code."
        return "Returns a computed result of this method."

    if is_ctor:
        return "构造函数：无显式返回值。"
    if is_dtor:
        return "析构函数：无显式返回值。"
    if rt_low in {"void"}:
        return "无返回值。"
    if rt_low in {"bool", "boolean"}:
        return "返回操作/条件是否成立。"
    if "string" in rt_low:
        return "返回字符串形式结果。"
    if "*" in rt or "ptr" in rt_low:
        return "返回指针/引用类结果。"
    if any(x in rt_low for x in ["int", "size_t", "uint", "long", "short", "float", "double"]):
        return "返回数值结果或状态码。"
    return "返回该方法计算得到的结果对象。"


def _arg_example_value(param_type: str, param_name: str) -> str:
    t = param_type.lower()
    if "bool" in t:
        return "true"
    if any(x in t for x in ["int", "size_t", "uint", "long", "short"]):
        return "0"
    if any(x in t for x in ["float", "double"]):
        return "0.0"
    if "string" in t or "char *" in t or "char*" in t:
        return '"sample"'
    if "*" in param_type:
        return "nullptr"
    if "&" in param_type:
        return param_name
    return "{}"


def render_call_example(
    class_name: str,
    method_name: str,
    args: str,
    return_type: str,
    method_sig: str,
    lang: str,
) -> str:
    params = split_params(args)
    arg_values: List[str] = []
    for i, p in enumerate(params, 1):
        name, ptype = parse_param_decl(p, i)
        arg_values.append(_arg_example_value(ptype, name))
    call_args = ", ".join(arg_values)

    is_ctor = method_name == class_name
    is_dtor = method_name == f"~{class_name}"
    is_static = bool(re.search(r"\bstatic\b", method_sig))
    returns_void = simplify_signature(return_type).strip().lower() == "void"

    if lang == "en":
        if is_ctor:
            snippet = f"{class_name} obj;" if not call_args else f"{class_name} obj({call_args});"
        elif is_dtor:
            snippet = "// destructor is invoked automatically by object lifetime"
        elif is_static:
            if returns_void:
                snippet = f"{class_name}::{method_name}({call_args});"
            else:
                snippet = f"auto result = {class_name}::{method_name}({call_args});"
        else:
            if returns_void:
                snippet = f"{class_name} obj;\nobj.{method_name}({call_args});"
            else:
                snippet = f"{class_name} obj;\nauto result = obj.{method_name}({call_args});"
    else:
        if is_ctor:
            snippet = f"{class_name} obj;" if not call_args else f"{class_name} obj({call_args});"
        elif is_dtor:
            snippet = "// 析构由对象生命周期自动触发"
        elif is_static:
            if returns_void:
                snippet = f"{class_name}::{method_name}({call_args});"
            else:
                snippet = f"auto result = {class_name}::{method_name}({call_args});"
        else:
            if returns_void:
                snippet = f"{class_name} obj;\nobj.{method_name}({call_args});"
            else:
                snippet = f"{class_name} obj;\nauto result = obj.{method_name}({call_args});"

    return f"```cpp\n{snippet}\n```"


def comment_or_fallback(comment: str, fallback: str) -> str:
    c = re.sub(r"\s+", " ", (comment or "").strip())
    return c if c else fallback


def indent_block(text: str, prefix: str = "  ") -> str:
    lines = text.splitlines()
    return "\n".join((prefix + ln) if ln.strip() else ln for ln in lines)


def find_leading_comment_for_line(
    file_key: str,
    line_no: int,
    leading_comments_by_file: Dict[str, Dict[int, str]],
) -> str:
    line_comments = leading_comments_by_file.get(file_key, {})
    if line_no in line_comments:
        return line_comments[line_no]
    # fallback: nearest previous comment anchor within small range
    for i in range(line_no - 1, max(0, line_no - 8), -1):
        if i in line_comments:
            return line_comments[i]
    return ""


def find_class_method_comment(
    cls: CppClass,
    method_name: str,
    fdef: Optional[FunctionDef],
    raw_by_file: Dict[str, str],
    leading_comments_by_file: Dict[str, Dict[int, str]],
) -> str:
    file_key = cls.file
    raw = raw_by_file.get(file_key, "")
    if raw:
        line_no = find_symbol_line(raw, method_name, prefer_no_scope=True)
        if line_no:
            c = find_leading_comment_for_line(file_key, line_no, leading_comments_by_file)
            if c:
                return c

    if fdef:
        c = find_leading_comment_for_line(fdef.file, fdef.start_line, leading_comments_by_file)
        if c:
            return c
    return ""


def find_class_method_location(
    cls: CppClass,
    method_name: str,
    fdef: Optional[FunctionDef],
    raw_by_file: Dict[str, str],
    base: Path,
) -> str:
    if fdef:
        return format_function_location(fdef, raw_by_file, base)

    raw = raw_by_file.get(cls.file, "")
    if raw:
        line_no = find_symbol_line(raw, method_name, prefer_no_scope=True)
        if line_no:
            return format_rel_location(cls.file, line_no, base)
    return ""


def group_nonclass_functions(
    defs: Sequence[FunctionDef],
    classes: Dict[str, CppClass],
    max_items: int,
) -> List[FunctionDef]:
    class_names = set(classes)
    selected: List[FunctionDef] = []
    seen: Set[str] = set()
    for f in defs:
        owner = owner_from_qname(f.qname)
        if owner in class_names:
            continue
        if f.qname in seen:
            continue
        seen.add(f.qname)
        selected.append(f)
        if len(selected) >= max_items:
            break
    return selected


def render_public_method_details(
    classes: Dict[str, CppClass],
    defs: Sequence[FunctionDef],
    graph: Dict[str, List[str]],
    lang: str,
    base: Path,
    raw_by_file: Dict[str, str],
    leading_comments_by_file: Dict[str, Dict[int, str]],
    callback_typedefs: Dict[str, CallbackTypeDef],
    max_items: int = 60,
) -> str:
    lines: List[str] = []
    count = 0
    defs_by_qname = index_functions(defs)
    for cls in sorted(classes.values(), key=lambda x: x.name):
        if not cls.public_methods:
            continue
        lines.append(f"### {cls.name}")
        lines.append("#### Public Interfaces" if lang == "en" else "#### public 接口列表")
        for method_sig in cls.public_methods:
            if count >= max_items:
                break
            ret_type, method_name, args = parse_method_signature(method_sig, cls.name)
            # Keep declaration style close to source declaration for display.
            display_sig = simplify_signature(method_sig)
            lines.append(f"##### `{display_sig}`")
            fdef = pick_function_def(defs, cls.name, method_name)
            comment = find_class_method_comment(
                cls=cls,
                method_name=method_name,
                fdef=fdef,
                raw_by_file=raw_by_file,
                leading_comments_by_file=leading_comments_by_file,
            )
            location = find_class_method_location(cls, method_name, fdef, raw_by_file, base)
            internal_location = infer_internal_impl_location(fdef, graph, defs_by_qname, raw_by_file, base)
            status_codes = extract_return_codes_from_source(fdef, raw_by_file.get(fdef.file, "")) if fdef else []
            callback_section = render_callback_section(args, callback_typedefs, lang)
            if lang == "en":
                desc = comment_or_fallback(comment, infer_method_description(cls.name, method_name, fdef, lang))
                lines.append("Function Prototype")
                lines.append("")
                lines.append(f"`{display_sig}`")
                lines.append("")
                lines.append("Description")
                lines.append("")
                lines.append(desc)
                lines.append("")
                lines.append("Parameter Details")
                lines.append("")
                lines.append(render_param_table(args, lang))
                lines.append("")
                lines.append("Return Value")
                lines.append("")
                lines.append(render_return_table(ret_type, method_name, cls.name, lang, status_codes=status_codes))
                lines.append("")
                if location:
                    lines.append("Implementation Location")
                    lines.append("")
                    lines.append(f"- Source: `{location}`")
                    if internal_location and internal_location != location:
                        lines.append(f"- Internal Implementation: `{internal_location}`")
                    lines.append("")
                if callback_section:
                    lines.append(callback_section)
                    lines.append("")
                lines.append("Call Example")
                lines.append(render_call_example(cls.name, method_name, args, ret_type, method_sig, lang))
                if fdef and graph.get(fdef.qname):
                    preview = ", ".join(f"`{t}`" for t in graph[fdef.qname][:3])
                    lines.append(f"Related calls: {preview}")
            else:
                desc = comment_or_fallback(comment, infer_method_description(cls.name, method_name, fdef, lang))
                lines.append("函数原型")
                lines.append("")
                lines.append(f"`{display_sig}`")
                lines.append("")
                lines.append("功能描述")
                lines.append("")
                lines.append(desc)
                lines.append("")
                lines.append("参数说明")
                lines.append("")
                lines.append(render_param_table(args, lang))
                lines.append("")
                lines.append("返回值")
                lines.append("")
                lines.append(render_return_table(ret_type, method_name, cls.name, lang, status_codes=status_codes))
                lines.append("")
                if location:
                    lines.append("实现位置")
                    lines.append("")
                    lines.append(f"- 源码位置：`{location}`")
                    if internal_location and internal_location != location:
                        lines.append(f"- 内部实现：`{internal_location}`")
                    lines.append("")
                if callback_section:
                    lines.append(callback_section)
                    lines.append("")
                lines.append("调用案例")
                lines.append(render_call_example(cls.name, method_name, args, ret_type, method_sig, lang))
                if fdef and graph.get(fdef.qname):
                    preview = "、".join(f"`{t}`" for t in graph[fdef.qname][:3])
                    lines.append(f"相关调用：{preview}")
            lines.append("")
            count += 1
        if count >= max_items:
            break

    extra = group_nonclass_functions(defs, classes, max_items=max_items)
    if extra:
        lines.append("### External Interfaces" if lang == "en" else "### 非类对外接口")
        for f in extra:
            ret_type = simplify_signature(f.return_type)
            display_sig = f.decl_signature or f.signature
            comment = find_leading_comment_for_line(f.file, f.start_line, leading_comments_by_file)
            desc = comment_or_fallback(comment, infer_method_description(owner_from_qname(f.qname), short_func(f.qname), f, lang))
            location = format_function_location(f, raw_by_file, base)
            internal_location = infer_internal_impl_location(f, graph, defs_by_qname, raw_by_file, base)
            status_codes = extract_return_codes_from_source(f, raw_by_file.get(f.file, ""))
            callback_section = render_callback_section(f.args, callback_typedefs, lang)
            lines.append(f"##### `{display_sig}`")
            if lang == "en":
                lines.append("Function Prototype")
                lines.append("")
                lines.append(f"`{display_sig}`")
                lines.append("")
                lines.append("Description")
                lines.append("")
                lines.append(desc)
                lines.append("")
                lines.append("Parameter Details")
                lines.append("")
                lines.append(render_param_table(f.args, lang))
                lines.append("")
                lines.append("Return Value")
                lines.append("")
                lines.append(render_return_table(ret_type, short_func(f.qname), owner_from_qname(f.qname), lang, status_codes=status_codes))
                lines.append("")
                lines.append("Implementation Location")
                lines.append("")
                lines.append(f"- Source: `{location}`")
                if internal_location and internal_location != location:
                    lines.append(f"- Internal Implementation: `{internal_location}`")
                lines.append("")
                if callback_section:
                    lines.append(callback_section)
                    lines.append("")
                lines.append("Call Example")
                lines.append(f"```cpp\n{short_func(f.qname)}({', '.join(_arg_example_value(parse_param_decl(p, i + 1)[1], parse_param_decl(p, i + 1)[0]) for i, p in enumerate(split_params(f.args)))});\n```")
            else:
                lines.append("函数原型")
                lines.append("")
                lines.append(f"`{display_sig}`")
                lines.append("")
                lines.append("功能描述")
                lines.append("")
                lines.append(desc)
                lines.append("")
                lines.append("参数说明")
                lines.append("")
                lines.append(render_param_table(f.args, lang))
                lines.append("")
                lines.append("返回值")
                lines.append("")
                lines.append(render_return_table(ret_type, short_func(f.qname), owner_from_qname(f.qname), lang, status_codes=status_codes))
                lines.append("")
                lines.append("实现位置")
                lines.append("")
                lines.append(f"- 源码位置：`{location}`")
                if internal_location and internal_location != location:
                    lines.append(f"- 内部实现：`{internal_location}`")
                lines.append("")
                if callback_section:
                    lines.append(callback_section)
                    lines.append("")
                lines.append("调用案例")
                lines.append(f"```cpp\n{short_func(f.qname)}({', '.join(_arg_example_value(parse_param_decl(p, i + 1)[1], parse_param_decl(p, i + 1)[0]) for i, p in enumerate(split_params(f.args)))});\n```")
            lines.append("")

    if lines:
        return "\n".join(lines).rstrip()

    if lang == "en":
        return "No interfaces were resolved from this target."
    return "未解析到可展示的对外接口。"


def to_rel(path: Path, base: Path) -> str:
    try:
        return str(path.relative_to(base)).replace("\\", "/")
    except Exception:
        pass
    try:
        return str(path.resolve().relative_to(base.resolve())).replace("\\", "/")
    except Exception:
        return str(path).replace("\\", "/")


def detect_module(relpath: str) -> str:
    if "/" not in relpath:
        return "."
    return relpath.split("/", 1)[0]


def resolve_include_target(include: str, rel_to_file: Dict[str, str], basename_to_rel: Dict[str, List[str]]) -> str:
    include = include.strip().replace("\\", "/")
    include = include[2:] if include.startswith("./") else include

    if include in rel_to_file:
        return include

    base = include.split("/")[-1]
    if base in basename_to_rel and len(basename_to_rel[base]) == 1:
        return basename_to_rel[base][0]

    suffix_hits = [k for k in rel_to_file if k.endswith("/" + include) or k == include]
    if len(suffix_hits) == 1:
        return suffix_hits[0]
    return ""


def build_module_dependencies(
    files: Sequence[Path],
    includes_by_file: Dict[str, List[str]],
    base: Path,
) -> List[Tuple[str, str, int]]:
    rel_list = [to_rel(f, base) for f in files]
    rel_to_file = {rel: rel for rel in rel_list}
    basename_to_rel: Dict[str, List[str]] = defaultdict(list)
    for rel in rel_list:
        basename_to_rel[Path(rel).name].append(rel)

    dep_counter: Dict[Tuple[str, str], int] = defaultdict(int)
    for rel in rel_list:
        src_module = detect_module(rel)
        for inc in includes_by_file.get(rel, []):
            target_rel = resolve_include_target(inc, rel_to_file, basename_to_rel)
            if not target_rel or target_rel == rel:
                continue
            dst_module = detect_module(target_rel)
            dep_counter[(src_module, dst_module)] += 1

    deps = sorted([(s, d, c) for (s, d), c in dep_counter.items()], key=lambda x: (-x[2], x[0], x[1]))
    return deps


def plantuml_class_diagram(
    classes: Dict[str, CppClass],
    functions: Sequence[FunctionDef],
    seq_edges: Sequence[Tuple[str, str]],
    max_classes: int,
    max_methods: int,
    lang: str,
    focus_entries: Optional[Sequence[str]] = None,
) -> str:
    ordered = sorted(classes.values(), key=lambda c: c.name)[:max_classes]
    selected = {c.name for c in ordered}
    comp_edges = {(a, b) for (a, b) in build_composition_edges(classes) if a in selected and b in selected}

    focus_set = {x for x in (focus_entries or []) if x}
    # Render non-class external APIs as interface classes, keeping full signatures with parameter lists.
    external_by_owner: Dict[str, List[str]] = defaultdict(list)
    for f in functions:
        owner = owner_from_qname(f.qname)
        if owner in selected:
            continue
        if focus_set and f.qname not in focus_set:
            continue
        disp = simplify_signature(f.decl_signature or f.signature)
        # Keep declaration readable in per-owner interface blocks.
        if owner != "Global":
            disp = re.sub(rf"\b{re.escape(owner)}::", "", disp)
        api_owner = "GlobalAPI" if owner == "Global" else f"{owner}API"
        if disp not in external_by_owner[api_owner]:
            external_by_owner[api_owner].append(disp)

    defs_idx = index_functions(functions)
    involved_class_calls: Dict[str, Set[str]] = defaultdict(set)
    usage_edges: Set[Tuple[str, str]] = set()
    primitive_prefixes = ("int", "uint", "size_t", "long", "short", "float", "double", "bool", "char", "void")

    def is_primitive_type(t: str) -> bool:
        low = t.lower()
        return low.startswith(primitive_prefixes)

    for src, dst in seq_edges:
        src_owner = resolve_source_owner(src)
        dst_owner = resolve_target_owner(dst, src, defs_idx)
        if dst_owner in {"Global", "GlobalAPI"} or dst_owner.endswith("API") or is_primitive_type(dst_owner):
            continue
        involved_class_calls[dst_owner].add(short_call_name(dst))
        usage_edges.add((src_owner, dst_owner))

    inferred_class_names = {
        n
        for n in involved_class_calls
        if n not in selected
        and n not in external_by_owner
        and n != "GlobalAPI"
        and any(ch.isupper() for ch in n)
    }

    if not ordered and not external_by_owner and not inferred_class_names:
        note = "No class/struct or external API detected" if lang == "en" else "未检测到 class/struct 或对外接口"
        return f"@startuml\n' {note}\n@enduml"

    lines: List[str] = ["@startuml", "hide empty members", "skinparam classAttributeIconSize 0"]
    alias_map: Dict[str, str] = {}

    def safe_alias(name: str, prefix: str = "N") -> str:
        base = re.sub(r"[^A-Za-z0-9_]", "_", name).strip("_")
        if not base:
            base = "Node"
        if base[0].isdigit():
            base = f"{prefix}_{base}"
        alias = f"{prefix}_{base}"
        idx = 2
        while alias in alias_map.values():
            alias = f"{prefix}_{base}_{idx}"
            idx += 1
        return alias

    for cls in ordered:
        lines.append(f"{cls.kind} {cls.name} {{")
        for member in cls.members:
            lines.append(f"  - {member}")
        for method in cls.methods:
            lines.append(f"  + {method}")
        lines.append("}")

    # External APIs are displayed as interfaces with full method signatures.
    max_external_count = max((len(v) for v in external_by_owner.values()), default=0)
    ext_limit = max(max_methods, max_external_count) if focus_set else max_methods
    for owner in sorted(external_by_owner):
        lines.append(f"interface {owner} {{")
        for sig in external_by_owner[owner][:ext_limit]:
            lines.append(f"  + {sig}")
        if len(external_by_owner[owner]) > ext_limit:
            lines.append("  ..")
        lines.append("}")

    for cname in sorted(inferred_class_names):
        alias = safe_alias(cname, prefix="I")
        alias_map[cname] = alias
        lines.append(f'class "{cname}" as {alias} {{')
        methods = sorted(involved_class_calls.get(cname, set()))
        for m in methods[:max_methods]:
            lines.append(f"  + {m}(...)")
        lines.append("}")

    for cls in ordered:
        for base in cls.bases:
            if base in selected:
                lines.append(f"{base} <|-- {cls.name}")

    for src, dst in sorted(comp_edges):
        lines.append(f"{src} *-- {dst}")

    def node_ref(name: str) -> str:
        if name in alias_map:
            return alias_map[name]
        return name

    for src, dst in sorted(usage_edges):
        if dst not in inferred_class_names and dst not in selected:
            continue
        if src == dst:
            continue
        lines.append(f"{node_ref(src)} ..> {node_ref(dst)}")

    lines.append("@enduml")
    return "\n".join(lines)


def plantuml_sequence_diagram(
    edges: Sequence[Tuple[str, str]],
    lang: str,
    defs_by_qname: Optional[Dict[str, FunctionDef]] = None,
    entry_qnames: Optional[Sequence[str]] = None,
    entry_blocks: Optional[Sequence[Tuple[str, Sequence[Tuple[str, str]]]]] = None,
) -> str:
    if not edges:
        if lang == "en":
            return "@startuml\nactor User\nUser -> System : flow not detected\n@enduml"
        return "@startuml\nactor User\nUser -> System : 未检测到可重建流程\n@enduml"

    lines: List[str] = ["@startuml"]

    participants: List[str] = []
    seen: Set[str] = set()

    def add_participant(name: str) -> None:
        if name and name not in seen:
            seen.add(name)
            participants.append(name)

    defs_idx = defs_by_qname or {}

    for q in entry_qnames or []:
        add_participant(resolve_source_owner(q))
    for src, dst in edges:
        add_participant(resolve_source_owner(src))
        add_participant(resolve_target_owner(dst, src, defs_idx))

    alias_by_name: Dict[str, str] = {}
    for idx, p in enumerate(participants, 1):
        alias = f"P{idx}"
        alias_by_name[p] = alias
        safe_label = p.replace('"', "'")
        lines.append(f'participant "{safe_label}" as {alias}')

    blocks = list(entry_blocks or [])
    if not blocks:
        blocks = [("", list(edges))]

    for entry, block_edges in blocks:
        if not block_edges:
            continue
        title = f"Entry: {entry}" if lang == "en" else f"入口函数: {entry}"
        lines.append(f"== {title} ==")
        for src, dst in block_edges:
            src_owner = resolve_source_owner(src)
            dst_owner = resolve_target_owner(dst, src, defs_idx)
            verb = "calls" if lang == "en" else "调用"
            src_alias = alias_by_name.get(src_owner)
            dst_alias = alias_by_name.get(dst_owner)
            if not src_alias or not dst_alias:
                continue
            lines.append(f"{src_alias} -> {dst_alias} : {short_call_name(src)}() {verb} {short_call_name(dst)}()")

    lines.append("@enduml")
    return "\n".join(lines)


def plantuml_sequence_diagrams_by_entry(
    lang: str,
    entry_blocks: Sequence[Tuple[str, Sequence[Tuple[str, str]]]],
    defs_by_qname: Optional[Dict[str, FunctionDef]] = None,
    entry_qnames: Optional[Sequence[str]] = None,
    fallback_edges: Optional[Sequence[Tuple[str, str]]] = None,
) -> List[Tuple[str, str]]:
    diagrams: List[Tuple[str, str]] = []
    for entry, block_edges in entry_blocks:
        puml = plantuml_sequence_diagram(
            list(block_edges),
            lang=lang,
            defs_by_qname=defs_by_qname,
            entry_qnames=[entry] if entry else [],
            entry_blocks=[(entry, list(block_edges))] if entry else None,
        )
        diagrams.append((entry or "(unknown)", puml))

    if diagrams:
        return diagrams

    if fallback_edges:
        puml = plantuml_sequence_diagram(
            list(fallback_edges),
            lang=lang,
            defs_by_qname=defs_by_qname,
            entry_qnames=list(entry_qnames or []),
            entry_blocks=None,
        )
        name = (entry_qnames or ["(auto)"])[0] if (entry_qnames or []) else "(auto)"
        return [(name, puml)]

    puml = plantuml_sequence_diagram([], lang=lang, defs_by_qname=defs_by_qname, entry_qnames=[], entry_blocks=None)
    return [("(none)" if lang == "en" else "(无)", puml)]


def render_file_list(files: Sequence[Path], base: Path) -> str:
    lines = [f"- `{to_rel(f, base)}`" for f in sorted(files, key=lambda p: to_rel(p, base))]
    return "\n".join(lines) if lines else "- (none)"


def _format_module_name(module: str, lang: str) -> str:
    if module == ".":
        return "root_files" if lang == "en" else "根目录文件"
    return module


def render_dependency_tree(
    files: Sequence[Path],
    deps: Sequence[Tuple[str, str, int]],
    base: Path,
    lang: str,
) -> str:
    module_file_count: Dict[str, int] = defaultdict(int)
    for f in files:
        module_file_count[detect_module(to_rel(f, base))] += 1

    module_deps: Dict[str, List[Tuple[str, int]]] = defaultdict(list)
    for src, dst, cnt in deps:
        module_deps[src].append((dst, cnt))

    modules = sorted(set(module_file_count) | set(module_deps), key=lambda x: (x != ".", x))
    root_name = base.name if base.name else "root"
    if base.is_file():
        root_name = base.stem
    if not modules:
        none_label = "(none)" if lang == "en" else "(无)"
        return f"{root_name}/\n└── {none_label}"

    lines: List[str] = [f"{root_name}/"]
    dep_prefix = "depends_on" if lang == "en" else "依赖"
    file_prefix = "files" if lang == "en" else "文件数"
    none_label = "(none)" if lang == "en" else "(无)"

    for idx, module in enumerate(modules):
        is_last = idx == len(modules) - 1
        branch = "└──" if is_last else "├──"
        child_prefix = "    " if is_last else "│   "
        module_label = _format_module_name(module, lang)
        lines.append(f"{branch} {module_label}/")
        lines.append(f"{child_prefix}├── {file_prefix}: {module_file_count.get(module, 0)}")

        deps_for_module = sorted(module_deps.get(module, []), key=lambda x: (-x[1], x[0]))
        if deps_for_module:
            dep_text = ", ".join(
                f"{_format_module_name(dst, lang)}({cnt})"
                for dst, cnt in deps_for_module
            )
        else:
            dep_text = none_label
        lines.append(f"{child_prefix}└── {dep_prefix}: {dep_text}")

    return "\n".join(lines)


def build_indegree_map(graph: Dict[str, List[str]]) -> Dict[str, int]:
    indegree: Dict[str, int] = defaultdict(int)
    for src, targets in graph.items():
        indegree.setdefault(src, 0)
        for dst in targets:
            if dst in graph:
                indegree[dst] += 1
    return indegree


def build_edge_maps(
    seq_edges: Sequence[Tuple[str, str]],
) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
    callers: Dict[str, List[str]] = defaultdict(list)
    callees: Dict[str, List[str]] = defaultdict(list)
    for src, dst in seq_edges:
        if src not in callees or dst not in callees[src]:
            callees[src].append(dst)
        if dst not in callers or src not in callers[dst]:
            callers[dst].append(src)
    return callers, callees


def score_key_function(
    f: FunctionDef,
    graph: Dict[str, List[str]],
    indegree: Dict[str, int],
    entry_set: Set[str],
    seq_node_set: Set[str],
) -> Tuple[int, int, int, str]:
    score = 0
    if f.qname in entry_set:
        score += 100
    if f.qname in seq_node_set:
        score += 40
    out_degree = len(graph.get(f.qname, []))
    in_degree = indegree.get(f.qname, 0)
    score += out_degree * 5 + in_degree * 2

    lname = short_func(f.qname).lower()
    if any(k in lname for k in ("init", "create", "build", "setup", "update", "parse", "load", "dispatch", "detect")):
        score += 8
    if any(k in lname for k in ("root", "rank", "graph", "comm", "channel", "socket", "buffer")):
        score += 4
    if owner_from_qname(f.qname) == "Global":
        score += 3
    return (score, out_degree, -f.start_line, f.qname)


def select_key_functions(
    functions: Sequence[FunctionDef],
    graph: Dict[str, List[str]],
    seq_edges: Sequence[Tuple[str, str]],
    entries: Sequence[str],
    limit: int = 10,
) -> List[FunctionDef]:
    defs_by_qname = index_functions(functions)
    indegree = build_indegree_map(graph)
    entry_set = set(entries)
    seq_node_set: Set[str] = set()
    for src, dst in seq_edges:
        if src in defs_by_qname:
            seq_node_set.add(src)
        if dst in defs_by_qname:
            seq_node_set.add(dst)

    ordered: List[FunctionDef] = []
    seen: Set[str] = set()

    def add(qname: str) -> None:
        f = defs_by_qname.get(qname)
        if f and f.qname not in seen:
            seen.add(f.qname)
            ordered.append(f)

    for qname in entries:
        add(qname)
    for src, dst in seq_edges:
        add(src)
        add(dst)

    if ordered:
        return ordered[:limit]

    ranked = sorted(
        functions,
        key=lambda f: score_key_function(f, graph, indegree, entry_set, seq_node_set),
        reverse=True,
    )
    for f in ranked:
        if len(ordered) >= limit:
            break
        if f.qname not in seen:
            seen.add(f.qname)
            ordered.append(f)

    return ordered[:limit]


def extract_function_source_lines(raw_text: str, start_line: int, max_scan_lines: int = 200) -> List[str]:
    if not raw_text or start_line <= 0:
        return []
    lines = raw_text.splitlines()
    if start_line > len(lines):
        return []

    start_idx = start_line - 1
    collected: List[str] = []
    found_open = False
    depth = 0
    end_reached = False

    for idx in range(start_idx, min(len(lines), start_idx + max_scan_lines)):
        line = lines[idx]
        collected.append(line.rstrip("\n"))
        for ch in line:
            if ch == "{":
                found_open = True
                depth += 1
            elif ch == "}" and found_open:
                depth -= 1
                if depth <= 0:
                    end_reached = True
                    break
        if end_reached:
            break

    return collected


def compact_code_snippet(lines: Sequence[str], max_lines: int = 16) -> str:
    compact: List[str] = []
    for line in lines:
        compact.append(line.rstrip())
    while compact and not compact[0].strip():
        compact.pop(0)
    while compact and not compact[-1].strip():
        compact.pop()
    if len(compact) > max_lines:
        compact = compact[:max_lines]
        compact.append("...")
    return "\n".join(compact)


def build_key_code_snippet(fdef: FunctionDef, raw_text: str, max_lines: int = 16) -> str:
    source_lines = extract_function_source_lines(raw_text, fdef.start_line)
    if not source_lines:
        return ""

    open_idx = 0
    for idx, line in enumerate(source_lines):
        if "{" in line:
            open_idx = idx
            break

    interesting: List[int] = list(range(0, min(open_idx + 1, len(source_lines))))
    call_names = {
        callee.split("::")[-1]
        for _, callee in fdef.call_sites[:6]
        if callee and callee.split("::")[-1]
    }
    control_pat = re.compile(r"\b(if|else|switch|case|for|while|return)\b")
    assign_pat = re.compile(r"(?<![=!<>])=(?!=)")
    signal_words = (
        "HCCLV2_FUNC_RUN",
        "devicePort",
        "currentStep",
        "Setup",
        "Update",
        "Init",
        "Connect",
        "Broadcast",
        "Parse",
        "Recv",
        "Send",
    )

    for idx, line in enumerate(source_lines[open_idx + 1 :], open_idx + 1):
        stripped = line.strip()
        if not stripped:
            continue
        if control_pat.search(stripped) or assign_pat.search(stripped):
            interesting.append(idx)
            continue
        if any(word in stripped for word in signal_words):
            interesting.append(idx)
            continue
        if any(f"{name}(" in stripped for name in call_names):
            interesting.append(idx)

    if len(interesting) <= open_idx + 1:
        for idx, line in enumerate(source_lines[open_idx + 1 :], open_idx + 1):
            if line.strip():
                interesting.append(idx)
            if len(interesting) >= min(len(source_lines), max_lines):
                break

    selected = sorted(set(i for i in interesting if 0 <= i < len(source_lines)))
    snippet_lines: List[str] = []
    prev: Optional[int] = None
    for idx in selected:
        if prev is not None and idx - prev > 1:
            snippet_lines.append("...")
        snippet_lines.append(source_lines[idx])
        prev = idx
        if len([x for x in snippet_lines if x != "..."]) >= max_lines:
            break

    return compact_code_snippet(snippet_lines, max_lines=max_lines)


def extract_assignment_targets(lines: Sequence[str], limit: int = 4) -> List[str]:
    assign_pat = re.compile(r"\b([A-Za-z_]\w*(?:\.[A-Za-z_]\w*|->\w+)*)\s*=(?!=)")
    targets: List[str] = []
    for line in lines:
        for m in assign_pat.finditer(line):
            target = m.group(1)
            if target not in targets:
                targets.append(target)
            if len(targets) >= limit:
                return targets
    return targets


def format_rel_location(file_name: str, start_line: int, base: Path) -> str:
    return f"{to_rel(Path(file_name), base)}:{start_line}"


def format_name_list(names: Sequence[str], lang: str) -> str:
    if not names:
        return "（无）" if lang == "zh" else "(none)"
    sep = "、" if lang == "zh" else ", "
    return sep.join(f"`{short_call_name(name)}`" for name in names)


def infer_key_interface_role(
    qname: str,
    graph: Dict[str, List[str]],
    callers: Dict[str, List[str]],
    entries: Set[str],
    lang: str,
) -> str:
    downstream = len(graph.get(qname, []))
    upstream = len(callers.get(qname, []))
    if qname in entries:
        return "主入口接口" if lang == "zh" else "Primary entry interface"
    if downstream > 1:
        return "关键分支接口" if lang == "zh" else "Key branch interface"
    if upstream > 0 and downstream > 0:
        return "关键中间接口" if lang == "zh" else "Key intermediate interface"
    if downstream > 0:
        return "关键调度接口" if lang == "zh" else "Key dispatch interface"
    return "关键执行接口" if lang == "zh" else "Key execution interface"


def infer_key_code_reason(
    fdef: FunctionDef,
    entries: Set[str],
    source_lines: Sequence[str],
    graph: Dict[str, List[str]],
    lang: str,
) -> str:
    joined = "\n".join(source_lines)
    assigns = extract_assignment_targets(source_lines)
    if fdef.qname in entries:
        return "作为主入口代码，决定整体主流程起点。" if lang == "zh" else "Acts as the primary entry code path."
    if re.search(r"\b(if|switch|case|while|for)\b", joined):
        return "包含关键分支或流程控制代码，决定后续调用路径。" if lang == "zh" else "Contains critical branching/control logic."
    if assigns:
        target_text = "、".join(f"`{x}`" for x in assigns[:3]) if lang == "zh" else ", ".join(f"`{x}`" for x in assigns[:3])
        return (
            f"负责更新关键状态或字段：{target_text}。"
            if lang == "zh"
            else f"Updates key state/fields: {target_text}."
        )
    if graph.get(fdef.qname):
        target_text = format_name_list(graph[fdef.qname][:3], lang)
        return (
            f"负责衔接关键下游调用：{target_text}。"
            if lang == "zh"
            else f"Bridges critical downstream calls: {target_text}."
        )
    return "位于主调用链上。" if lang == "zh" else "Located on the main call chain."


def infer_key_code_effect(
    fdef: FunctionDef,
    source_lines: Sequence[str],
    downstream: Sequence[str],
    lang: str,
) -> str:
    assigns = extract_assignment_targets(source_lines)
    parts: List[str] = []
    if downstream:
        if lang == "zh":
            parts.append(f"下游调用：{format_name_list(downstream[:4], lang)}")
        else:
            parts.append(f"Downstream calls: {format_name_list(downstream[:4], lang)}")
    if assigns:
        if lang == "zh":
            parts.append("状态更新：" + "、".join(f"`{x}`" for x in assigns[:4]))
        else:
            parts.append("State updates: " + ", ".join(f"`{x}`" for x in assigns[:4]))
    if parts:
        return "；".join(parts) if lang == "zh" else "; ".join(parts)
    return "影响当前接口的执行结果。" if lang == "zh" else "Affects the execution result of this interface."


def render_key_interfaces(
    functions: Sequence[FunctionDef],
    graph: Dict[str, List[str]],
    seq_edges: Sequence[Tuple[str, str]],
    entries: Sequence[str],
    lang: str,
    base: Path,
    raw_by_file: Dict[str, str],
    leading_comments_by_file: Dict[str, Dict[int, str]],
    callback_typedefs: Dict[str, CallbackTypeDef],
    max_items: int = 10,
) -> str:
    key_defs = select_key_functions(functions, graph, seq_edges, entries, limit=max_items)
    callers, callees = build_edge_maps(seq_edges)
    entry_set = set(entries)
    defs_by_qname = index_functions(functions)

    lines: List[str] = []
    for fdef in key_defs:
        upstream = callers.get(fdef.qname, [])
        downstream = callees.get(fdef.qname, graph.get(fdef.qname, []))
        comment = find_leading_comment_for_line(fdef.file, fdef.start_line, leading_comments_by_file)
        desc = comment_or_fallback(
            comment,
            infer_method_description(owner_from_qname(fdef.qname), short_func(fdef.qname), fdef, lang),
        )
        role = infer_key_interface_role(fdef.qname, graph, callers, entry_set, lang)
        location = format_function_location(fdef, raw_by_file, base)
        internal_location = infer_internal_impl_location(fdef, graph, defs_by_qname, raw_by_file, base)
        status_codes = extract_return_codes_from_source(fdef, raw_by_file.get(fdef.file, ""))
        display_sig = fdef.decl_signature or fdef.signature
        callback_section = render_callback_section(fdef.args, callback_typedefs, lang)
        lines.append(f"##### `{display_sig}`")
        if lang == "zh":
            lines.append("函数原型")
            lines.append("")
            lines.append(f"`{display_sig}`")
            lines.append("")
            lines.append("参数说明")
            lines.append("")
            lines.append(render_param_table(fdef.args, lang))
            lines.append("")
            lines.append("返回值")
            lines.append("")
            lines.append(render_return_table(fdef.return_type, short_func(fdef.qname), owner_from_qname(fdef.qname), lang, status_codes=status_codes))
            lines.append("")
            lines.append("实现位置")
            lines.append("")
            lines.append(f"- 源码位置：`{location}`")
            if internal_location and internal_location != location:
                lines.append(f"- 内部实现：`{internal_location}`")
            lines.append("")
            if callback_section:
                lines.append(callback_section)
                lines.append("")
            lines.append("接口作用")
            lines.append("")
            lines.append(f"- 类型：{role}")
            lines.append(f"- 作用：{desc}")
            lines.append("")
            lines.append("调用关系")
            lines.append("")
            lines.append(f"- 上游接口：{format_name_list(upstream[:4], lang)}")
            lines.append(f"- 下游接口：{format_name_list(downstream[:4], lang)}")
        else:
            lines.append("Function Prototype")
            lines.append("")
            lines.append(f"`{display_sig}`")
            lines.append("")
            lines.append("Parameter Details")
            lines.append("")
            lines.append(render_param_table(fdef.args, lang))
            lines.append("")
            lines.append("Return Value")
            lines.append("")
            lines.append(render_return_table(fdef.return_type, short_func(fdef.qname), owner_from_qname(fdef.qname), lang, status_codes=status_codes))
            lines.append("")
            lines.append("Implementation Location")
            lines.append("")
            lines.append(f"- Source: `{location}`")
            if internal_location and internal_location != location:
                lines.append(f"- Internal Implementation: `{internal_location}`")
            lines.append("")
            if callback_section:
                lines.append(callback_section)
                lines.append("")
            lines.append("Interface Role")
            lines.append("")
            lines.append(f"- Type: {role}")
            lines.append(f"- Purpose: {desc}")
            lines.append("")
            lines.append("Call Relationships")
            lines.append("")
            lines.append(f"- Upstream interfaces: {format_name_list(upstream[:4], lang)}")
            lines.append(f"- Downstream interfaces: {format_name_list(downstream[:4], lang)}")
        lines.append("")

    if lines:
        return "\n".join(lines).rstrip()
    return "未识别到关键接口。" if lang == "zh" else "No key interfaces were identified."


def render_key_code_details(
    functions: Sequence[FunctionDef],
    graph: Dict[str, List[str]],
    seq_edges: Sequence[Tuple[str, str]],
    entries: Sequence[str],
    lang: str,
    base: Path,
    raw_by_file: Dict[str, str],
    max_items: int = 8,
) -> str:
    key_defs = select_key_functions(functions, graph, seq_edges, entries, limit=max_items)
    _, callees = build_edge_maps(seq_edges)
    entry_set = set(entries)

    lines: List[str] = []
    for fdef in key_defs:
        raw = raw_by_file.get(fdef.file, "")
        source_lines = extract_function_source_lines(raw, fdef.start_line)
        snippet = build_key_code_snippet(fdef, raw)
        location = format_rel_location(fdef.file, fdef.start_line, base)
        reason = infer_key_code_reason(fdef, entry_set, source_lines, graph, lang)
        effect = infer_key_code_effect(fdef, source_lines, callees.get(fdef.qname, graph.get(fdef.qname, [])), lang)
        lines.append(f"##### `{fdef.qname}`")
        if lang == "zh":
            lines.append(f"- 位置：`{location}`")
            lines.append(f"- 关键性：{reason}")
            lines.append(f"- 流程影响：{effect}")
            lines.append("代码片段：")
        else:
            lines.append(f"- Location: `{location}`")
            lines.append(f"- Why it matters: {reason}")
            lines.append(f"- Flow impact: {effect}")
            lines.append("Code snippet:")
        if snippet:
            lines.append(f"```cpp\n{snippet}\n```")
        else:
            lines.append("```cpp\n// source snippet unavailable\n```")
        lines.append("")

    if lines:
        return "\n".join(lines).rstrip()
    return "未识别到关键代码。" if lang == "zh" else "No key code blocks were identified."


def render_markdown(
    classes: Dict[str, CppClass],
    functions: List[FunctionDef],
    graph: Dict[str, List[str]],
    class_puml: str,
    seq_diagrams: Sequence[Tuple[str, str]],
    seq_edges: List[Tuple[str, str]],
    lang: str,
    files: Sequence[Path],
    base: Path,
    deps: Sequence[Tuple[str, str, int]],
    focus: str,
    entries: Sequence[str],
    raw_by_file: Dict[str, str],
    leading_comments_by_file: Dict[str, Dict[int, str]],
) -> str:
    callback_typedefs = build_callback_typedef_map(raw_by_file)
    key_interfaces = render_key_interfaces(
        functions=functions,
        graph=graph,
        seq_edges=seq_edges,
        entries=entries,
        lang=lang,
        base=base,
        raw_by_file=raw_by_file,
        leading_comments_by_file=leading_comments_by_file,
        callback_typedefs=callback_typedefs,
    )
    key_code_details = render_key_code_details(
        functions=functions,
        graph=graph,
        seq_edges=seq_edges,
        entries=entries,
        lang=lang,
        base=base,
        raw_by_file=raw_by_file,
    )
    file_list = render_file_list(files, base)
    dep_tree = render_dependency_tree(files=files, deps=deps, base=base, lang=lang)

    if lang == "en":
        seq_blocks_md = []
        for idx, (entry, puml) in enumerate(seq_diagrams, 1):
            seq_blocks_md.append(
                f"### 2.{idx} Interface: `{entry}`\n```plantuml\n{puml}\n```"
            )
        seq_md = "\n\n".join(seq_blocks_md) if seq_blocks_md else "No sequence diagram."
    else:
        seq_blocks_md = []
        for idx, (entry, puml) in enumerate(seq_diagrams, 1):
            seq_blocks_md.append(
                f"### 2.{idx} 接口：`{entry}`\n```plantuml\n{puml}\n```"
            )
        seq_md = "\n\n".join(seq_blocks_md) if seq_blocks_md else "未生成时序图。"

    if lang == "en":
        return f"""# C/C++ Code Analysis Document

## 1. Class Diagram
```plantuml
{class_puml}
```

## 2. Sequence Diagrams
{seq_md}

## 3. Key Interfaces
{key_interfaces}

## 4. Key Code
{key_code_details}

## 5. Code Explanation
### 5.1 Structure Description
- Focus API: `{focus or "(auto entry)"}`
- Main classes/structs are presented in the class diagram.
- Key interfaces and key code are listed in Sections 3 and 4.

### 5.2 Call Flow Description
- Sequence flow is reconstructed from function-body call tokens.
- Recursive expansion is applied when focus APIs are specified.
- For scenario-specific analysis, critical branches and state updates should be interpreted together with Section 4.

## 6. Appendix
### 6.1 File List
{file_list}

### 6.2 Dependency Relationships
```text
{dep_tree}
```
"""

    return f"""# C/C++ 代码分析文档

## 1. 类图
```plantuml
{class_puml}
```

## 2. 时序图
{seq_md}

## 3. 关键接口说明
{key_interfaces}

## 4. 关键代码说明
{key_code_details}

## 5. 代码流程说明
### 5.1 结构说明
- 当前聚焦接口：`{focus or "(自动入口)"}`
- 主要类/结构体关系通过第 1 节类图展示。
- 关键接口与关键代码分别通过第 3、4 节展示。

### 5.2 调用流程说明
- 时序流程基于函数体调用标记重建。
- 指定聚焦接口时，会递归展开对应调用链。
- 场景限定分析时，应结合第 4 节中的关键分支、关键字段更新和关键调用代码理解主流程。

## 6. 附录
### 6.1 文件列表
{file_list}

### 6.2 依赖关系
```text
{dep_tree}
```
"""


def default_output_filename(target: Path) -> str:
    name = target.stem if target.is_file() else target.name
    safe = re.sub(r"[^A-Za-z0-9_\-]", "_", name)
    return f"code_analysis_{safe}.md"


def resolve_output_path(target: Path, output_arg: str) -> Path:
    default_name = default_output_filename(target)
    if not output_arg:
        return Path.cwd() / default_name

    out = Path(output_arg).expanduser()
    is_dir_like = output_arg.endswith(("/", "\\")) or (out.exists() and out.is_dir()) or out.suffix == ""
    if is_dir_like:
        out.mkdir(parents=True, exist_ok=True)
        return out / default_name

    out.parent.mkdir(parents=True, exist_ok=True)
    return out


def find_project_root(start: Path) -> Path:
    cur = start.resolve()
    cmake_candidate: Optional[Path] = None
    for cand in [cur, *cur.parents]:
        if (cand / ".git").exists() or (cand / ".repo").exists():
            return cand
        if cmake_candidate is None and (cand / "CMakeLists.txt").exists():
            cmake_candidate = cand
    if cmake_candidate is not None:
        return cmake_candidate
    return cur


def is_core_noise_symbol(name: str) -> bool:
    n = short_call_name(name).strip()
    if not n:
        return True
    if re.match(
        r"^(HCCL_|RPT_|CHECK_|CHK_|LOG_|UNLIKELY|LIKELY|ASSERT|TRACE|printf|fprintf|snprintf|memcpy|memset|strcpy|strlen|memcmp|memmove)\w*$",
        n,
        flags=re.I,
    ):
        return True
    noisy = {
        "describe",
        "c_str",
        "size",
        "empty",
        "begin",
        "end",
        "cbegin",
        "cend",
        "data",
        "find",
        "at",
        "count",
        "insert",
        "erase",
        "clear",
        "push_back",
        "emplace_back",
        "emplace",
        "push",
        "pop",
        "reserve",
        "resize",
        "front",
        "back",
        "lock",
        "unlock",
        "str",
        "getidentifier",
        "stringformat",
        "endpointdescinit",
    }
    return n.lower() in noisy


def is_core_owner_hint(owner_hint: str) -> bool:
    if not owner_hint:
        return True
    if owner_hint == INTERFACE_HINT:
        return True
    low = owner_hint.lower()
    if low.startswith("std") or low in {
        "string",
        "vector",
        "map",
        "set",
        "list",
        "deque",
        "array",
        "pair",
        "tuple",
        "mutex",
        "lock_guard",
    }:
        return False
    if is_interface_like_owner(owner_hint) or is_impl_like_owner(owner_hint):
        return True
    if owner_hint[0].isupper():
        return True
    return any(key in low for key in ("graph", "manager", "service", "controller", "adapter", "engine", "comm"))


def owner_matches_hint(owner: str, owner_hint: str) -> bool:
    if not owner_hint:
        return False
    if owner_hint == INTERFACE_HINT:
        return is_interface_like_owner(owner) or is_impl_like_owner(owner)
    return owner == owner_hint or owner.startswith(owner_hint)


def analyze(
    target: Path,
    max_classes: int,
    max_methods: int,
    max_seq_steps: int,
    max_recursion_depth: int,
    lang: str,
    focus: str,
    include_third_party: bool,
    extra_excludes: Set[str],
) -> str:
    classes: Dict[str, CppClass] = {}
    functions: List[FunctionDef] = []
    raw_by_file: Dict[str, str] = {}
    leading_comments_by_file: Dict[str, Dict[int, str]] = {}

    files = sorted(list(iter_cpp_files(target, include_third_party=include_third_party, extra_excludes=extra_excludes)))
    if not files:
        raise SystemExit(f"No C/C++ source files found under input: {target}")

    scope_root = find_project_root(target.parent) if target.is_file() else target
    base = scope_root if target.is_file() else target
    includes_by_rel: Dict[str, List[str]] = {}
    parsed_files: Set[Path] = set()

    def ingest_file(path: Path, raw: Optional[str] = None, stripped: Optional[str] = None) -> None:
        if path in parsed_files:
            return
        txt = raw if raw is not None else path.read_text(encoding="utf-8", errors="ignore")
        st = stripped if stripped is not None else strip_comments(txt)
        file_key = str(path)
        raw_by_file[file_key] = txt
        leading_comments_by_file[file_key] = build_leading_comment_map(txt)

        classes.update(parse_classes(path, st, max_methods=max_methods))
        functions.extend(parse_function_definitions(path, st))
        includes_by_rel[to_rel(path, base)] = extract_includes(txt)
        parsed_files.add(path)

    for path in files:
        ingest_file(path)

    # Default cross-file drill-down for single-file mode:
    # expand only along core call-chain symbols to avoid over-expansion.
    if target.is_file():
        scope_files = sorted(
            list(iter_cpp_files(scope_root, include_third_party=include_third_party, extra_excludes=extra_excludes))
        )

        max_rounds = 5
        max_new_files_total = 80
        added_total = 0

        for _ in range(max_rounds):
            graph_tmp = resolve_call_targets(functions)
            defs_tmp = index_functions(functions)
            entries_tmp = resolve_focus_entries(functions, focus)
            if not entries_tmp:
                entries_tmp = auto_detect_entries(functions, graph_tmp, target=target, max_entries=3)
            if not entries_tmp:
                entry_tmp = choose_entry(graph_tmp)
                entries_tmp = [entry_tmp] if entry_tmp else []

            seq_edges_tmp, _ = build_recursive_sequence_edges(
                graph_tmp,
                entries=entries_tmp,
                max_steps=max_seq_steps,
                max_depth=max_recursion_depth,
            )

            known_names = {f.name for f in functions}
            wanted: Set[Tuple[str, str]] = set()  # (owner_hint, method_name)
            for src, dst in seq_edges_tmp:
                if dst in graph_tmp:
                    continue
                s = short_call_name(dst)
                if not s or is_core_noise_symbol(s):
                    continue
                if len(s) < 3:
                    continue
                owner_hint = ""
                if "." in dst:
                    obj = dst.split(".", 1)[0]
                    src_def = defs_tmp.get(src)
                    if src_def:
                        owner_hint = type_to_owner_label(src_def.var_types.get(obj, ""))
                    if not owner_hint and "impl" in obj.lower():
                        owner_hint = INTERFACE_HINT
                if owner_hint and not is_core_owner_hint(owner_hint):
                    continue
                if s in known_names:
                    if not owner_hint:
                        continue
                    if any(owner_matches_hint(owner_from_qname(f.qname), owner_hint) and f.name == s for f in functions):
                        continue
                wanted.add((owner_hint, s))

            if not wanted:
                # Bootstrap from header declarations when the input file has no definitions.
                target_raw = raw_by_file.get(str(target), "")
                if target_raw:
                    decl_names = extract_declared_function_names(strip_comments(target_raw))
                    for sym in decl_names:
                        if (sym.startswith("Hccl") or "RankGraph" in sym) and not is_core_noise_symbol(sym):
                            wanted.add(("", sym))
                    if not wanted:
                        for sym in decl_names[:24]:
                            if not is_core_noise_symbol(sym):
                                wanted.add(("", sym))

            if not wanted:
                break

            new_batch: List[Tuple[Path, str, str]] = []
            symbol_set = {s for _, s in wanted}
            generic_symbols = {s for owner_hint, s in wanted if not owner_hint}
            wanted_by_symbol: Dict[str, Set[str]] = defaultdict(set)
            for owner_hint, sym in wanted:
                if owner_hint:
                    wanted_by_symbol[sym].add(owner_hint)
            has_owner_specific = bool(wanted_by_symbol)
            wants_interface_owner = any(prefers_interface_owner(owner_hint) for owner_hint, _ in wanted if owner_hint)

            missing_owner_hints = {
                owner_hint
                for owner_hint, _ in wanted
                if owner_hint and not any(owner_matches_hint(owner_from_qname(f.qname), owner_hint) for f in functions)
            }
            pinned_paths: Set[Path] = set()
            for owner_hint in sorted(missing_owner_hints):
                if not prefers_interface_owner(owner_hint):
                    continue
                for p in scope_files:
                    if p in parsed_files or p in pinned_paths:
                        continue
                    p_low = str(p).replace("\\", "/").lower()
                    if "/interface/" not in p_low and "_interface." not in p_low:
                        continue
                    raw = p.read_text(encoding="utf-8", errors="ignore")
                    stripped = strip_comments(raw)
                    if not any(sym in stripped for sym in symbol_set):
                        continue
                    defs = parse_function_definitions(p, stripped)
                    if any(d.name in symbol_set and owner_matches_hint(owner_from_qname(d.qname), owner_hint) for d in defs):
                        new_batch.append((p, raw, stripped))
                        pinned_paths.add(p)
                        break

            scored_candidates: List[Tuple[Tuple[int, int, int, int], Path, str, str]] = []
            for p in scope_files:
                if p in parsed_files or p in pinned_paths:
                    continue
                raw = p.read_text(encoding="utf-8", errors="ignore")
                stripped = strip_comments(raw)
                if not any(sym in stripped for sym in symbol_set):
                    continue
                defs = parse_function_definitions(p, stripped)
                if not defs:
                    continue

                symbol_hits: Set[str] = set()
                owner_exact_hits = 0
                owner_prefix_hits = 0
                iface_owner_hits = 0
                generic_hits = 0
                for d in defs:
                    sym = d.name
                    if sym not in symbol_set:
                        continue
                    symbol_hits.add(sym)
                    owner = owner_from_qname(d.qname)
                    if sym in generic_symbols:
                        generic_hits += 1
                    for owner_hint in wanted_by_symbol.get(sym, set()):
                        if owner == owner_hint:
                            owner_exact_hits += 1
                        elif owner.startswith(owner_hint):
                            owner_prefix_hits += 1
                        elif owner_hint.startswith("I") and owner.startswith("I"):
                            iface_owner_hits += 1

                if not symbol_hits:
                    continue
                if has_owner_specific and (owner_exact_hits + owner_prefix_hits + iface_owner_hits) <= 0:
                    continue
                if (owner_exact_hits + owner_prefix_hits + iface_owner_hits + generic_hits) <= 0:
                    continue

                p_low = str(p).replace("\\", "/").lower()
                path_bonus = 0
                if "rank_graph_v2" in p_low:
                    path_bonus += 8
                if "rank_graph" in p_low:
                    path_bonus += 3
                if wants_interface_owner and ("/interface/" in p_low or "_interface." in p_low):
                    path_bonus += 10
                if target.name.lower() in p_low:
                    path_bonus += 2

                score = (
                    owner_exact_hits * 12
                    + owner_prefix_hits * 8
                    + iface_owner_hits * 6
                    + generic_hits * (1 if has_owner_specific else 4)
                    + len(symbol_hits) * 3
                    + path_bonus,
                    owner_exact_hits + owner_prefix_hits + iface_owner_hits,
                    len(symbol_hits),
                    -len(p_low),
                )
                scored_candidates.append((score, p, raw, stripped))

            scored_candidates.sort(key=lambda x: x[0], reverse=True)
            remaining_slots = max(0, 24 - len(new_batch))
            for _, p, raw, stripped in scored_candidates[:remaining_slots]:
                new_batch.append((p, raw, stripped))

            if not new_batch:
                break

            for p, raw, stripped in new_batch:
                ingest_file(p, raw=raw, stripped=stripped)
                added_total += 1
                if added_total >= max_new_files_total:
                    break
            if added_total >= max_new_files_total:
                break

    graph = resolve_call_targets(functions)
    entries = resolve_focus_entries(functions, focus)
    if not entries:
        entries = auto_detect_entries(functions, graph, target=target, max_entries=3)
    if not entries:
        entry = choose_entry(graph)
        entries = [entry] if entry else []

    seq_edges, seq_blocks = build_recursive_sequence_edges(
        graph,
        entries=entries,
        max_steps=max_seq_steps,
        max_depth=max_recursion_depth,
    )

    defs_by_qname = index_functions(functions)
    class_puml = plantuml_class_diagram(
        classes,
        functions=functions,
        seq_edges=seq_edges,
        max_classes=max_classes,
        max_methods=max_methods,
        lang=lang,
        focus_entries=entries,
    )
    seq_diagrams = plantuml_sequence_diagrams_by_entry(
        lang=lang,
        entry_blocks=seq_blocks,
        defs_by_qname=defs_by_qname,
        entry_qnames=entries,
        fallback_edges=seq_edges,
    )
    analyzed_files = sorted(parsed_files)
    deps = build_module_dependencies(analyzed_files, includes_by_rel, base)

    return render_markdown(
        classes=classes,
        functions=functions,
        graph=graph,
        class_puml=class_puml,
        seq_diagrams=seq_diagrams,
        seq_edges=seq_edges,
        lang=lang,
        files=analyzed_files,
        base=base,
        deps=deps,
        focus=focus if focus.strip() else ", ".join(entries),
        entries=entries,
        raw_by_file=raw_by_file,
        leading_comments_by_file=leading_comments_by_file,
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate C/C++ class and sequence analysis markdown.")
    parser.add_argument("--root", required=True, help="Input file or directory path")
    parser.add_argument("-o", "--output", default="", help="Output markdown file path or output directory")
    parser.add_argument("--lang", choices=("zh", "en"), default="zh", help="Output markdown language")
    parser.add_argument("--focus", default="", help="Focus API/function names (comma-separated), recursive expansion")
    parser.add_argument("--max-recursion-depth", type=int, default=6, help="Maximum recursive depth for focus expansion")
    parser.add_argument("--max-classes", type=int, default=40, help="Maximum class count in class diagram")
    parser.add_argument("--max-methods", type=int, default=8, help="Maximum methods/members per class")
    parser.add_argument("--max-seq-steps", type=int, default=72, help="Maximum sequence interactions")
    parser.add_argument("--include-third-party", action="store_true", help="Include third-party/build directories")
    parser.add_argument("--exclude-dirs", default="", help="Extra excluded directory names, comma-separated")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    target = Path(args.root).resolve()
    if not target.exists():
        raise SystemExit(f"Invalid --root path: {target}")

    extra_excludes = {x.strip().lower() for x in args.exclude_dirs.split(",") if x.strip()}

    content = analyze(
        target=target,
        max_classes=args.max_classes,
        max_methods=args.max_methods,
        max_seq_steps=args.max_seq_steps,
        max_recursion_depth=args.max_recursion_depth,
        lang=args.lang,
        focus=args.focus,
        include_third_party=args.include_third_party,
        extra_excludes=extra_excludes,
    )

    output_path = resolve_output_path(target, args.output).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")
    print(f"Report generated: {output_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
