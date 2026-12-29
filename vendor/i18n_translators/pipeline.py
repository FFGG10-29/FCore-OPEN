"""
Translation pipeline orchestrating all domain-specific translators in
`i18n_translators/`.

Guarantees:
  - Operates on structured schema dicts (deepcopy), never brittle regex line scans.
  - Only dispatches UI sections (`menus`, `dialogs`, `tables`, `curves`, `gauges`,
    `front_page`, `datalog`); protocol sections (`defines`, `constants`,
    `constants_extensions`, `outputs`, `pc_variables`, `commands`) are untouched.
"""

from __future__ import annotations

import copy
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

FCORE_STUDIO_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = FCORE_STUDIO_DIR.parent.parent
if str(REPO_ROOT / "tools") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools"))

from fcore_schema.yaml_emitter import dump_yaml, write_single_yaml, write_split_yaml  # noqa: E402

from .common import TranslationContext, _CJK_RE, field_hash, load_lang_pack
from .datalog_and_help import translate_datalog
from .dialogs import translate_dialogs
from .gauges_and_frontpage import translate_front_page, translate_gauges
from .menus import translate_menus
from .tables_and_curves import translate_curves, translate_tables


def _load_yaml(path: Path) -> Any:
    import yaml  # type: ignore

    try:
        from yaml import CSafeLoader as Loader
    except ImportError:
        from yaml import SafeLoader as Loader
    return yaml.load(path.read_text(encoding="utf-8", errors="replace"), Loader=Loader)


def translate_constants_labels(fields: Any, ctx: TranslationContext) -> None:
    """Populate display-only `label` on board constants from `fields[crc32(name)]`.

    Strictly leaves `name` and all protocol/offset/scale keys untouched.
    """
    if not isinstance(fields, list):
        return
    fields_map = ctx.pack["fields"]
    for fld in fields:
        if not isinstance(fld, dict):
            continue
        name = fld.get("name")
        if not isinstance(name, str) or not name.strip():
            continue
        cur_label = fld.get("label")
        if isinstance(cur_label, str) and _CJK_RE.search(cur_label):
            continue
        hit = fields_map.get(field_hash(name))
        if hit:
            fld["label"] = hit
            ctx._bump("constants_labels", True)


def translate_schema_dict(
    schema: Dict[str, Any],
    pack: Dict[str, Dict[str, str]],
) -> Tuple[Dict[str, Any], TranslationContext]:
    """Deep-copy `schema` and translate all UI sections via domain translators."""
    zh = copy.deepcopy(schema)
    ctx = TranslationContext(pack)

    if isinstance(zh.get("menus"), list):
        translate_menus(zh["menus"], ctx)
    if isinstance(zh.get("dialogs"), list):
        translate_dialogs(zh["dialogs"], ctx)
    if isinstance(zh.get("tables"), list):
        translate_tables(zh["tables"], ctx)
    if isinstance(zh.get("curves"), list):
        translate_curves(zh["curves"], ctx)
    if isinstance(zh.get("gauges"), list):
        translate_gauges(zh["gauges"], ctx)
    if isinstance(zh.get("front_page"), dict):
        translate_front_page(zh["front_page"], ctx)
    if isinstance(zh.get("datalog"), list):
        translate_datalog(zh["datalog"], ctx)
    # Only runs on expanded board schemas (templates have empty constants.fields)
    const_fields = (
        zh.get("constants", {}).get("fields")
        if isinstance(zh.get("constants"), dict)
        else None
    )
    if isinstance(const_fields, list) and const_fields:
        translate_constants_labels(const_fields, ctx)

    return zh, ctx


def write_missing_report(
    missing_path: Path,
    source_name: str,
    pack_path: Path,
    ctx: TranslationContext,
) -> None:
    missing_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "_meta": {
            "source": source_name,
            "lang_pack": str(pack_path),
            "untranslated_unique_texts": len(ctx.missing),
            "by_domain": ctx.stats,
        },
        "missing": {k: ctx.missing[k] for k in sorted(ctx.missing.keys())},
    }
    missing_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
    )


def translate_yaml_file(
    src_path: Path,
    dst_path: Path,
    pack_path: Path,
    missing_path: Optional[Path] = None,
) -> TranslationContext:
    """Translate a single FCore YAML file (e.g. `fcore.template.yaml`)."""
    pack = load_lang_pack(pack_path)
    schema = _load_yaml(src_path)
    zh_schema, ctx = translate_schema_dict(schema, pack)
    write_single_yaml(zh_schema, dst_path)
    if missing_path is not None:
        write_missing_report(missing_path, src_path.name, pack_path, ctx)
    return ctx


def translate_board_dir(
    src_dir: Path,
    dst_dir: Path,
    pack_path: Path,
    missing_path: Optional[Path] = None,
) -> TranslationContext:
    """Translate a KiCad-style split board YAML directory recursively (including
    sharded `constants/*.yaml`, `dialogs/*.yaml`, and `symbol_index.json`).
    """
    pack = load_lang_pack(pack_path)
    ctx = TranslationContext(pack)
    dst_dir.mkdir(parents=True, exist_ok=True)

    ui_handlers = {
        "menus.yaml": lambda d: translate_menus(d.get("menus", []), ctx),
        "dialogs.yaml": lambda d: translate_dialogs(d.get("dialogs", []), ctx),
        "tables.yaml": lambda d: translate_tables(d.get("tables", []), ctx),
        "curves.yaml": lambda d: translate_curves(d.get("curves", []), ctx),
        "gauges.yaml": lambda d: translate_gauges(d.get("gauges", []), ctx),
        "front_page.yaml": lambda d: translate_front_page(d.get("front_page", {}), ctx),
        "datalog.yaml": lambda d: translate_datalog(d.get("datalog", []), ctx),
    }

    translated_labels: Dict[str, str] = {}

    for sub in sorted(src_dir.rglob("*")):
        if not sub.is_file():
            continue
        rel = sub.relative_to(src_dir)
        out_sub = dst_dir / rel
        out_sub.parent.mkdir(parents=True, exist_ok=True)
        rel_posix = rel.as_posix()

        if sub.suffix.lower() != ".yaml":
            shutil.copy2(sub, out_sub)
            continue

        if rel_posix in ui_handlers:
            data = _load_yaml(sub)
            if isinstance(data, dict):
                ui_handlers[rel_posix](data)
                out_sub.write_text(dump_yaml(data), encoding="utf-8", newline="\n")
            else:
                shutil.copy2(sub, out_sub)
        elif rel.parts[0] == "dialogs":
            data = _load_yaml(sub)
            if isinstance(data, dict) and isinstance(data.get("dialogs"), list):
                translate_dialogs(data["dialogs"], ctx)
                out_sub.write_text(dump_yaml(data), encoding="utf-8", newline="\n")
            else:
                shutil.copy2(sub, out_sub)
        elif rel.parts[0] == "constants" and rel.name != "protocol.yaml":
            data = _load_yaml(sub)
            if isinstance(data, dict) and isinstance(data.get("fields"), list):
                translate_constants_labels(data["fields"], ctx)
                for fld in data["fields"]:
                    if isinstance(fld, dict) and isinstance(fld.get("name"), str) and isinstance(fld.get("label"), str):
                        translated_labels[fld["name"]] = fld["label"]
                out_sub.write_text(dump_yaml(data), encoding="utf-8", newline="\n")
            else:
                shutil.copy2(sub, out_sub)
        elif rel_posix == "index.yaml":
            data = _load_yaml(sub)
            if isinstance(data, dict) and isinstance(data.get("source"), dict):
                data["source"]["lang"] = "zh"
                out_sub.write_text(dump_yaml(data), encoding="utf-8", newline="\n")
            else:
                shutil.copy2(sub, out_sub)
        else:
            # Protocol & metadata files are copied verbatim (zero risk of corruption)
            shutil.copy2(sub, out_sub)

    # Keep symbol_index.json labels synchronized with translated constants
    sym_out = dst_dir / "symbol_index.json"
    if sym_out.is_file() and translated_labels:
        try:
            sym_data = json.loads(sym_out.read_text(encoding="utf-8"))
            if isinstance(sym_data, dict):
                for section_key in ("constants", "fields", "symbols"):
                    entries = sym_data.get(section_key)
                    if isinstance(entries, dict):
                        for k, entry in entries.items():
                            if isinstance(entry, dict) and k in translated_labels:
                                entry["label"] = translated_labels[k]
                    elif isinstance(entries, list):
                        for entry in entries:
                            if isinstance(entry, dict):
                                nm = entry.get("name")
                                if isinstance(nm, str) and nm in translated_labels:
                                    entry["label"] = translated_labels[nm]
                sym_out.write_text(
                    json.dumps(sym_data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
        except Exception:
            pass

    if missing_path is not None:
        write_missing_report(missing_path, src_dir.name, pack_path, ctx)
    return ctx
