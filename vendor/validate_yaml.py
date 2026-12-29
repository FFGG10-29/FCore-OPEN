#!/usr/bin/env python3
"""
Validate generated FCore Studio YAML files and split board directories
(mirror of tunerstudio/validate_ini.py).

Works with pure Python 3 stdlib, and automatically uses PyYAML (`yaml.safe_load`)
for full parser verification if installed.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


REQUIRED_SCHEMA_KEYS = (
    "fcore_schema_version:",
    "source:",
)

_UNEXPANDED_VAR_RE = re.compile(r"@@[A-Za-z0-9_.-]+@@|@#[A-Za-z0-9_.-]+#@")

# Display-only keys allowed to differ between English and Chinese board YAML dirs.
_LOCALIZABLE_KEYS = frozenset(
    {
        "label",
        "title",
        "off_label",
        "on_label",
        "xy_labels",
        "up_down_label",
        "column_labels",
        "help",
        "units",
        "source",
        "bundle_sha256",
        "checksums",
    }
)


def _check_unbalanced_double_quotes(line: str) -> bool:
    """Return True if double quotes outside escapes are balanced."""
    in_quotes = False
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and in_quotes and i + 1 < n:
            i += 2
            continue
        if ch == '"':
            in_quotes = not in_quotes
        i += 1
    return not in_quotes


def validate_one(
    path: Path,
    require_header: bool = True,
    forbid_unexpanded_vars: bool = False,
) -> List[str]:
    errors: List[str] = []
    if not path.is_file():
        return [f"File not found: {path}"]

    text = path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()
    if not lines:
        return [f"Empty file: {path}"]

    if require_header:
        top_keys = {ln.strip() for ln in lines if ln and not ln[0].isspace() and not ln.startswith("#")}
        for req in REQUIRED_SCHEMA_KEYS:
            if not any(k.startswith(req) for k in top_keys):
                errors.append(f"{path}: missing required top-level key `{req[:-1]}`")

    for lineno, line in enumerate(lines, start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if "\t" in line[: len(line) - len(line.lstrip())]:
            errors.append(f"{path}:{lineno}: tab character used in YAML indentation")
        if not _check_unbalanced_double_quotes(stripped):
            errors.append(f"{path}:{lineno}: unbalanced double quotes -> {stripped[:120]}")
            if len(errors) >= 20:
                errors.append(f"{path}: stopped after 20 errors")
                break
        if forbid_unexpanded_vars:
            m_var = _UNEXPANDED_VAR_RE.search(stripped)
            if m_var:
                errors.append(
                    f"{path}:{lineno}: unexpanded template placeholder `{m_var.group(0)}` -> {stripped[:120]}"
                )
                if len(errors) >= 20:
                    errors.append(f"{path}: stopped after 20 errors")
                    break

    # Optional full parse check if PyYAML is installed locally
    if not errors:
        try:
            import yaml  # type: ignore

            loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
            yaml.load(text, Loader=loader)
        except ImportError:
            pass
        except Exception as exc:
            errors.append(f"{path}: PyYAML safe_load failed: {exc}")

    return errors


def _strip_localizable(obj: Any) -> Any:
    """Strip display-only localization fields so EN and ZH schemas can be compared
    for 100% protocol parity (offsets, types, scales, expressions, signatures).
    """
    if isinstance(obj, dict):
        return {
            k: _strip_localizable(v)
            for k, v in obj.items()
            if k not in _LOCALIZABLE_KEYS
        }
    if isinstance(obj, list):
        return [_strip_localizable(x) for x in obj]
    return obj


def _find_first_diff(a: Any, b: Any, path: str = "$") -> Optional[str]:
    if type(a) is not type(b):
        return f"{path}: type mismatch ({type(a).__name__} vs {type(b).__name__})"
    if isinstance(a, dict):
        keys_a, keys_b = set(a.keys()), set(b.keys())
        if keys_a != keys_b:
            only_a = sorted(keys_a - keys_b)[:5]
            only_b = sorted(keys_b - keys_a)[:5]
            return f"{path}: keys mismatch (en_only={only_a}, zh_only={only_b})"
        for k in sorted(a.keys()):
            diff = _find_first_diff(a[k], b[k], f"{path}.{k}")
            if diff:
                return diff
        return None
    if isinstance(a, list):
        if len(a) != len(b):
            return f"{path}: list length mismatch ({len(a)} vs {len(b)})"
        for i, (va, vb) in enumerate(zip(a, b)):
            diff = _find_first_diff(va, vb, f"{path}[{i}]")
            if diff:
                return diff
        return None
    if a != b:
        return f"{path}: value mismatch ({a!r} vs {b!r})"
    return None


def validate_en_zh_parity(en_dir: Path, zh_dir: Path) -> List[str]:
    """Assert that EN and ZH board directories have 100% identical protocol fields."""
    errors: List[str] = []
    try:
        import yaml  # type: ignore

        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    except ImportError:
        return []

    en_files = {p.relative_to(en_dir).as_posix(): p for p in sorted(en_dir.rglob("*.yaml"))}
    zh_files = {p.relative_to(zh_dir).as_posix(): p for p in sorted(zh_dir.rglob("*.yaml"))}

    missing_in_zh = sorted(set(en_files) - set(zh_files))
    extra_in_zh = sorted(set(zh_files) - set(en_files))
    if missing_in_zh:
        errors.append(f"Parity({en_dir.name} vs {zh_dir.name}): missing in zh: {missing_in_zh[:10]}")
    if extra_in_zh:
        errors.append(f"Parity({en_dir.name} vs {zh_dir.name}): extra in zh: {extra_in_zh[:10]}")

    for rel in sorted(set(en_files) & set(zh_files)):
        if rel == "help.yaml":
            continue
        en_data = yaml.load(en_files[rel].read_text(encoding="utf-8", errors="replace"), Loader=loader)
        zh_data = yaml.load(zh_files[rel].read_text(encoding="utf-8", errors="replace"), Loader=loader)
        diff = _find_first_diff(_strip_localizable(en_data), _strip_localizable(zh_data), path=rel)
        if diff:
            errors.append(f"Parity({en_dir.name} vs {zh_dir.name}): protocol drift -> {diff}")
            if len(errors) >= 15:
                break
    return errors


def validate_board_dir(board_dir: Path) -> List[str]:
    """Validate a KiCad-style split board YAML directory (index.yaml + shards + symbol_index.json)."""
    import json

    errors: List[str] = []
    index_file = board_dir / "index.yaml"
    if not index_file.is_file():
        return [f"{board_dir}: missing required index.yaml"]

    errors.extend(validate_one(index_file, require_header=True, forbid_unexpanded_vars=True))
    yaml_files = sorted(p for p in board_dir.rglob("*.yaml") if p != index_file)
    if not yaml_files:
        errors.append(f"{board_dir}: no module *.yaml files found alongside index.yaml")
        return errors

    for sub in yaml_files:
        errors.extend(validate_one(sub, require_header=False, forbid_unexpanded_vars=True))

    sym_file = board_dir / "symbol_index.json"
    if sym_file.is_file():
        try:
            json.loads(sym_file.read_text(encoding="utf-8"))
        except Exception as exc:
            errors.append(f"{sym_file}: invalid JSON: {exc}")
    return errors


def validate_files(paths: Iterable[Path]) -> int:
    total_errors = 0
    resolved_dirs: Dict[str, Path] = {}
    for raw_p in paths:
        p = Path(raw_p)
        if p.is_dir():
            resolved_dirs[str(p.resolve())] = p
            errs = validate_board_dir(p)
        else:
            errs = validate_one(p, require_header=True, forbid_unexpanded_vars=False)
        if errs:
            for e in errs:
                print(f"[FAIL] {e}", file=sys.stderr)
            total_errors += len(errs)
        else:
            suffix = "/ (split board dir)" if p.is_dir() else ""
            print(f"[PASS] {p}{suffix}")

    # Automatically run EN/ZH protocol parity whenever sibling <dir> & <dir>_zh are validated together
    checked_pairs: set[Tuple[str, str]] = set()
    for p in resolved_dirs.values():
        if p.name.endswith("_zh"):
            en_peer = p.with_name(p.name[:-3])
            if en_peer.is_dir():
                pair_key = (str(en_peer.resolve()), str(p.resolve()))
                if pair_key not in checked_pairs:
                    checked_pairs.add(pair_key)
                    p_errs = validate_en_zh_parity(en_peer, p)
                    if p_errs:
                        for e in p_errs:
                            print(f"[FAIL] {e}", file=sys.stderr)
                        total_errors += len(p_errs)
                    else:
                        print(f"[PASS] EN/ZH protocol parity: {en_peer.name}/ == {p.name}/")

    if total_errors:
        print(f"Total YAML validation errors: {total_errors}", file=sys.stderr)
        return 1
    print("All FCore YAML targets passed validation.")
    return 0


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python validate_yaml.py <file_or_board_dir> [...]")
        print("       python validate_yaml.py --check-parity <en_board_dir> <zh_board_dir>")
        sys.exit(1)
    if sys.argv[1] == "--check-parity" and len(sys.argv) == 4:
        errs = validate_en_zh_parity(Path(sys.argv[2]), Path(sys.argv[3]))
        if errs:
            for e in errs:
                print(f"[FAIL] {e}", file=sys.stderr)
            sys.exit(1)
        print(f"[PASS] EN/ZH protocol parity: {sys.argv[2]} == {sys.argv[3]}")
        sys.exit(0)
    sys.exit(validate_files(Path(a) for a in sys.argv[1:]))
