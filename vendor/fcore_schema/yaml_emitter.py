"""
Pure-stdlib YAML 1.2 emitter and single-file / KiCad-style split directory writers.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List

_YAML_BOOL_OR_NULL = {
    "true", "false", "null", "~", "yes", "no", "on", "off", "y", "n", "=", "<<",
}
_YAML_NUM_RE = re.compile(
    r"^[+-]?(?:0x[0-9a-fA-F]+|0o[0-7]+|\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)$"
)
_YAML_SPECIAL_START = set("-?:,[]{}#&*!|>'\"%@` ")


def _yaml_scalar(val: Any) -> str:
    if val is None:
        return "null"
    if isinstance(val, bool):
        return "true" if val else "false"
    if isinstance(val, (int, float)):
        return str(val)
    s = str(val)
    if s == "":
        return '""'
    needs_quote = (
        s[0] in _YAML_SPECIAL_START
        or s[-1] in (" ", "\t", ":")
        or s.lower() in _YAML_BOOL_OR_NULL
        or bool(_YAML_NUM_RE.match(s))
        or any(ch in s for ch in (": ", " #", "\n", "\r", "\t", '"', "'", "{", "}", "[", "]", ",", "\\", "@@", "@#"))
    )
    if not needs_quote:
        return s
    escaped = (
        s.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _is_compact_scalar_list(lst: List[Any]) -> bool:
    if not lst or len(lst) > 10:
        return False
    return all(
        isinstance(x, (int, float, bool))
        or (isinstance(x, str) and len(x) <= 28 and "\n" not in x)
        for x in lst
    )


def dump_yaml(data: Any, indent: int = 0) -> str:
    """Serialize nested dict/list/scalars to clean, valid YAML 1.2."""
    lines: List[str] = []
    _emit_yaml(data, indent, lines)
    return "\n".join(lines) + "\n"


def _emit_yaml(node: Any, indent: int, out: List[str]) -> None:
    pad = " " * indent
    if isinstance(node, dict):
        if not node:
            out.append(f"{pad}{{}}")
            return
        for k, v in node.items():
            key_str = _yaml_scalar(k)
            if isinstance(v, dict):
                if not v:
                    out.append(f"{pad}{key_str}: {{}}")
                else:
                    out.append(f"{pad}{key_str}:")
                    _emit_yaml(v, indent + 2, out)
            elif isinstance(v, list):
                if not v:
                    out.append(f"{pad}{key_str}: []")
                elif _is_compact_scalar_list(v):
                    flow = ", ".join(_yaml_scalar(x) for x in v)
                    out.append(f"{pad}{key_str}: [{flow}]")
                else:
                    out.append(f"{pad}{key_str}:")
                    _emit_yaml(v, indent + 2, out)
            else:
                out.append(f"{pad}{key_str}: {_yaml_scalar(v)}")
    elif isinstance(node, list):
        if not node:
            out.append(f"{pad}[]")
            return
        for item in node:
            if isinstance(item, dict) and item:
                items = list(item.items())
                first_k, first_v = items[0]
                first_key_str = _yaml_scalar(first_k)
                if isinstance(first_v, dict):
                    if not first_v:
                        out.append(f"{pad}- {first_key_str}: {{}}")
                    else:
                        out.append(f"{pad}- {first_key_str}:")
                        _emit_yaml(first_v, indent + 4, out)
                elif isinstance(first_v, list):
                    if not first_v:
                        out.append(f"{pad}- {first_key_str}: []")
                    elif _is_compact_scalar_list(first_v):
                        flow = ", ".join(_yaml_scalar(x) for x in first_v)
                        out.append(f"{pad}- {first_key_str}: [{flow}]")
                    else:
                        out.append(f"{pad}- {first_key_str}:")
                        _emit_yaml(first_v, indent + 4, out)
                else:
                    out.append(f"{pad}- {first_key_str}: {_yaml_scalar(first_v)}")
                if len(items) > 1:
                    rest = dict(items[1:])
                    _emit_yaml(rest, indent + 2, out)
            elif isinstance(item, list):
                if _is_compact_scalar_list(item):
                    flow = ", ".join(_yaml_scalar(x) for x in item)
                    out.append(f"{pad}- [{flow}]")
                else:
                    out.append(f"{pad}-")
                    _emit_yaml(item, indent + 2, out)
            else:
                out.append(f"{pad}- {_yaml_scalar(item)}")
    else:
        out.append(f"{pad}{_yaml_scalar(node)}")


def write_single_yaml(schema: Dict[str, Any], out_path: Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "# FCore Isomorphic ECU Schema (auto-generated from TunerStudio INI)\n"
        "# Upstream sync source stays in firmware/tunerstudio/ — do not hand-edit generated output.\n\n"
    )
    out_path.write_text(header + dump_yaml(schema), encoding="utf-8", newline="\n")


import hashlib
import json


_DOMAIN_RULES: List[tuple[str, tuple[str, ...]]] = [
    ("boost", ("boost", "wastegate", "turbo", "antilag", "als")),
    ("ignition", ("ign", "spark", "dwell", "coil", "knock", "timing", "multispark")),
    ("fuel", ("fuel", "ve", "inj", "lambda", "afr", "crank", "prime", "wallwetting", "stft", "ltft", "flex", "ethanol", "accelenrich")),
    ("idle", ("idle", "iac", "etb", "throttle", "pps", "pedal", "dfco", "coasting")),
    ("trigger", ("trigger", "cam", "vvt", "tooth", "sync", "firing", "cylinder")),
    ("can_tcu", ("can", "tcu", "trans", "gear", "shift", "obd", "wideband", "wbo", "gps")),
    ("io_pins", ("pin", "gpio", "adc", "spi", "uart", "sd", "led", "aux", "gppwm", "output", "input", "tach", "fan", "ac", "nitrous", "launch")),
    ("sensors", ("map", "maf", "clt", "iat", "oil", "baro", "temp", "press", "batt", "vbatt", "ego", "sensor", "therm", "vss", "speed")),
    ("diagnostics", ("diag", "test", "bench", "debug", "log", "sdlog", "status", "error", "warning", "protect", "limit", "rev")),
]


def _classify_domain(name: str, extra_hint: str = "") -> str:
    key = f"{name} {extra_hint}".lower()
    for domain, needles in _DOMAIN_RULES:
        for kw in needles:
            if kw in key:
                return domain
    return "misc"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _extract_ai_hint_summary(raw_hints: Any, key: str) -> Any:
    if not isinstance(raw_hints, dict):
        return None
    v = raw_hints.get(key)
    if v is None:
        return None
    if isinstance(v, str):
        return v
    if isinstance(v, dict):
        return v
    return str(v)


def _clean_display_label(raw: Any) -> str:
    text = str(raw or "").replace("&", "").strip()
    return text


def _harvest_field_labels(schema: Dict[str, Any]) -> Dict[str, str]:
    """Harvest human-readable display labels for constants from dialogs, tables, and curves."""
    is_zh = str(schema.get("source", {}).get("lang", "")).lower().startswith("zh")
    x_suffix = " - X 轴" if is_zh else " - X Axis"
    y_suffix = " - Y 轴" if is_zh else " - Y Axis"
    labels: Dict[str, str] = {}
    for dlg in schema.get("dialogs", []):
        if not isinstance(dlg, dict):
            continue
        for it in dlg.get("items", []):
            if not isinstance(it, dict):
                continue
            vname = str(it.get("var") or it.get("param") or "").strip()
            lbl = _clean_display_label(it.get("label"))
            if vname and lbl and lbl != vname:
                labels.setdefault(vname, lbl)
    for tbl in schema.get("tables", []):
        if not isinstance(tbl, dict):
            continue
        title = _clean_display_label(tbl.get("title"))
        zb = str(tbl.get("z_bins") or "").strip()
        if zb and title and title != zb:
            labels.setdefault(zb, title)
        xb = str(tbl.get("x_bins") or "").strip()
        xl = _clean_display_label(tbl.get("x_label"))
        if xb:
            if xl and xl != xb:
                labels.setdefault(xb, f"{title} · {xl}" if title and title != xl else xl)
            elif title and title != xb:
                labels.setdefault(xb, f"{title}{x_suffix}")
        yb = str(tbl.get("y_bins") or "").strip()
        yl = _clean_display_label(tbl.get("y_label"))
        if yb:
            if yl and yl != yb:
                labels.setdefault(yb, f"{title} · {yl}" if title and title != yl else yl)
            elif title and title != yb:
                labels.setdefault(yb, f"{title}{y_suffix}")
    for crv in schema.get("curves", []):
        if not isinstance(crv, dict):
            continue
        title = _clean_display_label(crv.get("title"))
        yb = str(crv.get("y_bins") or "").strip()
        if yb and title and title != yb:
            labels.setdefault(yb, title)
        xb = str(crv.get("x_bins") or "").strip()
        xl = _clean_display_label(crv.get("x_label"))
        if xb:
            if xl and xl != xb:
                labels.setdefault(xb, f"{title} · {xl}" if title and title != xl else xl)
            elif title and title != xb:
                labels.setdefault(xb, f"{title}{x_suffix}")
    return labels


def _build_symbol_index(
    schema: Dict[str, Any],
    field_to_file: Dict[str, str],
    dialog_to_file: Dict[str, str],
    signature: str,
    bundle_sha256: str,
) -> Dict[str, Any]:
    """Build O(1) inverted symbol index (`symbol_index.json`) for AI & FCoreTuner."""
    board = str(schema.get("source", {}).get("board", ""))
    meta = schema.get("meta", {}) if isinstance(schema.get("meta"), dict) else {}
    ai_hints = meta.get("ai_hints", {}) if isinstance(meta.get("ai_hints"), dict) else {}

    req_pwr: set[str] = set()
    read_only: set[str] = set()
    for ext in schema.get("constants_extensions", []):
        if not isinstance(ext, dict):
            continue
        d = str(ext.get("directive") or ext.get("key") or "").lower()
        t = str(ext.get("target") or ext.get("value") or "").strip()
        if d == "requirespowercycle" and t:
            req_pwr.add(t)
        elif d == "readonly" and t:
            read_only.add(t)

    # Map field name -> first owning dialog id
    field_dialog: Dict[str, str] = {}
    dialogs_idx: Dict[str, Any] = {}
    for dlg in schema.get("dialogs", []):
        if not isinstance(dlg, dict):
            continue
        did = str(dlg.get("id") or "")
        if not did:
            continue
        items = dlg.get("items", []) if isinstance(dlg.get("items"), list) else []
        fcount = 0
        for it in items:
            if not isinstance(it, dict):
                continue
            vname = str(it.get("var") or it.get("param") or "")
            if vname:
                fcount += 1
                field_dialog.setdefault(vname, did)
        dialogs_idx[did] = {
            "file": dialog_to_file.get(did, "dialogs/misc.yaml"),
            "title": str(dlg.get("title") or did),
            "type": str(dlg.get("type") or "dialog"),
            "field_count": fcount,
        }

    # Index fields (page, offset, kind, dtype, units, shard file, dialog, flags, ai_hint)
    fields_idx: Dict[str, Any] = {}
    field_units: Dict[str, str] = {}
    for fld in schema.get("constants", {}).get("fields", []):
        if not isinstance(fld, dict):
            continue
        name = str(fld.get("name") or "")
        if not name:
            continue
        units = str(fld.get("units") or "")
        if units:
            field_units[name] = units
        entry: Dict[str, Any] = {
            "file": field_to_file.get(name, "constants/misc.yaml"),
            "page": fld.get("page", 1),
            "offset": fld.get("offset", 0),
            "kind": str(fld.get("kind") or ""),
            "dtype": str(fld.get("data_type") or ""),
        }
        lbl = _clean_display_label(fld.get("label"))
        if lbl and lbl != name:
            entry["label"] = lbl
        if units:
            entry["units"] = units
        if name in field_dialog:
            entry["dialog"] = field_dialog[name]
        if name in req_pwr:
            entry["requires_power_cycle"] = True
        if name in read_only:
            entry["read_only"] = True
        ah = _extract_ai_hint_summary(ai_hints, name)
        if ah is not None:
            entry["ai_hint"] = ah
        fields_idx[name] = entry

    # Index tables & curves with axis units + ai_hint
    tables_idx: Dict[str, Any] = {}
    for tbl in schema.get("tables", []):
        if not isinstance(tbl, dict):
            continue
        tid = str(tbl.get("id") or "")
        if not tid:
            continue
        zb = str(tbl.get("z_bins") or "")
        xb = str(tbl.get("x_bins") or "")
        yb = str(tbl.get("y_bins") or "")
        tentry: Dict[str, Any] = {
            "file": "tables.yaml",
            "title": str(tbl.get("title") or tid),
            "z_bins": zb,
            "x_bins": xb,
            "y_bins": yb,
        }
        if xb in field_units:
            tentry["x_units"] = field_units[xb]
        if yb in field_units:
            tentry["y_units"] = field_units[yb]
        if zb in field_units:
            tentry["z_units"] = field_units[zb]
        ah = _extract_ai_hint_summary(ai_hints, tid) or _extract_ai_hint_summary(ai_hints, zb)
        if ah is not None:
            tentry["ai_hint"] = ah
        tables_idx[tid] = tentry

    curves_idx: Dict[str, Any] = {}
    for crv in schema.get("curves", []):
        if not isinstance(crv, dict):
            continue
        cid = str(crv.get("id") or "")
        if not cid:
            continue
        xb = str(crv.get("x_bins") or "")
        yb = str(crv.get("y_bins") or "")
        centry: Dict[str, Any] = {
            "file": "curves.yaml",
            "title": str(crv.get("title") or cid),
            "x_bins": xb,
            "y_bins": yb,
        }
        if xb in field_units:
            centry["x_units"] = field_units[xb]
        if yb in field_units:
            centry["y_units"] = field_units[yb]
        ah = _extract_ai_hint_summary(ai_hints, cid) or _extract_ai_hint_summary(ai_hints, yb)
        if ah is not None:
            centry["ai_hint"] = ah
        curves_idx[cid] = centry

    # Flat menu path index
    menus_idx: List[Dict[str, Any]] = []
    for md in schema.get("menus", []):
        if not isinstance(md, dict):
            continue
        for top in md.get("menus", []):
            if not isinstance(top, dict):
                continue
            top_title = str(top.get("title") or "").replace("&", "")
            for it in top.get("items", []):
                if not isinstance(it, dict):
                    continue
                if it.get("type") == "group_menu":
                    grp_title = str(it.get("title") or it.get("label") or "").replace("&", "")
                    for ch in it.get("children", []):
                        if not isinstance(ch, dict):
                            continue
                        tgt = str(ch.get("target") or "")
                        lbl = str(ch.get("label") or tgt).replace("&", "")
                        if tgt:
                            menus_idx.append({"target": tgt, "label": lbl, "path": f"{top_title} / {grp_title} / {lbl}"})
                else:
                    tgt = str(it.get("target") or "")
                    lbl = str(it.get("label") or tgt).replace("&", "")
                    if tgt:
                        menus_idx.append({"target": tgt, "label": lbl, "path": f"{top_title} / {lbl}"})

    return {
        "board": board,
        "signature": signature,
        "bundle_sha256": bundle_sha256,
        "fields": fields_idx,
        "tables": tables_idx,
        "curves": curves_idx,
        "dialogs": dialogs_idx,
        "menus": menus_idx,
    }


def write_split_yaml(schema: Dict[str, Any], out_dir: Path) -> List[Path]:
    """
    KiCad-style modular board YAML directory writer:
      - Shards `constants/` and `dialogs/` by functional domain (100-450 KB each)
      - Separates `SettingContextHelp` into standalone `help.yaml`
      - Emits `index.yaml` manifest (with signature, bundle_sha256, shards, checksums)
      - Emits `symbol_index.json` O(1) inverted index for AI & FCoreTuner
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    # Clean legacy monolithic files if present from earlier runs
    for legacy_name in ("constants.yaml", "dialogs.yaml"):
        legacy_p = out_dir / legacy_name
        if legacy_p.is_file():
            legacy_p.unlink(missing_ok=True)

    # Clean shard subdirs before rewriting
    for sub in ("constants", "dialogs"):
        sub_dir = out_dir / sub
        if sub_dir.is_dir():
            for old in sub_dir.glob("*.yaml"):
                old.unlink(missing_ok=True)
        sub_dir.mkdir(parents=True, exist_ok=True)

    # 1. Separate SettingContextHelp -> help.yaml (Optimization #5)
    other_sections = dict(schema.get("other_sections", {}))
    setting_context_help = other_sections.pop("SettingContextHelp", {})

    # 2. Harvest display labels from dialogs/tables/curves and shard constants.fields by domain
    field_labels = _harvest_field_labels(schema)
    const_shards_data: Dict[str, List[Any]] = {}
    field_to_file: Dict[str, str] = {}
    for fld in schema.get("constants", {}).get("fields", []):
        if isinstance(fld, dict):
            fname = str(fld.get("name", ""))
            if fname and fname in field_labels:
                cur = fld.get("label")
                hv = field_labels[fname]
                if not cur or (not any("\u4e00" <= ch <= "\u9fff" for ch in str(cur)) and any("\u4e00" <= ch <= "\u9fff" for ch in str(hv))):
                    fld["label"] = hv
        else:
            fname = ""
        dom = _classify_domain(fname)
        const_shards_data.setdefault(dom, []).append(fld)
        if fname:
            field_to_file[fname] = f"constants/{dom}.yaml"

    # 3. Shard dialogs by domain (Optimization #2)
    dialog_shards_data: Dict[str, List[Any]] = {}
    dialog_to_file: Dict[str, str] = {}
    for dlg in schema.get("dialogs", []):
        did = str(dlg.get("id", "")) if isinstance(dlg, dict) else ""
        dtitle = str(dlg.get("title", "")) if isinstance(dlg, dict) else ""
        dom = _classify_domain(did)
        dialog_shards_data.setdefault(dom, []).append(dlg)
        if did:
            dialog_to_file[did] = f"dialogs/{dom}.yaml"

    # 4. Assemble all module payloads (relative POSIX path -> payload)
    buckets: Dict[str, Any] = {
        "meta.yaml": {"defines": schema["defines"], "meta": schema["meta"]},
        "constants/protocol.yaml": {
            "constants": {
                "protocol": schema["constants"].get("protocol", {}),
                "pages": schema["constants"].get("pages", []),
                "slots": schema["constants"].get("slots", []),
            },
            "constants_extensions": schema["constants_extensions"],
        },
    }
    const_shard_files: List[str] = ["constants/protocol.yaml"]
    for dom in sorted(const_shards_data.keys()):
        rel = f"constants/{dom}.yaml"
        buckets[rel] = {"domain": dom, "fields": const_shards_data[dom]}
        const_shard_files.append(rel)

    buckets["outputs.yaml"] = {"outputs": schema["outputs"]}
    buckets["pc_variables.yaml"] = {"pc_variables": schema["pc_variables"]}
    buckets["curves.yaml"] = {"curves": schema["curves"]}
    buckets["tables.yaml"] = {"tables": schema["tables"]}
    buckets["gauges.yaml"] = {"gauges": schema["gauges"]}
    buckets["menus.yaml"] = {"menus": schema["menus"]}

    dialog_shard_files: List[str] = []
    for dom in sorted(dialog_shards_data.keys()):
        rel = f"dialogs/{dom}.yaml"
        buckets[rel] = {"domain": dom, "dialogs": dialog_shards_data[dom]}
        dialog_shard_files.append(rel)

    buckets["commands.yaml"] = {"commands": schema["commands"]}
    buckets["front_page.yaml"] = {"front_page": schema["front_page"]}
    buckets["datalog.yaml"] = {"datalog": schema["datalog"]}
    buckets["help.yaml"] = {"setting_context_help": setting_context_help}
    buckets["other.yaml"] = {"other_sections": other_sections}

    written: List[Path] = []
    checksums: Dict[str, str] = {}
    bundle_hasher = hashlib.sha256()

    for rel_path, payload in buckets.items():
        p = out_dir / rel_path
        p.parent.mkdir(parents=True, exist_ok=True)
        text = dump_yaml(payload)
        raw_bytes = text.encode("utf-8")
        p.write_bytes(raw_bytes)
        digest = _sha256_bytes(raw_bytes)
        checksums[rel_path] = digest
        bundle_hasher.update(f"{rel_path}:{digest}\n".encode("utf-8"))
        written.append(p)

    bundle_sha256 = bundle_hasher.hexdigest()[:16]
    signature = str(
        schema.get("meta", {}).get("tunerstudio", {}).get("signature", "")
    )

    # 5. Write O(1) inverted symbol_index.json (Optimization #1)
    sym_index = _build_symbol_index(
        schema,
        field_to_file=field_to_file,
        dialog_to_file=dialog_to_file,
        signature=signature,
        bundle_sha256=bundle_sha256,
    )
    sym_path = out_dir / "symbol_index.json"
    sym_path.write_text(
        json.dumps(sym_index, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
        newline="\n",
    )
    written.append(sym_path)

    # 6. Write upgraded index.yaml manifest (Optimization #1)
    index_payload: Dict[str, Any] = {
        "fcore_schema_version": schema["fcore_schema_version"],
        "source": schema["source"],
        "signature": signature,
        "bundle_sha256": bundle_sha256,
        "symbol_index": "symbol_index.json",
        "files": list(buckets.keys()),
        "shards": {
            "constants": const_shard_files,
            "dialogs": dialog_shard_files,
        },
        "checksums": checksums,
    }
    index_path = out_dir / "index.yaml"
    index_path.write_text(dump_yaml(index_payload), encoding="utf-8", newline="\n")
    written.insert(0, index_path)
    return written
