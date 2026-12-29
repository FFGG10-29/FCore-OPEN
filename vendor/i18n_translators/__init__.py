"""
Modular domain-specific Chinese translators for FCore YAML schemas.
Each submodule translates only its own UI display fields and never touches
protocol, memory offset, or expression keys.
"""

from .common import TranslationContext, field_hash, load_lang_pack
from .pipeline import translate_schema_dict, translate_yaml_file, translate_board_dir

__all__ = [
    "TranslationContext",
    "field_hash",
    "load_lang_pack",
    "translate_schema_dict",
    "translate_yaml_file",
    "translate_board_dir",
]
