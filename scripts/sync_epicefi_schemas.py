#!/usr/bin/env python3
"""
Sync upstream epicEFI `.ini` files from https://content.epicefi.com/firmware/latest/
(or a dated archive https://content.epicefi.com/firmware/<YYYY-MM-DD>/), convert each
INI into dual-language FCore modular YAML packages (EN + ZH), run strict protocol
parity verification, pack Release zip archives into `dist/`, and update
`schema_manifest.json` keyed by exact ECU `signature`.

Strict policy:
  - Extracts ONLY `*.ini` from upstream bundle zips and immediately deletes the zip.
  - Never stores or redistributes any upstream firmware binaries (`.bin`/`.elf`/`.srec`).
  - Refuses to publish any board if unexpanded placeholders or EN/ZH protocol drift occur.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import hashlib
import json
import re
import shutil
import sys
import tempfile
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))
from publish_local_board_schema import _build_mp_index  # noqa: E402

OPEN_ROOT = _SCRIPTS_DIR.parent
DEFAULT_UPSTREAM_URL = "https://content.epicefi.com/firmware/latest/"
DEFAULT_MANIFEST = OPEN_ROOT / "schema_manifest.json"
DEFAULT_DIST = OPEN_ROOT / "dist"
DEFAULT_USER_AGENT = "Mozilla/5.0 (compatible; FCore-Schema-Sync/1.0)"

# Popular epicEFI boards synced by default when neither --boards nor --all is passed
DEFAULT_BOARDS = [
    "proteus_f4",
    "proteus_f7",
    "proteus_h7",
    "uaefi",
    "uaefi121",
    "EFIPRO_H7",
    "microrusefi",
    "MEGA144H7",
    "f407",
]

_HREF_ZIP_RE = re.compile(r'href=["\']([^"\']+\.zip)["\']', re.IGNORECASE)
_SIGNATURE_RE = re.compile(r'^\s*signature\s*=\s*"([^"]+)"', re.MULTILINE)


def _setup_converter_imports(vendor_dir: Optional[Path] = None) -> Tuple[Any, Any, Any, Path]:
    """Locate pure-Python FCore schema converter, translator, validator, and lang.zh.json.

    Search order:
      1. `--vendor-dir` (explicit override)
      2. `<FCore-OPEN>/vendor/` (standalone mode for GitHub Actions)
      3. Sibling `../FCoreEFI/` (local developer workspace)
    """
    candidates: List[Tuple[Path, Path, Path]] = []
    if vendor_dir is not None:
        candidates.append((vendor_dir, vendor_dir, vendor_dir / "i18n" / "lang.zh.json"))
    local_vendor = OPEN_ROOT / "vendor"
    candidates.append((local_vendor, local_vendor, local_vendor / "i18n" / "lang.zh.json"))
    sibling_efi = OPEN_ROOT.parent / "FCoreEFI"
    candidates.append(
        (
            sibling_efi / "tools",
            sibling_efi / "firmware" / "fcore_studio",
            sibling_efi / "firmware" / "fcore_studio" / "i18n" / "lang.zh.json",
        )
    )

    for tools_path, studio_path, lang_pack in candidates:
        if (tools_path / "fcore_schema" / "pipeline.py").is_file() and (
            studio_path / "validate_yaml.py"
        ).is_file():
            for p in (str(tools_path), str(studio_path)):
                if p not in sys.path:
                    sys.path.insert(0, p)
            from fcore_schema import pipeline as fcore_pipeline  # type: ignore
            from fcore_schema import yaml_emitter as fcore_emitter  # type: ignore
            import translate_yaml_zh  # type: ignore
            import validate_yaml  # type: ignore

            return (fcore_pipeline, fcore_emitter), translate_yaml_zh, validate_yaml, lang_pack

    raise RuntimeError(
        "Could not locate `fcore_schema` / `validate_yaml.py`. "
        "Run `.\\scripts\\sync_vendor_tools.ps1` first or keep `../FCoreEFI` alongside `FCore-OPEN`."
    )


def _http_get_bytes(url: str, timeout: int = 60) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _http_download_file(url: str, dst: Path, timeout: int = 120) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp, dst.open("wb") as out:
        shutil.copyfileobj(resp, out, length=1024 * 256)


def fetch_bundle_links(base_url: str) -> List[Tuple[str, str]]:
    """Return list of `(filename, absolute_url)` for all `.zip` bundles listed at `base_url`."""
    html = _http_get_bytes(base_url).decode("utf-8", errors="replace")
    seen: set[str] = set()
    links: List[Tuple[str, str]] = []
    for raw_href in _HREF_ZIP_RE.findall(html):
        href = raw_href.strip()
        if not href or href.startswith("?"):
            continue
        abs_url = urllib.parse.urljoin(base_url, href)
        fname = Path(urllib.parse.urlparse(abs_url).path).name
        if not fname.lower().endswith(".zip") or fname in seen:
            continue
        # Skip host-only / simulator / non-ECU utility bundles if needed
        seen.add(fname)
        links.append((fname, abs_url))
    return sorted(links)


def infer_board_name(zip_filename: str, ini_filename: str) -> str:
    """Derive a clean canonical board identifier from INI or zip filename."""
    stem = Path(ini_filename).stem
    for prefix in ("rusefi_", "epicefi_", "fcore_"):
        if stem.lower().startswith(prefix):
            stem = stem[len(prefix) :]
            break
    if stem:
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", stem)
    zstem = Path(zip_filename).stem
    zstem = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", zstem)
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", zstem)


def matches_board_filter(zip_filename: str, boards: Optional[List[str]]) -> bool:
    if not boards:
        return True
    low = zip_filename.lower()
    return any(b.lower() in low for b in boards)


def extract_ini_from_zip(zip_path: Path, out_dir: Path) -> List[Path]:
    """Extract ONLY `.ini` files from `zip_path` (zero firmware binaries)."""
    extracted: List[Path] = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            name = info.filename
            low = name.lower()
            if not low.endswith(".ini"):
                continue
            # Ignore auxiliary non-ECU ini files such as build_info / projectCfg / tuning_views
            base = Path(name).name
            base_low = base.lower()
            if any(skip in base_low for skip in ("build_info", "tuning_views", "project")):
                continue
            dst = out_dir / base
            with zf.open(info, "r") as src, dst.open("wb") as out:
                shutil.copyfileobj(src, out)
            extracted.append(dst)
    return extracted


def peek_ini_signature(ini_path: Path) -> Optional[str]:
    text = ini_path.read_text(encoding="utf-8", errors="replace")
    m = _SIGNATURE_RE.search(text[:16384])
    return m.group(1).strip() if m else None


def short_sig_hash(signature: str) -> str:
    return hashlib.sha256(signature.encode("utf-8")).hexdigest()[:10]


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 256), b""):
            h.update(chunk)
    return h.hexdigest()


def zip_directory(src_dir: Path, dst_zip: Path) -> None:
    dst_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(dst_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for file_path in sorted(src_dir.rglob("*")):
            if file_path.is_file():
                rel = file_path.relative_to(src_dir).as_posix()
                zf.write(file_path, arcname=rel)


def load_manifest(path: Path, upstream_url: str) -> Dict[str, Any]:
    if path.is_file():
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("schemas"), dict):
            return data
    return {
        "manifest_version": "1.0",
        "updated_at": "",
        "upstream_source": upstream_url,
        "schemas": {},
    }


def save_manifest(path: Path, manifest: Dict[str, Any]) -> None:
    manifest["updated_at"] = _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch upstream epicEFI `.ini` files and build verified EN/ZH FCore YAML packages."
    )
    parser.add_argument(
        "--source-url",
        type=str,
        default=DEFAULT_UPSTREAM_URL,
        help=f"Upstream firmware directory URL (default: {DEFAULT_UPSTREAM_URL}).",
    )
    parser.add_argument(
        "--date",
        type=str,
        default=None,
        help="Optional YYYY-MM-DD archive date (overrides --source-url to /firmware/<date>/).",
    )
    parser.add_argument(
        "--boards",
        type=str,
        default=None,
        help="Comma-separated board name filters (e.g. proteus_f7,proteus_h7,uaefi).",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Sync all boards found in upstream listing instead of DEFAULT_BOARDS.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=0,
        help="Optional max number of bundles to process (0 = no limit).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Re-convert signatures already present in schema_manifest.json.",
    )
    parser.add_argument(
        "--repo",
        type=str,
        default="FFGG10-29/FCore-OPEN",
        help="GitHub owner/repo used to build Release download URLs in schema_manifest.json.",
    )
    parser.add_argument(
        "--release-tag",
        type=str,
        default="schemas-latest",
        help="GitHub Release tag hosting the generated YAML zips.",
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        default=DEFAULT_MANIFEST,
        help="Path to schema_manifest.json.",
    )
    parser.add_argument(
        "--dist-dir",
        type=Path,
        default=DEFAULT_DIST,
        help="Output directory for generated Release zip archives.",
    )
    parser.add_argument(
        "--vendor-dir",
        type=Path,
        default=None,
        help="Optional path containing vendored fcore_schema + i18n_translators + validate_yaml.py.",
    )
    args = parser.parse_args(argv)

    source_url = args.source_url
    if args.date:
        source_url = f"https://content.epicefi.com/firmware/{args.date.strip('/')}/"
    if not source_url.endswith("/"):
        source_url += "/"

    if args.all:
        board_filter: Optional[List[str]] = None
    elif args.boards:
        board_filter = [b.strip() for b in args.boards.split(",") if b.strip()]
    else:
        board_filter = list(DEFAULT_BOARDS)

    (fcore_pipeline, fcore_emitter), translate_yaml_zh, validate_yaml, lang_pack_path = (
        _setup_converter_imports(args.vendor_dir)
    )
    pack = translate_yaml_zh.load_lang_pack(lang_pack_path) if lang_pack_path.is_file() else None
    if pack is None:
        print(f"[ERROR] Missing Chinese language pack: {lang_pack_path}", file=sys.stderr)
        return 1

    print(f"[INFO] Fetching upstream listing: {source_url}")
    bundles = fetch_bundle_links(source_url)
    selected = [(fn, url) for fn, url in bundles if matches_board_filter(fn, board_filter)]
    if args.limit > 0:
        selected = selected[: args.limit]
    print(f"[INFO] Found {len(bundles)} upstream bundles; selected {len(selected)} to inspect.")

    manifest = load_manifest(args.manifest, source_url)
    schemas_map: Dict[str, Any] = manifest["schemas"]
    release_base = f"https://github.com/{args.repo}/releases/download/{args.release_tag}"

    added = 0
    skipped = 0
    failed = 0

    with tempfile.TemporaryDirectory(prefix="fcore_open_sync_") as tmp_root_str:
        tmp_root = Path(tmp_root_str)
        for zip_name, zip_url in selected:
            bundle_tmp = tmp_root / Path(zip_name).stem
            bundle_tmp.mkdir(parents=True, exist_ok=True)
            zip_file = bundle_tmp / zip_name
            try:
                print(f"[DL] {zip_name}")
                _http_download_file(zip_url, zip_file)
                ini_files = extract_ini_from_zip(zip_file, bundle_tmp)
            except Exception as exc:
                print(f"[WARN] Failed downloading/extracting {zip_name}: {exc}", file=sys.stderr)
                failed += 1
                continue
            finally:
                # Never retain upstream firmware binaries
                if zip_file.exists():
                    zip_file.unlink()

            if not ini_files:
                print(f"[SKIP] No ECU .ini found in {zip_name}")
                continue

            for ini_path in ini_files:
                sig = peek_ini_signature(ini_path)
                if not sig:
                    print(f"[SKIP] No signature header in {ini_path.name} ({zip_name})")
                    continue
                if sig in schemas_map and not args.force:
                    print(f"[SKIP] Already indexed: {sig}")
                    skipped += 1
                    continue

                board = infer_board_name(zip_name, ini_path.name)
                sig_id = short_sig_hash(sig)
                en_dir = bundle_tmp / f"fcore_{board}"
                zh_dir = bundle_tmp / f"fcore_{board}_zh"

                try:
                    schema_en, stats = fcore_pipeline.parse_ini_to_fcore_schema(ini_path)
                    schema_en["source"]["board"] = board
                    schema_en["source"]["lang"] = "en"
                    schema_en["source"]["upstream_bundle"] = zip_name
                    fcore_emitter.write_split_yaml(schema_en, en_dir)

                    schema_zh, zh_ctx = translate_yaml_zh.translate_schema_dict(schema_en, pack)
                    schema_zh["source"]["lang"] = "zh"
                    fcore_emitter.write_split_yaml(schema_zh, zh_dir)

                    errs = []
                    errs.extend(validate_yaml.validate_board_dir(en_dir))
                    errs.extend(validate_yaml.validate_board_dir(zh_dir))
                    errs.extend(validate_yaml.validate_en_zh_parity(en_dir, zh_dir))
                    if errs:
                        for e in errs[:10]:
                            print(f"[FAIL] {board} ({sig}): {e}", file=sys.stderr)
                        failed += 1
                        continue

                    en_zip_name = f"fcore_{board}_{sig_id}_en.zip"
                    zh_zip_name = f"fcore_{board}_{sig_id}_zh.zip"
                    mp_idx_name = f"fcore_{board}_{sig_id}_mp_index.json"
                    en_zip_path = args.dist_dir / en_zip_name
                    zh_zip_path = args.dist_dir / zh_zip_name
                    mp_idx_path = args.dist_dir / mp_idx_name
                    zip_directory(en_dir, en_zip_path)
                    zip_directory(zh_dir, zh_zip_path)

                    mp_index = _build_mp_index(zh_dir, sig)
                    mp_idx_bytes = json.dumps(mp_index, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
                    mp_idx_path.parent.mkdir(parents=True, exist_ok=True)
                    mp_idx_path.write_bytes(mp_idx_bytes)
                    mp_idx_size = len(mp_idx_bytes)

                    schemas_map[sig] = {
                        "board": board,
                        "channel": "epicefi_upstream",
                        "signature": sig,
                        "release_tag": args.release_tag,
                        "en_zip": f"{release_base}/{en_zip_name}",
                        "zh_zip": f"{release_base}/{zh_zip_name}",
                        "en_sha256": sha256_file(en_zip_path),
                        "zh_sha256": sha256_file(zh_zip_path),
                        "mp_index_file": mp_idx_name,
                        "mp_index_url": f"{release_base}/{mp_idx_name}",
                        "mp_index_sha256": sha256_file(mp_idx_path),
                        "mp_index_size_bytes": mp_idx_size,
                        "constants_count": stats.get("constants", 0),
                        "zh_translated": zh_ctx.totals().get("translated", 0),
                        "source_bundle": zip_name,
                        "generated_at": _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                    manifest.setdefault("latest_by_board", {})[board] = sig
                    added += 1
                    print(
                        f"[OK] {board} | {sig} -> {en_zip_name} + {zh_zip_name} + {mp_idx_name} "
                        f"(constants={stats.get('constants', 0)}, zh={zh_ctx.totals().get('translated', 0)})"
                    )
                except Exception as exc:
                    print(f"[FAIL] Conversion error for {board} ({zip_name}): {exc}", file=sys.stderr)
                    failed += 1

    if added > 0 or not args.manifest.is_file():
        save_manifest(args.manifest, manifest)
        print(f"[OK] Updated {args.manifest} (total_signatures={len(schemas_map)})")

    print(f"[SUMMARY] added={added}, skipped={skipped}, failed={failed}")
    return 1 if (failed > 0 and added == 0) else 0


if __name__ == "__main__":
    raise SystemExit(main())
