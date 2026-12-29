"""
Main dispatch pipeline orchestrating all domain section parsers in `fcore_schema`.
"""

from __future__ import annotations

import datetime as _dt
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .lexer import (
    ConditionStack,
    DEFINE_RE,
    ELSE_RE,
    ENDIF_RE,
    IF_RE,
    SECTION_RE,
    SLOT_ONLY_RE,
    UNSET_RE,
    attach_guards,
    extract_template_guard,
    strip_inline_comment,
)
from .sections.constants import ConstantsSectionParser
from .sections.dialogs import DialogsSectionParser
from .sections.editors import EditorsSectionParser
from .sections.extras import ExtrasSectionParser
from .sections.gauges_and_io import GaugesAndIoSectionParser
from .sections.menus import MenusSectionParser
from .sections.meta import MetaSectionParser

_TS_PROPRIETARY_VIEW_SECTIONS = {"TuningViews", "EncodedData"}


def parse_ini_to_fcore_schema(
    ini_path: Path,
    keep_ts_views: bool = False,
) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """Parse a TunerStudio `.ini` or `.template.ini` into an isomorphic FCore dict."""
    raw_text = ini_path.read_text(encoding="utf-8", errors="replace").lstrip("\ufeff")
    raw_lines = raw_text.splitlines()
    is_template = "template" in ini_path.name.lower() or any(
        "@@" in ln for ln in raw_lines[:200]
    )
    return parse_ini_lines_to_fcore_schema(
        raw_lines,
        source_name=ini_path.name,
        keep_ts_views=keep_ts_views,
        is_template=is_template,
    )


def parse_ini_lines_to_fcore_schema(
    raw_lines: list[str],
    source_name: str = "<memory>",
    keep_ts_views: bool = False,
    is_template: Optional[bool] = None,
) -> Tuple[Dict[str, Any], Dict[str, int]]:
    """Parse INI lines in memory into an isomorphic FCore dict (zero disk I/O)."""
    if is_template is None:
        is_template = any("@@" in ln for ln in raw_lines[:200])

    schema: Dict[str, Any] = {
        "fcore_schema_version": "1.0",
        "source": {
            "file": source_name,
            "mode": "template" if is_template else "expanded",
            "generated_at": _dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "converter": "tools/fcore_schema/pipeline.py",
        },
        "defines": [],
        "meta": {
            "top_level": {},
            "setting_groups": [],
            "megatune": {},
            "tunerstudio": {},
            "burst_mode": {},
        },
        "constants": {
            "protocol": {},
            "pages": [],
            "slots": [],
            "fields": [],
        },
        "constants_extensions": [],
        "outputs": {
            "protocol": {},
            "slots": [],
            "channels": [],
            "expressions": [],
        },
        "pc_variables": [],
        "curves": [],
        "tables": [],
        "gauges": [],
        "menus": [],
        "dialogs": [],
        "commands": [],
        "front_page": {
            "gauges": [],
            "indicators": [],
        },
        "datalog": [],
        "other_sections": {},
    }

    stats: Dict[str, int] = {
        "total_lines": len(raw_lines),
        "sections_seen": 0,
        "defines": 0,
        "constants": 0,
        "outputs_channels": 0,
        "outputs_expressions": 0,
        "pc_variables": 0,
        "curves": 0,
        "tables": 0,
        "gauges": 0,
        "menus": 0,
        "dialogs": 0,
        "commands": 0,
        "datalog": 0,
        "include_slots": 0,
        "skipped_ts_views": 0,
        "raw_fallbacks": 0,
    }

    meta_p = MetaSectionParser(schema, stats)
    const_p = ConstantsSectionParser(schema, stats)
    edit_p = EditorsSectionParser(schema, stats)
    menu_p = MenusSectionParser(schema, stats)
    dlg_p = DialogsSectionParser(schema, stats)
    gio_p = GaugesAndIoSectionParser(schema, stats)
    ext_p = ExtrasSectionParser(schema, stats)

    cond_stack = ConditionStack()
    current_section: Optional[str] = None
    sections_seen_set = set()

    for lineno, raw_line in enumerate(raw_lines, start=1):
        stripped = raw_line.strip()
        if not stripped:
            continue

        # 1. Special template block markers inside comments
        if "CONFIG_DEFINITION_START" in stripped:
            const_p.mark_config_def_start(lineno)
            if is_template:
                schema["constants"]["slots"].append(
                    {"include_slot": "@@CONFIG_DEFINITION@@"}
                )
            continue
        if "CONFIG_DEFINITION_END" in stripped:
            const_p.mark_config_def_end(lineno)
            continue
        if "CONSTANTS_EXTENSIONS_GENERATED" in stripped:
            if is_template:
                schema["constants_extensions"].append(
                    {"include_slot": "@@CONSTANTS_EXTENSIONS_GENERATED@@"}
                )
            continue

        # 2. Pure comment lines
        if stripped.startswith(";"):
            continue

        # 3. Preprocessor directives
        if stripped.startswith("#"):
            m_def = DEFINE_RE.match(stripped)
            if m_def:
                d_val = (
                    m_def.group(2)
                    if m_def.group(2) is not None
                    else (m_def.group(3) or "")
                ).strip()
                meta_p.handle_define(
                    m_def.group(1), d_val, current_section, cond_stack.current_expr()
                )
                continue
            m_unset = UNSET_RE.match(stripped)
            if m_unset:
                meta_p.handle_unset(
                    m_unset.group(1), current_section, cond_stack.current_expr()
                )
                continue
            m_if = IF_RE.match(stripped)
            if m_if:
                directive = m_if.group(1)
                expr = strip_inline_comment(m_if.group(2))
                if directive == "elif":
                    cond_stack.handle_elif(expr)
                else:
                    cond_stack.push_if(directive, expr)
                continue
            if ELSE_RE.match(stripped):
                cond_stack.handle_else()
                continue
            if ENDIF_RE.match(stripped):
                cond_stack.pop_endif()
                continue

        # Strip inline `;` comments and trailing `@@if_...` guards
        clean_line = strip_inline_comment(raw_line).strip()
        if not clean_line:
            continue
        clean_line, template_guard = extract_template_guard(clean_line)
        when_expr = cond_stack.current_expr()
        block_id = cond_stack.current_block_id()

        # 4. Section header `[SectionName]`
        m_sec = SECTION_RE.match(clean_line)
        if m_sec:
            current_section = m_sec.group(1).strip()
            sections_seen_set.add(current_section)
            meta_p.reset_section()
            edit_p.reset_section()
            menu_p.reset_section()
            dlg_p.reset_section()
            gio_p.reset_section()
            ext_p.reset_section()
            if current_section == "Constants":
                const_p.enter_constants()
            continue

        # 4b. Skip TunerStudio MS Java Swing proprietary blobs
        if not keep_ts_views:
            if current_section in _TS_PROPRIETARY_VIEW_SECTIONS:
                stats["skipped_ts_views"] += 1
                continue
            if (
                clean_line.lower().startswith("include_file")
                and "tuning_views.ini" in clean_line.lower()
            ):
                stats["skipped_ts_views"] += 1
                continue

        # 5. Standalone template include slot `@@...@@`
        m_slot = SLOT_ONLY_RE.match(clean_line)
        if m_slot:
            slot_entry = attach_guards(
                {"include_slot": m_slot.group(1)}, when_expr, template_guard
            )
            stats["include_slots"] += 1
            if current_section == "Constants":
                schema["constants"]["slots"].append(slot_entry)
            elif current_section == "ConstantsExtensions":
                schema["constants_extensions"].append(slot_entry)
            elif current_section == "OutputChannels":
                schema["outputs"]["slots"].append(slot_entry)
            elif current_section == "PcVariables":
                schema["pc_variables"].append(slot_entry)
            elif current_section == "CurveEditor":
                schema["curves"].append(slot_entry)
            elif current_section == "TableEditor":
                schema["tables"].append(slot_entry)
            elif current_section == "GaugeConfigurations":
                schema["gauges"].append(slot_entry)
            elif current_section == "Menu":
                menu_p.append_slot(slot_entry)
            elif current_section == "UserDefined":
                dlg_p.append_slot(slot_entry) if hasattr(dlg_p, "append_slot") else schema["dialogs"].append(slot_entry)
            elif current_section == "ControllerCommands":
                schema["commands"].append(slot_entry)
            elif current_section == "FrontPage":
                schema["front_page"].setdefault("slots", []).append(slot_entry)
            elif current_section == "Datalog":
                schema["datalog"].append(slot_entry)
            else:
                sec_key = current_section or "top_level"
                schema["other_sections"].setdefault(sec_key, []).append(slot_entry)
            continue

        # 6. Top-level before any `[Section]`
        if current_section is None:
            meta_p.handle_top_level(clean_line)
            continue

        # 7. Dispatch to domain section parser
        if current_section == "SettingGroups":
            meta_p.handle_setting_groups(clean_line, when_expr, template_guard)
        elif current_section in ("MegaTune", "TunerStudio", "BurstMode"):
            meta_p.handle_meta_kv_section(
                current_section, clean_line, when_expr, template_guard
            )
        elif current_section == "Constants":
            const_p.handle_constants(clean_line, when_expr, template_guard)
        elif current_section == "ConstantsExtensions":
            const_p.handle_constants_extensions(clean_line, when_expr, template_guard)
        elif current_section == "OutputChannels":
            const_p.handle_outputs(clean_line, when_expr, template_guard)
        elif current_section == "PcVariables":
            const_p.handle_pc_variables(clean_line, when_expr, template_guard)
        elif current_section == "CurveEditor":
            edit_p.handle_curve(clean_line, when_expr, template_guard, block_id)
        elif current_section == "TableEditor":
            edit_p.handle_table(clean_line, when_expr, template_guard, block_id)
        elif current_section == "GaugeConfigurations":
            gio_p.handle_gauges(clean_line, when_expr, template_guard)
        elif current_section == "Menu":
            menu_p.handle_line(clean_line, when_expr, template_guard)
        elif current_section == "UserDefined":
            dlg_p.handle_line(clean_line, when_expr, template_guard)
        elif current_section == "ControllerCommands":
            gio_p.handle_commands(clean_line, when_expr, template_guard)
        elif current_section == "FrontPage":
            gio_p.handle_front_page(clean_line, when_expr, template_guard)
        elif current_section == "Datalog":
            gio_p.handle_datalog(clean_line, when_expr, template_guard)
        else:
            ext_p.handle_line(current_section, clean_line, when_expr, template_guard)

    stats["sections_seen"] = len(sections_seen_set)
    return schema, stats
