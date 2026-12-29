"""文本提取与切块。

设计目标（按优先级）：
1. 原样保留内容：不改写空白，代码缩进不走样。
2. 结构对齐：Markdown 在标题处必切；代码优先在 def/class 等定义行切。
3. 去重友好：软边界是否切分由前一个 block 的内容哈希决定、与位置无关，
   因此局部修改只影响所在片段，其余片段可复用已经算好的向量。
4. token 预算：每段落在 [tmin, tmax] 内，不触发模型截断。
"""

from __future__ import annotations

import hashlib
import re
import zlib
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# 类型与 token 估算
# ---------------------------------------------------------------------------

MARKDOWN_EXTS = {".md", ".markdown", ".mdx", ".rst"}
CODE_EXTS = {
    ".cs", ".csproj", ".sln", ".props", ".targets", ".razor", ".cshtml", ".vbhtml",
    ".xaml", ".axaml", ".json", ".xml", ".config", ".resx", ".yaml", ".yml",
    ".sql", ".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd", ".py",
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".vue", ".java", ".kt", ".kts",
    ".go", ".c", ".h", ".cpp", ".hpp", ".cc", ".rs", ".php", ".rb", ".swift",
    ".css", ".scss", ".less", ".html", ".htm", ".proto", ".tf", ".lua", ".dart",
    ".scala", ".groovy", ".gradle", ".ini", ".toml", ".r", ".pl", ".ex",
}
TEXT_EXTS = {".txt", ".log"}
BINARY_DOC_EXTS = {".pdf", ".docx"}
ALL_EXTS = MARKDOWN_EXTS | CODE_EXTS | TEXT_EXTS | BINARY_DOC_EXTS


def detect_kind(filename: str) -> str:
    """返回 markdown / code / text，决定切块策略。"""
    ext = Path(filename).suffix.lower()
    if ext in MARKDOWN_EXTS:
        return "markdown"
    if ext in CODE_EXTS:
        return "code"
    return "text"


_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af\uf900-\ufaff\uff00-\uffef]")
_NONSPACE = re.compile(r"\S")
_WORD = re.compile(r"[A-Za-z0-9_]+")


def est_tokens(text: str) -> int:
    """粗略估算 token 数：CJK 字符约 1 字 1 token，单词约 3 字符 1 token，符号各 1 token。宁多勿少。"""
    cjk = len(_CJK.findall(text))
    words = _WORD.findall(text)
    punct = len(_NONSPACE.findall(text)) - cjk - sum(len(w) for w in words)
    return cjk + punct + sum((len(w) + 2) // 3 for w in words)


@dataclass
class Block:
    """切块的最小单位：标题、段落、围栏代码、表格、定义组……"""

    text: str
    start: int  # 1-based 起始行
    end: int  # 1-based 结束行（含）
    kind: str  # heading | code | table | para | rule | frontmatter | def | group
    heading: str | None = None  # 所在标题链 / 代码定义链
    strong: bool = False  # 强边界：当前片段达到 tmin 即在此切（Markdown 标题）
    preferred: bool = False  # 优先边界：达到 target 即在此切（代码定义行）
    weak: bool = True  # 软边界：达到 target 后按内容哈希决定
    tokens: int = 0

    def __post_init__(self) -> None:
        self.tokens = est_tokens(self.text)


@dataclass
class Chunk:
    text: str
    start: int
    end: int
    heading: str | None
    tokens: int
    kind: str  # 首个 block 的类型，用于展示与语法高亮
    _key: str | None = None

    @property
    def key(self) -> str:
        """内容哈希：相同文本的片段在全库共享同一个向量。"""
        if self._key is None:
            self._key = hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:20]
        return self._key


# ---------------------------------------------------------------------------
# 编码探测与文本提取
# ---------------------------------------------------------------------------


def decode_bytes(data: bytes) -> str:
    """UTF-8（含 BOM）→ UTF-16 → GB18030 → latin-1。"""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace")
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace")
    for enc in ("utf-8", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def extract_text(path: str | Path) -> str:
    """把文件转成纯文本。不支持的格式抛 ValueError。"""
    p = Path(path)
    ext = p.suffix.lower()
    if ext in BINARY_DOC_EXTS:
        data = p.read_bytes()
    else:
        data = p.read_bytes()
        return decode_bytes(data)

    if ext == ".pdf":
        try:
            from pypdf import PdfReader

            reader = PdfReader(p)
            pages = [(page.extract_text() or "") for page in reader.pages]
        except ValueError:
            raise
        except Exception as e:  # pypdf 的异常类型很多，统一成可读信息
            raise ValueError(f"PDF 无法解析: {e}") from e
        return "\n\n".join(pages)

    # docx
    try:
        import docx

        doc = docx.Document(str(p))
    except ValueError:
        raise
    except Exception as e:
        raise ValueError(f"DOCX 无法解析: {e}") from e
    parts = [para.text for para in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


# ---------------------------------------------------------------------------
# Markdown 结构解析
# ---------------------------------------------------------------------------

_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_SETEXT = re.compile(r"^ {0,3}(=+|-{2,})\s*$")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$")
_HR = re.compile(r"^ {0,3}([-*_])(?:\s*\1){2,}\s*$")


def _ctx(stack: list[tuple[int, str]]) -> str | None:
    return " › ".join(t for _, t in stack) or None


def _blocks_markdown(lines: list[str]) -> list[Block]:
    blocks: list[Block] = []
    stack: list[tuple[int, str]] = []
    n = len(lines)

    def add(text: str, s: int, e: int, kind: str, **kw) -> None:
        blocks.append(Block(text=text, start=s, end=e, kind=kind, heading=_ctx(stack), **kw))

    def push(level: int, text: str) -> None:
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, text))

    i = 0
    if n and lines[0].strip() == "---":  # YAML front matter
        close = next((k for k in range(1, n) if lines[k].strip() in ("---", "...")), None)
        if close:
            add("\n".join(lines[: close + 1]), 1, close + 1, "frontmatter")
            i = close + 1

    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue

        m = _FENCE_OPEN.match(line)
        if m:  # 围栏代码：整体保留，不拆；记下语言供语法高亮
            fence = m.group(1)
            closer = re.compile(r"^ {0,3}%s{%d,}\s*$" % (re.escape(fence[0]), len(fence)))
            j = i + 1
            while j < n and not closer.match(lines[j]):
                j += 1
            end = min(j, n - 1)
            info = m.group(2).strip().split(" ")[0].lower() if m.group(2).strip() else ""
            add("\n".join(lines[i : end + 1]), i + 1, end + 1, f"code:{info}" if info else "code")
            i = end + 1
            continue

        m = _HEADING.match(line)
        if m:  # ATX 标题：一级标题强切，其余优先切
            level, text = len(m.group(1)), m.group(2).strip()
            push(level, text)
            add(line, i + 1, i + 1, "heading", strong=level == 1, preferred=True, weak=False)
            i += 1
            continue

        if _TABLE_ROW.match(line):  # 表格整体保留
            j = i
            while j + 1 < n and _TABLE_ROW.match(lines[j + 1]):
                j += 1
            add("\n".join(lines[i : j + 1]), i + 1, j + 1, "table")
            i = j + 1
            continue

        if _HR.match(line):
            add(line, i + 1, i + 1, "rule")
            i += 1
            continue

        # 段落：连续非空行（围栏、标题、表格、setext 下划线会打断）
        j = i
        while j + 1 < n and lines[j + 1].strip():
            nxt = lines[j + 1]
            if _FENCE_OPEN.match(nxt) or _HEADING.match(nxt) or _TABLE_ROW.match(nxt) or _SETEXT.match(nxt):
                break
            j += 1

        if j + 1 < n and _SETEXT.match(lines[j + 1]):  # setext 标题
            level = 1 if lines[j + 1].strip().startswith("=") else 2
            push(level, lines[i].strip())
            add("\n".join(lines[i : j + 2]), i + 1, j + 2, "heading", strong=level == 1, preferred=True, weak=False)
            i = j + 2
            continue

        add("\n".join(lines[i : j + 1]), i + 1, j + 1, "para")
        i = j + 1
    return blocks


# ---------------------------------------------------------------------------
# 代码结构解析
# ---------------------------------------------------------------------------

_ATTR = re.compile(r"^[ \t]*(?:@[\w.]+(?:\s*\(.*\))?|\[(?:[^\[\]]|\[[^\[\]]*\])*\])\s*$")
_MODIFIERS = r"(?:public|private|protected|internal|static|final|abstract|sealed|partial|virtual|override|async|export|default|unsafe|extern|new|readonly)"
_DEF = re.compile(
    r"""^[ \t]{0,4}(?:
        (?:%s\s+)+[\w<>\[\],\s.?]*?\b\w+\s*\(                 # public async Task<int> Foo(int x)
      | (?:class|interface|enum|struct|record|namespace|module|trait|impl|type)\s+\w+
      | (?:async\s+)?def\s+\w+
      | (?:export\s+)?(?:async\s+)?function\b
      | (?:fn|func|fun)\s+\w+
      | \#\s*(?:define|region|endregion|namespace)\b
      | (?:CREATE|ALTER|DROP)\s+(?:OR\s+REPLACE\s+)?(?:UNIQUE\s+)?(?:TABLE|VIEW|FUNCTION|PROCEDURE|INDEX|TYPE|SCHEMA|DATABASE|TRIGGER)\b
    )"""
    % _MODIFIERS,
    re.VERBOSE,
)
_CTRL_WORDS = {"if", "for", "while", "switch", "return", "catch", "using", "lock", "foreach", "elif", "with"}
# C / Go 风格的顶层函数：行首无缩进、以 ") {" 结尾
_CFUNC = re.compile(r"^[A-Za-z_][\w\s\*]*?\b\w+\s*\([^;]*\)\s*\{\s*$")
# JS/TS 顶层声明：仅行首无缩进时才算（缩进的 var 多半是 C#/Java 局部变量）
_JS_TOP = re.compile(r"^(?:export\s+)?(?:const|let|var)\s+\w+")


def _indent(line: str) -> int:
    w = 0
    for ch in line:
        if ch == " ":
            w += 1
        elif ch == "\t":
            w += 4
        else:
            break
    return w


def _def_name(line: str) -> str | None:
    s = line.strip()
    m = re.search(r"([A-Za-z_]\w*)\s*\(", s)
    if m and m.group(1) not in _CTRL_WORDS:
        return m.group(1)
    m = re.search(r"\b(?:class|interface|enum|struct|record|namespace|module|trait|impl|type)\s+([A-Za-z_]\w*)", s)
    if m:
        return m.group(1)
    m = re.search(r"\b(?:const|let|var)\s+([A-Za-z_]\w*)", s)
    if m:
        return m.group(1)
    m = re.search(r"#\s*region\s+(.*)$", s)
    if m:
        return m.group(1).strip() or "region"
    m = re.search(
        r"(?:CREATE|ALTER|DROP)\s+(?:OR\s+REPLACE\s+)?(?:UNIQUE\s+)?"
        r"(?:TABLE|VIEW|FUNCTION|PROCEDURE|INDEX|TYPE|SCHEMA|DATABASE|TRIGGER)\s+"
        r"(?:IF\s+(?:NOT\s+)?EXISTS\s+)?([\w.$]+)",
        s,
        re.IGNORECASE,
    )
    if m:
        return m.group(1)
    return s[:60]


def _blocks_code(lines: list[str]) -> list[Block]:
    blocks: list[Block] = []
    stack: list[tuple[int, str]] = []
    start: int | None = None
    buf: list[str] = []
    attr_only = True  # 当前 block 是否只含特性/装饰器行
    preferred = False

    def flush(end: int) -> None:
        nonlocal start, buf, attr_only, preferred
        if start is not None and buf:
            blocks.append(
                Block(
                    text="\n".join(buf),
                    start=start,
                    end=end,
                    kind="def" if preferred else "group",
                    heading=_ctx(stack),
                    preferred=preferred,
                    weak=not preferred,
                )
            )
        start, buf, attr_only, preferred = None, [], True, False

    for i, line in enumerate(lines, start=1):
        if not line.strip():
            flush(i - 1)
            continue
        if _ATTR.match(line):  # 特性/装饰器归入下一个定义，不单独成块
            if start is None:
                start = i
            buf.append(line)
            continue
        if _DEF.match(line) or _CFUNC.match(line) or _JS_TOP.match(line):
            if start is not None and not attr_only:
                flush(i - 1)
            if start is None:
                start = i
            preferred, attr_only = True, False
            w = _indent(line)
            name = _def_name(line)
            if name:
                while stack and stack[-1][0] >= w:
                    stack.pop()
                stack.append((w, name))
        else:
            if start is None:
                start = i
            attr_only = False
        buf.append(line)
    flush(len(lines))
    return blocks


# ---------------------------------------------------------------------------
# 纯文本（txt / PDF / DOCX 提取结果）
# ---------------------------------------------------------------------------


def _blocks_text(lines: list[str]) -> list[Block]:
    blocks: list[Block] = []
    start: int | None = None
    buf: list[str] = []

    def flush(end: int) -> None:
        nonlocal start, buf
        if start is not None and buf:
            blocks.append(Block(text="\n".join(buf), start=start, end=end, kind="para"))
        start, buf = None, []

    for i, line in enumerate(lines, start=1):
        if not line.strip():
            flush(i - 1)
            continue
        if start is None:
            start = i
        buf.append(line)
    flush(len(lines))
    return blocks


# ---------------------------------------------------------------------------
# 组装
# ---------------------------------------------------------------------------

_SENT_SPLIT = re.compile(
    r"(?<=[。！？!?；;])(?![”’\"')\]])|(?<=[.!?][\s\n])(?=[A-Z0-9\"'(“])|(?<=\n)(?=\n)"
)
_SEPS = (",", ";", "}", ")", "]", "|", ">", " ")


def _sentences(text: str) -> list[str]:
    # 全部为零宽切点，拼回去与原文完全一致
    return _SENT_SPLIT.split(text) if text else []


def _split_line(line: str, target: int, tmax: int) -> list[str]:
    """单行超长（如压缩 JSON）时按分隔符切段。"""
    out: list[str] = []
    n, start = len(line), 0
    step = max(16, target // 2)
    while start < n:
        end = min(n, start + step)
        while end < n and est_tokens(line[start:end]) < target:
            end = min(n, end + step)
        if end < n:
            lo = start + (end - start) // 2
            cut = max(line.rfind(s, lo, end) for s in _SEPS) + 1
            if cut > lo:
                end = cut
        out.append(line[start:end])
        start = end
    return out


def _split_big(b: Block, target: int, tmin: int, tmax: int) -> list[Chunk]:
    """超大 block：代码/表格按行（单行超长再按字符），散文按句（超长句再按字符）。"""
    units: list[tuple[str, int]] = []  # (text, start_line)
    line_based = b.kind.startswith("code") or b.kind in ("table", "frontmatter")
    if line_based:
        for k, line in enumerate(b.text.split("\n")):
            if est_tokens(line) > tmax:
                units.extend((seg, b.start + k) for seg in _split_line(line, target, tmax))
            else:
                units.append((line, b.start + k))
        joiner, prob = "\n", 16
    else:
        pos = 0
        for s in _sentences(b.text):
            sline = b.start + b.text.count("\n", 0, pos)
            if est_tokens(s) > tmax:
                units.extend((seg, sline) for seg in _split_line(s, target, tmax))
            else:
                units.append((s, sline))
            pos += len(s)
        joiner, prob = "", 8

    chunks: list[Chunk] = []
    cur: list[str] = []
    cur_tok = 0
    for text, sline in units:
        tok = est_tokens(text)
        if cur and (cur_tok + tok > tmax or (cur_tok >= tmin and zlib.crc32(text.encode("utf-8")) % prob == 0)):
            chunks.append(Chunk(joiner.join(cur), start, end, b.heading, cur_tok, b.kind))
            cur, cur_tok = [], 0
        if not cur:
            start = sline
        cur.append(text)
        cur_tok += tok
        end = sline + text.count("\n")
    if cur:
        chunks.append(Chunk(joiner.join(cur), start, end, b.heading, cur_tok, b.kind))
    return chunks


def _assemble(blocks: list[Block], target: int, tmin: int, tmax: int) -> list[Chunk]:
    """
    内容定义切块：边界是否切分只取决于前一个 block 的内容哈希（与位置无关），
    再用 tmin（最短）/ tmax（最长）约束尺寸。优先边界（标题、定义行）切分概率更高。
    这样局部修改只改变所在片段，后续片段会在下一个内容边界重新对齐、哈希不变。
    """
    chunks: list[Chunk] = []
    cur: list[Block] = []
    cur_tok = 0

    def flush() -> None:
        nonlocal cur, cur_tok
        if cur:
            # 标题链：取片段内最后一个标题 block 的上下文，没有标题则取首个 block 的上下文
            titles = [x.heading for x in cur if x.kind == "heading" and x.heading]
            chunks.append(
                Chunk(
                    text="\n".join(x.text for x in cur),
                    start=cur[0].start,
                    end=cur[-1].end,
                    heading=titles[-1] if titles else cur[0].heading,
                    tokens=cur_tok,
                    kind=cur[0].kind,
                )
            )
            cur, cur_tok = [], 0

    for b in blocks:
        if b.tokens > tmax:
            flush()
            chunks.extend(_split_big(b, target, tmin, tmax))
            continue
        if cur:
            if cur_tok + b.tokens > tmax:
                flush()
            elif b.strong and cur_tok >= tmin:
                flush()
            elif cur_tok >= tmin:
                h = zlib.crc32(cur[-1].text.encode("utf-8"))
                if b.preferred and h % 4 == 0:
                    flush()
                elif cur[-1].weak and h % 8 == 0:
                    flush()
        cur.append(b)
        cur_tok += b.tokens
    flush()
    return chunks


def chunk_text(text: str, kind: str = "text", target: int = 300, tmin: int = 60, tmax: int = 450) -> list[Chunk]:
    """把纯文本切成片段。kind 取 markdown / code / text。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if text.endswith("\n"):
        text = text[:-1]
    if not text.strip():
        return []
    lines = text.split("\n")
    builder = {"markdown": _blocks_markdown, "code": _blocks_code}.get(kind, _blocks_text)
    return _assemble(builder(lines), target, tmin, tmax)


def normalize(text: str) -> str:
    """与 chunk_text 一致的换行规范化，用于保证预览行号与片段行号对齐。"""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return text[:-1] if text.endswith("\n") else text
