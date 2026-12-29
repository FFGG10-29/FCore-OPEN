"""
Lexing, tokenizing, and preprocessor condition tracking for TunerStudio INI files.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")
TRAILING_IF_GUARD_RE = re.compile(r"\s*(@@if_[A-Za-z0-9_]+)(?:\s*@@)?\s*$")
SLOT_ONLY_RE = re.compile(r"^\s*(@@[A-Za-z0-9_]+@@)\s*$")
DEFINE_RE = re.compile(r"^\s*#define\s+([A-Za-z0-9_]+)\s*(?:=\s*(.*)|\s+(.*))?$")
UNSET_RE = re.compile(r"^\s*#unset\s+([A-Za-z0-9_]+)\s*$")
IF_RE = re.compile(r"^\s*#(if|ifdef|ifndef|elif)\s+(.+?)\s*$")
ELSE_RE = re.compile(r"^\s*#else\b")
ENDIF_RE = re.compile(r"^\s*#endif\b")
KV_RE = re.compile(r"^\s*([A-Za-z0-9_.\-$@]+)\s*=\s*(.*)$")

# Matches malformed INI field args where a quoted label is separated from the
# variable name by whitespace/tabs instead of a comma:
#   "Fire sparks for this angle duration"\tmultisparkMaxSparkingAngle
_QUOTED_THEN_IDENT_RE = re.compile(r'^"((?:[^"\\]|\\.)*)"[\t ]+([A-Za-z_][A-Za-z0-9_.\-$@]*)$')


def strip_inline_comment(line: str) -> str:
    """Strip `;` comments outside double quotes and `{...}` expressions."""
    in_quotes = False
    brace_depth = 0
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and in_quotes and i + 1 < n:
            i += 2
            continue
        if ch == '"':
            in_quotes = not in_quotes
        elif not in_quotes:
            if ch == "{":
                brace_depth += 1
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1
            elif ch == ";" and brace_depth == 0:
                return line[:i].rstrip()
        i += 1
    return line.rstrip()


def split_ts_args(text: str) -> List[str]:
    """Split comma-separated TunerStudio arguments respecting quotes, {}, and []."""
    parts: List[str] = []
    buf: List[str] = []
    in_quotes = False
    brace_depth = 0
    bracket_depth = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\" and in_quotes and i + 1 < n:
            buf.append(ch)
            buf.append(text[i + 1])
            i += 2
            continue
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
        elif not in_quotes:
            if ch == "{":
                brace_depth += 1
                buf.append(ch)
            elif ch == "}" and brace_depth > 0:
                brace_depth -= 1
                buf.append(ch)
            elif ch == "[":
                bracket_depth += 1
                buf.append(ch)
            elif ch == "]" and bracket_depth > 0:
                bracket_depth -= 1
                buf.append(ch)
            elif ch == "," and brace_depth == 0 and bracket_depth == 0:
                parts.append("".join(buf).strip())
                buf = []
            else:
                buf.append(ch)
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail or parts:
        parts.append(tail)
    return parts


def split_quoted_tab_pair(arg: str) -> Optional[Tuple[str, str]]:
    """
    Recover `"label"\\tvarName` when upstream INI omits the comma between a
    quoted label and its variable name.
    """
    m = _QUOTED_THEN_IDENT_RE.match(arg.strip())
    if m:
        return m.group(1), m.group(2)
    return None


def unquote(val: str) -> str:
    """Remove surrounding double quotes if present, keeping inner escapes intact."""
    s = val.strip()
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        # Only strip outer quotes when the opening quote actually closes at the end
        # (protects against '"A", "B"' being mistakenly unquoted into 'A", "B').
        in_q = False
        i = 0
        n = len(s)
        while i < n:
            ch = s[i]
            if ch == "\\" and in_q and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                in_q = not in_q
                if not in_q and i < n - 1:
                    return s
            i += 1
        return s[1:-1]
    return s


def parse_scalar_value(val: str) -> Any:
    """Parse int/float/bool when unambiguous, otherwise return clean string."""
    s = val.strip()
    if not s:
        return ""
    if s[0] == '"' and s[-1] == '"' and len(s) >= 2:
        uq = unquote(s)
        if uq != s:
            return uq
    if s.startswith("{") and s.endswith("}"):
        return s
    if "@@" in s or "@#" in s:
        return s
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    try:
        if re.fullmatch(r"[+-]?\d+", s):
            return int(s)
        if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+)(?:[eE][+-]?\d+)?", s):
            return float(s)
    except ValueError:
        pass
    return s


def extract_template_guard(line: str) -> Tuple[str, Optional[str]]:
    """Extract trailing inline `@@if_...` template guard if present."""
    m = TRAILING_IF_GUARD_RE.search(line)
    if m:
        return line[: m.start()].rstrip(), m.group(1)
    return line, None


def attach_guards(
    obj: Dict[str, Any],
    when_expr: Optional[str],
    template_guard: Optional[str],
    build_when_expr: Optional[str] = None,
) -> Dict[str, Any]:
    if when_expr:
        obj["when"] = when_expr
    if build_when_expr:
        obj["build_when"] = build_when_expr
    if template_guard:
        obj["template_guard"] = template_guard
    return obj


class ConditionStack:
    """Tracks `#if` (runtime) and `#ifdef/#ifndef` (build-time, tagged as ifdef(...)/ifndef(...))."""

    def __init__(self) -> None:
        # Each frame: (active_expr, previous_branches_negated, block_id)
        self._stack: List[Tuple[str, List[str], int]] = []
        self._next_block_id = 1

    def push_if(self, directive: str, expr: str) -> int:
        expr = expr.strip()
        if directive == "ifdef":
            cond = f"ifdef({expr})"
        elif directive == "ifndef":
            cond = f"ifndef({expr})"
        else:
            cond = expr
        bid = self._next_block_id
        self._next_block_id += 1
        self._stack.append((cond, [], bid))
        return bid

    def handle_elif(self, expr: str) -> Optional[int]:
        if not self._stack:
            return None
        prev_cond, prev_negs, bid = self._stack.pop()
        prev_negs = prev_negs + [f"!({prev_cond})"]
        self._stack.append((expr.strip(), prev_negs, bid))
        return bid

    def handle_else(self) -> Optional[int]:
        if not self._stack:
            return None
        prev_cond, prev_negs, bid = self._stack.pop()
        prev_negs = prev_negs + [f"!({prev_cond})"]
        self._stack.append(("", prev_negs, bid))
        return bid

    def pop_endif(self) -> Optional[int]:
        if not self._stack:
            return None
        _, _, bid = self._stack.pop()
        return bid

    def current_block_id(self) -> Optional[int]:
        return self._stack[-1][2] if self._stack else None

    def current_expr(self) -> Optional[str]:
        if not self._stack:
            return None
        parts: List[str] = []
        for cond, negs, _ in self._stack:
            parts.extend(negs)
            if cond:
                parts.append(cond)
        return " && ".join(parts) if parts else None
