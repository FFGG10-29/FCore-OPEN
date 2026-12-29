"""Domain translator for `[Menu]` (`menus.yaml`)."""

from __future__ import annotations

from typing import Any, List

from .common import TranslationContext


def _translate_menu_items(items: List[Any], ctx: TranslationContext) -> None:
    for item in items:
        if not isinstance(item, dict):
            continue
        if isinstance(item.get("label"), str):
            item["label"] = ctx.lookup(item["label"], domain="menus", is_menu=True)
        if isinstance(item.get("children"), list):
            _translate_menu_items(item["children"], ctx)


def translate_menus(menus: List[Any], ctx: TranslationContext) -> None:
    for md in menus:
        if not isinstance(md, dict):
            continue
        for menu in md.get("menus", []):
            if not isinstance(menu, dict):
                continue
            if isinstance(menu.get("title"), str):
                menu["title"] = ctx.lookup(menu["title"], domain="menus", is_menu=True)
            if isinstance(menu.get("items"), list):
                _translate_menu_items(menu["items"], ctx)
