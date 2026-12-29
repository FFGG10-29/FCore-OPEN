"""
Parser for `[GaugeConfigurations]`, `[FrontPage]`, `[Datalog]`, and
`[ControllerCommands]`.
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from ..lexer import (
    KV_RE,
    attach_guards,
    parse_scalar_value,
    split_ts_args,
    unquote,
)


class GaugesAndIoSectionParser:
    def __init__(self, schema: Dict[str, Any], stats: Dict[str, int]) -> None:
        self.schema = schema
        self.stats = stats
        self.current_gauge_category: Optional[str] = None

    def reset_section(self) -> None:
        self.current_gauge_category = None

    def handle_gauges(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        if k.lower() == "gaugecategory":
            self.current_gauge_category = unquote(v)
            return
        args = split_ts_args(v)
        g: Dict[str, Any] = {"id": k}
        if self.current_gauge_category:
            g["category"] = self.current_gauge_category
        if len(args) >= 11:
            g["channel"] = args[0]
            g["title"] = unquote(args[1])
            g["units"] = unquote(args[2])
            g["lo"] = parse_scalar_value(args[3])
            g["hi"] = parse_scalar_value(args[4])
            g["low_danger"] = parse_scalar_value(args[5])
            g["low_warning"] = parse_scalar_value(args[6])
            g["hi_warning"] = parse_scalar_value(args[7])
            g["hi_danger"] = parse_scalar_value(args[8])
            g["value_digits"] = parse_scalar_value(args[9])
            g["label_digits"] = parse_scalar_value(args[10])
        else:
            g["raw"] = v
        self.schema["gauges"].append(attach_guards(g, when_expr, template_guard))
        self.stats["gauges"] += 1

    def handle_commands(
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
        self.schema["commands"].append(
            attach_guards(
                {"id": k, "payload": [unquote(a) for a in args]},
                when_expr,
                template_guard,
            )
        )
        self.stats["commands"] += 1

    def handle_front_page(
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
        if k_low.startswith("gauge"):
            self.schema["front_page"]["gauges"].append(
                attach_guards({"slot": k, "gauge": v}, when_expr, template_guard)
            )
        elif k_low == "indicator":
            self.schema["front_page"]["indicators"].append(
                attach_guards(
                    {
                        "expr": args[0] if args else v,
                        "off_label": unquote(args[1]) if len(args) > 1 else "",
                        "on_label": unquote(args[2]) if len(args) > 2 else "",
                        "colors": args[3:] if len(args) > 3 else [],
                    },
                    when_expr,
                    template_guard,
                )
            )
        else:
            self.schema["other_sections"].setdefault("FrontPage", []).append(
                attach_guards({"key": k, "value": v}, when_expr, template_guard)
            )

    def handle_datalog(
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
        if k.lower() == "entry":
            dl: Dict[str, Any] = {
                "channel": args[0] if args else "",
                "label": unquote(args[1]) if len(args) > 1 else "",
                "type": args[2] if len(args) > 2 else "",
                "format": unquote(args[3]) if len(args) > 3 else "",
            }
            if len(args) > 4:
                dl["condition"] = args[4]
            self.schema["datalog"].append(attach_guards(dl, when_expr, template_guard))
            self.stats["datalog"] += 1
        else:
            self.schema["other_sections"].setdefault("Datalog", []).append(
                attach_guards({"key": k, "value": v}, when_expr, template_guard)
            )
