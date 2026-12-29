"""
Parser for `[Constants]`, `[ConstantsExtensions]`, `[PcVariables]`, and
`[OutputChannels]`.

P1 #1 fix: Protocol directives (`pageValueWrite`, `retrieveConfigError`,
`writeBlocks`, `refreshLocalStoreOnActivity`) are routed to `constants.protocol`
instead of polluting `constants.fields`.
"""

from __future__ import annotations

import re
from typing import Any, Dict, Optional

from ..lexer import (
    KV_RE,
    attach_guards,
    parse_scalar_value,
    split_ts_args,
    unquote,
)

CONSTANTS_PROTOCOL_KEYS = {
    "endianness",
    "npages",
    "pagesize",
    "pageidentifier",
    "pagereadcommand",
    "pagewritecommand",
    "pagevaluewrite",
    "pagechunkwrite",
    "burncommand",
    "crc32checkcommand",
    "blockingfactor",
    "enable2ndbytecanid",
    "interwritedelay",
    "pageactivationdelay",
    "blockreadtimeout",
    "tswriteblocks",
    "writeblocks",
    "defaultwritedelay",
    "messageenvelopeformat",
    "retrievedatacommand",
    "retrieveconfigerror",
    "refreshlocalstoreonactivity",
    "page",
}

OUTPUTS_PROTOCOL_KEYS = {
    "ochgetcommand",
    "ochblocksize",
    "scatteredochgetcommand",
    "scatteredoffsetarray",
    "scatteredgetenabled",
}


def parse_constant_entry(
    name: str,
    rhs: str,
    current_page: Optional[int],
    when_expr: Optional[str],
    template_guard: Optional[str],
) -> Dict[str, Any]:
    """Parse a [Constants], [PcVariables], or [OutputChannels] field entry."""
    args = split_ts_args(rhs)
    if not args:
        return attach_guards({"name": name, "raw": rhs}, when_expr, template_guard)

    kind = args[0].lower()
    entry: Dict[str, Any] = {"name": name, "kind": kind}
    if current_page is not None:
        entry["page"] = current_page

    if kind == "scalar" and len(args) >= 3:
        entry["data_type"] = args[1]
        if re.fullmatch(r"\d+", args[2]) or "@@" in args[2]:
            entry["offset"] = parse_scalar_value(args[2])
            if len(args) > 3:
                entry["units"] = unquote(args[3])
            if len(args) > 4:
                entry["scale"] = parse_scalar_value(args[4])
            if len(args) > 5:
                entry["translate"] = parse_scalar_value(args[5])
            if len(args) > 6:
                entry["min"] = parse_scalar_value(args[6])
            if len(args) > 7:
                entry["max"] = parse_scalar_value(args[7])
            if len(args) > 8:
                entry["digits"] = parse_scalar_value(args[8])
            if len(args) > 9:
                entry["flags"] = args[9:]
        else:
            entry["units"] = unquote(args[2])
            if len(args) > 3:
                entry["min"] = parse_scalar_value(args[3])
            if len(args) > 4:
                entry["max"] = parse_scalar_value(args[4])
            if len(args) > 5:
                entry["digits"] = parse_scalar_value(args[5])
            if len(args) > 6:
                entry["flags"] = args[6:]
    elif kind == "bits" and len(args) >= 3:
        entry["data_type"] = args[1]
        if args[2].startswith("["):
            entry["bit_range"] = args[2]
            entry["options"] = [unquote(x) for x in args[3:]]
        else:
            entry["offset"] = parse_scalar_value(args[2])
            if len(args) > 3:
                entry["bit_range"] = args[3]
            if len(args) > 4:
                entry["options"] = [unquote(x) for x in args[4:]]
    elif kind == "array" and len(args) >= 3:
        entry["data_type"] = args[1]
        if args[2].startswith("["):
            entry["shape"] = args[2]
            idx = 3
        else:
            entry["offset"] = parse_scalar_value(args[2])
            if len(args) > 3:
                entry["shape"] = args[3]
            idx = 4
        if len(args) > idx:
            entry["units"] = unquote(args[idx])
        if len(args) > idx + 1:
            entry["scale"] = parse_scalar_value(args[idx + 1])
        if len(args) > idx + 2:
            entry["translate"] = parse_scalar_value(args[idx + 2])
        if len(args) > idx + 3:
            entry["min"] = parse_scalar_value(args[idx + 3])
        if len(args) > idx + 4:
            entry["max"] = parse_scalar_value(args[idx + 4])
        if len(args) > idx + 5:
            entry["digits"] = parse_scalar_value(args[idx + 5])
        if len(args) > idx + 6:
            entry["flags"] = args[idx + 6 :]
    elif kind == "string" and len(args) >= 3:
        entry["encoding"] = args[1]
        if len(args) >= 4 and (re.fullmatch(r"\d+", args[2]) or "@@" in args[2]):
            if current_page is not None:
                entry["offset"] = parse_scalar_value(args[2])
                entry["length"] = parse_scalar_value(args[3])
                if len(args) > 4:
                    entry["flags"] = args[4:]
            else:
                entry["length"] = parse_scalar_value(args[2])
                entry["extra"] = [parse_scalar_value(x) for x in args[3:]]
        else:
            entry["length"] = parse_scalar_value(args[2])
    elif kind == "continuouschannelvalue" and len(args) >= 2:
        entry["channel"] = args[1]
    else:
        entry["raw"] = rhs

    return attach_guards(entry, when_expr, template_guard)


class ConstantsSectionParser:
    def __init__(self, schema: Dict[str, Any], stats: Dict[str, int]) -> None:
        self.schema = schema
        self.stats = stats
        self.current_page: Optional[int] = None
        self.in_config_def_block = False

    def enter_constants(self) -> None:
        self.current_page = 1

    def mark_config_def_start(self, lineno: int) -> None:
        self.in_config_def_block = True
        self.schema["constants"]["slots"].append(
            {"type": "config_definition_start", "line": lineno}
        )
        self.stats["include_slots"] += 1

    def mark_config_def_end(self, lineno: int) -> None:
        self.in_config_def_block = False
        self.schema["constants"]["slots"].append(
            {"type": "config_definition_end", "line": lineno}
        )

    def handle_constants(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            self.schema["constants"]["slots"].append(
                attach_guards({"raw": clean_line}, when_expr, template_guard)
            )
            self.stats["raw_fallbacks"] += 1
            return

        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        if k_low == "page":
            p_val = parse_scalar_value(v)
            self.current_page = p_val if isinstance(p_val, int) else self.current_page
            self.schema["constants"]["pages"].append(
                attach_guards({"page": p_val}, when_expr, template_guard)
            )
        elif k_low in CONSTANTS_PROTOCOL_KEYS:
            args = split_ts_args(v)
            val: Any = (
                [parse_scalar_value(a) for a in args]
                if len(args) > 1
                else parse_scalar_value(v)
            )
            if when_expr or template_guard:
                proto = self.schema["constants"]["protocol"]
                proto.setdefault(k, [])
                if not isinstance(proto[k], list):
                    proto[k] = [proto[k]]
                proto[k].append(attach_guards({"value": val}, when_expr, template_guard))
            else:
                self.schema["constants"]["protocol"][k] = val
        else:
            entry = parse_constant_entry(
                k, v, self.current_page, when_expr, template_guard
            )
            if self.in_config_def_block:
                entry["in_config_def"] = True
            self.schema["constants"]["fields"].append(entry)
            self.stats["constants"] += 1

    def handle_constants_extensions(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        args = split_ts_args(v)
        item: Dict[str, Any] = {"directive": k}
        if len(args) == 1:
            item["target"] = unquote(args[0])
        elif len(args) >= 2:
            item["target"] = unquote(args[0])
            item["value"] = (
                parse_scalar_value(args[1])
                if len(args) == 2
                else [parse_scalar_value(a) for a in args[1:]]
            )
        self.schema["constants_extensions"].append(
            attach_guards(item, when_expr, template_guard)
        )

    def handle_outputs(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        if k_low in OUTPUTS_PROTOCOL_KEYS:
            self.schema["outputs"]["protocol"][k] = parse_scalar_value(v)
        elif v.startswith("{") and v.endswith("}"):
            self.schema["outputs"]["expressions"].append(
                attach_guards(
                    {"name": k, "expr": v[1:-1].strip()}, when_expr, template_guard
                )
            )
            self.stats["outputs_expressions"] += 1
        else:
            entry = parse_constant_entry(k, v, None, when_expr, template_guard)
            self.schema["outputs"]["channels"].append(entry)
            self.stats["outputs_channels"] += 1

    def handle_pc_variables(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        self.schema["pc_variables"].append(
            parse_constant_entry(k, v, None, when_expr, template_guard)
        )
        self.stats["pc_variables"] += 1
