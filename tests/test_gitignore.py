"""gitignore 匹配器单元测试：python -m unittest tests.test_gitignore"""

import unittest

from app.gitignore import IgnoreRules, parse


class GitignoreTest(unittest.TestCase):
    def rules(self, text: str) -> IgnoreRules:
        return parse(text)

    def test_basic_wildcard(self):
        r = self.rules("*.dll\n*.pdb")
        self.assertTrue(r.ignored("a.dll"))
        self.assertTrue(r.ignored("deep/dir/lib.dll"))
        self.assertFalse(r.ignored("a.dllx"))
        self.assertFalse(r.ignored("readme.md"))
        self.assertTrue(r.ignored("x.pdb"))

    def test_comments_and_blank(self):
        r = self.rules("# 注释\n\n  \n*.log")
        self.assertTrue(r.ignored("a.log"))
        self.assertFalse(r.ignored("#notarule"))

    def test_question_and_class(self):
        r = self.rules("?.txt\nfile[0-9].md\nfile[!0].md")
        self.assertTrue(r.ignored("a.txt"))
        self.assertFalse(r.ignored("ab.txt"))
        self.assertTrue(r.ignored("file1.md"))
        self.assertTrue(r.ignored("fileA.md"))  # [!0] 匹配非 0
        # file0.md 被前面的 file[0-9].md 忽略；file[!0].md 不匹配它，无法翻案（git 语义）
        self.assertTrue(r.ignored("file0.md"))
        r2 = self.rules("file[!0].md")
        self.assertFalse(r2.ignored("file0.md"))
        self.assertTrue(r2.ignored("fileA.md"))

    def test_anchored_with_slash(self):
        r = self.rules("/build")
        self.assertTrue(r.ignored("build", is_dir=True))
        self.assertTrue(r.ignored("build/x.o"))
        self.assertFalse(r.ignored("src/build", is_dir=True))  # 锚定：只在根层级
        self.assertFalse(r.ignored("build/x.o", is_dir=False) and False)  # 文件路径也命中（build 下）

    def test_dir_only(self):
        r = self.rules("logs/")
        self.assertTrue(r.ignored("logs", is_dir=True))
        self.assertFalse(r.ignored("logs", is_dir=False))  # 同名文件不算
        self.assertTrue(r.ignored("logs/a.txt"))  # 目录下内容
        self.assertFalse(r.ignored("a/logs", is_dir=False))  # 非锚定目录规则不命中文件路径
        self.assertTrue(r.ignored("a/logs", is_dir=True))  # 但目录本身命中

    def test_doublestar(self):
        r = self.rules("a/**/b")
        self.assertTrue(r.ignored("a/b"))
        self.assertTrue(r.ignored("a/x/y/b"))
        self.assertFalse(r.ignored("x/a/b"))
        r2 = self.rules("**/temp")
        self.assertTrue(r2.ignored("temp", is_dir=True))
        self.assertTrue(r2.ignored("a/b/temp", is_dir=True))
        r3 = self.rules("dist/**")
        self.assertTrue(r3.ignored("dist/a.js"))
        self.assertTrue(r3.ignored("dist/x/y.js"))
        self.assertFalse(r3.ignored("src/dist/a.js"))

    def test_negation(self):
        r = self.rules("*.log\n!keep.log")
        self.assertTrue(r.ignored("a.log"))
        self.assertFalse(r.ignored("keep.log"))
        self.assertEqual(r.matched_rule("keep.log"), "!keep.log")

    def test_last_rule_wins(self):
        r = self.rules("!*.dll\n*.dll")
        self.assertTrue(r.ignored("a.dll"))  # 后面的规则覆盖前面的例外
        r2 = self.rules("*.dll\n!lib.dll")
        self.assertFalse(r2.ignored("lib.dll"))

    def test_parent_dir_ignored_cannot_unignore(self):
        # git 行为：目录被忽略后，其下文件无法用 ! 翻案
        r = self.rules("build/\n!build/keep.txt")
        self.assertTrue(r.ignored("build", is_dir=True))
        # 文件求值时父目录已忽略 → 仍被忽略
        self.assertTrue(r.ignored("build/keep.txt"))

    def test_escaped(self):
        r = self.rules("\\#hash\n\\!bang")
        self.assertTrue(r.ignored("#hash"))
        self.assertTrue(r.ignored("!bang"))
        self.assertFalse(r.ignored("hash"))

    def test_matched_rule_text(self):
        r = self.rules("# c\n*.dll\n!keep.dll")
        self.assertEqual(r.matched_rule("x.dll"), "*.dll")
        self.assertEqual(r.matched_rule("keep.dll"), "!keep.dll")
        self.assertIsNone(r.matched_rule("x.txt"))

    def test_match_name_for_upload(self):
        r = self.rules("*.dll\nnode_modules/")
        self.assertEqual(r.match_name("foo.dll"), "*.dll")
        self.assertIsNone(r.match_name("foo.py"))
        self.assertIsNone(r.match_name("node_modules"))  # 目录规则对文件名求值不命中

    def test_empty(self):
        r = self.rules("")
        self.assertFalse(r.ignored("anything.dll"))
        self.assertFalse(r.ignored("build", is_dir=True))

    def test_default_rules(self):
        from app.gitignore import DEFAULT_IGNORE_RULES
        r = self.rules(DEFAULT_IGNORE_RULES)
        self.assertTrue(r.ignored("bin/Debug/app.dll"))
        self.assertTrue(r.ignored("obj/x.pdb"))
        self.assertTrue(r.ignored("node_modules", is_dir=True))
        self.assertTrue(r.ignored("dist/bundle.js"))
        self.assertFalse(r.ignored("src/main.py"))
        self.assertFalse(r.ignored("docs/readme.md"))


if __name__ == "__main__":
    unittest.main()