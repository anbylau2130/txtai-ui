"""Markdown 渲染器单元测试：python -m unittest tests.test_markdown_render"""

import unittest

from app.markdown_render import render, sanitize


class RenderTest(unittest.TestCase):
    def test_basic_structure_and_chinese_ids(self):
        r = render("# 部署说明\n\n## Docker 部署\n\n段落\n\n- 甲\n- 乙\n\n| a | b |\n|---|---|\n| 1 | 2 |\n")
        self.assertIn('id="部署说明"', r["html"])
        self.assertIn('id="docker-部署"', r["html"])
        self.assertIn("<table>", r["html"])
        self.assertIn("<li>甲</li>", r["html"])
        self.assertEqual([(t["text"], t["level"], t["line"]) for t in r["toc"]], [("部署说明", 1, 1), ("Docker 部署", 2, 3)])

    def test_fenced_code_highlighted(self):
        r = render("```python\ndef f():\n    return 1\n```\n")
        self.assertIn('<div class="highlight">', r["html"])
        self.assertIn('class="k"', r["html"])
        self.assertIn('class="nf">f<', r["html"])
        self.assertIn("return", r["html"])

    def test_headings_inside_code_fence_ignored(self):
        r = render("```\n# not a heading\n```\n\n## real\n")
        self.assertEqual([t["text"] for t in r["toc"]], ["real"])
        self.assertEqual((r["toc"][0]["level"], r["toc"][0]["line"]), (2, 5))

    def test_duplicate_headings_get_unique_ids(self):
        r = render("## 配置\n\na\n\n## 配置\n\nb\n\n### 配置\n")
        self.assertEqual([t["id"] for t in r["toc"]], ["配置", "配置_1", "配置_2"])
        self.assertEqual([t["line"] for t in r["toc"]], [1, 5, 9])

    def test_tasklist(self):
        r = render("- [x] 完成\n- [ ] 未完成\n")
        self.assertIn('type="checkbox"', r["html"])
        self.assertIn("checked", r["html"])
        self.assertIn("disabled", r["html"])

    def test_script_stripped_text_kept(self):
        html = sanitize('<p>ok</p><script>alert(1)</script><style>p{}</style><p onclick="x()">after <b>b</b></p>'
                        '<a href="javascript:alert(1)">bad</a><a href="https://a.b">good</a><img src="data:text/html,x">'
                        '<iframe src="x">hidden</iframe><div class="sidebar" data-x="1" style="color:red"><span class="k">s</span></div>')
        self.assertNotIn("<script", html)
        self.assertNotIn("alert", html)
        self.assertNotIn("onclick", html)
        self.assertNotIn("javascript:", html)
        self.assertNotIn("data:text/html", html)
        self.assertNotIn("hidden", html)
        self.assertNotIn('class="sidebar"', html)
        self.assertNotIn("style=", html)
        self.assertNotIn("data-x", html)
        self.assertIn("<p>ok</p>", html)
        self.assertIn("after <b>b</b>", html)
        self.assertIn('href="https://a.b"', html)
        self.assertIn('rel="noopener noreferrer"', html)
        self.assertIn('<div><span class="k">s</span></div>', html)

    def test_unbalanced_tags_closed(self):
        html = sanitize("<p>a<div>b<span>c")
        self.assertEqual(html, "<p>a<div>b<span>c</span></div></p>")

    def test_image_allowed(self):
        html = sanitize('<img src="https://x/y.png" alt="y" onerror="z()" width="10">')
        self.assertEqual(html, '<img src="https://x/y.png" alt="y" width="10">')


if __name__ == "__main__":
    unittest.main()
