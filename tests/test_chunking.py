"""切块器单元测试：python -m unittest tests.test_chunking"""

import random
import unittest

from app.chunking import chunk_text, decode_bytes, detect_kind, est_tokens, normalize

SMALL = dict(target=20, tmin=5, tmax=60)


def cn(i: int, reps: int = 2) -> str:
    return f"第{i}段。" + "这是一段用于测试切块策略的中文文本内容。" * reps


class Helpers(unittest.TestCase):
    def test_est_tokens(self):
        self.assertEqual(est_tokens("中文"), 2)
        self.assertEqual(est_tokens("abcdef"), 2)
        self.assertEqual(est_tokens("  \n"), 0)
        self.assertGreaterEqual(est_tokens("x = foo(a, b)  # 注释"), 8)

    def test_decode(self):
        self.assertEqual(decode_bytes("中文abc".encode("gb18030")), "中文abc")
        self.assertEqual(decode_bytes(b"\xef\xbb\xbf" + "中文".encode("utf-8")), "中文")
        self.assertEqual(decode_bytes("中文".encode("utf-8")), "中文")
        self.assertEqual(decode_bytes(b"\xff\xd8\xff\xe0"), "\xff\xd8\xff\xe0")  # 二进制兜底不抛异常

    def test_detect_kind(self):
        self.assertEqual(detect_kind("a.MD"), "markdown")
        self.assertEqual(detect_kind("a.py"), "code")
        self.assertEqual(detect_kind("a.pdf"), "text")
        self.assertEqual(detect_kind("a"), "text")


class Consistency(unittest.TestCase):
    """片段必须与原文行号严格对应：不重叠、不丢行、不超预算。"""

    def assert_consistent(self, text: str, kind: str, **kw):
        text = normalize(text)
        chunks = chunk_text(text, kind, **kw)
        self.assertTrue(chunks)
        lines = text.split("\n")
        covered: set[int] = set()
        pos = 1
        for c in chunks:
            self.assertGreaterEqual(c.start, pos, "片段顺序错乱")
            self.assertLessEqual(c.end, len(lines))
            expected = "\n".join(l for l in lines[c.start - 1 : c.end] if l.strip())
            self.assertEqual(c.text, expected, f"L{c.start}-{c.end} 文本与原文不一致")
            self.assertLessEqual(c.tokens, kw.get("tmax", 450))
            covered.update(range(c.start, c.end + 1))
            pos = c.end + 1
        for i, line in enumerate(lines, 1):
            if line.strip():
                self.assertIn(i, covered, f"第 {i} 行丢失")
        return chunks


class MarkdownTest(Consistency):
    SAMPLE = """# 标题一

段落一。

## 子标题

```python
def f():
    return 1
```

| a | b |
|---|---|
| 1 | 2 |

# 标题二

正文二。
"""

    def test_structure(self):
        chunks = self.assert_consistent(self.SAMPLE, "markdown", **SMALL)
        texts = [c.text for c in chunks]
        self.assertEqual(texts[0].split("\n")[0], "# 标题一")
        self.assertTrue(any(t.startswith("# 标题二") for t in texts), "一级标题应开启新片段")
        self.assertTrue(any("```python\ndef f():\n    return 1\n```" in t for t in texts), "围栏代码不能被拆开")
        self.assertTrue(any("| a | b |\n|---|---|\n| 1 | 2 |" in t for t in texts), "表格不能被拆开")
        sub = next(c for c in chunks if "## 子标题" in c.text)
        self.assertEqual(sub.heading, "标题一 › 子标题")  # 取片段内最后一个标题的上下文

    def test_setext_heading(self):
        md = normalize("大标题\n=====\n\n正文。\n\n小节\n---\n\n正文二。\n")
        chunks = self.assert_consistent(md, "markdown", **SMALL)
        self.assertEqual(chunks[0].kind, "heading")
        self.assertTrue(chunks[0].heading.startswith("大标题"))
        self.assertTrue(any(c.heading == "大标题 › 小节" for c in chunks))

    def test_front_matter(self):
        md = normalize("---\ntitle: x\n---\n\n# A\n\n正文。\n")
        chunks = self.assert_consistent(md, "markdown", **SMALL)
        self.assertEqual(chunks[0].kind, "frontmatter")

    def test_insert_locality(self):
        rnd = random.Random(7)
        sections = []
        for i in range(300):
            body = "\n\n".join(cn(i * 10 + k, rnd.randint(1, 4)) for k in range(rnd.randint(1, 3)))
            sections.append(f"## 第{i}节\n\n{body}")
        doc = "\n\n".join(sections)
        edited = "\n\n".join(sections[:150] + [f"## 新插入\n\n{cn(9999, 2)}"] + sections[150:])
        before = {c.key for c in chunk_text(doc, "markdown")}
        after = {c.key for c in chunk_text(edited, "markdown")}
        self.assertGreater(len(before), 50)
        self.assertLessEqual(len(before ^ after), 6, "插入一节只应改变其所在片段")

    def test_long_paragraph_split_by_sentence(self):
        para = "".join(f"这是第{i}句用于验证超长段落切分的内容。" for i in range(200))
        chunks = chunk_text(para, "markdown")
        self.assertGreater(len(chunks), 3)
        for c in chunks:
            self.assertLessEqual(c.tokens, 450)
            self.assertEqual(c.start, c.end)
        self.assertEqual("".join(c.text for c in chunks), para)


class CodeTest(Consistency):
    def test_indentation_preserved(self):
        code = (
            "class Foo:\n"
            "    def bar(self):\n"
            "        if self.x:\n"
            "            return [i for i in range(10) if i % 2]\n"
            "\treturn None\n"
        )
        chunks = chunk_text(code, "code")
        self.assertEqual(len(chunks), 1)
        self.assertEqual(chunks[0].text, normalize(code))
        self.assertEqual(chunks[0].heading, "Foo")

    def test_heading_chain(self):
        body = "\n".join(f"        value_{k} = compute_{k}(self.data, {k})  # 计算第 {k} 个值" for k in range(40))
        code = "class Foo:\n" + "".join(f"    def method{i}(self):\n{body}\n\n" for i in range(4))
        chunks = chunk_text(code, "code")
        self.assertGreater(len(chunks), 2)
        for c in chunks:
            self.assertRegex(c.heading, r"^Foo( › method\d)?$")
        self.assertTrue(any(c.heading == "Foo › method1" for c in chunks))

    def _csharp(self, n: int, rnd: random.Random) -> str:
        parts = ["using System;", "", "namespace App;", ""]
        for i in range(n):
            parts += [
                "[HttpGet]",
                f"public async Task<Result{i}> Method{i}(int id)",
                "{",
                *[f"    var x{i}_{k} = await _svc.Call{i}(id, {k});" for k in range(rnd.randint(1, 6))],
                "    return Ok(x);",
                "}",
                "",
            ]
        return "\n".join(parts)

    def test_defs_are_boundaries_and_attributes_attached(self):
        rnd = random.Random(3)
        chunks = self.assert_consistent(self._csharp(80, rnd), "code")
        self.assertGreater(len(chunks), 5)
        for c in chunks[1:]:
            first = c.text.split("\n")
            self.assertTrue(first[0].startswith(("[", "public")), c.text[:50])
            if first[0].startswith("["):
                self.assertTrue(first[1].startswith("public"), "特性行必须与定义在一起")

    def test_edit_locality(self):
        rnd = random.Random(3)
        original = self._csharp(80, rnd)
        lines = original.split("\n")
        cut = next(i for i, l in enumerate(lines) if "Method40(" in l) - 1  # 在第 40 个方法前插入
        edited = "\n".join(lines[:cut] + ["public void NewMethod()", "{", "}", ""] + lines[cut:])
        before = {c.key for c in chunk_text(original, "code")}
        after = {c.key for c in chunk_text(edited, "code")}
        self.assertLessEqual(len(before ^ after), 6, "插入一个方法只应改变其所在片段")

    def test_minified_line_split(self):
        rnd = random.Random(1)
        line = '{"k0":0,' + "".join(rnd.choice(["abc", "中文键", "x_y"]) + f':{rnd.randint(0, 999)},' for _ in range(4000))
        chunks = chunk_text(line, "code")
        self.assertGreater(len(chunks), 5)
        for c in chunks:
            self.assertLessEqual(c.tokens, 450)
            self.assertEqual((c.start, c.end), (1, 1))
        self.assertEqual("".join(c.text for c in chunks), line)

    def test_crlf_same_keys(self):
        code = "def a():\n    return 1\n\n\ndef b():\n    return 2\n"
        lf = [c.key for c in chunk_text(code, "code")]
        crlf = [c.key for c in chunk_text(code.replace("\n", "\r\n"), "code")]
        self.assertEqual(lf, crlf)


class TextTest(Consistency):
    def test_paragraphs(self):
        rnd = random.Random(11)
        paras = [cn(i, rnd.randint(1, 5)) for i in range(200)]
        doc = "\n\n".join(paras)
        self.assertGreater(len(self.assert_consistent(doc, "text")), 20)
        edited = "\n\n".join(paras[:100] + [cn(9999, 3)] + paras[100:])
        before = {c.key for c in chunk_text(doc, "text")}
        after = {c.key for c in chunk_text(edited, "text")}
        self.assertLessEqual(len(before ^ after), 4)

    def test_empty(self):
        self.assertEqual(chunk_text("", "text"), [])
        self.assertEqual(chunk_text("  \n\n  ", "markdown"), [])


if __name__ == "__main__":
    unittest.main()
