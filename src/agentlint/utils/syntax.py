"""Tree-sitter languages shared by syntax-aware rules. Parsers stay local to each scan."""

from functools import cache

from tree_sitter import Language


@cache
def language(suffix: str) -> Language:
    if suffix == ".kt":
        import tree_sitter_kotlin as kotlin

        return Language(kotlin.language())
    if suffix == ".swift":
        import tree_sitter_swift as swift

        return Language(swift.language())
    if suffix in {".ts", ".mts", ".cts", ".tsx"}:
        import tree_sitter_typescript as ts

        return Language(ts.language_tsx() if suffix == ".tsx" else ts.language_typescript())
    import tree_sitter_javascript as js

    return Language(js.language())
