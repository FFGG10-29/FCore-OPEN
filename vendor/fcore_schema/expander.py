"""
Pure in-memory template expander: `fcore.template.yaml` + `fcore_vars_<board>.json`
-> board-expanded FCore schema dict (ZERO `.ini` files written to disk).
"""

from __future__ import annotations

import copy
import datetime as _dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from .lexer import (
    parse_scalar_value,
    split_ts_args,
    unquote,
)
from .pipeline import parse_ini_lines_to_fcore_schema

_VAR_RE = re.compile(r"@@([^@\r\n]+?)@@")
_VAR_UNQUOTE_RE = re.compile(r"@#([^#@\r\n]+?)#@")
_INLINE_IF_RE = re.compile(r"\s*@@if_([A-Za-z0-9_]+)(?:\s*@@)?")
_IFDEF_CLAUSE_RE = re.compile(r"^(!?)\s*\(?\s*(ifdef|ifndef)\((.+)\)\s*\)?$")
_TOKEN_RE = re.compile(
    r"\s*(?:(&&|\|\||==|!=|>=|<=|>|<|!|\(|\))|([A-Za-z_][A-Za-z0-9_]*)|([0-9]+(?:\.[0-9]+)?))"
)


def _coerce_var_value(raw: Optional[str]) -> Any:
    if raw is None:
        return False
    s = raw.strip()
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        return int(s)
    except ValueError:
        pass
    try:
        return float(s)
    except ValueError:
        pass
    return s


def _is_truthy(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() == "true"
    return bool(val)


def eval_build_expr(expr: str, vars_ci: Dict[str, str]) -> bool:
    """Evaluate a ConfigDefinition JEXL-like boolean expression over VariableRegistry."""
    s = expr.strip()
    if not s:
        return False

    tokens: List[Tuple[str, str]] = []
    pos = 0
    n = len(s)
    while pos < n:
        if s[pos].isspace():
            pos += 1
            continue
        m = _TOKEN_RE.match(s, pos)
        if not m:
            # Unknown token: warn visibly and treat conservatively as false
            print(
                f"[WARN] expander.eval_build_expr: unsupported token at pos {pos} in expression `{s}` -> False",
                file=sys.stderr,
            )
            return False
        if m.group(1) is not None:
            tokens.append(("OP", m.group(1)))
        elif m.group(2) is not None:
            tokens.append(("ID", m.group(2)))
        else:
            tokens.append(("NUM", m.group(3)))
        pos = m.end()

    idx = 0

    def peek() -> Optional[Tuple[str, str]]:
        return tokens[idx] if idx < len(tokens) else None

    def consume() -> Tuple[str, str]:
        nonlocal idx
        t = tokens[idx]
        idx += 1
        return t

    def parse_or() -> Any:
        left = parse_and()
        while peek() == ("OP", "||"):
            consume()
            right = parse_and()
            left = _is_truthy(left) or _is_truthy(right)
        return left

    def parse_and() -> Any:
        left = parse_cmp()
        while peek() == ("OP", "&&"):
            consume()
            right = parse_cmp()
            left = _is_truthy(left) and _is_truthy(right)
        return left

    def parse_cmp() -> Any:
        left = parse_unary()
        nxt = peek()
        if nxt and nxt[0] == "OP" and nxt[1] in ("==", "!=", ">=", "<=", ">", "<"):
            op = consume()[1]
            right = parse_unary()
            try:
                if op == "==":
                    return left == right
                if op == "!=":
                    return left != right
                if op == ">=":
                    return float(left) >= float(right)
                if op == "<=":
                    return float(left) <= float(right)
                if op == ">":
                    return float(left) > float(right)
                if op == "<":
                    return float(left) < float(right)
            except (TypeError, ValueError):
                return str(left) == str(right) if op == "==" else False
        return left

    def parse_unary() -> Any:
        if peek() == ("OP", "!"):
            consume()
            return not _is_truthy(parse_unary())
        return parse_primary()

    def parse_primary() -> Any:
        t = peek()
        if t is None:
            return False
        if t == ("OP", "("):
            consume()
            val = parse_or()
            if peek() == ("OP", ")"):
                consume()
            return val
        consume()
        kind, text = t
        if kind == "NUM":
            return float(text) if "." in text else int(text)
        low = text.lower()
        if low == "true":
            return True
        if low == "false":
            return False
        return _coerce_var_value(vars_ci.get(low))

    return _is_truthy(parse_or())


def apply_variables(text: str, vars_ci: Dict[str, str]) -> str:
    """Replicate VariableRegistry.applyVariables (`@@VAR@@` and `@#VAR#@`)."""
    if "@@" not in text and "@#" not in text:
        return text
    cur = text
    for _ in range(8):
        changed = False

        def _rep_var(m: re.Match) -> str:
            nonlocal changed
            key = m.group(1)
            val = vars_ci.get(key.lower())
            if val is not None:
                changed = True
                return val
            return m.group(0)

        def _rep_unq(m: re.Match) -> str:
            nonlocal changed
            key = m.group(1)
            val = vars_ci.get(key.lower())
            if val is not None:
                changed = True
                return unquote(val)
            return m.group(0)

        nxt = _VAR_RE.sub(_rep_var, cur)
        nxt = _VAR_UNQUOTE_RE.sub(_rep_unq, nxt)
        cur = nxt
        if not changed:
            break
    return cur


def _split_top_level_and(expr: str) -> List[str]:
    parts: List[str] = []
    buf: List[str] = []
    depth = 0
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch == "(":
            depth += 1
            buf.append(ch)
            i += 1
        elif ch == ")":
            depth = max(0, depth - 1)
            buf.append(ch)
            i += 1
        elif depth == 0 and expr[i : i + 2] == "&&":
            parts.append("".join(buf).strip())
            buf = []
            i += 2
        else:
            buf.append(ch)
            i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _eval_when_and_strip_build_clauses(
    when_expr: Optional[str], vars_ci: Dict[str, str]
) -> Tuple[bool, Optional[str]]:
    """
    Evaluate build-time `ifdef(...)` / `ifndef(...)` clauses inside `when`.
    Returns `(keep_item, remaining_runtime_when)`.
    """
    if not when_expr:
        return True, None
    clauses = _split_top_level_and(when_expr)
    runtime_clauses: List[str] = []
    for clause in clauses:
        m = _IFDEF_CLAUSE_RE.match(clause.strip())
        if m:
            neg = m.group(1) == "!"
            kind = m.group(2)
            inner = m.group(3).strip()
            res = eval_build_expr(inner, vars_ci)
            if kind == "ifndef":
                res = not res
            if neg:
                res = not res
            if not res:
                return False, None
        else:
            runtime_clauses.append(clause)
    return True, (" && ".join(runtime_clauses) if runtime_clauses else None)


def _preprocess_ini_fragment(
    text: str, vars_ci: Dict[str, str], firmware_dir: Path
) -> List[str]:
    """
    In-memory equivalent of TSProjectConsumer.processAndUse() for included
    fragments / board slot contents (zero disk writes).
    """
    out: List[str] = []
    # Stack frames: "EMIT" (active branch) | "SKIP" (inactive, no branch taken yet)
    # | "DONE" (inactive, an earlier branch was already taken) | "PASSTHROUGH"
    stack: List[str] = []

    def is_emitting() -> bool:
        return all(st in ("EMIT", "PASSTHROUGH") for st in stack)

    def process_lines(lines: List[str]) -> None:
        for raw_line in lines:
            stripped = raw_line.strip()
            if stripped.startswith("include_file"):
                rel = stripped[len("include_file") :].strip()
                if "tuning_views.ini" in rel.lower():
                    continue
                inc_path = firmware_dir / rel
                if not inc_path.is_file():
                    inc_path = firmware_dir.parent / rel
                if inc_path.is_file():
                    process_lines(
                        inc_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    )
                continue

            parts = stripped.split(None, 1)
            head = parts[0] if parts else ""
            arg = parts[1].strip() if len(parts) > 1 else ""
            if head == "#ifdef":
                stack.append("EMIT" if eval_build_expr(arg, vars_ci) else "SKIP")
                continue
            if head == "#ifndef":
                stack.append("EMIT" if not eval_build_expr(arg, vars_ci) else "SKIP")
                continue
            if head == "#if":
                stack.append("PASSTHROUGH")
            elif head == "#elif":
                if stack and stack[-1] != "PASSTHROUGH":
                    prev = stack.pop()
                    if prev in ("EMIT", "DONE"):
                        stack.append("DONE")
                    else:
                        stack.append("EMIT" if eval_build_expr(arg, vars_ci) else "SKIP")
                    continue
            elif head == "#else":
                if stack and stack[-1] != "PASSTHROUGH":
                    prev = stack.pop()
                    stack.append("EMIT" if prev == "SKIP" else "DONE")
                    continue
            elif head == "#endif":
                if stack and stack[-1] != "PASSTHROUGH":
                    stack.pop()
                    continue

            if not is_emitting():
                continue

            line = raw_line
            m_if = _INLINE_IF_RE.search(line)
            if m_if:
                if not eval_build_expr(m_if.group(1), vars_ci):
                    continue
                line = line[: m_if.start()] + line[m_if.end() :]

            line = apply_variables(line, vars_ci)
            out.append(line)

    process_lines(text.splitlines())
    return out


def _expand_scalar(val: Any, vars_ci: Dict[str, str], coerce_numeric: bool = True) -> Any:
    if isinstance(val, str):
        had_var = "@@" in val or "@#" in val
        s = apply_variables(val, vars_ci)
        if had_var and coerce_numeric:
            return parse_scalar_value(s)
        return s
    if isinstance(val, list):
        return [_expand_scalar(x, vars_ci, coerce_numeric=coerce_numeric) for x in val]
    if isinstance(val, dict):
        return {
            k: _expand_scalar(v, vars_ci, coerce_numeric=coerce_numeric)
            for k, v in val.items()
        }
    return val


def _filter_and_expand_obj(
    obj: Dict[str, Any], vars_ci: Dict[str, str]
) -> Optional[Dict[str, Any]]:
    """
    Evaluate `template_guard`, build-time `when` clauses, and any inline
    `@@if_<token>` embedded in string values; return None if pruned.
    """
    tg = obj.get("template_guard")
    if isinstance(tg, str) and tg.startswith("@@if_"):
        tok = tg[len("@@if_") :].strip()
        if not eval_build_expr(tok, vars_ci):
            return None

    keep, new_when = _eval_when_and_strip_build_clauses(obj.get("when"), vars_ci)
    if not keep:
        return None

    res: Dict[str, Any] = {}
    for k, v in obj.items():
        if k == "template_guard":
            continue
        if k == "when":
            if new_when:
                res["when"] = apply_variables(new_when, vars_ci)
            continue
        if isinstance(v, str) and "@@if_" in v:
            m = _INLINE_IF_RE.search(v)
            if m:
                if not eval_build_expr(m.group(1), vars_ci):
                    return None
                v = (v[: m.start()] + v[m.end() :]).strip()
                v = unquote(v)
        if isinstance(v, list):
            new_list = []
            for item in v:
                if isinstance(item, dict):
                    expanded_item = _filter_and_expand_obj(item, vars_ci)
                    if expanded_item is not None:
                        new_list.append(expanded_item)
                elif isinstance(item, str) and "@@if_" in item:
                    m = _INLINE_IF_RE.search(item)
                    if m:
                        if not eval_build_expr(m.group(1), vars_ci):
                            return None
                        cleaned = unquote((item[: m.start()] + item[m.end() :]).strip())
                        new_list.append(parse_scalar_value(apply_variables(cleaned, vars_ci)))
                    else:
                        new_list.append(_expand_scalar(item, vars_ci))
                else:
                    new_list.append(_expand_scalar(item, vars_ci))
            res[k] = new_list
        elif isinstance(v, dict):
            expanded_sub = _filter_and_expand_obj(v, vars_ci)
            if expanded_sub is not None:
                res[k] = expanded_sub
        else:
            # Keep command/signature/string values as strings when appropriate
            coerce = k not in ("signature", "value", "label", "title", "text", "command")
            expanded_val = _expand_scalar(v, vars_ci, coerce_numeric=coerce)
            if k in ("label", "title", "off_label", "on_label") and isinstance(expanded_val, str):
                expanded_val = unquote(expanded_val)
            res[k] = expanded_val
    return res


def _parse_section_fragment(
    section_name: str,
    raw_text: str,
    vars_ci: Dict[str, str],
    firmware_dir: Path,
) -> Dict[str, Any]:
    if not raw_text or not raw_text.strip():
        return {}
    lines = _preprocess_ini_fragment(raw_text, vars_ci, firmware_dir)
    if not lines:
        return {}
    wrapped = [f"[{section_name}]"] + lines
    parsed, _ = parse_ini_lines_to_fcore_schema(
        wrapped, source_name=f"<slot:{section_name}>", keep_ts_views=False, is_template=False
    )
    return parsed


def _slot_key(slot_str: str) -> str:
    s = slot_str.strip()
    if s.startswith("@@") and s.endswith("@@"):
        return s[2:-2]
    return s


def _expand_list_section(
    items: List[Any],
    section_name: str,
    schema_key: str,
    vars_ci: Dict[str, str],
    firmware_dir: Path,
    extra_slots: Optional[Dict[str, str]] = None,
) -> List[Any]:
    out: List[Any] = []
    for item in items:
        if not isinstance(item, dict):
            out.append(_expand_scalar(item, vars_ci))
            continue
        if "include_slot" in item:
            # Evaluate guards on the slot itself first
            if _filter_and_expand_obj({"when": item.get("when"), "template_guard": item.get("template_guard")}, vars_ci) is None:
                continue
            key = _slot_key(item["include_slot"])
            raw = (extra_slots or {}).get(key)
            if raw is None:
                raw = vars_ci.get(key.lower(), "")
            parsed = _parse_section_fragment(section_name, raw, vars_ci, firmware_dir)
            if parsed:
                out.extend(parsed.get(schema_key, []))
            continue
        expanded = _filter_and_expand_obj(item, vars_ci)
        if expanded is not None:
            out.append(expanded)
    return out


def _expand_menu_items(
    items: List[Any],
    vars_ci: Dict[str, str],
    firmware_dir: Path,
) -> List[Any]:
    out: List[Any] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        if "include_slot" in item:
            if _filter_and_expand_obj({"when": item.get("when"), "template_guard": item.get("template_guard")}, vars_ci) is None:
                continue
            key = _slot_key(item["include_slot"])
            raw = vars_ci.get(key.lower(), "")
            if not raw.strip():
                continue
            # Wrap under a dummy top-level menu so subMenu / groupMenu / groupChildMenu attach cleanly
            lines = _preprocess_ini_fragment(raw, vars_ci, firmware_dir)
            if not lines:
                continue
            wrapped = ["[Menu]", 'menu = "__slot_parent__"'] + lines
            parsed, _ = parse_ini_lines_to_fcore_schema(
                wrapped, source_name=f"<slot:Menu:{key}>", keep_ts_views=False, is_template=False
            )
            parsed_dialogs = parsed.get("menus", [])
            if parsed_dialogs:
                first_dlg = parsed_dialogs[0]
                dlg_menus = first_dlg.get("menus", []) if isinstance(first_dlg, dict) else []
                if dlg_menus:
                    out.extend(dlg_menus[0].get("items", []))
                    if len(dlg_menus) > 1:
                        out.extend(dlg_menus[1:])
                elif isinstance(first_dlg, dict) and "items" in first_dlg:
                    out.extend(first_dlg.get("items", []))
                if len(parsed_dialogs) > 1:
                    out.extend(parsed_dialogs[1:])
            continue

        expanded = _filter_and_expand_obj(
            {k: v for k, v in item.items() if k not in ("menus", "items", "children")},
            vars_ci,
        )
        if expanded is None:
            continue
        if "menus" in item and isinstance(item["menus"], list):
            expanded["menus"] = _expand_menu_items(item["menus"], vars_ci, firmware_dir)
        if "items" in item and isinstance(item["items"], list):
            expanded["items"] = _expand_menu_items(item["items"], vars_ci, firmware_dir)
        if "children" in item and isinstance(item["children"], list):
            expanded["children"] = _expand_menu_items(item["children"], vars_ci, firmware_dir)
        out.append(expanded)
    return out


def _expand_dialogs(
    dialogs: List[Any],
    vars_ci: Dict[str, str],
    firmware_dir: Path,
) -> List[Any]:
    out: List[Any] = []
    for entry in dialogs:
        if not isinstance(entry, dict):
            continue
        if "include_slot" in entry:
            if _filter_and_expand_obj({"when": entry.get("when"), "template_guard": entry.get("template_guard")}, vars_ci) is None:
                continue
            key = _slot_key(entry["include_slot"])
            raw = vars_ci.get(key.lower(), "")
            if not raw.strip():
                continue
            lines = _preprocess_ini_fragment(raw, vars_ci, firmware_dir)
            if not lines:
                continue
            # If fragment starts with fields/items rather than dialog=/indicatorPanel=/readoutPanel=/help=,
            # wrap under a dummy dialog so items attach cleanly to the preceding dialog.
            first_non_empty = next(
                (ln.strip() for ln in lines if ln.strip() and not ln.strip().startswith(";")),
                "",
            )
            starts_container = bool(
                re.match(r"^(?:dialog|indicatorPanel|readoutPanel|help)\s*=", first_non_empty)
            )
            if starts_container:
                parsed, _ = parse_ini_lines_to_fcore_schema(
                    ["[UserDefined]"] + lines,
                    source_name=f"<slot:UserDefined:{key}>",
                    keep_ts_views=False,
                    is_template=False,
                )
                out.extend(parsed.get("dialogs", []))
            elif out and isinstance(out[-1], dict) and out[-1].get("type") == "help_page":
                parsed, _ = parse_ini_lines_to_fcore_schema(
                    ["[UserDefined]", 'help = __slot_parent__, ""'] + lines,
                    source_name=f"<slot:UserDefined:{key}>",
                    keep_ts_views=False,
                    is_template=False,
                )
                parsed_dlgs = parsed.get("dialogs", [])
                if parsed_dlgs:
                    first = parsed_dlgs[0]
                    if first.get("lines"):
                        out[-1].setdefault("lines", []).extend(first["lines"])
                    if first.get("web_help") and not out[-1].get("web_help"):
                        out[-1]["web_help"] = first["web_help"]
                    if len(parsed_dlgs) > 1:
                        out.extend(parsed_dlgs[1:])
            else:
                parsed, _ = parse_ini_lines_to_fcore_schema(
                    ["[UserDefined]", 'dialog = __slot_parent__, "__slot_parent__"'] + lines,
                    source_name=f"<slot:UserDefined:{key}>",
                    keep_ts_views=False,
                    is_template=False,
                )
                parsed_dlgs = parsed.get("dialogs", [])
                if parsed_dlgs:
                    leading_items = parsed_dlgs[0].get("items", [])
                    if leading_items and out and isinstance(out[-1], dict):
                        out[-1].setdefault("items", []).extend(leading_items)
                    if len(parsed_dlgs) > 1:
                        out.extend(parsed_dlgs[1:])
            continue

        expanded = _filter_and_expand_obj(entry, vars_ci)
        if expanded is not None:
            out.append(expanded)
    return out


def expand_template_to_board(
    template_yaml_path: Path,
    snapshot_path: Path,
    firmware_dir: Path,
    board_name: str,
) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """
    Expand `fcore.template.yaml` using `fcore_vars_<board>.json` completely in memory
    (ZERO `.ini` files written to disk).
    """
    tpl: Dict[str, Any] = yaml.safe_load(template_yaml_path.read_text(encoding="utf-8"))
    snap: Dict[str, Any] = json.loads(snapshot_path.read_text(encoding="utf-8"))

    raw_vars: Dict[str, str] = snap.get("variables", {})
    vars_ci: Dict[str, str] = {k.lower(): v for k, v in raw_vars.items()}

    fields_section: str = snap.get("fields_section", "") or ""
    setting_context_help: str = snap.get("setting_context_help", "") or ""
    constants_ext_gen: str = snap.get("constants_extensions_generated", "") or ""

    schema: Dict[str, Any] = {
        "fcore_schema_version": tpl.get("fcore_schema_version", "1.0"),
        "source": {
            "file": template_yaml_path.name,
            "mode": "expanded",
            "board": board_name,
            "generated_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "converter": "tools/fcore_schema/expander.py",
        },
        "defines": [],
        "meta": {},
        "constants": {"protocol": {}, "pages": [], "slots": [], "fields": []},
        "constants_extensions": [],
        "outputs": {"protocol": {}, "slots": [], "channels": [], "expressions": []},
        "pc_variables": [],
        "curves": [],
        "tables": [],
        "gauges": [],
        "menus": [],
        "dialogs": [],
        "commands": [],
        "front_page": {"gauges": [], "indicators": []},
        "datalog": [],
        "other_sections": {},
    }

    # 1. defines (expand @@...@@ enum macros into native YAML string arrays)
    for d in tpl.get("defines", []):
        if not isinstance(d, dict):
            continue
        ed = _filter_and_expand_obj(d, vars_ci)
        if ed is None:
            continue
        val = ed.get("value")
        if isinstance(val, str) and "," in val and '"' in val:
            parts = [unquote(p) for p in split_ts_args(val)]
            if len(parts) >= 2:
                ed["value"] = parts
        schema["defines"].append(ed)

    # 2. meta
    tpl_meta = tpl.get("meta", {})
    expanded_meta = _filter_and_expand_obj(tpl_meta, vars_ci) or {}
    schema["meta"] = expanded_meta

    # 3. constants
    tpl_const = tpl.get("constants", {})
    schema["constants"]["protocol"] = (
        _filter_and_expand_obj(tpl_const.get("protocol", {}), vars_ci) or {}
    )
    const_pages: List[int] = list(tpl_const.get("pages", []))
    const_fields: List[Any] = []
    for fld in tpl_const.get("fields", []):
        ef = _filter_and_expand_obj(fld, vars_ci) if isinstance(fld, dict) else fld
        if ef is not None:
            const_fields.append(ef)

    # Always expand CONFIG_DEFINITION (fields_section) + any extra slots (e.g. PAGE_CONTENT_3)
    saw_config_def = False
    for slot in tpl_const.get("slots", []):
        if not isinstance(slot, dict) or "include_slot" not in slot:
            continue
        key = _slot_key(slot["include_slot"])
        if key == "CONFIG_DEFINITION":
            saw_config_def = True
            raw_text = "page = 1\n" + fields_section
        else:
            raw_text = vars_ci.get(key.lower(), "")
        parsed = _parse_section_fragment("Constants", raw_text, vars_ci, firmware_dir)
        if parsed:
            for p in parsed["constants"].get("pages", []):
                if p not in const_pages:
                    const_pages.append(p)
            const_fields.extend(parsed["constants"].get("fields", []))
    if not saw_config_def and fields_section.strip():
        parsed = _parse_section_fragment(
            "Constants", "page = 1\n" + fields_section, vars_ci, firmware_dir
        )
        if parsed:
            for p in parsed["constants"].get("pages", []):
                if p not in const_pages:
                    const_pages.append(p)
            const_fields.extend(parsed["constants"].get("fields", []))
    schema["constants"]["pages"] = const_pages
    schema["constants"]["fields"] = const_fields

    # 4. constants_extensions
    schema["constants_extensions"] = _expand_list_section(
        tpl.get("constants_extensions", []),
        "ConstantsExtensions",
        "constants_extensions",
        vars_ci,
        firmware_dir,
        extra_slots={"CONSTANTS_EXTENSIONS_GENERATED": constants_ext_gen},
    )
    if constants_ext_gen.strip() and not any(
        isinstance(x, dict) and x.get("include_slot") == "@@CONSTANTS_EXTENSIONS_GENERATED@@"
        for x in tpl.get("constants_extensions", [])
    ):
        parsed = _parse_section_fragment(
            "ConstantsExtensions", constants_ext_gen, vars_ci, firmware_dir
        )
        if parsed:
            schema["constants_extensions"].extend(parsed.get("constants_extensions", []))

    # 5. outputs
    tpl_out = tpl.get("outputs", {})
    schema["outputs"]["protocol"] = (
        _filter_and_expand_obj(tpl_out.get("protocol", {}), vars_ci) or {}
    )
    out_channels: List[Any] = []
    out_exprs: List[Any] = []
    for slot in tpl_out.get("slots", []):
        if not isinstance(slot, dict) or "include_slot" not in slot:
            continue
        key = _slot_key(slot["include_slot"])
        raw_text = vars_ci.get(key.lower(), "")
        parsed = _parse_section_fragment("OutputChannels", raw_text, vars_ci, firmware_dir)
        if parsed:
            out_channels.extend(parsed["outputs"].get("channels", []))
            out_exprs.extend(parsed["outputs"].get("expressions", []))
    for ch in tpl_out.get("channels", []):
        ec = _filter_and_expand_obj(ch, vars_ci) if isinstance(ch, dict) else ch
        if ec is not None:
            out_channels.append(ec)
    for ex in tpl_out.get("expressions", []):
        ee = _filter_and_expand_obj(ex, vars_ci) if isinstance(ex, dict) else ex
        if ee is not None:
            out_exprs.append(ee)
    schema["outputs"]["channels"] = out_channels
    schema["outputs"]["expressions"] = out_exprs

    # 6. pc_variables, curves, tables, gauges, commands, datalog
    schema["pc_variables"] = _expand_list_section(
        tpl.get("pc_variables", []), "PcVariables", "pc_variables", vars_ci, firmware_dir
    )
    schema["curves"] = _expand_list_section(
        tpl.get("curves", []), "CurveEditor", "curves", vars_ci, firmware_dir
    )
    schema["tables"] = _expand_list_section(
        tpl.get("tables", []), "TableEditor", "tables", vars_ci, firmware_dir
    )
    schema["gauges"] = _expand_list_section(
        tpl.get("gauges", []), "GaugeConfigurations", "gauges", vars_ci, firmware_dir
    )
    schema["commands"] = _expand_list_section(
        tpl.get("commands", []), "ControllerCommands", "commands", vars_ci, firmware_dir
    )
    schema["datalog"] = _expand_list_section(
        tpl.get("datalog", []), "Datalog", "datalog", vars_ci, firmware_dir
    )

    # 7. front_page
    tpl_fp = tpl.get("front_page", {})
    fp_gauges = [
        x
        for x in (
            _filter_and_expand_obj(g, vars_ci) if isinstance(g, dict) else g
            for g in tpl_fp.get("gauges", [])
        )
        if x is not None
    ]
    fp_inds = [
        x
        for x in (
            _filter_and_expand_obj(ind, vars_ci) if isinstance(ind, dict) else ind
            for ind in tpl_fp.get("indicators", [])
        )
        if x is not None
    ]
    for slot in tpl_fp.get("slots", []):
        if not isinstance(slot, dict) or "include_slot" not in slot:
            continue
        key = _slot_key(slot["include_slot"])
        raw_text = vars_ci.get(key.lower(), "")
        parsed = _parse_section_fragment("FrontPage", raw_text, vars_ci, firmware_dir)
        if parsed:
            fp_gauges.extend(parsed["front_page"].get("gauges", []))
            fp_inds.extend(parsed["front_page"].get("indicators", []))
    schema["front_page"] = {"gauges": fp_gauges, "indicators": fp_inds}

    # 8. menus
    schema["menus"] = _expand_menu_items(tpl.get("menus", []), vars_ci, firmware_dir)

    # 9. dialogs
    schema["dialogs"] = _expand_dialogs(tpl.get("dialogs", []), vars_ci, firmware_dir)

    # 10. other_sections (including SettingContextHelp from snapshot + VeAnalyze include_file)
    other_out: Dict[str, Any] = {}
    if setting_context_help.strip():
        parsed_help = _parse_section_fragment(
            "SettingContextHelp", setting_context_help, vars_ci, firmware_dir
        )
        if parsed_help and "SettingContextHelp" in parsed_help.get("other_sections", {}):
            other_out["SettingContextHelp"] = parsed_help["other_sections"]["SettingContextHelp"]

    for sec_name, sec_val in tpl.get("other_sections", {}).items():
        if isinstance(sec_val, list):
            sec_items: List[Any] = []
            for entry in sec_val:
                if isinstance(entry, dict) and "include_slot" in entry:
                    key = _slot_key(entry["include_slot"])
                    raw_text = vars_ci.get(key.lower(), "")
                    parsed = _parse_section_fragment(sec_name, raw_text, vars_ci, firmware_dir)
                    if parsed:
                        if sec_name == "PcVariables":
                            schema["pc_variables"].extend(parsed.get("pc_variables", []))
                        elif sec_name == "ConstantsExtensions":
                            schema["constants_extensions"].extend(parsed.get("constants_extensions", []))
                        elif sec_name == "ControllerCommands":
                            schema["commands"].extend(parsed.get("commands", []))
                        elif sec_name == "FrontPage":
                            schema["front_page"]["gauges"].extend(parsed["front_page"].get("gauges", []))
                            schema["front_page"]["indicators"].extend(parsed["front_page"].get("indicators", []))
                        else:
                            extra = parsed.get("other_sections", {}).get(sec_name)
                            if isinstance(extra, list):
                                sec_items.extend(extra)
                            elif isinstance(extra, dict):
                                other_out.setdefault(sec_name, {})
                                if isinstance(other_out[sec_name], dict):
                                    other_out[sec_name].update(extra)
                    continue
                expanded = _filter_and_expand_obj(entry, vars_ci) if isinstance(entry, dict) else _expand_scalar(entry, vars_ci)
                if expanded is not None:
                    sec_items.append(expanded)
            if sec_items:
                if sec_name in other_out and isinstance(other_out[sec_name], list):
                    other_out[sec_name].extend(sec_items)
                else:
                    other_out[sec_name] = sec_items
        elif isinstance(sec_val, dict):
            expanded_dict = _filter_and_expand_obj(sec_val, vars_ci) or {}
            if sec_name in other_out and isinstance(other_out[sec_name], dict):
                other_out[sec_name].update(expanded_dict)
            elif expanded_dict:
                other_out[sec_name] = expanded_dict
        else:
            other_out[sec_name] = _expand_scalar(sec_val, vars_ci)

    # Normalize PortEditor.enabled_ports when expanded from a comma-quoted macro string
    pe = other_out.get("PortEditor")
    if isinstance(pe, dict) and isinstance(pe.get("enabled_ports"), list):
        expanded_ports: List[str] = []
        for entry in pe["enabled_ports"]:
            if isinstance(entry, str) and "," in entry and '"' in entry:
                parts = [unquote(p) for p in split_ts_args(entry)]
                expanded_ports.extend(parts)
            else:
                expanded_ports.append(unquote(entry) if isinstance(entry, str) else str(entry))
        pe["enabled_ports"] = expanded_ports

    schema["other_sections"] = other_out

    stats = {
        "constants": len(schema["constants"]["fields"]),
        "outputs_channels": len(schema["outputs"]["channels"]),
        "outputs_expressions": len(schema["outputs"]["expressions"]),
        "curves": len(schema["curves"]),
        "tables": len(schema["tables"]),
        "gauges": len(schema["gauges"]),
        "menus": len(schema["menus"]),
        "dialogs": len(schema["dialogs"]),
        "commands": len(schema["commands"]),
        "datalog": len(schema["datalog"]),
    }
    return schema, stats
