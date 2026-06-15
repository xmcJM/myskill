#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable

SOURCE_SUFFIXES = {
    ".h",
    ".hh",
    ".hpp",
    ".hxx",
    ".c",
    ".cc",
    ".cpp",
    ".cxx",
    ".ipp",
    ".inl",
}
SKIP_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".idea",
    ".vscode",
    "build",
    "cmake-build-debug",
    "cmake-build-release",
    "out",
    "dist",
    "vendor",
    "external",
    "third_party",
    "third-party",
    "Third_Party",
    "__pycache__",
}
BAD_PREFIXES = {
    "if",
    "for",
    "while",
    "switch",
    "return",
    "typedef",
    "using",
    "template",
    "class",
    "struct",
    "namespace",
    "catch",
}
CALL_KEYWORDS = BAD_PREFIXES | {
    "sizeof",
    "alignof",
    "decltype",
    "static_cast",
    "reinterpret_cast",
    "const_cast",
    "dynamic_cast",
    "new",
    "delete",
}
PARAM_NAME_RE = re.compile(r"([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*$")


@dataclass
class SourceRef:
    kind: str
    path: str
    line: int


@dataclass
class ParamDoc:
    name: str
    decl: str
    direction: str
    description: str
    constraint_hint: str


@dataclass
class FunctionDoc:
    name: str
    prototype: str
    summary: str
    params: list[ParamDoc] = field(default_factory=list)
    return_desc: str = ""
    interface_limits: list[str] = field(default_factory=list)
    process_clues: list[str] = field(default_factory=list)
    sources: list[SourceRef] = field(default_factory=list)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Extract a first-pass interface documentation skeleton from C/C++ files."
    )
    parser.add_argument("paths", nargs="+", help="Files or directories to inspect")
    parser.add_argument(
        "--function",
        help="Regex used to filter function names",
    )
    parser.add_argument(
        "--format",
        choices={"markdown", "json"},
        default="markdown",
        help="Output format",
    )
    return parser.parse_args()


def load_text(path: Path) -> str:
    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError:
            continue
    return path.read_text(encoding="utf-8", errors="replace")


def iter_source_files(entries: Iterable[str]) -> list[Path]:
    files: list[Path] = []
    for raw in entries:
        path = Path(raw)
        if not path.exists():
            continue
        if path.is_file() and path.suffix in SOURCE_SUFFIXES:
            files.append(path)
            continue
        if not path.is_dir():
            continue
        for child in sorted(path.rglob("*")):
            if child.is_dir() and child.name in SKIP_DIRS:
                continue
            if child.is_file() and child.suffix in SOURCE_SUFFIXES and not any(
                part in SKIP_DIRS for part in child.parts
            ):
                files.append(child)
    return files


def strip_line_comment(line: str) -> str:
    in_single = False
    in_double = False
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
            continue
        if char == "\\" and (in_single or in_double):
            escaped = True
            continue
        if char == "'" and not in_double:
            in_single = not in_single
            continue
        if char == '"' and not in_single:
            in_double = not in_double
            continue
        if not in_single and not in_double and line[index : index + 2] == "//":
            return line[:index]
    return line


def normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def clean_prototype(text: str) -> str:
    text = normalize_space(text)
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    text = re.sub(r"\s+,", ",", text)
    text = re.sub(r",\s*", ", ", text)
    return text.strip()


def split_params(params: str) -> list[str]:
    if not params or params.strip() == "void":
        return []
    items: list[str] = []
    start = 0
    depth = 0
    for index, char in enumerate(params):
        if char == "(":
            depth += 1
        elif char == ")":
            depth = max(depth - 1, 0)
        elif char == "," and depth == 0:
            items.append(params[start:index].strip())
            start = index + 1
    tail = params[start:].strip()
    if tail:
        items.append(tail)
    return items


def extract_param_name(param_decl: str) -> str:
    stripped = param_decl.split("=")[0].strip()
    if stripped == "...":
        return "..."
    match = PARAM_NAME_RE.search(stripped)
    if match:
        return match.group(1)
    token = stripped.split()[-1] if stripped.split() else "param"
    return token.strip("*&")


def guess_direction(decl: str, explicit: str) -> str:
    if explicit:
        return explicit
    if "*" in decl or "&" in decl or "[" in decl:
        return "输入" if "const" in decl else "输入/输出"
    return "输入"


def infer_constraint_hint(name: str, decl: str, direction: str) -> str:
    hints: list[str] = []
    lowered = name.lower()
    lowered_decl = decl.lower()
    if "*" in decl or "&" in decl or "[" in decl:
        if direction in {"输出", "输入/输出"}:
            hints.append("确认非空、可写范围以及由谁分配或释放")
        else:
            hints.append("确认非空、可访问范围和生命周期")
    if re.search(r"(len|size|count|num|capacity|length|bytes?)", lowered):
        hints.append("确认取值范围、单位以及与缓冲区长度的对应关系")
    if re.search(r"(timeout|time_out|time|ms|usec|msec)", lowered):
        hints.append("确认时间单位、上限以及 0 值语义")
    if re.search(r"(idx|index|rank|id|offset)", lowered):
        hints.append("确认合法范围和越界处理")
    if re.search(r"(handle|thread|stream|comm|ctx|context)", lowered) or "handle" in lowered_decl:
        hints.append("确认句柄是否需要预初始化、是否绑定线程或上下文")
    if re.search(r"(mode|type|op|protocol|kind|flag)", lowered):
        hints.append("确认允许枚举值、保留值和默认行为")
    if direction in {"输出", "输入/输出"}:
        hints.append("确认失败返回后该输出值是否仍然有效")
    return "；".join(dict.fromkeys(hints)) or "待结合实现补充非空、范围、状态和生命周期约束"


def find_matching_paren(text: str, open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def parse_signature(statement: str) -> tuple[str, str, list[str]] | None:
    compact = normalize_space(statement)
    if not compact:
        return None
    ender = compact[-1]
    if ender not in {";", "{"}:
        return None
    head = compact[:-1].strip()
    if not head or any(head.startswith(prefix + " ") for prefix in BAD_PREFIXES):
        return None
    open_index = head.find("(")
    if open_index < 0:
        return None
    close_index = find_matching_paren(head, open_index)
    if close_index < 0:
        return None
    before = head[:open_index].strip()
    params = head[open_index + 1 : close_index].strip()
    if not before or "=" in before:
        return None
    tokens = before.split()
    if len(tokens) < 2:
        return None
    raw_name = tokens[-1].strip("*&")
    if "::" in raw_name:
        raw_name = raw_name.split("::")[-1]
    if raw_name == "operator" or not re.fullmatch(r"~?[A-Za-z_]\w*", raw_name):
        return None
    return raw_name, clean_prototype(head), split_params(params)


def find_comment_block(lines: list[str], start_line: int) -> str:
    index = start_line - 2
    while index >= 0 and not lines[index].strip():
        index -= 1
    if index < 0:
        return ""
    if lines[index].lstrip().startswith("///") or lines[index].lstrip().startswith("//!"):
        block: list[str] = []
        while index >= 0 and (
            lines[index].lstrip().startswith("///") or lines[index].lstrip().startswith("//!")
        ):
            block.append(lines[index])
            index -= 1
        return "\n".join(reversed(block))
    if "*/" not in lines[index]:
        return ""
    block: list[str] = []
    while index >= 0:
        block.append(lines[index])
        if "/**" in lines[index] or "/*!" in lines[index]:
            return "\n".join(reversed(block))
        if "/*" in lines[index]:
            return ""
        index -= 1
    return ""


def clean_comment_line(line: str) -> str:
    stripped = line.strip()
    if stripped in {"/*", "/**", "/*!", "*/"}:
        return ""
    stripped = re.sub(r"^/\*\*!?\s*", "", stripped)
    stripped = re.sub(r"^\s*\*\s?", "", stripped)
    stripped = re.sub(r"^\s*///\s?", "", stripped)
    stripped = re.sub(r"^\s*//!\s?", "", stripped)
    stripped = re.sub(r"\s*\*/$", "", stripped)
    return stripped.strip()


def parse_comment_block(raw_comment: str) -> dict[str, object]:
    result = {
        "brief": "",
        "params": {},
        "return": "",
        "notes": [],
        "warnings": [],
    }
    if not raw_comment:
        return result
    current_key: tuple[str, str] | None = None
    brief_lines: list[str] = []
    for raw_line in raw_comment.splitlines():
        line = clean_comment_line(raw_line)
        if not line:
            continue
        param_match = re.match(r"@param(?:\[(in|out|inout)\])?\s+([A-Za-z_]\w*)\s*(.*)", line)
        if param_match:
            direction_map = {"in": "输入", "out": "输出", "inout": "输入/输出"}
            direction = direction_map.get(param_match.group(1) or "", "")
            name = param_match.group(2)
            desc = param_match.group(3).strip()
            result["params"][name] = {"direction": direction, "description": desc}
            current_key = ("param", name)
            continue
        for tag, field_name in (("@brief", "brief"), ("@return", "return"), ("@note", "notes"), ("@warning", "warnings")):
            if line.startswith(tag):
                content = line[len(tag) :].strip()
                if field_name in {"notes", "warnings"}:
                    result[field_name].append(content)
                else:
                    result[field_name] = content
                current_key = (field_name, "")
                break
        else:
            if line.startswith("WARNING:") or "重要约束" in line:
                result["warnings"].append(line)
                current_key = ("warnings", "")
            elif current_key == ("brief", ""):
                result["brief"] = normalize_space(f"{result['brief']} {line}")
            elif current_key == ("return", ""):
                result["return"] = normalize_space(f"{result['return']} {line}")
            elif current_key and current_key[0] == "param":
                entry = result["params"][current_key[1]]
                entry["description"] = normalize_space(f"{entry['description']} {line}")
            elif current_key == ("notes", ""):
                result["notes"][-1] = normalize_space(f"{result['notes'][-1]} {line}")
            elif current_key == ("warnings", ""):
                result["warnings"][-1] = normalize_space(f"{result['warnings'][-1]} {line}")
            else:
                brief_lines.append(line)
    if not result["brief"] and brief_lines:
        result["brief"] = normalize_space(" ".join(brief_lines))
    return result


def extract_body(lines: list[str], start_index: int) -> tuple[str, int]:
    body_lines: list[str] = []
    depth = 0
    started = False
    next_index = start_index + 1
    for index in range(start_index, len(lines)):
        raw_line = lines[index]
        code = strip_line_comment(raw_line)
        if not started and "{" not in code:
            continue
        started = True
        body_lines.append(raw_line)
        depth += code.count("{")
        depth -= code.count("}")
        if depth == 0:
            next_index = index + 1
            break
    return "\n".join(body_lines), next_index


def extract_process_clues(body: str, function_name: str) -> list[str]:
    if not body:
        return []
    after_open = body.split("{", 1)[1] if "{" in body else body
    before_close = after_open.rsplit("}", 1)[0] if "}" in after_open else after_open
    clues: list[str] = []
    for line in before_close.splitlines():
        comment_index = line.find("//")
        if comment_index >= 0:
            clue = normalize_space(line[comment_index + 2 :])
            if clue:
                clues.append(clue)
    for block in re.findall(r"/\*(.*?)\*/", before_close, flags=re.S):
        clue = normalize_space(block)
        if clue:
            clues.append(clue)
    cleaned = re.sub(r"/\*.*?\*/", " ", before_close, flags=re.S)
    cleaned = re.sub(r"//.*", " ", cleaned)
    for call in re.findall(r"\b([A-Za-z_]\w*(?:::\w+)*)\s*\(", cleaned):
        short_name = call.split("::")[-1]
        if (
            short_name == function_name
            or short_name in CALL_KEYWORDS
            or re.fullmatch(r"[A-Z0-9_]+", short_name)
        ):
            continue
        clues.append(f"调用 {short_name}")
    deduped: list[str] = []
    seen = set()
    for clue in clues:
        if clue not in seen:
            seen.add(clue)
            deduped.append(clue)
        if len(deduped) >= 8:
            break
    return deduped


def build_function_docs(path: Path) -> list[FunctionDoc]:
    text = load_text(path)
    lines = text.splitlines()
    docs: list[FunctionDoc] = []
    line_index = 0
    while line_index < len(lines):
        line = lines[line_index]
        stripped = line.strip()
        if "(" not in stripped or stripped.startswith(("#", "//", "/*", "*")):
            line_index += 1
            continue
        statement_lines = [line]
        open_seen = "(" in stripped
        paren_depth = strip_line_comment(line).count("(") - strip_line_comment(line).count(")")
        end_line = line_index + 1
        while end_line < len(lines):
            current = strip_line_comment(statement_lines[-1]).strip()
            if open_seen and paren_depth <= 0 and current.endswith(("{", ";")):
                break
            if len(statement_lines) >= 12:
                break
            next_line = lines[end_line]
            statement_lines.append(next_line)
            code = strip_line_comment(next_line)
            open_seen = open_seen or "(" in code
            paren_depth += code.count("(") - code.count(")")
            if open_seen and paren_depth <= 0 and code.strip().endswith(("{", ";")):
                break
            end_line += 1
        statement = "\n".join(statement_lines)
        statement_end_index = line_index + len(statement_lines) - 1
        parsed = parse_signature(statement)
        if not parsed:
            line_index += 1
            continue
        name, prototype, param_decls = parsed
        source_line = line_index + 1
        comment = parse_comment_block(find_comment_block(lines, line_index + 1))
        params: list[ParamDoc] = []
        comment_params = comment["params"]
        for param_decl in param_decls:
            param_name = extract_param_name(param_decl)
            explicit = comment_params.get(param_name, {})
            direction = guess_direction(param_decl, explicit.get("direction", ""))
            params.append(
                ParamDoc(
                    name=param_name,
                    decl=normalize_space(param_decl),
                    direction=direction,
                    description=explicit.get("description", ""),
                    constraint_hint=infer_constraint_hint(param_name, param_decl, direction),
                )
            )
        kind = "定义" if prototype and normalize_space(statement).endswith("{") else "声明"
        limits = [normalize_space(item) for item in [*comment["warnings"], *comment["notes"]] if item]
        process_clues: list[str] = []
        if kind == "定义":
            body, next_index = extract_body(lines, statement_end_index)
            process_clues = extract_process_clues(body, name)
            line_index = next_index
        else:
            line_index = statement_end_index + 1
        docs.append(
            FunctionDoc(
                name=name,
                prototype=prototype,
                summary=str(comment["brief"]),
                params=params,
                return_desc=str(comment["return"]),
                interface_limits=limits,
                process_clues=process_clues,
                sources=[SourceRef(kind=kind, path=str(path), line=source_line)],
            )
        )
    return docs


def merge_docs(items: list[FunctionDoc]) -> list[FunctionDoc]:
    merged: dict[str, FunctionDoc] = {}
    for item in items:
        key = normalize_space(
            re.sub(r"\b(?:extern|static|inline|constexpr|virtual|friend)\b", " ", item.prototype)
        )
        if key not in merged:
            merged[key] = item
            continue
        current = merged[key]
        if not current.summary and item.summary:
            current.summary = item.summary
        if len(item.summary) > len(current.summary):
            current.summary = item.summary
        if item.return_desc and not current.return_desc:
            current.return_desc = item.return_desc
        current.interface_limits = list(dict.fromkeys([*current.interface_limits, *item.interface_limits]))
        current.process_clues = list(dict.fromkeys([*current.process_clues, *item.process_clues]))
        current.sources.extend(item.sources)
        deduped_sources: list[SourceRef] = []
        seen_sources = set()
        for source in current.sources:
            key_tuple = (source.kind, source.path, source.line)
            if key_tuple not in seen_sources:
                seen_sources.add(key_tuple)
                deduped_sources.append(source)
        current.sources = deduped_sources
        existing_params = {param.name: param for param in current.params}
        for param in item.params:
            if param.name not in existing_params:
                current.params.append(param)
                continue
            existing = existing_params[param.name]
            if not existing.description and param.description:
                existing.description = param.description
            if existing.direction == "输入/输出" and param.direction != "输入/输出":
                existing.direction = param.direction
            if param.constraint_hint and param.constraint_hint not in existing.constraint_hint:
                existing.constraint_hint = normalize_space(
                    f"{existing.constraint_hint}；{param.constraint_hint}"
                )
    return sorted(merged.values(), key=lambda item: (item.name, item.sources[0].path, item.sources[0].line))


def to_json(items: list[FunctionDoc]) -> str:
    payload = []
    for item in items:
        payload.append(
            {
                "name": item.name,
                "prototype": item.prototype,
                "summary": item.summary,
                "params": [asdict(param) for param in item.params],
                "return_desc": item.return_desc,
                "interface_limits": item.interface_limits,
                "process_clues": item.process_clues,
                "sources": [asdict(source) for source in item.sources],
            }
        )
    return json.dumps(payload, ensure_ascii=False, indent=2)


def render_call_guidance(item: FunctionDoc) -> list[str]:
    name = item.name
    lower_name = name.lower()
    param_names = {param.name.lower() for param in item.params}

    if "configinit" in lower_name:
        return [
            "在调用任意 `*Config` 族初始化接口前，先传入可写 `config` 结构体执行一次默认值初始化。",
            "如需调整通信域配置，应在本接口返回后修改字段，再把同一 `config` 传给后续初始化或创建子通信域接口。",
        ]
    if "initall" in lower_name:
        return [
            "在单机场景中准备好 `devices` 数组和等长的 `comms` 输出数组后调用，数组顺序就是通信域创建顺序。",
            "创建成功后的每个通信域都需要在不再使用时分别执行 `HcclCommDestroy`。",
        ]
    if "init" in lower_name or "createsubcomm" in lower_name:
        return [
            "调用前先准备好 rank table、rootInfo、rank 列表或 `config` 等初始化输入，并为输出句柄提供可写存储。",
            "成功返回后使用输出 `comm` 或 `subComm` 参与后续查询和通信，生命周期结束时与 `HcclCommDestroy` 配对。",
        ]
    if "destroy" in lower_name:
        return [
            "在该通信域不再承载新的通信任务后调用，避免和仍在运行的集合通信或资源切换接口交错使用。",
            "销毁后原句柄不可继续传给查询、配置或通信接口。",
        ]
    if "setconfig" in lower_name:
        return [
            "在通信域创建前或运行期调整全局配置时调用；如果环境变量已经固定配置值，应先确认接口调用是否还能生效。",
            "设置完成后，后续新建或已存在通信域会按实现中的同步逻辑继承该配置。",
        ]
    if "getconfig" in lower_name or "geterrorstring" in lower_name or "capability" in lower_name:
        return [
            "按函数原型直接调用即可；若有输出指针，调用方需先准备可写存储。",
        ]
    if "getcommname" in lower_name or "gethandlewithname" in lower_name or "getrank" in lower_name or "getstatus" in lower_name or "getinfo" in lower_name or "asyncerror" in lower_name:
        return [
            "在目标通信域已经初始化完成后调用；若接口通过名称查找通信域，需要先拿到稳定的通信域名称。",
            "输出参数由调用方提供可写缓冲区或指针，接口只负责填充结果。",
        ]
    if "barrier" in lower_name:
        return [
            "在所有 rank 都进入同一通信域并持有有效 `stream` 时调用，通常用于显式同步通信阶段。",
            "该接口应在各 rank 上按一致顺序下发，避免部分 rank 缺失调用导致同步点挂起。",
        ]
    if "suspend" in lower_name or "resume" in lower_name:
        return [
            "这是故障恢复路径接口，不应放在常规通信主流程中穿插调用。",
            "恢复场景里需要先满足任务中止、集群同步等前置条件，再继续后续操作。",
        ]
    if "workingdevnicset" in lower_name:
        return [
            "在通信任务完成后、需要切换通信网卡时调用；同一通信域内所有 rank 都要按相同顺序、使用一致的 `ranks/useBackup/nRanks` 配置下发。",
            "切换完成后，后续同类型同参数任务会沿用更新后的网卡配置；不再需要时无需额外回收句柄。",
        ]
    if "groupstart" in lower_name:
        return [
            "在准备批量下发一组集合通信接口前调用，可与 `HcclGroupEnd` 配对形成一个批处理区间。",
            "嵌套场景允许多次调用，但必须保持 `Start/End` 成对闭合。",
        ]
    if "groupend" in lower_name:
        return [
            "在一组批量下发接口之后调用，并确保前面存在匹配的 `HcclGroupStart`。",
            "只有最外层 `GroupEnd` 会真正触发累计任务执行，因此业务侧要保证批次边界清晰。",
        ]

    guidance: list[str] = []
    if any(name in param_names for name in {"comm", "subcomm", "winhandle"}):
        guidance.append("调用前确认传入的通信域或窗口句柄已经通过对应初始化/注册接口成功创建。")
    if any(param.direction != "输入" for param in item.params):
        guidance.append("输出参数由调用方提供可写内存，接口只负责回填结果。")
    if not guidance:
        guidance.append("按函数原型直接调用，调用前准备合法参数；若依赖初始化或配对接口，需结合相邻接口文档确认顺序。")
    return guidance


def render_main_implementation(item: FunctionDoc) -> list[str]:
    if item.process_clues:
        return item.process_clues

    lower_name = item.name.lower()
    if "get" in lower_name:
        return [
            "if 输出参数为空 -> 返回参数错误",
            "读取通信域对象或全局状态中的目标信息",
            "将结果写回输出参数并返回",
        ]
    if "set" in lower_name:
        return [
            "if 输入参数或配置值非法 -> 返回错误",
            "将设置项转交给底层通信域对象或全局配置管理逻辑处理",
            "按执行结果返回",
        ]
    if "init" in lower_name or "create" in lower_name:
        return [
            "if 初始化输入或输出句柄非法 -> 返回错误",
            "构造底层通信域或子通信域资源，并按需要同步配置",
            "将创建结果回填给调用方",
        ]
    if "destroy" in lower_name:
        return [
            "if comm 非法 -> 返回错误",
            "释放通信域关联的内部资源并从全局管理结构中移除",
            "返回销毁结果",
        ]
    return [
        "当前仅找到声明或缺少稳定实现线索，主要实现需结合源码补充",
    ]


def render_flow_block(steps: list[str]) -> list[str]:
    cleaned = [step.strip().rstrip("。") for step in steps if step.strip()]
    if not cleaned:
        cleaned = ["当前仅找到声明或缺少稳定实现线索，主要实现需结合源码补充"]
    lines = ["```text", cleaned[0]]
    for step in cleaned[1:]:
        lines.append(f"  -> {step}")
    lines.append("```")
    return lines


def render_markdown(items: list[FunctionDoc]) -> str:
    blocks: list[str] = []
    for item in items:
        blocks.append(f"# {item.name}")
        blocks.append("")
        blocks.append("## 功能说明")
        blocks.append("")
        blocks.append(item.summary or "待结合声明和实现补充接口用途。")
        blocks.append("")
        blocks.append("## 函数原型")
        blocks.append("")
        blocks.append("```c")
        blocks.append(item.prototype)
        blocks.append("```")
        blocks.append("")
        blocks.append("## 参数说明")
        blocks.append("")
        if item.params:
            blocks.append("| 参数名 | 输入/输出 | 描述 |")
            blocks.append("| --- | --- | --- |")
            for param in item.params:
                description = param.description or "待结合注释或实现补充。"
                blocks.append(f"| {param.name} | {param.direction} | {description} |")
        else:
            blocks.append("- 无参数。")
        blocks.append("")
        blocks.append("## 参数约束")
        blocks.append("")
        if item.params:
            for param in item.params:
                blocks.append(f"- `{param.name}`：{param.constraint_hint}")
        else:
            blocks.append("- 无参数约束。")
        blocks.append("")
        blocks.append("## 接口限制")
        blocks.append("")
        if item.interface_limits:
            for limit in item.interface_limits:
                blocks.append(f"- {limit}")
        else:
            blocks.append("- 当前未从声明中提取到显式限制，需结合实现和调用点补充。")
        blocks.append("")
        blocks.append("## 调用方式")
        blocks.append("")
        for clue in render_call_guidance(item):
            blocks.append(f"- {clue}")
        blocks.append("")
        blocks.append("## 主要实现")
        blocks.append("")
        blocks.extend(render_flow_block(render_main_implementation(item)))
        blocks.append("")
        blocks.append("## 返回值")
        blocks.append("")
        blocks.append(item.return_desc or "待结合注释或错误码定义补充。")
        blocks.append("")
    return "\n".join(blocks).rstrip() + "\n"


def main() -> int:
    args = parse_args()
    matcher = re.compile(args.function) if args.function else None
    files = iter_source_files(args.paths)
    if not files:
        print("No source files found.", file=sys.stderr)
        return 1
    docs: list[FunctionDoc] = []
    for path in files:
        docs.extend(build_function_docs(path))
    docs = merge_docs(docs)
    if matcher:
        docs = [item for item in docs if matcher.search(item.name)]
    if not docs:
        print("No matching functions found.", file=sys.stderr)
        return 1
    if args.format == "json":
        sys.stdout.write(to_json(docs))
    else:
        sys.stdout.write(render_markdown(docs))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
