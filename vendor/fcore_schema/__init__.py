"""
FCore Schema Isomorphic Converter Package (`tools/fcore_schema`).

Modular, domain-separated parser collection converting rusEFI TunerStudio INI /
template files into FCore's structured YAML schema, with built-in audit gate.
"""

from .lexer import (
    ConditionStack,
    attach_guards,
    extract_template_guard,
    parse_scalar_value,
    split_ts_args,
    strip_inline_comment,
    unquote,
)
from .pipeline import parse_ini_to_fcore_schema
from .yaml_emitter import (
    _yaml_scalar,
    dump_yaml,
    write_single_yaml,
    write_split_yaml,
)

__all__ = [
    "ConditionStack",
    "attach_guards",
    "extract_template_guard",
    "parse_scalar_value",
    "split_ts_args",
    "strip_inline_comment",
    "unquote",
    "parse_ini_to_fcore_schema",
    "_yaml_scalar",
    "dump_yaml",
    "write_single_yaml",
    "write_split_yaml",
]
