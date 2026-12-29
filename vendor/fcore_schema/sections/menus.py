"""
Parser for `[Menu]`.

P0 #2 fix: Preserves both `{enableCondition}` and `{visibleCondition}` on
`subMenu` / `groupChildMenu` items instead of letting the second `{...}`
overwrite the first:
  - 1st `{...}` -> `condition` (enable condition)
  - 2nd `{...}` -> `visible_if` (visibility condition)
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from ..lexer import KV_RE, attach_guards, split_ts_args, unquote

# Recover upstream INI missing comma between target id and quoted label:
#   dcMotorActuatorHw\t\t\t"H-Bridge hardware"
_IDENT_THEN_QUOTED_RE = re.compile(r'^([A-Za-z_][A-Za-z0-9_.\-$@]*)[\t ]+("(?:[^"\\]|\\.)*")$')


def _build_menu_leaf(
    kind: str,
    args: List[str],
    when_expr: Optional[str],
    template_guard: Optional[str],
) -> Dict[str, Any]:
    if args:
        m_pair = _IDENT_THEN_QUOTED_RE.match(args[0].strip())
        if m_pair:
            args = [m_pair.group(1), m_pair.group(2)] + args[1:]
    item: Dict[str, Any] = {
        "type": kind,
        "target": args[0] if args else "",
        "label": unquote(args[1]) if len(args) > 1 else "",
    }
    conds: List[str] = []
    for extra in args[2:]:
        if not extra:
            continue
        if extra.startswith("{") and extra.endswith("}"):
            conds.append(extra)
        else:
            item.setdefault("flags", []).append(extra)
    if len(conds) >= 1:
        item["condition"] = conds[0]
    if len(conds) >= 2:
        item["visible_if"] = conds[1]
    if len(conds) > 2:
        item["extra_conditions"] = conds[2:]
    return attach_guards(item, when_expr, template_guard)


class MenusSectionParser:
    def __init__(self, schema: Dict[str, Any], stats: Dict[str, int]) -> None:
        self.schema = schema
        self.stats = stats
        self.current_menu_dialog: Optional[Dict[str, Any]] = None
        self.current_menu: Optional[Dict[str, Any]] = None
        self.current_group_menu: Optional[Dict[str, Any]] = None

    def reset_section(self) -> None:
        self.current_menu_dialog = None
        self.current_menu = None
        self.current_group_menu = None

    def append_slot(self, slot_entry: Dict[str, Any]) -> None:
        if self.current_menu is not None:
            self.current_menu["items"].append(slot_entry)
        else:
            self.schema["menus"].append(slot_entry)

    def handle_line(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            if clean_line.lower() == "std_separator":
                sep = attach_guards({"type": "separator"}, when_expr, template_guard)
                if self.current_group_menu is not None:
                    self.current_group_menu["children"].append(sep)
                elif self.current_menu is not None:
                    self.current_menu["items"].append(sep)
            elif self.current_menu is not None:
                self.current_menu["items"].append(
                    attach_guards(
                        {"type": "raw", "raw": clean_line}, when_expr, template_guard
                    )
                )
                self.stats["raw_fallbacks"] += 1
            return

        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        args = split_ts_args(v)
        if k_low == "menudialog":
            self.current_menu_dialog = attach_guards(
                {"menu_dialog": unquote(v), "menus": []},
                when_expr,
                template_guard,
            )
            self.schema["menus"].append(self.current_menu_dialog)
            self.current_menu = None
            self.current_group_menu = None
        elif k_low == "menu":
            if self.current_menu_dialog is None:
                self.current_menu_dialog = {"menu_dialog": "main", "menus": []}
                self.schema["menus"].append(self.current_menu_dialog)
            menu_obj: Dict[str, Any] = {
                "title": unquote(args[0]) if args else unquote(v),
                "items": [],
            }
            menu_conds = [
                a for a in args[1:] if a.startswith("{") and a.endswith("}")
            ]
            if len(menu_conds) >= 1:
                menu_obj["condition"] = menu_conds[0]
            if len(menu_conds) >= 2:
                menu_obj["visible_if"] = menu_conds[1]
            self.current_menu = attach_guards(menu_obj, when_expr, template_guard)
            self.current_menu_dialog["menus"].append(self.current_menu)
            self.current_group_menu = None
            self.stats["menus"] += 1
        elif k_low == "submenu":
            item = _build_menu_leaf("sub_menu", args, when_expr, template_guard)
            self.current_group_menu = None
            if self.current_menu is not None:
                self.current_menu["items"].append(item)
        elif k_low == "groupmenu":
            self.current_group_menu = attach_guards(
                {"type": "group_menu", "label": unquote(v), "children": []},
                when_expr,
                template_guard,
            )
            if self.current_menu is not None:
                self.current_menu["items"].append(self.current_group_menu)
        elif k_low == "groupchildmenu":
            item = _build_menu_leaf("group_child_menu", args, when_expr, template_guard)
            if self.current_group_menu is not None:
                self.current_group_menu["children"].append(item)
            elif self.current_menu is not None:
                self.current_menu["items"].append(item)
        else:
            if self.current_menu is not None:
                self.current_menu["items"].append(
                    attach_guards({"type": k, "raw": v}, when_expr, template_guard)
                )
