"""
Parser for `[CurveEditor]` and `[TableEditor]`.

P0 #4 fix: Tracks mutually-exclusive headers declared inside the same
`#if / #else / #endif` block (e.g. `lambdaTableTbl` vs `afrTableTbl`) so that
shared body properties (`xBins`, `yBins`, `zBins`, `xyLabels`, `topicHelp`,
`gridOrient`, `upDownLabel`) after `#endif` are attached to ALL headers in the
group instead of leaving earlier branches as empty shells.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from ..lexer import (
    KV_RE,
    attach_guards,
    parse_scalar_value,
    split_ts_args,
    unquote,
)


class EditorsSectionParser:
    def __init__(self, schema: Dict[str, Any], stats: Dict[str, int]) -> None:
        self.schema = schema
        self.stats = stats
        self._active_curves: List[Dict[str, Any]] = []
        self._curve_block_id: Optional[int] = None
        self._active_tables: List[Dict[str, Any]] = []
        self._table_block_id: Optional[int] = None

    def reset_section(self) -> None:
        self._active_curves = []
        self._curve_block_id = None
        self._active_tables = []
        self._table_block_id = None

    def _targets_for_prop(
        self,
        active: List[Dict[str, Any]],
        header_block_id: Optional[int],
        current_block_id: Optional[int],
    ) -> List[Dict[str, Any]]:
        if not active:
            return []
        # Still inside the same #if/#else block where the branch header was declared:
        # apply only to the current branch's header.
        if header_block_id is not None and current_block_id == header_block_id:
            return [active[-1]]
        # Outside the #if/#else block (after #endif): apply to all headers in the group.
        return active

    def handle_curve(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
        current_block_id: Optional[int],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        args = split_ts_args(v)
        if k_low == "curve":
            curve = attach_guards(
                {
                    "id": args[0] if args else v,
                    "title": unquote(args[1]) if len(args) > 1 else "",
                },
                when_expr,
                template_guard,
            )
            self.schema["curves"].append(curve)
            self.stats["curves"] += 1
            if (
                current_block_id is not None
                and current_block_id == self._curve_block_id
                and self._active_curves
                and self._active_curves[-1].get("when") != when_expr
            ):
                self._active_curves.append(curve)
            else:
                self._active_curves = [curve]
                self._curve_block_id = current_block_id
            return

        targets = self._targets_for_prop(
            self._active_curves, self._curve_block_id, current_block_id
        )
        for cur in targets:
            if k_low == "columnlabel":
                cur["column_labels"] = [unquote(a) for a in args]
            elif k_low == "xaxis":
                cur["x_axis"] = [parse_scalar_value(a) for a in args]
            elif k_low == "yaxis":
                cur["y_axis"] = [parse_scalar_value(a) for a in args]
            elif k_low == "xbins":
                cur["x_bins"] = args[0]
                if len(args) > 1:
                    cur["x_channel"] = args[1]
                if len(args) > 2:
                    cur["x_bins_extra"] = args[2:]
            elif k_low == "ybins":
                cur["y_bins"] = args[0]
                if len(args) > 1:
                    cur["y_channel"] = args[1]
            elif k_low == "gauge":
                cur["gauge"] = args[0]
            elif k_low == "topichelp":
                cur["topic_help"] = unquote(v)
            elif k_low == "size":
                cur["size"] = parse_scalar_value(v)
            else:
                cur[k] = (
                    [parse_scalar_value(a) for a in args]
                    if len(args) > 1
                    else parse_scalar_value(v)
                )

    def handle_table(
        self,
        clean_line: str,
        when_expr: Optional[str],
        template_guard: Optional[str],
        current_block_id: Optional[int],
    ) -> None:
        m_kv = KV_RE.match(clean_line)
        if not m_kv:
            return
        k, v = m_kv.group(1), m_kv.group(2).strip()
        k_low = k.lower()
        args = split_ts_args(v)
        if k_low == "table":
            tbl = attach_guards(
                {
                    "id": args[0] if args else v,
                    "map3d_id": args[1] if len(args) > 1 else "",
                    "title": unquote(args[2]) if len(args) > 2 else "",
                    "page": parse_scalar_value(args[3]) if len(args) > 3 else 1,
                },
                when_expr,
                template_guard,
            )
            self.schema["tables"].append(tbl)
            self.stats["tables"] += 1
            if (
                current_block_id is not None
                and current_block_id == self._table_block_id
                and self._active_tables
                and self._active_tables[-1].get("when") != when_expr
            ):
                self._active_tables.append(tbl)
            else:
                self._active_tables = [tbl]
                self._table_block_id = current_block_id
            return

        targets = self._targets_for_prop(
            self._active_tables, self._table_block_id, current_block_id
        )
        for tbl in targets:
            if k_low == "topichelp":
                tbl["topic_help"] = unquote(v)
            elif k_low == "xylabels":
                tbl["xy_labels"] = [unquote(a) for a in args]
            elif k_low == "xbins":
                tbl["x_bins"] = args[0]
                if len(args) > 1:
                    tbl["x_channel"] = args[1]
                if len(args) > 2:
                    tbl["x_flags"] = args[2:]
            elif k_low == "ybins":
                tbl["y_bins"] = args[0]
                if len(args) > 1:
                    tbl["y_channel"] = args[1]
                if len(args) > 2:
                    tbl["y_flags"] = args[2:]
            elif k_low == "zbins":
                tbl["z_bins"] = args[0]
            elif k_low == "gridheight":
                tbl["grid_height"] = parse_scalar_value(v)
            elif k_low == "gridorient":
                tbl["grid_orient"] = [parse_scalar_value(a) for a in args]
            elif k_low == "updownlabel":
                tbl["up_down_label"] = [unquote(a) for a in args]
            else:
                tbl[k] = (
                    [parse_scalar_value(a) for a in args]
                    if len(args) > 1
                    else parse_scalar_value(v)
                )
