"""gitignore 风格的忽略规则匹配器。

支持全部 gitignore 语法：
- ``#`` 注释、空行
- ``*``（段内通配，不跨 ``/``）、``?``、``[...]`` / ``[!...]`` 字符类
- ``**`` 跨目录通配（``a/**/b``、``**/foo``、``foo/**``）
- 尾部 ``/`` 只匹配目录；含 ``/``（或前导 ``/``）锚定到规则所在层级
- ``!`` 前缀表示例外（重新包含）
- 反斜杠转义（``\\#hash``、``\\!bang``、``\\*literal``）
- 父目录被忽略时其下内容一律忽略，且无法用 ``!`` 翻案（与 git 行为一致）

规则从后往前应用：最后一条匹配的规则决定路径是否被忽略。

性能：规则段在解析时预编译；目录是否被忽略按目录路径缓存——扫描时成千上万个文件
只共享几十个目录，这样每个文件只需判定自身这一层。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

DEFAULT_IGNORE_RULES = """\
# ===== 导入规则（gitignore 语法）=====
# 每行一条规则；! 开头表示例外（重新包含）；尾部 / 表示只匹配目录。
# 修改后对之后的扫描 / 上传生效；重新扫描目录时会同步移除命中规则的已入库文档。

# ---- .NET 编译产物 ----
*.dll
*.exe
*.pdb
*.nupkg
*.snupkg

# ---- Java / Kotlin ----
*.class
*.jar
*.war
*.ear

# ---- Python ----
*.pyc
*.pyo
*.pyd

# ---- C / C++ / 原生 ----
*.o
*.obj
*.a
*.lib
*.so
*.dylib

# ---- 其他二进制 ----
*.wasm
*.bin
*.dat

# ---- 依赖与构建目录 ----
node_modules/
dist/
build/
out/
target/
vendor/
"""

_DIR_CACHE_MAX = 50000


@dataclass
class _Rule:
    text: str  # 规则原文（用于提示用户匹配了哪条）
    neg: bool  # ! 例外
    dir_only: bool  # 尾部 / 只匹配目录
    anchored: bool  # 含 / → 只从规则所在层级开始匹配
    segs: list[str] = field(default_factory=list)  # 路径段（已去转义），"**" 为跨目录标记
    compiled: list = field(default_factory=list)  # 与 segs 对应：_Segment 或 "**"
    has_globstar: bool = False


def _tokenize(pattern: str) -> list[str]:
    """按未转义的 / 切段；段内保留反斜杠转义，交给 _seg_to_regex / _unescape 处理。"""
    out: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
            buf.append(c)
            buf.append(pattern[i + 1])
            i += 2
            continue
        if c == "/":
            out.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(c)
        i += 1
    out.append("".join(buf))
    return out


def _unescape(seg: str) -> str:
    """去掉转义反斜杠（转义任意字符都表示该字符本身）。"""
    out: list[str] = []
    i = 0
    while i < len(seg):
        if seg[i] == "\\" and i + 1 < len(seg):
            out.append(seg[i + 1])
            i += 2
        else:
            out.append(seg[i])
            i += 1
    return "".join(out)


def _has_wildcard(seg: str) -> bool:
    i = 0
    while i < len(seg):
        if seg[i] == "\\":
            i += 2
            continue
        if seg[i] in "*?[":
            return True
        i += 1
    return False


def _seg_to_regex(seg: str, rule_text: str) -> re.Pattern:
    """单个路径段 → 段内正则。支持 * ? [cls]；段内连续 * 按 * 处理（** 只在独立段有意义）。

    字符类之外的字符全部 re.escape；类内内容原样使用，非法的类（如 ``[z-a]``）抛 ValueError，
    这样规则在保存时就能被拒绝，而不是等到扫描时才出错。
    """
    i, n = 0, len(seg)
    out: list[str] = []
    while i < n:
        c = seg[i]
        if c == "\\" and i + 1 < n:
            out.append(re.escape(seg[i + 1]))
            i += 2
        elif c == "*":
            while i < n and seg[i] == "*":
                i += 1
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = i + 1
            negate = j < n and seg[j] in "!^"
            if negate:
                j += 1
            while j < n and seg[j] != "]":
                j += 1
            if j >= n:  # 未闭合 → 字面量
                out.append(re.escape(c))
                i += 1
            else:
                inner = _unescape(seg[i + 1 : j])
                if negate:
                    inner = inner.replace("^", "").replace("!", "")
                out.append("[^" + inner + "]" if negate else "[" + inner + "]")
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    try:
        return re.compile("^" + "".join(out) + "$")
    except re.error as e:
        raise ValueError(f"规则「{rule_text}」无效：{e}") from e


class _Segment:
    """编译后的单段：字面量（无通配符）或正则。"""

    __slots__ = ("literal", "regex")

    def __init__(self, seg: str, rule_text: str = ""):
        if _has_wildcard(seg):
            self.literal = None
            self.regex = _seg_to_regex(seg, rule_text)
        else:
            self.literal = _unescape(seg)
            self.regex = None

    def match(self, name: str) -> bool:
        if self.literal is not None:
            return name == self.literal
        return bool(self.regex.match(name))


def _match_globstar(compiled: list, si: int, parts: list[str], pi: int) -> bool:
    """含 ** 的模式做回溯匹配。"""
    while si < len(compiled):
        s = compiled[si]
        if s == "**":
            if si == len(compiled) - 1:  # 结尾 ** 匹配剩余全部内容
                return True
            for k in range(pi, len(parts) + 1):
                if _match_globstar(compiled, si + 1, parts, k):
                    return True
            return False
        if pi >= len(parts):
            return False
        if not s.match(parts[pi]):
            return False
        si += 1
        pi += 1
    return pi == len(parts)


def _match(compiled: list, parts: list[str]) -> bool:
    if "**" in compiled:
        return _match_globstar(compiled, 0, parts, 0)
    if len(compiled) != len(parts):
        return False
    return all(c.match(p) for c, p in zip(compiled, parts))


class IgnoreRules:
    """编译一组 gitignore 规则；对相对扫描根的 POSIX 路径求值。

    规则不可变；非法规则（无法编译的字符类）在构造时抛 ValueError。
    """

    def __init__(self, rules: str | list[str]):
        if isinstance(rules, str):
            rules = rules.splitlines()
        self.rules: list[_Rule] = []
        self._dir_cache: dict[str, bool] = {}  # 目录路径 -> 是否被忽略
        for raw in rules:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            neg = line.startswith("!")
            if neg:
                line = line[1:].strip()
            if not line:
                continue
            dir_only = line.endswith("/")
            if dir_only:
                line = line[:-1]
            anchored = "/" in line
            line = line.strip("/")
            if not line:
                continue
            segs = _tokenize(line)
            if not segs:
                continue
            text = raw.strip()
            compiled: list = []
            for s in segs:
                if s == "**":
                    compiled.append("**")
                else:
                    compiled.append(_Segment(s, text))
            self.rules.append(_Rule(
                text=text, neg=neg, dir_only=dir_only, anchored=anchored,
                segs=[_unescape(s) for s in segs], compiled=compiled, has_globstar="**" in compiled,
            ))

    # ------------------------------------------------------------------ 求值
    def _hits(self, rule: _Rule, parts: list[str]) -> bool:
        compiled = rule.compiled
        if rule.anchored:
            if rule.has_globstar:
                return _match(compiled, parts)
            # 锚定规则匹配以模式开头的路径（含更深层级，如 /build 命中 build/x.o）
            if len(parts) < len(compiled):
                return False
            return all(c.match(p) for c, p in zip(compiled, parts[: len(compiled)]))
        # 非锚定：匹配任意深度后缀（git：不含 / 的模式在每一层级尝试）
        return any(_match(compiled, parts[start:]) for start in range(len(parts) - len(compiled) + 1))

    def _decide(self, parts: list[str], is_dir: bool) -> bool:
        """对单条路径（不含父目录检查）求值：最后一条匹配的规则决定结果。"""
        result = False
        for rule in self.rules:
            if rule.dir_only and not is_dir:
                continue
            if self._hits(rule, parts):
                result = not rule.neg
        return result

    def _rule_for(self, parts: list[str], is_dir: bool) -> str | None:
        """决定该路径结果的规则原文（可能是 ! 例外）。"""
        result: str | None = None
        for rule in self.rules:
            if rule.dir_only and not is_dir:
                continue
            if self._hits(rule, parts):
                result = rule.text
        return result

    def _dir_ignored(self, path: str) -> bool:
        """目录是否被忽略（带缓存）。"""
        v = self._dir_cache.get(path)
        if v is None:
            if len(self._dir_cache) >= _DIR_CACHE_MAX:
                self._dir_cache.clear()
            v = self._decide(path.split("/"), True)
            self._dir_cache[path] = v
        return v

    def _parent_ignored(self, dir_parts: list[str]) -> bool:
        key = ""
        for seg in dir_parts:
            key = f"{key}/{seg}" if key else seg
            if self._dir_ignored(key):
                return True
        return False

    def ignored(self, relpath: str, is_dir: bool = False) -> bool:
        """relpath: 相对扫描根的 POSIX 路径（可带开头 /）。返回是否被忽略。

        父目录被忽略时其下内容一律忽略（git 行为，! 无法翻案）。
        """
        relpath = relpath.strip("/")
        if not relpath:
            return False
        parts = relpath.split("/")
        if len(parts) > 1 and self._parent_ignored(parts[:-1]):
            return True
        return self._decide(parts, is_dir)

    def ignored_dir(self, relpath: str) -> bool:
        return self.ignored(relpath, is_dir=True)

    def matched_rule(self, relpath: str, is_dir: bool = False) -> str | None:
        """返回导致该路径被忽略的规则原文；未被忽略返回 None。

        若是父目录被忽略导致，返回让那个父目录被忽略的规则。
        """
        relpath = relpath.strip("/")
        if not relpath:
            return None
        parts = relpath.split("/")
        for i in range(1, len(parts)):
            if self._decide(parts[:i], True):
                return self._rule_for(parts[:i], True)
        return self._rule_for(parts, is_dir) if self._decide(parts, is_dir) else None

    def match_name(self, name: str, is_dir: bool = False) -> str | None:
        """上传场景：只有文件名（无目录上下文），按 basename 求值。返回导致忽略的规则原文或 None。"""
        name = name.strip("/")
        if not name:
            return None
        return self.matched_rule(name, is_dir=is_dir)


def parse(rules) -> IgnoreRules:
    """解析规则文本（字符串或行列表）。非法规则抛 ValueError。"""
    return IgnoreRules(rules)
