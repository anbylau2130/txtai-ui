"""语法高亮：基于 Pygments，服务端生成安全的 HTML。"""

from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Iterator

from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer
from pygments.lexers import get_lexer_by_name
from pygments.util import ClassNotFound

_INLINE = HtmlFormatter(nowrap=True)
_LEXERS: dict[str, object] = {}
MAX_HIGHLIGHT_CHARS = 60_000

EXT_LANG = {
    ".cs": "csharp", ".csx": "csharp", ".razor": "html", ".cshtml": "html", ".vbhtml": "html", ".xaml": "xml",
    ".axaml": "xml", ".xml": "xml", ".config": "xml", ".csproj": "xml", ".props": "xml", ".targets": "xml",
    ".resx": "xml", ".json": "json", ".yaml": "yaml", ".yml": "yaml", ".sql": "sql", ".py": "python",
    ".js": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".jsx": "javascript", ".ts": "typescript",
    ".tsx": "typescript", ".vue": "html", ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".go": "go",
    ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp", ".cc": "cpp", ".rs": "rust", ".php": "php", ".rb": "ruby",
    ".swift": "swift", ".css": "css", ".scss": "scss", ".less": "less", ".html": "html", ".htm": "html",
    ".md": "markdown", ".markdown": "markdown", ".mdx": "markdown", ".rst": "markdown", ".sh": "bash",
    ".bash": "bash", ".zsh": "bash", ".ps1": "powershell", ".psm1": "powershell", ".bat": "batch", ".cmd": "batch",
    ".proto": "protobuf", ".tf": "terraform", ".lua": "lua", ".dart": "dart", ".scala": "scala", ".groovy": "groovy",
    ".ini": "ini", ".toml": "toml", ".r": "r", ".pl": "perl", ".ex": "elixir", ".sln": "text",
}
# Markdown 内部 block 类型对应的语言
KIND_LANG = {"para": "markdown", "heading": "markdown", "table": "markdown", "rule": "markdown", "frontmatter": "yaml"}
FENCE_ALIASES = {"c#": "csharp", "cs": "csharp", "csharp": "csharp", "js": "javascript", "ts": "typescript",
                 "py": "python", "sh": "bash", "shell": "bash", "yml": "yaml", "ps": "powershell",
                 "powershell": "powershell", "xml": "xml", "html": "html", "json": "json", "text": "text",
                 "": None, "plain": None, "txt": None}


def lang_for(name: str, chunk_kind: str | None = None, chunk_lang: str | None = None) -> str | None:
    """决定一段文本用哪种语言高亮：显式语言 > Markdown block 类型 > 文件扩展名。"""
    if chunk_lang is not None:
        return FENCE_ALIASES.get(chunk_lang, chunk_lang) or None
    if chunk_kind and chunk_kind.startswith("code:"):
        lang = chunk_kind[5:]
        return FENCE_ALIASES.get(lang, lang) or None
    if chunk_kind in KIND_LANG:
        return KIND_LANG[chunk_kind]
    return EXT_LANG.get(Path(name).suffix.lower())


def lexer_for(lang: str | None):
    key = lang or "text"
    if key not in _LEXERS:
        try:
            _LEXERS[key] = get_lexer_by_name(key, stripnl=False, ensurenl=False, tabsize=4)
        except ClassNotFound:
            _LEXERS[key] = TextLexer(stripnl=False, ensurenl=False)
    return _LEXERS[key]


def highlight_inline(text: str, lang: str | None) -> str:
    """片段内联高亮（不含 <pre>），用于检索结果卡片。"""
    if not text:
        return ""
    if len(text) > MAX_HIGHLIGHT_CHARS:
        return html.escape(text)
    return highlight(text, lexer_for(lang), _INLINE)


_LINE_ANCHOR = re.compile(r'<a id="L-(\d+)" name="L-\d+"></a>')


def _wrap_lines(code_html: str, hl: set[int]) -> str:
    """把 Pygments 输出的每行包成独立的块级元素（id=L-行号），高亮行加 hll 类。

    Pygments 自带的 hll 是行内 span 且把换行符包在里面，配合块级显示会把一行撑成两行高、行号错位；
    自己按行号锚点切分后每行固定高度，行号列与代码列严格对齐。
    """
    parts = _LINE_ANCHOR.split(code_html)
    out = [parts[0]]
    for i in range(1, len(parts), 2):
        n = int(parts[i])
        content = parts[i + 1]
        if content.endswith("\n"):
            content = content[:-1]
        out.append(f'<span class="line{" hll" if n in hl else ""}" id="L-{n}">{content}</span>')
    return "".join(out)


def highlight_page(page: str, lang: str | None, start_line: int, context: str = "", hl_lines: list[int] | None = None) -> str:
    """整页高亮：带行号、每行一个块级元素 id="L<行号>"，可指定高亮行。

    context 为页面前面的若干行文本（须以换行结尾），仅用于让词法状态（多行字符串、注释块）延续，不会输出。
    做法：对 context+page 整体取 token，再按字符位置丢掉 context 部分（跨界的 token 会被切开）。
    """
    import io

    if len(page) > MAX_HIGHLIGHT_CHARS:  # 超长页不做高亮，但保留换行
        return "<pre class=\"plain\">" + html.escape(page) + "</pre>"
    fmt = HtmlFormatter(
        linenos="table", linenostart=start_line, lineanchors="L", anchorlinenos=True,
        wrapcode=True, lineseparator="\n",
    )
    lexer = lexer_for(lang)
    offset = len(context)

    def tokens() -> Iterator[tuple[object, str]]:
        pos = 0
        for ttype, value in lexer.get_tokens(context + page):
            end = pos + len(value)
            if end > offset:
                yield ttype, value[offset - pos:] if pos < offset else value
            pos = end

    out = io.StringIO()
    fmt.format(tokens(), out)
    hl = {n for n in (hl_lines or []) if start_line <= n}
    return _wrap_lines(out.getvalue(), hl)
