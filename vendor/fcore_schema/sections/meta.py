"""
Parser for top-level keys, `#define`/`#unset` macros, `[SettingGroups]`,
`[MegaTune]`, `[TunerStudio]`, and `[BurstMode]`.

P0 #1 fix: `#define` comma-separated string lists (e.g. `gpio_list`,
`output_pin_e_list`, `adc_channel_e_list`) are parsed into native YAML arrays
instead of stripping outer quotes from the combined string.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from ..lexer import (
    KV_RE,
    attach_guards,
    parse_scalar_value,
    split_ts_args,
    strip_inline_comment,
    unquote,
)


def parse_define_value(raw_val: str) -> Any:
    """Parse a `#define` RHS into a native YAML list (if multi-item) or scalar."""
    cleaned = strip_inline_comment(raw_val).strip()
    if not cleaned:
        return ""
    args = split_ts_args(cleaned)
    if len(args) > 1:
        return [unquote(a) for a in args]
    return parse_scalar_value(cleaned)


class MetaSectionParser:
    def __init__(self, schema: Dict[str, Any], stats: Dict[str, int]) -> None:
        self.schema = schema
        self.stats = stats
        self.current_setting_group: Optional[Dict[str, Any]] = None

    def reset_section(self) -> None:
        self.current_setting_group = None

    def handle_define(
        self,
        name: str,
        raw_val: str,
        section: Optional[str],
        when_expr: Optional[str],
    ) -> None:
        self.schema["defines"].append(
            attach_guards(
                {
                    "name": name,
                    "value": parse_define_value(raw_val),
                    "section": section or "top",
                },
                when_expr,
                None,
            )
        )
        self.stats["defines"] += 1

    def handle_unset(
        self,
        name: str,
        section: Optional[str],
        when_expr: Optional[str],
    ) -> None:
        self.schema["defines"].append(
            attach_guards(
                {
                    "name": name,
                    "unset": True,
                    "section": section or "top",
                },
                when_expr,
                None,
            )
        )
        self.stats["defines"] += 1

    def handle_top_level(self, clean_line: str) -> None:
        m_kv = KV_RE.match(clean_line)
        if m_kv:
            self.schema["meta"]["top_level"][m_kv.group(1)] = parse_scalar_value(
                m_kv.group(2)
            )

    def handle_setting_groups(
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
        args = split_ts_args(v)
        if k_low == "settinggroup":
            self.current_setting_group = attach_guards(
                {
                    "id": args[0] if args else v,
                    "label": unquote(args[1]) if len(args) > 1 else "",
                    "options": [],
                },
                when_expr,
                template_guard,
            )
            self.schema["meta"]["setting_groups"].append(self.current_setting_group)
        elif k_low == "settingoption" and self.current_setting_group is not None:
            opt = attach_guards(
                {
                    "id": args[0] if args else v,
                    "label": unquote(args[1]) if len(args) > 1 else "",
                },
                when_expr,
                template_guard,
            )
            if len(args) > 2:
                opt["default"] = parse_scalar_value(args[2])
            self.current_setting_group["options"].append(opt)
        else:
            self.schema["other_sections"].setdefault("SettingGroups", []).append(
                attach_guards({"key": k, "value": v}, when_expr, template_guard)
            )

    def handle_meta_kv_section(
        self,
        section: str,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        target_key = {
            "MegaTune": "megatune",
            "TunerStudio": "tunerstudio",
            "BurstMode": "burst_mode",
        }[section]
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        parsed_v = parse_scalar_value(v)
        if when_expr or template_guard:
            self.schema["meta"][target_key][k] = attach_guards(
                {"value": parsed_v}, when_expr, template_guard
            )
        else:
            self.schema["meta"][target_key][k] = parsed_v
