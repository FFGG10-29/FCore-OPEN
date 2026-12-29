"""Domain translator for `[TableEditor]` and `[CurveEditor]`."""

from __future__ import annotations

from typing import Any, List

from .common import TranslationContext


def translate_tables(tables: List[Any], ctx: TranslationContext) -> None:
    for tbl in tables:
        if not isinstance(tbl, dict):
            continue
        z_var = tbl.get("z_bins") if isinstance(tbl.get("z_bins"), str) else None
        if isinstance(tbl.get("title"), str):
            tbl["title"] = ctx.lookup(tbl["title"], domain="tables", param_name=z_var)
        for list_key in ("xy_labels", "up_down_label"):
            vals = tbl.get(list_key)
            if isinstance(vals, list):
                tbl[list_key] = [
                    ctx.lookup(v, domain="tables") if isinstance(v, str) else v
                    for v in vals
                ]


def translate_curves(curves: List[Any], ctx: TranslationContext) -> None:
    for crv in curves:
        if not isinstance(crv, dict):
            continue
        y_var = crv.get("y_bins") if isinstance(crv.get("y_bins"), str) else None
        if isinstance(crv.get("title"), str):
            crv["title"] = ctx.lookup(crv["title"], domain="curves", param_name=y_var)
        cols = crv.get("column_labels")
        if isinstance(cols, list):
            crv["column_labels"] = [
                ctx.lookup(v, domain="curves") if isinstance(v, str) else v
                for v in cols
            ]
