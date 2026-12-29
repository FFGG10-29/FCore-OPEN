"""
Shared language pack loader, CRC32 field hashing, noise filters, and lookup
context shared by all domain translators in `i18n_translators/`.
"""

from __future__ import annotations

import json
import re
import zlib
from pathlib import Path
from typing import Dict, Optional

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_HAS_ALPHA_RE = re.compile(r"[A-Za-z]")

# Non-UI technical constants / button-box enums / HTML banners / bare pin codes
# that should NOT pollute zh_CN_missing.json.
_SKIP_PATTERNS = (
    re.compile(r"^\d+\s+(?:ETB_MAP_|cmd_buttonbox_)", re.I),
    re.compile(r"^!?<html>", re.I),
    re.compile(r"^(?:ADC|CAN|SPI|PWM|AUX|VVT|EGT|ETB|LS|HS|INJ|IGN|AV|AT|VR|HALL)\s*#?\d+$", re.I),
    re.compile(r"^[A-Z0-9_]+$"),  # ALL_CAPS technical identifiers like RPM, MAP, TPS
)

# Mirrors FCoreTuner `i18n_provider.dart` `_disambiguatedLabels`
DISAMBIGUATED_LABELS: Dict[str, str] = {
    "Cam Sensor (Primary channel)": "凸轮轴传感器(主通道)",
    "Crank Sensor (Primary channel)": "曲轴传感器(主通道)",
}


def field_hash(var_name: str) -> str:
    """IEEE 802.3 CRC-32 matching FCoreTuner `fieldHash(varName)` (trimmed, lowercase)."""
    return str(zlib.crc32(var_name.strip().lower().encode("utf-8")) & 0xFFFFFFFF)


def is_url_like(text: str) -> bool:
    t = text.strip()
    if t.startswith("!"):
        t = t[1:].lstrip()
    return t.startswith(("http://", "https://"))


def needs_translation(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    if "@@" in t or "@#" in t:
        return False
    if t.startswith("{") and t.endswith("}"):
        return False
    if is_url_like(t):
        return False
    if _CJK_RE.search(t):
        return False
    if not _HAS_ALPHA_RE.search(t):
        return False
    for pat in _SKIP_PATTERNS:
        if pat.match(t):
            return False
    return True


def load_lang_pack(pack_path: Path) -> Dict[str, Dict[str, str]]:
    """Load bundled `i18n/lang.zh.json`."""
    if not pack_path.is_file():
        raise FileNotFoundError(f"Language pack not found: {pack_path}")
    raw = json.loads(pack_path.read_text(encoding="utf-8"))

    def _as_str_map(key: str) -> Dict[str, str]:
        v = raw.get(key)
        if isinstance(v, dict):
            return {
                str(k): str(val)
                for k, val in v.items()
                if isinstance(val, str) and val.strip()
            }
        return {}

    return {
        "fields": _as_str_map("fields"),
        "menusByLabel": _as_str_map("menusByLabel"),
        "gen": _as_str_map("gen"),
        "ui": _as_str_map("ui"),
        "enums": _as_str_map("enums"),
        "units": _as_str_map("units"),
    }


class TranslationContext:
    """Mutable lookup state shared across domain translators."""

    def __init__(self, pack: Dict[str, Dict[str, str]]) -> None:
        self.pack = pack
        self.missing: Dict[str, str] = {}
        self.stats: Dict[str, Dict[str, int]] = {}
        # Pre-built lowercase indexes for case-insensitive fallback lookup
        self._gen_low = {k.strip().lower(): v for k, v in pack["gen"].items()}
        self._ui_low = {k.strip().lower(): v for k, v in pack["ui"].items()}
        self._menus_low = {k.strip().lower(): v for k, v in pack["menusByLabel"].items()}
        self._enums_low = {
            (k[5:] if k.startswith("enum:") else k).strip().lower(): v
            for k, v in pack["enums"].items()
        }

    def _bump(self, domain: str, hit: bool) -> None:
        bucket = self.stats.setdefault(domain, {"translated": 0, "untranslated": 0})
        bucket["translated" if hit else "untranslated"] += 1

    def totals(self) -> Dict[str, int]:
        t = sum(v["translated"] for v in self.stats.values())
        u = sum(v["untranslated"] for v in self.stats.values())
        return {"translated": t, "untranslated": u}

    def _match_text(self, text: str, *, is_menu: bool) -> Optional[str]:
        t = text.strip()
        if not t:
            return None
        t_low = t.lower()
        if is_menu:
            return (
                self.pack["menusByLabel"].get(t_low)
                or self._menus_low.get(t_low)
                or self.pack["gen"].get(t)
                or self._gen_low.get(t_low)
                or self.pack["ui"].get(t)
                or self._ui_low.get(t_low)
            )
        return (
            self.pack["gen"].get(t)
            or self.pack["menusByLabel"].get(t_low)
            or self.pack["ui"].get(t)
            or self.pack["enums"].get(f"enum:{t}")
            or self.pack["units"].get(f"unit:{t}")
            or self._gen_low.get(t_low)
            or self._menus_low.get(t_low)
            or self._ui_low.get(t_low)
            or self._enums_low.get(t_low)
        )

    def lookup(
        self,
        en_text: str,
        *,
        domain: str,
        is_menu: bool = False,
        param_name: Optional[str] = None,
        is_unit: bool = False,
    ) -> str:
        """Return translated text if found, otherwise original `en_text`."""
        if not isinstance(en_text, str) or not needs_translation(en_text):
            return en_text

        t = en_text.strip()
        if t in DISAMBIGUATED_LABELS:
            self._bump(domain, True)
            return DISAMBIGUATED_LABELS[t]

        hit: Optional[str] = None
        if is_unit:
            hit = self.pack["units"].get(f"unit:{t}") or self.pack["units"].get(t)
        else:
            if param_name:
                hit = self.pack["fields"].get(field_hash(param_name))
            if not hit:
                hit = self._match_text(t, is_menu=is_menu)
            # Strip mnemonic '&' prefix/marker (e.g. '&Idle', '&Cranking/start')
            if not hit and "&" in t:
                no_amp = t.replace("&", "").strip()
                hit = self._match_text(no_amp, is_menu=is_menu)
            # Handle leading '#' / '!' TunerStudio banner prefixes
            if not hit and len(t) > 1 and t[0] in ("#", "!"):
                inner = t[1:].strip()
                inner_hit = self._match_text(inner, is_menu=is_menu)
                if not inner_hit and "&" in inner:
                    inner_hit = self._match_text(inner.replace("&", "").strip(), is_menu=is_menu)
                if inner_hit:
                    hit = f"{t[0]} {inner_hit}"

        if hit:
            self._bump(domain, True)
            return hit

        if not is_unit and t not in self.missing:
            self.missing[t] = ""
        self._bump(domain, False)
        return en_text
