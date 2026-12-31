"""Markdown 渲染：Python-Markdown + Pygments 代码高亮 + 白名单净化。

渲染在服务端完成，前端只负责展示。文档里嵌的原始 HTML 会经过净化：脚本/样式/表单等整段丢弃，
其余只保留白名单内的标签和属性，链接只允许 http(s)/mailto/相对路径。
"""

from __future__ import annotations

import re
import unicodedata
from html import escape
from html.parser import HTMLParser
from typing import Any

import markdown

DROP_WITH_CONTENT = {"script", "style", "iframe", "object", "embed", "link", "meta", "form", "noscript", "template", "canvas", "svg", "math"}
ALLOWED_TAGS = {
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "a", "br", "hr", "img", "blockquote", "pre", "code", "em", "strong", "del",
    "s", "ul", "ol", "li", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "caption", "div", "span", "sup", "sub",
    "dl", "dt", "dd", "details", "summary", "kbd", "mark", "small", "b", "i", "u", "abbr", "input", "label", "section",
}
VOID = {"br", "hr", "img", "input"}
ALLOWED_ATTRS = {
    "*": {"class", "id", "title", "align", "lang"},
    "a": {"href", "rel", "target"},
    "img": {"src", "alt", "width", "height"},
    "td": {"colspan", "rowspan"}, "th": {"colspan", "rowspan"},
    "ol": {"start", "type", "reversed"}, "ul": {"start", "type"},
    "input": {"type", "checked", "disabled"},
}
# 允许的 class：Pygments 短类名（k / s2 / nn / mi …）、代码块与扩展自带前缀，以及本应用的前缀 mdv-
ALLOWED_CLASSES = re.compile(r"^([a-z]{1,3}[0-9]?|normal|hll|tok-.*|language-.*|highlight|md-.*|task-list.*|footnote.*|toc.*|arithmatex.*|critic.*|keys.*|kbd.*|superfences.*|hilite.*|mdv-.*)$")


def _safe_url(value: str) -> bool:
    v = value.strip().replace("\n", "").replace("\r", "")
    if re.match(r"^(https?:|mailto:)", v, re.I) or v.startswith(("#", "/", "./", "../")) or not re.match(r"^[a-z][a-z0-9+.-]*:", v, re.I):
        return True
    return v.startswith("data:image/") and not v.startswith("data:image/svg")


class _Sanitizer(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.stack: list[str] = []
        self._skip_tag: str | None = None
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._skip_depth:
            if tag == self._skip_tag:
                self._skip_depth += 1
            return
        if tag in DROP_WITH_CONTENT:
            self._skip_tag, self._skip_depth = tag, 1
            return
        if tag not in ALLOWED_TAGS:
            return  # 不认识的标签：去掉标签本身，保留其中的文字
        parts = []
        href_value = None
        for name, value in attrs:
            name = name.lower()
            value = value or ""
            if name not in ALLOWED_ATTRS.get(tag, set()) and name not in ALLOWED_ATTRS["*"]:
                continue
            if name == "class":
                value = " ".join(c for c in value.split() if ALLOWED_CLASSES.match(c))
                if not value:
                    continue
            if name in ("href", "src") and not _safe_url(value):
                continue
            if tag == "input" and name == "type" and value.lower() != "checkbox":
                continue
            if name == "id" and not _ID_OK.match(value):
                continue
            parts.append(f' {name}="{escape(value, quote=True)}"')
            if tag == "a" and name == "href":
                href_value = value
        if href_value is not None and not href_value.startswith("#"):
            # 外部网址、站内文件链接在新标签页打开（站内链接会被阅读视图拦下、在抽屉里打开）；
            # 页内锚点只需在当前视图里滚动，不该开新标签页
            parts.append(' target="_blank" rel="noopener noreferrer"')
        self.out.append(f"<{tag}{''.join(parts)}>")
        if tag not in VOID:
            self.stack.append(tag)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in VOID:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if self._skip_depth:
            if tag == self._skip_tag:
                self._skip_depth -= 1
                if not self._skip_depth:
                    self._skip_tag = None
            return
        if tag in self.stack:
            while self.stack:
                open_tag = self.stack.pop()
                self.out.append(f"</{open_tag}>")
                if open_tag == tag:
                    break

    def handle_data(self, data: str) -> None:
        if not self._skip_depth:
            self.out.append(escape(data, quote=False))

    def result(self) -> str:
        while self.stack:
            self.out.append(f"</{self.stack.pop()}>")
        return "".join(self.out)


def sanitize(html: str) -> str:
    p = _Sanitizer()
    p.feed(html)
    p.close()
    return p.result()


# id 的字符白名单。净化器按它决定是否保留 id 属性；_slugify 生成的标题 id 只用其中一部分
# （字母数字、汉字、下划线、连字符）。两边必须一致，否则标题上的 id 会被净化器剥掉，
# 渲染视图里点目录就找不到标题
_ID_OK = re.compile(r"^[A-Za-z0-9_\-\u4e00-\u9fff.:]+$")
_ID_STRIP = re.compile(r"[^A-Za-z0-9_\-\u4e00-\u9fff\s]")


def _slugify(value: str, separator: str) -> str:
    """保留中文等 Unicode 字符的标题 id（默认 slugify 会把非 ASCII 全部去掉）。

    先做 NFKC 归一化（全角数字/字母、①②、Ⅰ Ⅱ 等转成 ASCII），再滤掉 id 白名单之外的字符，
    保证生成的 id 能原样通过 sanitize()。
    """
    value = re.sub(r"<[^>]+>", "", value).strip().lower()
    value = unicodedata.normalize("NFKC", value)
    value = _ID_STRIP.sub("", value)
    return re.sub(r"\s+", separator, value) or "section"


def _norm_title(t: str) -> str:
    t = re.sub(r"<[^>]+>", "", t)
    return re.sub(r"[`*_~\[\]()!\\]", "", t).strip().lower()


def _heading_lines(text: str) -> list[tuple[int, int, str]]:
    """扫描源码，按出现顺序给出 (级别, 行号, 文本)，用于把目录项对应到源码行号。"""
    out: list[tuple[int, int, str]] = []
    fence: re.Pattern | None = None
    prev_blank = True
    lines = text.replace("\r\n", "\n").split("\n")
    for i, line in enumerate(lines, start=1):
        m = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if m:
            if fence is None:
                fence = re.compile(r"^ {0,3}" + re.escape(m.group(1)[0]) + "{" + str(len(m.group(1))) + r",}\s*$")
            elif fence.match(line):
                fence = None
            prev_blank = False
            continue
        if fence is not None:
            continue
        h = re.match(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$", line)
        if h:
            out.append((len(h.group(1)), i, h.group(2).strip()))
            prev_blank = False
            continue
        if not line.strip():
            prev_blank = True
            continue
        s = re.match(r"^ {0,3}(=+|-{2,})\s*$", line)
        if s and not prev_blank and i >= 2:
            title = lines[i - 2].strip()
            if title and not re.match(r"^ {0,3}([-*+]>?|\d+\.|>|#\s)", lines[i - 2]):
                out.append((1 if s.group(1).startswith("=") else 2, i - 1, title))
        prev_blank = False
    return out


def _flatten(tokens: list[dict[str, Any]], headings: list[tuple[int, int, str]]) -> list[dict[str, Any]]:
    """把 toc 树摊平，并按顺序与源码标题对齐，得到每个标题所在的行号。"""
    flat: list[dict[str, Any]] = []

    def walk(items):
        for t in items:
            flat.append({"level": int(t.get("level", 1)), "id": t.get("id", ""), "text": re.sub(r"<[^>]+>", "", t.get("name", "")).strip(), "line": None})
            walk(t.get("children", []))

    walk(tokens)
    j = 0
    for item in flat:
        want = _norm_title(item["text"])
        while j < len(headings):
            level, line_no, title = headings[j]
            j += 1
            if level == item["level"] and _norm_title(title) == want:
                item["line"] = line_no
                break
    return flat


def render(text: str) -> dict[str, Any]:
    md = markdown.Markdown(
        extensions=[
            "pymdownx.superfences", "pymdownx.highlight", "pymdownx.tasklist", "pymdownx.tilde", "pymdownx.caret", "pymdownx.mark",
            "markdown.extensions.toc", "markdown.extensions.tables", "markdown.extensions.footnotes", "markdown.extensions.attr_list",
            "markdown.extensions.def_list", "markdown.extensions.abbr", "markdown.extensions.md_in_html", "markdown.extensions.sane_lists",
        ],
        extension_configs={
            "pymdownx.highlight": {"guess_lang": False, "css_class": "highlight", "linenums": False, "anchor_linenums": False},
            "markdown.extensions.toc": {"permalink": False, "slugify": _slugify, "separator": "-"},
            "pymdownx.tasklist": {"custom_checkbox": False},
        },
    )
    html = sanitize(md.convert(text))
    return {"html": html, "toc": _flatten(md.toc_tokens, _heading_lines(text))}
