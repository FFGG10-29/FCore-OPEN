"""
Parser for `[UserDefined]`.

P0 #3 + P1 #2 fixes:
  - Recognizes all 4 top-level containers cleanly:
      1. `dialog`
      2. `indicatorPanel` (`type: indicator_panel`)
      3. `readoutPanel`   (`type: readout_panel`)  -> fixes 20 misplaced + 76 orphan items
      4. `help`           (`type: help_page`)      -> fixes 13 misplaced help pages + 785 text lines
  - Structurally parses `displayOnlyField`, `runtimeValue`, `gauge`, `readout`,
    `settingSelector` / `settingOption`, `text`, and `webHelp` (zero raw fallbacks).
  - Recovers upstream INI missing-comma `"label"\\tvarName` pairs in `field`
    entries so labels and variable names never get fused.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..lexer import (
    KV_RE,
    attach_guards,
    parse_scalar_value,
    split_quoted_tab_pair,
    split_ts_args,
    unquote,
)


def _normalize_field_args(args: List[str]) -> List[str]:
    """Fix `"label"\\tvarName` missing-comma pairs in `field`/`displayOnlyField`."""
    if not args:
        return args
    pair = split_quoted_tab_pair(args[0])
    if pair is not None:
        label_part, var_part = pair
        return [f'"{label_part}"', var_part] + args[1:]
    return args


def _parse_field_item(
    item_type: str,
    raw_args: List[str],
    when_expr: Optional[str],
    template_guard: Optional[str],
) -> Dict[str, Any]:
    args = _normalize_field_args(raw_args)
    label_raw = unquote(args[0]) if args else ""
    # Normalize accidental tab inside label text (e.g. "Engine\tRPM Over Target")
    label_clean = " ".join(label_raw.split("\t")) if "\t" in label_raw else label_raw
    fld: Dict[str, Any] = {"type": item_type, "label": label_clean}
    if len(args) > 1 and args[1]:
        # Handle edge case like `"ETB SENT input"\tEtbSentInput, 1, {cond}` where
        # a numeric flag or condition follows.
        fld["var"] = args[1]
    conds: List[str] = []
    extra_flags: List[str] = []
    for extra in args[2:]:
        if not extra:
            continue
        if extra.startswith("{") and extra.endswith("}"):
            conds.append(extra)
        else:
            extra_flags.append(extra)
    if len(conds) >= 1:
        fld["enable_if"] = conds[0]
    if len(conds) >= 2:
        fld["visible_if"] = conds[1]
    if extra_flags:
        fld["flags"] = extra_flags
    return attach_guards(fld, when_expr, template_guard)


def _parse_readout_entry(
    args: List[str],
    when_expr: Optional[str],
    template_guard: Optional[str],
) -> Dict[str, Any]:
    if len(args) == 1:
        return attach_guards({"gauge": args[0]}, when_expr, template_guard)
    item: Dict[str, Any] = {
        "channel": args[0],
        "title": unquote(args[1]) if len(args) > 1 else "",
        "units": unquote(args[2]) if len(args) > 2 else "",
    }
    if len(args) >= 11:
        item["lo"] = parse_scalar_value(args[3])
        item["hi"] = parse_scalar_value(args[4])
        item["low_danger"] = parse_scalar_value(args[5])
        item["low_warning"] = parse_scalar_value(args[6])
        item["hi_warning"] = parse_scalar_value(args[7])
        item["hi_danger"] = parse_scalar_value(args[8])
        item["value_digits"] = parse_scalar_value(args[9])
        item["label_digits"] = parse_scalar_value(args[10])
    elif len(args) > 3:
        item["extra"] = [parse_scalar_value(a) for a in args[3:]]
    return attach_guards(item, when_expr, template_guard)


class DialogsSectionParser:
    def __init__(self, schema: Dict[str, Any], stats: Dict[str, int]) -> None:
        self.schema = schema
        self.stats = stats
        self.current_dialog: Optional[Dict[str, Any]] = None
        self.current_live_graph: Optional[Dict[str, Any]] = None
        self.current_indicator_panel: Optional[Dict[str, Any]] = None
        self.current_readout_panel: Optional[Dict[str, Any]] = None
        self.current_help_page: Optional[Dict[str, Any]] = None
        self.current_setting_selector: Optional[Dict[str, Any]] = None

    def reset_section(self) -> None:
        self.current_dialog = None
        self.current_live_graph = None
        self.current_indicator_panel = None
        self.current_readout_panel = None
        self.current_help_page = None
        self.current_setting_selector = None

    def _clear_top_containers(self) -> None:
        self.current_dialog = None
        self.current_live_graph = None
        self.current_indicator_panel = None
        self.current_readout_panel = None
        self.current_help_page = None
        self.current_setting_selector = None

    def handle_line(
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

        # --- Top-level [UserDefined] containers ---
        if k_low == "dialog":
            self._clear_top_containers()
            dlg = attach_guards(
                {
                    "id": args[0] if args else v,
                    "title": unquote(args[1]) if len(args) > 1 else "",
                },
                when_expr,
                template_guard,
            )
            if len(args) > 2:
                dlg["layout"] = args[2]
            dlg["items"] = []
            self.schema["dialogs"].append(dlg)
            self.current_dialog = dlg
            self.stats["dialogs"] += 1
            return

        if k_low == "indicatorpanel":
            self._clear_top_containers()
            pnl = attach_guards(
                {
                    "type": "indicator_panel",
                    "id": args[0] if args else v,
                    "columns": parse_scalar_value(args[1]) if len(args) > 1 else 1,
                    "indicators": [],
                },
                when_expr,
                template_guard,
            )
            self.schema["dialogs"].append(pnl)
            self.current_indicator_panel = pnl
            return

        if k_low == "readoutpanel":
            self._clear_top_containers()
            rpnl = attach_guards(
                {
                    "type": "readout_panel",
                    "id": args[0] if args else v,
                    "columns": parse_scalar_value(args[1]) if len(args) > 1 else 1,
                    "readouts": [],
                },
                when_expr,
                template_guard,
            )
            self.schema["dialogs"].append(rpnl)
            self.current_readout_panel = rpnl
            return

        if k_low == "help":
            self._clear_top_containers()
            hp = attach_guards(
                {
                    "type": "help_page",
                    "id": args[0] if args else v,
                    "title": unquote(args[1]) if len(args) > 1 else "",
                    "lines": [],
                },
                when_expr,
                template_guard,
            )
            self.schema["dialogs"].append(hp)
            self.current_help_page = hp
            return

        # --- Container-specific children ---
        if k_low == "indicator" and self.current_indicator_panel is not None:
            ind = attach_guards(
                {
                    "expr": args[0] if args else v,
                    "off_label": unquote(args[1]) if len(args) > 1 else "",
                    "on_label": unquote(args[2]) if len(args) > 2 else "",
                },
                when_expr,
                template_guard,
            )
            if len(args) > 3:
                ind["colors"] = [a for a in args[3:]]
            self.current_indicator_panel["indicators"].append(ind)
            return

        if k_low == "readout" and self.current_readout_panel is not None:
            self.current_readout_panel["readouts"].append(
                _parse_readout_entry(args, when_expr, template_guard)
            )
            return

        if self.current_help_page is not None:
            if k_low == "text":
                self.current_help_page["lines"].append(unquote(v))
                return
            if k_low == "webhelp":
                self.current_help_page["web_help"] = unquote(v)
                return

        if self.current_dialog is not None:
            if k_low != "settingoption":
                self.current_setting_selector = None

            if k_low == "topichelp":
                self.current_dialog["topic_help"] = unquote(v)
            elif k_low == "field":
                self.current_dialog["items"].append(
                    _parse_field_item("field", args, when_expr, template_guard)
                )
            elif k_low == "displayonlyfield":
                self.current_dialog["items"].append(
                    _parse_field_item(
                        "display_only_field", args, when_expr, template_guard
                    )
                )
            elif k_low == "runtimevalue":
                rv: Dict[str, Any] = {
                    "type": "runtime_value",
                    "label": unquote(args[0]) if args else "",
                    "channel": args[1] if len(args) > 1 else "",
                }
                if len(args) > 2 and args[2]:
                    rv["enable_if"] = args[2]
                if len(args) > 3 and args[3]:
                    rv["visible_if"] = args[3]
                self.current_dialog["items"].append(
                    attach_guards(rv, when_expr, template_guard)
                )
            elif k_low == "panel":
                pnl_item: Dict[str, Any] = {
                    "type": "panel",
                    "ref": args[0] if args else v,
                }
                if len(args) > 1 and args[1]:
                    pnl_item["position"] = args[1]
                if len(args) > 2 and args[2]:
                    pnl_item["condition"] = args[2]
                self.current_dialog["items"].append(
                    attach_guards(pnl_item, when_expr, template_guard)
                )
            elif k_low == "gauge":
                g_item: Dict[str, Any] = {
                    "type": "gauge",
                    "gauge": args[0] if args else v,
                }
                if len(args) > 1 and args[1]:
                    g_item["position"] = args[1]
                self.current_dialog["items"].append(
                    attach_guards(g_item, when_expr, template_guard)
                )
            elif k_low == "commandbutton":
                btn: Dict[str, Any] = {
                    "type": "command_button",
                    "label": unquote(args[0]) if args else "",
                    "command": args[1] if len(args) > 1 else "",
                }
                if len(args) > 2 and args[2]:
                    btn["condition"] = args[2]
                self.current_dialog["items"].append(
                    attach_guards(btn, when_expr, template_guard)
                )
            elif k_low == "slider":
                sld: Dict[str, Any] = {
                    "type": "slider",
                    "label": unquote(args[0]) if args else "",
                    "var": args[1] if len(args) > 1 else "",
                }
                if len(args) > 2:
                    sld["orientation"] = args[2]
                if len(args) > 3:
                    sld["condition"] = args[3]
                self.current_dialog["items"].append(
                    attach_guards(sld, when_expr, template_guard)
                )
            elif k_low == "settingselector":
                sel = attach_guards(
                    {
                        "type": "setting_selector",
                        "label": unquote(args[0]) if args else "",
                        "options": [],
                    },
                    when_expr,
                    template_guard,
                )
                self.current_dialog["items"].append(sel)
                self.current_setting_selector = sel
            elif k_low == "settingoption" and self.current_setting_selector is not None:
                assignments: Dict[str, Any] = {}
                for assign in args[1:]:
                    if "=" in assign:
                        ak, av = assign.split("=", 1)
                        assignments[ak.strip()] = parse_scalar_value(av.strip())
                opt = attach_guards(
                    {
                        "label": unquote(args[0]) if args else "",
                        "assignments": assignments,
                    },
                    when_expr,
                    template_guard,
                )
                self.current_setting_selector["options"].append(opt)
            elif k_low == "livegraph":
                lg = attach_guards(
                    {
                        "type": "live_graph",
                        "id": args[0] if args else v,
                        "title": unquote(args[1]) if len(args) > 1 else "",
                        "position": args[2] if len(args) > 2 else "",
                        "lines": [],
                    },
                    when_expr,
                    template_guard,
                )
                self.current_dialog["items"].append(lg)
                self.current_live_graph = lg
            elif k_low == "graphline" and self.current_live_graph is not None:
                self.current_live_graph["lines"].append(args[0] if args else v)
            else:
                self.current_dialog["items"].append(
                    attach_guards({"type": k, "raw": v}, when_expr, template_guard)
                )
            return

        # Truly orphaned entry (should be 0 on well-formed INIs)
        self.schema["other_sections"].setdefault("UserDefined_orphan", []).append(
            attach_guards({"key": k, "value": v}, when_expr, template_guard)
        )
