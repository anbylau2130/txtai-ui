"""gitignore 风格的忽略规则匹配器。

支持全部 gitignore 语法：
- ``#`` 注释、空行
- ``*``（可跨 ``/``）、``?``、``[...]`` / ``[!...]`` 字符类
- ``**`` 跨目录通配（``a/**/b``、``**/foo``、``foo/**``）
- 尾部 ``/`` 只匹配目录；含 ``/``（或前导 ``/``）锚定到规则所在层级
- ``!`` 前缀表示例外（重新包含）
- 反斜杠转义（``\\#``、``\\!``、``\\ ``）
- 父目录被忽略时其下内容一律忽略，且无法用 ``!`` 翻案（与 git 行为一致）

规则从后往前应用：最后一条匹配的规则决定路径是否被忽略。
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


@dataclass
class _Rule:
    text: str  # 规则原文（用于提示用户匹配了哪条）
    neg: bool  # ! 例外
    dir_only: bool  # 尾部 / 只匹配目录
    anchored: bool  # 含 / → 只从规则所在层级开始匹配
    segs: list[str] = field(default_factory=list)  # 路径段，"**" 为跨目录标记
    last_literal: str = ""  # 最后一段是字面量时的值（剪枝用）


def _tokenize(pattern: str) -> list[str]:
    """按 / 切段；反斜杠转义在段内处理。"""
    out: list[str] = []
    buf: list[str] = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if c == "\\" and i + 1 < len(pattern):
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


def _seg_to_regex(seg: str) -> re.Pattern:
    """单个路径段 → 段内正则。支持 * ? [cls]；段内连续 * 按 * 处理（** 只在独立段有意义）。"""
    i, n = 0, len(seg)
    out: list[str] = []
    while i < n:
        c = seg[i]
        if c == "*":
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
                inner = seg[i + 1 : j]
                if negate:
                    inner = inner.replace("^", "").replace("!", "")
                out.append("[^" + inner + "]" if negate else "[" + inner + "]")
                i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("^" + "".join(out) + "$")


class _Segment:
    """编译后的单段：字面量（无通配符）或正则。"""

    __slots__ = ("literal", "regex")

    def __init__(self, seg: str):
        if any(ch in seg for ch in "*?["):
            self.literal = None
            self.regex = _seg_to_regex(seg)
        else:
            self.literal = seg
            self.regex = None

    def match(self, name: str) -> bool:
        if self.literal is not None:
            return name == self.literal
        return bool(self.regex.match(name))


def _match_globstar(segs: list[str], si: int, parts: list[str], pi: int) -> bool:
    """含 ** 的模式做回溯匹配。"""
    while si < len(segs):
        s = segs[si]
        if s == "**":
            if si == len(segs) - 1:  # 结尾 ** 匹配剩余全部内容
                return True
            for k in range(pi, len(parts) + 1):
                if _match_globstar(segs, si + 1, parts, k):
                    return True
            return False
        if pi >= len(parts):
            return False
        if not _Segment(s).match(parts[pi]):
            return False
        si += 1
        pi += 1
    return pi == len(parts)


class IgnoreRules:
    """编译一组 gitignore 规则；对相对扫描根的 POSIX 路径求值。"""

    def __init__(self, rules: str | list[str]):
        if isinstance(rules, str):
            rules = rules.splitlines()
        self.rules: list[_Rule] = []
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
            segs = [p for p in _tokenize(line) if p != ""]
            if not segs:
                continue
            last = segs[-1]
            self.rules.append(_Rule(
                text=raw.strip(), neg=neg, dir_only=dir_only, anchored=anchored, segs=segs,
                last_literal=last if not any(ch in last for ch in "*?[") else "",
            ))

    # ------------------------------------------------------------------ 求值
    def _hits(self, rule: _Rule, parts: list[str]) -> bool:
        segs = rule.segs
        if rule.anchored:
            if "**" in segs:
                return self._match(segs, parts)
            # 锚定规则匹配以模式开头的路径（含更深层级，如 /build 命中 build/x.o）
            if len(parts) < len(segs):
                return False
            return all(_Segment(s).match(p) for s, p in zip(segs, parts[: len(segs)]))
        # 非锚定：匹配任意深度后缀（git：不含 / 的模式在每一层级尝试）
        return any(self._match(segs, parts[start:]) for start in range(len(parts) - len(segs) + 1))

    @staticmethod
    def _match(segs: list[str], parts: list[str]) -> bool:
        if "**" in segs:
            return _match_globstar(segs, 0, parts, 0)
        if len(segs) != len(parts):
            return False
        return all(_Segment(s).match(p) for s, p in zip(segs, parts))

    def _decide(self, parts: list[str], is_dir: bool) -> bool:
        """对单条路径（不含父目录检查）求值：最后一条匹配的规则决定结果。"""
        result = False
        for rule in self.rules:
            if rule.dir_only and not is_dir:
                continue
            if self._hits(rule, parts):
                result = not rule.neg
        return result

    def ignored(self, relpath: str, is_dir: bool = False) -> bool:
        """relpath: 相对扫描根的 POSIX 路径（可带开头 /）。返回是否被忽略。

        父目录被忽略时其下内容一律忽略（git 行为，! 无法翻案）。
        """
        relpath = relpath.strip("/")
        if not relpath:
            return False
        parts = relpath.split("/")
        for i in range(1, len(parts)):
            if self._decide(parts[:i], is_dir=True):
                return True
        return self._decide(parts, is_dir)

    def ignored_dir(self, relpath: str) -> bool:
        return self.ignored(relpath, is_dir=True)

    def matched_rule(self, relpath: str, is_dir: bool = False) -> str | None:
        """返回决定该路径结果的规则原文；未被忽略返回 None。"""
        relpath = relpath.strip("/")
        if not relpath:
            return None
        parts = relpath.split("/")
        for i in range(1, len(parts)):
            hit = self._rule_for(parts[:i], is_dir=True)
            if hit:
                return hit
        return self._rule_for(parts, is_dir)

    def _rule_for(self, parts: list[str], is_dir: bool) -> str | None:
        result: str | None = None
        for rule in self.rules:
            if rule.dir_only and not is_dir:
                continue
            if self._hits(rule, parts):
                result = rule.text
        return result

    def match_name(self, name: str, is_dir: bool = False) -> str | None:
        """上传场景：只有文件名（无目录上下文），按 basename 求值。返回命中的规则原文或 None。"""
        name = name.strip("/")
        if not name:
            return None
        return self.matched_rule(name, is_dir=is_dir)

def parse(rules) -> IgnoreRules:
    """解析规则文本（字符串或行列表）。"""
    return IgnoreRules(rules)
