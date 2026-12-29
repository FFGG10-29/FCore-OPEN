"""Domain translator for `[Datalog]` (`datalog.yaml`)."""

from __future__ import annotations

from typing import Any, List

from .common import TranslationContext


def translate_datalog(datalog: List[Any], ctx: TranslationContext) -> None:
    for entry in datalog:
        if not isinstance(entry, dict):
            continue
        if isinstance(entry.get("label"), str):
            entry["label"] = ctx.lookup(entry["label"], domain="datalog")
