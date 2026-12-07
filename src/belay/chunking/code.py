from pathlib import PurePosixPath

import tree_sitter
import tree_sitter_language_pack

from belay.chunking.model import Chunk, split_lines
from belay.chunking.windows import window_chunks

LANGUAGES = {
    ".php": "php", ".py": "python", ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".jsx": "javascript", ".ts": "typescript", ".tsx": "tsx", ".css": "css", ".scss": "scss",
}
JS = {"function_declaration", "class_declaration", "export_statement", "lexical_declaration"}
TS = JS | {"interface_declaration", "type_alias_declaration"}
DEFINITION_TYPES = {
    "python": {"function_definition", "class_definition", "decorated_definition"},
    "javascript": JS,
    "typescript": TS,
    "tsx": TS,
    "php": {"function_definition", "class_declaration", "interface_declaration", "trait_declaration",
            "enum_declaration"},
    "css": set(),
    "scss": set(),
}
FUNCTION_VALUES = {"arrow_function", "function_expression", "function"}
MAX_DEFINITION = 120
PACK = 60


def language_for(path: str) -> str | None:
    return LANGUAGES.get(PurePosixPath(path).suffix.lower())


def _parser(lang: str) -> tree_sitter.Parser | None:
    try:
        return tree_sitter.Parser(tree_sitter_language_pack.get_language(lang))
    except Exception:
        return None


def _text(node) -> str:
    return node.text.decode("utf-8", "replace")


def _declarator_name(node) -> tuple[str | None, bool]:
    for child in node.named_children:
        if child.type == "variable_declarator":
            name = child.child_by_field_name("name")
            value = child.child_by_field_name("value")
            return (_text(name) if name else None), bool(value and value.type in FUNCTION_VALUES)
    return None, False


def _definition_name(node) -> str | None:
    if node.type == "decorated_definition":
        node = node.child_by_field_name("definition") or node
    if node.type == "export_statement":
        inner = node.child_by_field_name("declaration")
        if inner is None:
            return None
        if inner.type == "lexical_declaration":
            return _declarator_name(inner)[0]
        node = inner
    name = node.child_by_field_name("name")
    return _text(name) if name else None


def _is_definition(node, lang: str) -> bool:
    if node.type not in DEFINITION_TYPES[lang]:
        return False
    if node.type == "lexical_declaration":
        return _declarator_name(node)[1]
    return _definition_name(node) is not None


def _top_level(root, lang: str):
    for node in root.children:
        body = node.child_by_field_name("body") if lang == "php" and node.type == "namespace_definition" else None
        if body is not None:
            yield from body.children
        else:
            yield node


def _span(lines: list[str], path: str, lang: str, start: int, end: int, symbol: str | None) -> list[Chunk]:
    if end - start + 1 > (MAX_DEFINITION if symbol else PACK):
        return window_chunks(path, lines[start:end + 1], lang, first_line=start + 1, symbol=symbol)
    header = f"{path} · {symbol}" if symbol else path
    body = "\n".join(lines[start:end + 1])
    return [Chunk(path, start + 1, end + 1, symbol, lang, header + "\n" + body)]


def chunk_code(path: str, content: str) -> list[Chunk]:
    lines = split_lines(content)
    lang = language_for(path)
    fallback = lang or PurePosixPath(path).suffix.lstrip(".").lower() or "text"
    parser = _parser(lang) if lang else None
    if parser is None:
        return window_chunks(path, lines, fallback)
    root = parser.parse(content.encode()).root_node
    nodes = list(_top_level(root, lang))
    if root.type == "ERROR" or not nodes or all(n.type == "ERROR" for n in nodes if n.is_named):
        return window_chunks(path, lines, lang)

    chunks: list[Chunk] = []
    pending: list[tuple[int, int]] = []

    def flush():
        group: tuple[int, int] | None = None
        for start, end in pending:
            if group and end - group[0] + 1 <= PACK:
                group = (group[0], end)
                continue
            if group:
                chunks.extend(_span(lines, path, lang, *group, None))
            group = (start, end)
        if group:
            chunks.extend(_span(lines, path, lang, *group, None))
        pending.clear()

    for node in nodes:
        start, end = node.start_point[0], node.end_point[0]
        if node.end_point[1] == 0 and end > start:
            end -= 1
        if _is_definition(node, lang):
            flush()
            chunks.extend(_span(lines, path, lang, start, end, _definition_name(node) or _declarator_name(node)[0]))
        else:
            pending.append((start, end))
    flush()
    return chunks
