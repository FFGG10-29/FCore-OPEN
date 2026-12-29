"""
Domain translator for `[UserDefined]` (`dialogs.yaml`).

Handles all 4 top-level containers cleanly:
  - `dialog` (title + field/display_only_field/runtime_value/command_button/
    slider/setting_selector/live_graph)
  - `indicator_panel` (off_label / on_label)
  - `readout_panel` (title / units)
  - `help_page` (title)
"""

from __future__ import annotations

from typing import Any, List

from .common import TranslationContext


def translate_dialogs(dialogs: List[Any], ctx: TranslationContext) -> None:
    for node in dialogs:
        if not isinstance(node, dict):
            continue

        node_type = node.get("type", "dialog")

        if node_type == "indicator_panel":
            for ind in node.get("indicators", []):
                if not isinstance(ind, dict):
                    continue
                if isinstance(ind.get("off_label"), str):
                    ind["off_label"] = ctx.lookup(ind["off_label"], domain="dialogs")
                if isinstance(ind.get("on_label"), str):
                    ind["on_label"] = ctx.lookup(ind["on_label"], domain="dialogs")
            continue

        if node_type == "readout_panel":
            for ro in node.get("readouts", []):
                if not isinstance(ro, dict):
                    continue
                if isinstance(ro.get("title"), str):
                    ro["title"] = ctx.lookup(ro["title"], domain="dialogs")
                if isinstance(ro.get("units"), str):
                    ro["units"] = ctx.lookup(ro["units"], domain="dialogs", is_unit=True)
            continue

        if node_type == "help_page":
            if isinstance(node.get("title"), str):
                node["title"] = ctx.lookup(node["title"], domain="dialogs")
            continue

        # Standard dialog
        if isinstance(node.get("title"), str):
            node["title"] = ctx.lookup(node["title"], domain="dialogs", is_menu=True)

        for item in node.get("items", []):
            if not isinstance(item, dict):
                continue
            it_type = item.get("type", "")
            if it_type in ("field", "display_only_field"):
                var_name = item.get("var") if isinstance(item.get("var"), str) else None
                if isinstance(item.get("label"), str):
                    item["label"] = ctx.lookup(
                        item["label"], domain="dialogs", param_name=var_name
                    )
            elif it_type in ("runtime_value", "command_button", "slider"):
                if isinstance(item.get("label"), str):
                    item["label"] = ctx.lookup(item["label"], domain="dialogs")
            elif it_type == "live_graph":
                if isinstance(item.get("title"), str):
                    item["title"] = ctx.lookup(item["title"], domain="dialogs")
            elif it_type == "setting_selector":
                if isinstance(item.get("label"), str):
                    item["label"] = ctx.lookup(item["label"], domain="dialogs")
                for opt in item.get("options", []):
                    if isinstance(opt, dict) and isinstance(opt.get("label"), str):
                        opt["label"] = ctx.lookup(opt["label"], domain="dialogs")
