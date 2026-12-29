"""
Parser for `[SettingContextHelp]`, `[PortEditor]`, `[LoggerDefinition]`,
`[VeAnalyze]`, and lossless preservation of any future/unknown upstream sections.

P1 #3 fixes:
  - `[SettingContextHelp]`: strips redundant outer double quotes from all 3592+
    help strings.
  - `[PortEditor]`, `[LoggerDefinition]`, `[VeAnalyze]`: structured YAML output
    instead of flat key/value dumps.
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


class ExtrasSectionParser:
    def __init__(self, schema: Dict[str, Any], stats: Dict[str, int]) -> None:
        self.schema = schema
        self.stats = stats
        self._current_logger: Optional[Dict[str, Any]] = None
        self._current_ve_map: Optional[Dict[str, Any]] = None

    def reset_section(self) -> None:
        self._current_logger = None
        self._current_ve_map = None

    def handle_line(
        self,
        section: str,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        if section == "SettingContextHelp":
            self._handle_context_help(clean_line, when_expr, template_guard)
        elif section == "PortEditor":
            self._handle_port_editor(clean_line, when_expr, template_guard)
        elif section == "LoggerDefinition":
            self._handle_logger_definition(clean_line, when_expr, template_guard)
        elif section == "VeAnalyze":
            self._handle_ve_analyze(clean_line, when_expr, template_guard)
        else:
            self._handle_generic(section, clean_line, when_expr, template_guard)

    def _handle_context_help(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        sec_list = self.schema["other_sections"].setdefault("SettingContextHelp", [])
        if m_kv:
            raw_v = m_kv.group(2).strip()
            # SettingContextHelp values are always single strings; strip outer quotes
            # even when inner unescaped quotes appear in upstream help text.
            if len(raw_v) >= 2 and raw_v[0] == '"' and raw_v[-1] == '"':
                val = raw_v[1:-1]
            else:
                val = unquote(raw_v)
            sec_list.append(
                attach_guards(
                    {"key": m_kv.group(1), "value": val},
                    when_expr,
                    template_guard,
                )
            )
        else:
            sec_list.append(attach_guards({"raw": clean_line}, when_expr, template_guard))
            self.stats["raw_fallbacks"] += 1

    def _handle_port_editor(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        pe = self.schema["other_sections"].setdefault("PortEditor", {})
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            pe.setdefault("raw_entries", []).append(
                attach_guards({"raw": clean_line}, when_expr, template_guard)
            )
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        args = split_ts_args(v)
        if k_low == "porteditor":
            pe["id"] = args[0] if args else v
            pe["title"] = unquote(args[1]) if len(args) > 1 else ""
        elif k_low == "enabledports":
            pe["enabled_ports_var"] = args[0] if args else ""
            pe["enabled_ports"] = [unquote(a) for a in args[1:]]
        elif k_low == "operators":
            pe["operators_var"] = args[0] if args else ""
            pe["operators"] = [unquote(a) for a in args[1:]]
        else:
            pe[k] = (
                [parse_scalar_value(a) for a in args]
                if len(args) > 1
                else parse_scalar_value(v)
            )

    def _handle_logger_definition(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        loggers = self.schema["other_sections"].setdefault("LoggerDefinition", [])
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        args = split_ts_args(v)
        if k_low == "loggerdef":
            self._current_logger = attach_guards(
                {
                    "id": args[0] if args else v,
                    "title": unquote(args[1]) if len(args) > 1 else "",
                    "type": args[2] if len(args) > 2 else "",
                    "record_fields": [],
                },
                when_expr,
                template_guard,
            )
            loggers.append(self._current_logger)
        elif self._current_logger is not None:
            if k_low == "recordfield":
                rf: Dict[str, Any] = {
                    "id": args[0] if args else "",
                    "label": unquote(args[1]) if len(args) > 1 else "",
                    "bit_offset": parse_scalar_value(args[2]) if len(args) > 2 else 0,
                    "bit_count": parse_scalar_value(args[3]) if len(args) > 3 else 1,
                    "scale": parse_scalar_value(args[4]) if len(args) > 4 else 1.0,
                    "units": unquote(args[5]) if len(args) > 5 else "",
                }
                self._current_logger["record_fields"].append(
                    attach_guards(rf, when_expr, template_guard)
                )
            elif k_low == "recorddef":
                self._current_logger["record_def"] = [
                    parse_scalar_value(a) for a in args
                ]
            else:
                self._current_logger[k] = parse_scalar_value(v)

    def _handle_ve_analyze(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        ve_list = self.schema["other_sections"].setdefault("VeAnalyze", [])
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            target = (
                self._current_ve_map.setdefault("includes", [])
                if self._current_ve_map is not None
                else ve_list
            )
            target.append(attach_guards({"raw": clean_line}, when_expr, template_guard))
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        args = split_ts_args(v)
        if k_low == "veanalyzemap":
            self._current_ve_map = attach_guards(
                {
                    "table": args[0] if args else "",
                    "target_table": args[1] if len(args) > 1 else "",
                    "lambda_channel": args[2] if len(args) > 2 else "",
                    "ego_channel": args[3] if len(args) > 3 else "",
                    "condition": args[4] if len(args) > 4 else "",
                    "filters": [],
                },
                when_expr,
                template_guard,
            )
            ve_list.append(self._current_ve_map)
        elif self._current_ve_map is not None:
            if k_low == "lambdatargettables":
                self._current_ve_map["lambda_target_tables"] = [
                    unquote(a) for a in args
                ]
            elif k_low == "filter":
                if len(args) == 1:
                    flt: Dict[str, Any] = {"id": args[0], "builtin": True}
                else:
                    flt = {
                        "id": args[0] if args else "",
                        "label": unquote(args[1]) if len(args) > 1 else "",
                        "channel": args[2] if len(args) > 2 else "",
                        "op": args[3] if len(args) > 3 else "",
                        "threshold": parse_scalar_value(args[4]) if len(args) > 4 else "",
                    }
                    if len(args) > 6 and args[6]:
                        flt["enabled_by_default"] = parse_scalar_value(args[6])
                self._current_ve_map["filters"].append(
                    attach_guards(flt, when_expr, template_guard)
                )
            else:
                self._current_ve_map[k] = (
                    [parse_scalar_value(a) for a in args]
                    if len(args) > 1
                    else parse_scalar_value(v)
                )
        else:
            ve_list.append(
                attach_guards({"key": k, "value": v}, when_expr, template_guard)
            )

    def _handle_generic(
        self,
        section: str,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        sec_list = self.schema["other_sections"].setdefault(section, [])
        m_kv = KV_RE.match(clean_line)
        if m_kv:
            sec_list.append(
                attach_guards(
                    {"key": m_kv.group(1), "value": m_kv.group(2).strip()},
                    when_expr,
                    template_guard,
                )
            )
        else:
            sec_list.append(attach_guards({"raw": clean_line}, when_expr, template_guard))
            self.stats["raw_fallbacks"] += 1
