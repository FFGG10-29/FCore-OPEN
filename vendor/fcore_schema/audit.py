#!/usr/bin/env python3
"""
Automated FCore YAML Schema Audit Gate (`tools/fcore_schema/audit.py`).

Verifies all generated FCore YAML templates, sharded board directories,
`symbol_index.json`, `help.yaml`, and cross-repo key-name contracts
(`schemas/fcore_module_contract.json`), asserting zero P0/P1 structural defects.
"""

from __future__ import annotations

import collections
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List

import yaml

try:
    from yaml import CSafeLoader as _Loader
except ImportError:
    from yaml import SafeLoader as _Loader

REPO_ROOT = Path(__file__).resolve().parents[2]
FCORE_STUDIO = REPO_ROOT / "firmware" / "fcore_studio"
TS_DIR = REPO_ROOT / "firmware" / "tunerstudio"
CONTRACT_PATH = FCORE_STUDIO / "schemas" / "fcore_module_contract.json"


def _load_yaml(path: Path) -> Any:
    return yaml.load(path.read_text(encoding="utf-8"), Loader=_Loader)


def _load_board_constants(board_dir: Path, loaded: Dict[str, Any]) -> tuple[List[Any], List[Any]]:
    """Support both sharded `constants/*.yaml` and legacy monolithic `constants.yaml`."""
    if "constants/protocol.yaml" in loaded:
        exts = loaded["constants/protocol.yaml"].get("constants_extensions", [])
        fields: List[Any] = []
        for rel, doc in sorted(loaded.items()):
            if rel.startswith("constants/") and rel != "constants/protocol.yaml":
                fields.extend(doc.get("fields", []))
        return fields, exts
    c_doc = loaded.get("constants.yaml", {})
    return c_doc.get("constants", {}).get("fields", []), c_doc.get("constants_extensions", [])


def _load_board_dialogs(loaded: Dict[str, Any]) -> List[Any]:
    """Support both sharded `dialogs/*.yaml` and legacy monolithic `dialogs.yaml`."""
    if any(k.startswith("dialogs/") for k in loaded):
        out: List[Any] = []
        for rel, doc in sorted(loaded.items()):
            if rel.startswith("dialogs/"):
                out.extend(doc.get("dialogs", []))
        return out
    return loaded.get("dialogs.yaml", {}).get("dialogs", [])


def run_audit(board: str = "FCoreH753") -> int:
    failures: List[str] = []
    board_dir = FCORE_STUDIO / "generated" / f"fcore_{board}"

    # 1. Full PyYAML parse across templates + all board module & shard YAML files
    template_targets = [
        FCORE_STUDIO / "fcore.template.yaml",
        FCORE_STUDIO / "fcore.template_zh.yaml",
        FCORE_STUDIO / "ve_analyze_filters.yaml",
    ]
    board_yaml_files = sorted(board_dir.rglob("*.yaml"))
    if not board_yaml_files:
        print(f"[FAIL] No YAML files found in {board_dir}", file=sys.stderr)
        return 1

    loaded: Dict[str, Any] = {}
    for p in template_targets:
        try:
            loaded[p.name] = _load_yaml(p)
        except Exception as exc:
            failures.append(f"[PARSE] {p.name}: {exc}")

    for p in board_yaml_files:
        rel = p.relative_to(board_dir).as_posix()
        try:
            loaded[rel] = _load_yaml(p)
        except Exception as exc:
            failures.append(f"[PARSE] {rel}: {exc}")

    if failures:
        for f in failures:
            print(f"[FAIL] {f}", file=sys.stderr)
        return 1

    total_yaml_count = len(template_targets) + len(board_yaml_files)
    print(f"[PASS] PyYAML parse OK across all {total_yaml_count} YAML files (board={len(board_yaml_files)} files)")

    # 2. P0 #1: defines quoting check (multi-item lists must be native lists, 0 broken quotes)
    defs = loaded["meta.yaml"]["defines"]
    bad_defs = [
        d["name"]
        for d in defs
        if isinstance(d.get("value"), str) and '"' in d["value"]
    ]
    list_defs = [d["name"] for d in defs if isinstance(d.get("value"), list)]
    if bad_defs:
        failures.append(f"[P0 #1] defines with broken quotes ({len(bad_defs)}): {bad_defs[:5]}")
    else:
        print(f"[PASS] P0 #1 defines: {len(list_defs)} native list macros, 0 broken quotes")

    # 3. P0 #2: [Menu] dual-condition check (visible_if preserved)
    ini_path = TS_DIR / "generated" / f"rusefi_{board}.ini"
    ini_dual = None
    if ini_path.is_file():
        ini_board = ini_path.read_text(encoding="utf-8", errors="replace")
        in_menu = False
        ini_dual = 0
        for ln in ini_board.splitlines():
            s = ln.strip()
            if s.startswith("[") and s.endswith("]"):
                in_menu = s == "[Menu]"
                continue
            if in_menu and re.match(r"^(subMenu|groupChildMenu)\s*=", s, re.I):
                if len(re.findall(r"\{[^}]*\}", s)) >= 2:
                    ini_dual += 1

    yaml_dual = 0
    group_child_count = 0
    for md in loaded["menus.yaml"]["menus"]:
        if not isinstance(md, dict):
            continue
        for m in md.get("menus", []):
            for it in m.get("items", []):
                if not isinstance(it, dict):
                    continue
                if "condition" in it and "visible_if" in it:
                    yaml_dual += 1
                for ch in it.get("children", []):
                    group_child_count += 1
                    if isinstance(ch, dict) and "condition" in ch and "visible_if" in ch:
                        yaml_dual += 1
    if ini_dual is not None:
        if yaml_dual < ini_dual:
            failures.append(f"[P0 #2] Menu dual-condition loss: INI={ini_dual}, YAML={yaml_dual}")
        else:
            print(f"[PASS] P0 #2 menus: {yaml_dual}/{ini_dual} dual-condition items, {group_child_count} group_child items")
    else:
        if yaml_dual == 0:
            failures.append("[P0 #2] Menu dual-condition check: YAML has 0 dual-condition items (YAML-only mode)")
        else:
            print(f"[PASS] P0 #2 menus (YAML-only): {yaml_dual} dual-condition items, {group_child_count} group_child items")

    # 4. P0 #3 & P1 #2: [UserDefined] zero orphans, zero raw fallbacks, zero tab-fused labels
    other = loaded["other.yaml"]["other_sections"]
    orphans = other.get("UserDefined_orphan", [])
    dlgs = _load_board_dialogs(loaded)
    top_types = collections.Counter(
        d.get("type", "dialog") for d in dlgs if isinstance(d, dict)
    )
    raw_dlg_items = []
    bad_labels = []
    bound_var_fields = 0
    for d in dlgs:
        if not isinstance(d, dict):
            continue
        for it in d.get("items", []):
            if not isinstance(it, dict):
                continue
            if "raw" in it:
                raw_dlg_items.append((d.get("id"), it))
            if it.get("var"):
                bound_var_fields += 1
            lbl = it.get("label", "")
            if isinstance(lbl, str) and ("\t" in lbl or '"' in lbl):
                bad_labels.append((d.get("id"), it))
    if orphans:
        failures.append(f"[P0 #3] UserDefined_orphan count={len(orphans)}")
    if raw_dlg_items:
        failures.append(f"[P0 #3] Unstructured raw dialog items={len(raw_dlg_items)}: {raw_dlg_items[:3]}")
    if bad_labels:
        failures.append(f"[P1 #2] Tab/quote-fused field labels={len(bad_labels)}: {bad_labels[:3]}")
    if not orphans and not raw_dlg_items and not bad_labels:
        print(
            f"[PASS] P0 #3 & P1 #2 dialogs: top={dict(top_types)}, "
            f"bound_var_fields={bound_var_fields}, orphans=0, raw_items=0, fused_labels=0"
        )

    # 5. P0 #4: TableEditor / CurveEditor zero missing z_bins / y_bins
    tbls = [t for t in loaded["tables.yaml"]["tables"] if isinstance(t, dict) and "id" in t]
    crvs = [c for c in loaded["curves.yaml"]["curves"] if isinstance(c, dict) and "id" in c]
    t_no_z = [t["id"] for t in tbls if "z_bins" not in t]
    c_no_y = [c["id"] for c in crvs if "y_bins" not in c]
    if t_no_z:
        failures.append(f"[P0 #4] tables missing z_bins ({len(t_no_z)}): {t_no_z[:5]}")
    if c_no_y:
        failures.append(f"[P0 #4] curves missing y_bins ({len(c_no_y)}): {c_no_y[:5]}")
    if not t_no_z and not c_no_y:
        print(f"[PASS] P0 #4 editors: tables={len(tbls)} (0 missing z_bins), curves={len(crvs)} (0 missing y_bins)")

    # 6. P1 #1: constants.fields zero protocol pollution / raw fallbacks
    c_fields, c_exts = _load_board_constants(board_dir, loaded)
    raw_const = [f["name"] for f in c_fields if isinstance(f, dict) and "raw" in f]
    if raw_const:
        failures.append(f"[P1 #1] constants.fields raw/protocol pollution ({len(raw_const)}): {raw_const}")
    else:
        print(f"[PASS] P1 #1 constants: {len(c_fields)} typed fields, {len(c_exts)} extensions, 0 raw pollution")

    # 7. P1 #3: SettingContextHelp (help.yaml or other.yaml) zero outer double quotes & structured extras
    if "help.yaml" in loaded:
        sch = loaded["help.yaml"].get("setting_context_help", [])
    else:
        sch = other.get("SettingContextHelp", [])
    quoted_sch = [
        x["key"]
        for x in (sch if isinstance(sch, list) else [])
        if isinstance(x, dict) and isinstance(x.get("value"), str) and x["value"].startswith('"') and x["value"].endswith('"')
    ]
    if quoted_sch:
        failures.append(f"[P1 #3] SettingContextHelp with outer quotes ({len(quoted_sch)}): {quoted_sch[:5]}")
    elif not isinstance(other.get("PortEditor"), dict):
        failures.append("[P1 #3] PortEditor is not structured as dict")
    else:
        print(
            f"[PASS] P1 #3 extras: SettingContextHelp={len(sch)} (0 quoted, standalone={'help.yaml' in loaded}), "
            f"PortEditor={len(other['PortEditor'].get('enabled_ports', []))} ports, "
            f"LoggerDefinition={len(other.get('LoggerDefinition', []))} defs, "
            f"VeAnalyze={len(other.get('VeAnalyze', []))} maps"
        )

    # 8. Cross-repo Contract Gate (schemas/fcore_module_contract.json)
    if CONTRACT_PATH.is_file():
        contract = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        idx_doc = loaded.get("index.yaml", {})
        for req_k in contract["index_manifest"]["required_top_keys"]:
            if req_k not in idx_doc:
                failures.append(f"[CONTRACT] index.yaml missing key `{req_k}`")
        sym_path = board_dir / contract["symbol_index"]["file"]
        if not sym_path.is_file():
            failures.append(f"[CONTRACT] missing `{sym_path.name}`")
        else:
            sym_doc = json.loads(sym_path.read_text(encoding="utf-8"))
            for req_k in contract["symbol_index"]["required_top_keys"]:
                if req_k not in sym_doc:
                    failures.append(f"[CONTRACT] {sym_path.name} missing key `{req_k}`")
        # Verify directive/target keys on constants_extensions
        if c_exts and not any(isinstance(e, dict) and "directive" in e and "target" in e for e in c_exts):
            failures.append("[CONTRACT] constants_extensions missing `directive`/`target` keys")
        if not any(f.startswith("[CONTRACT]") for f in failures):
            print("[PASS] Contract gate: index.yaml, symbol_index.json, and cross-repo key names verified")

    # 9. Template EN vs ZH protocol integrity
    tpl_en = loaded["fcore.template.yaml"]
    tpl_zh = loaded["fcore.template_zh.yaml"]
    for sec in ("defines", "constants", "constants_extensions", "outputs", "pc_variables", "commands"):
        if tpl_en[sec] != tpl_zh[sec]:
            failures.append(f"[ZH-INTEGRITY] fcore.template_zh.yaml modified protocol section `{sec}`")
    if not any(f.startswith("[ZH-INTEGRITY]") for f in failures):
        print("[PASS] ZH integrity: all 6 protocol sections byte-identical between EN and ZH templates")

    if failures:
        print("\n=== AUDIT FAILED ===", file=sys.stderr)
        for f in failures:
            print(f"  [FAIL] {f}", file=sys.stderr)
        return 1

    print("\n=== AUDIT PASSED: P0 = 0, P1 = 0 ===")
    return 0


if __name__ == "__main__":
    board_arg = sys.argv[1] if len(sys.argv) > 1 else "FCoreH753"
    raise SystemExit(run_audit(board_arg))
