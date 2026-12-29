"""Domain translator for `[GaugeConfigurations]` and `[FrontPage]`."""

from __future__ import annotations

from typing import Any, Dict, List

from .common import TranslationContext


def translate_gauges(gauges: List[Any], ctx: TranslationContext) -> None:
    for g in gauges:
        if not isinstance(g, dict):
            continue
        if isinstance(g.get("title"), str):
            g["title"] = ctx.lookup(g["title"], domain="gauges")
        if isinstance(g.get("units"), str):
            g["units"] = ctx.lookup(g["units"], domain="gauges", is_unit=True)


def translate_front_page(front_page: Dict[str, Any], ctx: TranslationContext) -> None:
    if not isinstance(front_page, dict):
        return
    for ind in front_page.get("indicators", []):
        if not isinstance(ind, dict):
            continue
        if isinstance(ind.get("off_label"), str):
            ind["off_label"] = ctx.lookup(ind["off_label"], domain="front_page")
        if isinstance(ind.get("on_label"), str):
            ind["on_label"] = ctx.lookup(ind["on_label"], domain="front_page")
