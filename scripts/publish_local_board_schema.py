#!/usr/bin/env python3
"""
Package a first-party FCore board's already-generated EN + ZH modular YAML dirs
(e.g. `../FCoreEFI/firmware/fcore_studio/generated/fcore_FCoreH753[_zh]/`) into
Release zip archives under `FCore-OPEN/dist/`, verify 100% EN/ZH protocol parity,
and register the exact ECU `signature` into `schema_manifest.json`.

Optionally runs `gh release upload` when `--upload` is specified.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

OPEN_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_MANIFEST = OPEN_ROOT / "schema_manifest.json"
DEFAULT_DIST = OPEN_ROOT / "dist"
DEFAULT_FCORE_GENERATED = OPEN_ROOT.parent / "FCoreEFI" / "firmware" / "fcore_studio" / "generated"


def _load_validator(vendor_dir: Optional[Path] = None) -> Any:
    candidates = []
    if vendor_dir is not None:
        candidates.append(vendor_dir)
    candidates.append(OPEN_ROOT / "vendor")
    candidates.append(OPEN_ROOT.parent / "FCoreEFI" / "firmware" / "fcore_studio")
    for p in candidates:
        if (p / "validate_yaml.py").is_file():
            if str(p) not in sys.path:
                sys.path.insert(0, str(p))
            import validate_yaml  # type: ignore

            return validate_yaml
    raise RuntimeError("validate_yaml.py not found in FCore-OPEN/vendor or ../FCoreEFI/firmware/fcore_studio.")


def _extract_signature_from_index(index_yaml: Path) -> str:
    import yaml  # type: ignore

    data = yaml.safe_load(index_yaml.read_text(encoding="utf-8", errors="replace"))
    raw = str(data.get("signature", "")).strip()
    # Unwrap nested quotes like "\"rusEFI master.2026.12.29.FCoreH753.706220201\""
    while len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        raw = raw[1:-1].strip()
    if not raw:
        raise ValueError(f"Missing `signature` field in {index_yaml}")
    return raw


def _count_constants(board_dir: Path) -> int:
    sym = board_dir / "symbol_index.json"
    if sym.is_file():
        try:
            data = json.loads(sym.read_text(encoding="utf-8"))
            for k in ("constants", "fields", "symbols"):
                v = data.get(k)
                if isinstance(v, (dict, list)):
                    return len(v)
        except Exception:
            pass
    return 0


def _short_hash(signature: str) -> str:
    return hashlib.sha256(signature.encode("utf-8")).hexdigest()[:10]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


_ELEM_BYTES = {
    "U08": 1, "S08": 1,
    "U16": 2, "S16": 2,
    "U32": 4, "S32": 4, "F32": 4,
}
_DEFAULT_MACROS = {
    "LAMBDA": True,
    "HUNDREDTH_VE": False,
    "HUNDREDTH_IGN": False,
    "HUNDREDTH_TABLE_SWITCH": False,
    "THOUSANDTH_USER_TABLE": False,
    "THOUSANDTH_USER_CURVE": False,
}
_BIT_RANGE_RE = re.compile(r"\[?\s*(\d+)\s*:\s*(\d+)\s*\]?")
_SHAPE_RE = re.compile(r"\[?\s*(\d+)(?:\s*x\s*(\d+))?\s*\]?", re.IGNORECASE)


def _norm_type(t: Any) -> str:
    return re.sub(r"\s+", "", str(t or "U08")).upper()


def _elem_bytes(t: Any) -> int:
    return _ELEM_BYTES.get(_norm_type(t), 1)


def _eval_when(expr: Optional[str], macros: Dict[str, bool]) -> bool:
    if not expr:
        return True
    s = str(expr).strip()
    if not s:
        return True
    # Strip enclosing balanced parentheses
    while s.startswith("(") and s.endswith(")"):
        depth = 0
        balanced = True
        for i, ch in enumerate(s):
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0 and i < len(s) - 1:
                    balanced = False
                    break
        if balanced:
            s = s[1:-1].strip()
        else:
            break
    if "||" in s:
        return any(_eval_when(part, macros) for part in s.split("||"))
    if "&&" in s:
        return all(_eval_when(part, macros) for part in s.split("&&"))
    if s.startswith("!"):
        return not _eval_when(s[1:], macros)
    return bool(macros.get(s, False))


def _resolve_options(raw_opts: Any, defines_map: Dict[str, Any]) -> Tuple[List[str], List[int]]:
    if not isinstance(raw_opts, list) or not raw_opts:
        return [], []
    expanded: List[str] = []
    for item in raw_opts:
        s = str(item)
        if s.startswith("$"):
            ref = s[1:].strip()
            val = defines_map.get(ref)
            if isinstance(val, list):
                expanded.extend(str(x) for x in val)
                continue
        expanded.append(s)
    # Remove trailing empty placeholder if all options are empty
    if not expanded:
        return [], []
    values = list(range(len(expanded)))
    return expanded, values


def _pick_bins(array_defs: Dict[str, Dict[str, Any]], base: str, suffixes: List[str]) -> Optional[str]:
    if not base:
        return None
    for suf in suffixes:
        cand = base + suf
        if cand in array_defs:
            return cand
    return None


def _resolve_array_name(tid: str, array_defs: Dict[str, Dict[str, Any]]) -> str:
    if tid in array_defs:
        return tid
    for cand in (
        re.sub(r"Tbl$", "", tid, flags=re.IGNORECASE),
        re.sub(r"Table$", "", tid, flags=re.IGNORECASE),
        re.sub(r"Tbl$", "Table", tid, flags=re.IGNORECASE),
        tid + "Table",
    ):
        if cand in array_defs:
            return cand
    return tid


def _build_mp_index(zh_dir: Path, signature: str) -> Dict[str, Any]:
    import yaml  # type: ignore

    def load_yaml(p: Path) -> Dict[str, Any]:
        if not p.is_file():
            return {}
        data = yaml.safe_load(p.read_text(encoding="utf-8", errors="replace"))
        return data if isinstance(data, dict) else {}

    meta = load_yaml(zh_dir / "meta.yaml")
    macros = dict(_DEFAULT_MACROS)
    defines_map: Dict[str, Any] = {}
    for d in meta.get("defines", []) or []:
        if not isinstance(d, dict) or not d.get("name"):
            continue
        name = str(d["name"])
        if d.get("unset"):
            macros[name] = False
        elif "value" in d:
            defines_map[name] = d["value"]
            macros[name] = True

    proto_doc = load_yaml(zh_dir / "constants" / "protocol.yaml")
    proto = (proto_doc.get("constants") or {}).get("protocol") or {}
    page_sizes_raw = proto.get("pageSize") or []
    page_sizes = [int(x) for x in (page_sizes_raw if isinstance(page_sizes_raw, list) else [page_sizes_raw])]

    field_map: Dict[str, Dict[str, Any]] = {}
    array_defs: Dict[str, Dict[str, Any]] = {}
    fallback_fields: Dict[str, Dict[str, Any]] = {}
    opt_pool: List[Dict[str, Any]] = []
    opt_pool_keys: Dict[str, int] = {}

    def intern_options(opts: List[str], vals: List[int]) -> int:
        key = json.dumps([opts, vals], ensure_ascii=False, separators=(",", ":"))
        idx = opt_pool_keys.get(key)
        if idx is None:
            idx = len(opt_pool)
            opt_pool_keys[key] = idx
            opt_pool.append({"options": opts, "optionValues": vals})
        return idx

    def convert_field(f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        kind = str(f.get("kind", "")).strip()
        offset = f.get("offset")
        if offset is None:
            return None
        try:
            off_int = int(offset)
        except Exception:
            return None
        dt = _norm_type(f.get("data_type"))
        if kind == "scalar":
            rec: Dict[str, Any] = {"kind": "scalar", "dataType": dt, "offset": off_int}
            if f.get("scale") is not None:
                rec["scale"] = f["scale"]
            if f.get("translate") not in (None, 0, 0.0):
                rec["translate"] = f["translate"]
            if f.get("units"):
                rec["units"] = str(f["units"])
            if f.get("min") is not None:
                rec["lo"] = f["min"]
            if f.get("max") is not None:
                rec["hi"] = f["max"]
            if f.get("digits") not in (None, 0):
                rec["digits"] = int(f["digits"])
            return rec
        if kind == "bits":
            br = str(f.get("bit_range", ""))
            m = _BIT_RANGE_RE.search(br)
            if not m:
                return None
            b0, b1 = int(m.group(1)), int(m.group(2))
            bit_lo, bit_hi = (b0, b1) if b0 <= b1 else (b1, b0)
            rec = {"kind": "bits", "dataType": dt, "offset": off_int, "bitLo": bit_lo, "bitHi": bit_hi}
            opts, vals = _resolve_options(f.get("options"), defines_map)
            if opts:
                rec["optPoolId"] = intern_options(opts, vals)
            return rec
        if kind == "array":
            sm = _SHAPE_RE.search(str(f.get("shape", "")))
            x_size = int(sm.group(1)) if sm else 1
            y_size = int(sm.group(2)) if (sm and sm.group(2)) else 1
            byte_size = x_size * y_size * _elem_bytes(dt)
            rec = {
                "kind": "array",
                "dataType": dt,
                "offset": off_int,
                "xSize": x_size,
                "ySize": y_size,
                "byteSize": byte_size,
            }
            if f.get("scale") is not None:
                rec["scale"] = f["scale"]
            if f.get("translate") not in (None, 0, 0.0):
                rec["translate"] = f["translate"]
            if f.get("units"):
                rec["units"] = str(f["units"])
            if f.get("min") is not None:
                rec["lo"] = f["min"]
            if f.get("max") is not None:
                rec["hi"] = f["max"]
            if f.get("digits") not in (None, 0):
                rec["digits"] = int(f["digits"])
            return rec
        return None

    constants_dir = zh_dir / "constants"
    for p in sorted(constants_dir.glob("*.yaml")):
        if p.name == "protocol.yaml":
            continue
        doc = load_yaml(p)
        for f in doc.get("fields", []) or []:
            if not isinstance(f, dict) or not f.get("name"):
                continue
            name = str(f["name"])
            if name in field_map:
                continue
            active = _eval_when(f.get("when"), macros)
            conv = convert_field(f)
            if conv is None:
                continue
            if active:
                field_map[name] = conv
                if conv["kind"] == "array":
                    array_defs[name] = conv
            elif name not in fallback_fields:
                fallback_fields[name] = conv

    for name, conv in fallback_fields.items():
        if name not in field_map:
            field_map[name] = conv
            if conv["kind"] == "array":
                array_defs[name] = conv

    def fill_from_array(item: Dict[str, Any], arr: Optional[Dict[str, Any]]) -> bool:
        if not arr:
            return False
        item["offset"] = arr["offset"]
        item["dataType"] = arr["dataType"]
        item["scale"] = arr.get("scale", 1)
        item["translate"] = arr.get("translate", 0)
        if arr.get("units"):
            item["units"] = arr["units"]
        if arr.get("lo") is not None:
            item["lo"] = arr["lo"]
        if arr.get("hi") is not None:
            item["hi"] = arr["hi"]
        if arr.get("digits") is not None:
            item["digits"] = arr["digits"]
        item["byteSize"] = arr["byteSize"]
        return True

    def fill_bins(item: Dict[str, Any], arr_name: Optional[str], off_key: str, size_key: str) -> None:
        arr = array_defs.get(arr_name) if arr_name else None
        if not arr:
            return
        item[off_key] = arr["offset"]
        item[size_key] = arr["xSize"] * _elem_bytes(arr["dataType"])

    tables_out: List[Dict[str, Any]] = []
    table_ids: set[str] = set()
    for t in load_yaml(zh_dir / "tables.yaml").get("tables", []) or []:
        if not isinstance(t, dict) or not t.get("id"):
            continue
        if not _eval_when(t.get("when"), macros):
            continue
        tid = str(t["id"])
        if tid in table_ids:
            continue
        table_ids.add(tid)
        nm = str(t.get("z_bins") or "")
        if nm not in array_defs:
            nm = _resolve_array_name(tid, array_defs)
        rec_t: Dict[str, Any] = {
            "id": tid,
            "title": str(t.get("title") or tid),
            "arrayName": nm,
        }
        data_arr = array_defs.get(nm)
        if fill_from_array(rec_t, data_arr):
            rec_t["xSize"] = data_arr["xSize"]
            rec_t["ySize"] = data_arr["ySize"]
            if data_arr.get("lo") is not None:
                rec_t["zMin"] = data_arr["lo"]
            if data_arr.get("hi") is not None:
                rec_t["zMax"] = data_arr["hi"]
        else:
            rec_t["readOnly"] = True
        x_bins = str(t.get("x_bins") or "") or _pick_bins(array_defs, nm, ["RpmBins", "XBins", "Bins1"]) or _pick_bins(array_defs, re.sub(r"Table$", "", nm, flags=re.IGNORECASE), ["RpmBins", "XBins"]) or ""
        y_bins = str(t.get("y_bins") or "") or _pick_bins(array_defs, nm, ["LoadBins", "YBins", "Bins2"]) or _pick_bins(array_defs, re.sub(r"Table$", "", nm, flags=re.IGNORECASE), ["LoadBins", "YBins"]) or ""
        rec_t["xBinsName"] = x_bins
        rec_t["yBinsName"] = y_bins
        rec_t["xBinsLabel"] = x_bins
        rec_t["yBinsLabel"] = y_bins
        fill_bins(rec_t, x_bins, "xBinsOffset", "xBinSize")
        fill_bins(rec_t, y_bins, "yBinsOffset", "yBinSize")
        tables_out.append(rec_t)

    curves_out: List[Dict[str, Any]] = []
    curve_ids: set[str] = set()
    for c in load_yaml(zh_dir / "curves.yaml").get("curves", []) or []:
        if not isinstance(c, dict) or not c.get("id"):
            continue
        if not _eval_when(c.get("when"), macros):
            continue
        cid = str(c["id"])
        if cid in curve_ids:
            continue
        curve_ids.add(cid)
        nm = str(c.get("y_bins") or "")
        if nm not in array_defs:
            nm = _resolve_array_name(re.sub(r"Curve$", "", cid, flags=re.IGNORECASE), array_defs)
        rec_c: Dict[str, Any] = {
            "id": cid,
            "title": str(c.get("title") or cid),
            "yBinsName": str(c.get("y_bins") or nm),
            "xBinsName": str(c.get("x_bins") or ""),
        }
        data_arr = array_defs.get(nm)
        if fill_from_array(rec_c, data_arr):
            rec_c["size"] = data_arr["xSize"] * data_arr["ySize"]
            if data_arr.get("lo") is not None:
                rec_c["yMin"] = data_arr["lo"]
            if data_arr.get("hi") is not None:
                rec_c["yMax"] = data_arr["hi"]
        else:
            rec_c["readOnly"] = True
        fill_bins(rec_c, rec_c["xBinsName"], "xBinsOffset", "xBinSize")
        curves_out.append(rec_c)

    dialogs_out: List[Dict[str, Any]] = []
    dialog_ids: set[str] = set()
    dialogs_dir = zh_dir / "dialogs"
    for p in sorted(dialogs_dir.glob("*.yaml")):
        doc = load_yaml(p)
        for d in doc.get("dialogs", []) or []:
            if not isinstance(d, dict) or not d.get("id"):
                continue
            if d.get("type") in ("indicator_panel", "readout_panel", "help_page"):
                dialog_ids.add(str(d["id"]))
                continue
            did = str(d["id"])
            dialog_ids.add(did)
            fields_out: List[Dict[str, Any]] = []
            panels_out: List[str] = []
            for it in d.get("items", []) or []:
                if not isinstance(it, dict):
                    continue
                it_type = it.get("type")
                if it_type == "field":
                    var_name = str(it.get("var") or "").strip()
                    label = str(it.get("label") or "")
                    if var_name:
                        fc = field_map.get(var_name)
                        ctype = "info"
                        if fc:
                            if fc["kind"] == "scalar":
                                ctype = "number"
                            elif fc["kind"] == "bits":
                                pool_id = fc.get("optPoolId")
                                opts = (
                                    opt_pool[pool_id]["options"]
                                    if (isinstance(pool_id, int) and 0 <= pool_id < len(opt_pool))
                                    else []
                                )
                                valid_opts = [o for o in opts if str(o).strip().upper() != "INVALID"]
                                is_single_bit = int(fc.get("bitHi", 0)) == int(fc.get("bitLo", 0))
                                ctype = "toggle" if (is_single_bit and len(valid_opts) <= 2) else "picker"
                        fields_out.append({"label": label, "key": var_name, "cName": var_name, "type": ctype})
                    elif label:
                        fields_out.append({"label": label, "key": "", "type": "info"})
                elif it_type == "panel":
                    ref = str(it.get("ref") or "").strip()
                    if ref:
                        panels_out.append(ref)
            rec_d: Dict[str, Any] = {"id": did, "title": str(d.get("title") or did), "fields": fields_out}
            if panels_out:
                rec_d["panels"] = panels_out
            dialogs_out.append(rec_d)

    def convert_menu_items(items: Any) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for it in items or []:
            if not isinstance(it, dict):
                continue
            it_type = str(it.get("type") or "")
            label = str(it.get("label") or it.get("title") or "")
            children = it.get("children") or it.get("items")
            if it_type == "group_menu" or (isinstance(children, list) and children):
                out.append({"type": "group", "label": label, "items": convert_menu_items(children)})
                continue
            target = str(it.get("target") or "").strip()
            if not target or target == "std_separator":
                if target == "std_separator":
                    out.append({"type": "separator", "target": "std_separator", "label": ""})
                continue
            if target in table_ids:
                mapped = "table"
            elif target in curve_ids:
                mapped = "curve"
            elif target in dialog_ids:
                mapped = "dialog"
            else:
                mapped = "unknown"
            out.append({"type": mapped, "target": target, "label": label})
        return out

    menu_roots_out: List[Dict[str, Any]] = []
    menus_doc = load_yaml(zh_dir / "menus.yaml")
    top_menus = menus_doc.get("menus") or []
    if top_menus and isinstance(top_menus[0], dict):
        for root in top_menus[0].get("menus") or []:
            if not isinstance(root, dict):
                continue
            menu_roots_out.append({
                "label": str(root.get("title") or root.get("label") or ""),
                "items": convert_menu_items(root.get("items") or []),
            })

    return {
        "signature": signature,
        "pageSizes": page_sizes,
        "tables": tables_out,
        "curves": curves_out,
        "dialogs": dialogs_out,
        "fieldMap": field_map,
        "optionPool": opt_pool,
        "menuRoots": menu_roots_out,
        "generatedAt": int(_dt.datetime.now(_dt.timezone.utc).timestamp() * 1000),
    }


def _zip_dir(src_dir: Path, dst_zip: Path) -> None:
    dst_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_file():
                zf.write(file_path, arcname=file_path.relative_to(src_dir).as_posix())


def _load_manifest(path: Path) -> Dict[str, Any]:
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("schemas", {})
            data.setdefault("latest_by_board", {})
            return data
    return {
        "manifest_version": "1.0",
        "updated_at": "",
        "upstream_source": "https://content.epicefi.com/firmware/latest/",
        "latest_by_board": {},
        "schemas": {},
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Package first-party FCore board EN/ZH YAML dirs into FCore-OPEN dist/ & manifest."
    )
    parser.add_argument("--board", type=str, default="FCoreH753", help="Board name (default: FCoreH753).")
    parser.add_argument(
        "--generated-dir",
        type=Path,
        default=DEFAULT_FCORE_GENERATED,
        help="Path to FCoreEFI/firmware/fcore_studio/generated.",
    )
    parser.add_argument("--repo", type=str, default="FFGG10-29/FCore-OPEN", help="GitHub owner/repo.")
    parser.add_argument(
        "--release-tag",
        type=str,
        default="schemas-latest",
        help="GitHub Release tag hosting the YAML zip assets.",
    )
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--dist-dir", type=Path, default=DEFAULT_DIST)
    parser.add_argument("--vendor-dir", type=Path, default=None)
    parser.add_argument(
        "--upload",
        action="store_true",
        help="Upload generated zips to GitHub Release immediately via `gh release upload --clobber`.",
    )
    args = parser.parse_args(argv)

    en_dir = args.generated_dir / f"fcore_{args.board}"
    zh_dir = args.generated_dir / f"fcore_{args.board}_zh"
    if not en_dir.is_dir() or not zh_dir.is_dir():
        print(f"[ERROR] Expected both {en_dir} and {zh_dir} to exist.", file=sys.stderr)
        return 1

    validate_yaml = _load_validator(args.vendor_dir)
    errs: List[str] = []
    errs.extend(validate_yaml.validate_board_dir(en_dir))
    errs.extend(validate_yaml.validate_board_dir(zh_dir))
    errs.extend(validate_yaml.validate_en_zh_parity(en_dir, zh_dir))
    if errs:
        for e in errs[:20]:
            print(f"[FAIL] {e}", file=sys.stderr)
        return 1

    sig = _extract_signature_from_index(en_dir / "index.yaml")
    sig_id = _short_hash(sig)

    en_zip_name = f"fcore_{args.board}_{sig_id}_en.zip"
    zh_zip_name = f"fcore_{args.board}_{sig_id}_zh.zip"
    mp_idx_name = f"fcore_{args.board}_{sig_id}_mp_index.json"
    en_zip = args.dist_dir / en_zip_name
    zh_zip = args.dist_dir / zh_zip_name
    mp_idx_path = args.dist_dir / mp_idx_name
    _zip_dir(en_dir, en_zip)
    _zip_dir(zh_dir, zh_zip)

    mp_index = _build_mp_index(zh_dir, sig)
    mp_idx_bytes = json.dumps(mp_index, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    mp_idx_path.parent.mkdir(parents=True, exist_ok=True)
    mp_idx_path.write_bytes(mp_idx_bytes)
    mp_idx_size = len(mp_idx_bytes)
    if mp_idx_size > 3 * 1024 * 1024:
        print(
            f"[ERROR] {mp_idx_name} is {mp_idx_size / (1024 * 1024):.2f} MB (> 3 MB limit); trimming required.",
            file=sys.stderr,
        )
        return 1

    release_base = f"https://github.com/{args.repo}/releases/download/{args.release_tag}"
    manifest = _load_manifest(args.manifest)
    manifest["schemas"][sig] = {
        "board": args.board,
        "channel": "fcore_official",
        "signature": sig,
        "release_tag": args.release_tag,
        "en_zip": f"{release_base}/{en_zip_name}",
        "zh_zip": f"{release_base}/{zh_zip_name}",
        "en_sha256": _sha256_file(en_zip),
        "zh_sha256": _sha256_file(zh_zip),
        "mp_index_file": mp_idx_name,
        "mp_index_url": f"{release_base}/{mp_idx_name}",
        "mp_index_sha256": _sha256_file(mp_idx_path),
        "mp_index_size_bytes": mp_idx_size,
        "constants_count": _count_constants(en_dir),
        "generated_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }
    manifest["latest_by_board"][args.board] = sig
    manifest["updated_at"] = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    args.manifest.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"[OK] Packaged {args.board} ({sig})")
    print(f"     EN       -> {en_zip}")
    print(f"     ZH       -> {zh_zip}")
    print(f"     MP INDEX -> {mp_idx_path} ({mp_idx_size / 1024:.1f} KB, tables={len(mp_index['tables'])}, curves={len(mp_index['curves'])}, dialogs={len(mp_index['dialogs'])}, fieldMap={len(mp_index['fieldMap'])}, menuRoots={len(mp_index['menuRoots'])})")
    print(f"     Manifest updated -> {args.manifest}")

    if args.upload:
        # Ensure release exists, then upload zips + mp index
        chk = subprocess.run(
            ["gh", "release", "view", args.release_tag, "--repo", args.repo],
            capture_output=True,
            text=True,
        )
        if chk.returncode != 0:
            subprocess.run(
                [
                    "gh",
                    "release",
                    "create",
                    args.release_tag,
                    "--repo",
                    args.repo,
                    "--title",
                    f"FCore Dual-Language Board Schemas ({args.release_tag})",
                    "--notes",
                    "Official FCoreH753 & upstream epicEFI dual-language YAML schema packages.",
                ],
                check=True,
            )
        subprocess.run(
            [
                "gh",
                "release",
                "upload",
                args.release_tag,
                str(en_zip),
                str(zh_zip),
                str(mp_idx_path),
                "--repo",
                args.repo,
                "--clobber",
            ],
            check=True,
        )
        print(f"[OK] Uploaded {en_zip_name}, {zh_zip_name} & {mp_idx_name} to {args.repo}@{args.release_tag}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
