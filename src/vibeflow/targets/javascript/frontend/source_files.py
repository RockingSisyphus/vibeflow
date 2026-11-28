"""File kinds used for JavaScript source scanning and SDK discovery."""

MODULE_SUFFIXES = frozenset({".js", ".mjs", ".cjs", ".ts", ".mts", ".cts"})
SOURCE_SUFFIXES = MODULE_SUFFIXES | {".jsx", ".tsx"}
DECLARATION_SUFFIXES = (".d.ts", ".d.mts", ".d.cts")
