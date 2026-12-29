#!/usr/bin/env python3
"""
Chinese FCore YAML Translator CLI (`firmware/fcore_studio/translate_yaml_zh.py`).

Thin CLI & facade delegating to the domain-specific translator modules under
`firmware/fcore_studio/i18n_translators/`:
  - menus.py
  - dialogs.py
  - tables_and_curves.py
  - gauges_and_frontpage.py
  - datalog_and_help.py
  - pipeline.py
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional

FCORE_STUDIO_DIR = Path(__file__).resolve().parent
DEFAULT_INPUT = FCORE_STUDIO_DIR / "fcore.template.yaml"
DEFAULT_OUTPUT = FCORE_STUDIO_DIR / "fcore.template_zh.yaml"
DEFAULT_LANG_PACK = FCORE_STUDIO_DIR / "i18n" / "lang.zh.json"
DEFAULT_MISSING = FCORE_STUDIO_DIR / "i18n" / "zh_CN_missing.json"

if str(FCORE_STUDIO_DIR) not in sys.path:
    sys.path.insert(0, str(FCORE_STUDIO_DIR))

from i18n_translators import (  # noqa: E402
    TranslationContext,
    load_lang_pack,
    translate_board_dir as _translate_board_dir,
    translate_schema_dict,
    translate_yaml_file as _translate_yaml_file,
)


def translate_path(
    src: Path,
    dst: Path,
    lang_pack_path: Path = DEFAULT_LANG_PACK,
    missing_path: Optional[Path] = None,
) -> Dict[str, int]:
    """Unified file-or-directory entry used by `sync_from_tunerstudio.py`."""
    if src.is_dir():
        ctx = _translate_board_dir(src, dst, lang_pack_path, missing_path=missing_path)
    else:
        ctx = _translate_yaml_file(src, dst, lang_pack_path, missing_path=missing_path)
    return ctx.totals()


def translate_file(
    src: Path,
    dst: Path,
    pack_path: Path = DEFAULT_LANG_PACK,
    missing_path: Optional[Path] = DEFAULT_MISSING,
) -> Dict[str, int]:
    ctx = _translate_yaml_file(src, dst, pack_path, missing_path=missing_path)
    totals = ctx.totals()
    size_kb = dst.stat().st_size / 1024.0
    print(
        f"[OK] {src.name} -> {dst.name} ({size_kb:.1f} KB | "
        f"translated={totals['translated']}, untranslated={totals['untranslated']}, "
        f"unique_missing={len(ctx.missing)})"
    )
    if missing_path is not None:
        print(f"     + missing report -> {missing_path}")
    return totals


def translate_board(
    src_dir: Path,
    dst_dir: Path,
    pack_path: Path = DEFAULT_LANG_PACK,
    missing_path: Optional[Path] = None,
) -> Dict[str, int]:
    ctx = _translate_board_dir(src_dir, dst_dir, pack_path, missing_path=missing_path)
    totals = ctx.totals()
    print(
        f"[OK] {src_dir.name}/ -> {dst_dir.name}/ "
        f"(translated={totals['translated']}, untranslated={totals['untranslated']}, "
        f"unique_missing={len(ctx.missing)})"
    )
    return totals


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Translate FCore YAML template or split board dir into Chinese using modular i18n_translators."
    )
    parser.add_argument(
        "input_path",
        nargs="?",
        type=Path,
        default=DEFAULT_INPUT,
        help="Input YAML file or split board dir (default: fcore.template.yaml).",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        default=None,
        help="Output YAML file or split board dir (default: fcore.template_zh.yaml or <dir>_zh).",
    )
    parser.add_argument(
        "--lang-pack",
        type=Path,
        default=DEFAULT_LANG_PACK,
        help="Path to lang.zh.json.",
    )
    parser.add_argument(
        "--missing-out",
        type=Path,
        default=DEFAULT_MISSING,
        help="Path to write zh_CN_missing.json report.",
    )
    args = parser.parse_args(argv)

    src: Path = args.input_path
    if src.is_dir():
        dst = args.output or src.parent / f"{src.name}_zh"
        translate_board(src, dst, pack_path=args.lang_pack, missing_path=args.missing_out)
    elif src.is_file():
        dst = args.output or (DEFAULT_OUTPUT if src == DEFAULT_INPUT else src.with_name(f"{src.stem}_zh{src.suffix}"))
        translate_file(src, dst, pack_path=args.lang_pack, missing_path=args.missing_out)
    else:
        print(f"[ERROR] Input not found: {src}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
