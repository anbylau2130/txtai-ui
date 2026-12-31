"""存储层单元测试：python -m unittest tests.test_store"""

import tempfile
import unittest
from pathlib import Path

from app.store import DEFAULT_GROUP, Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.s = Store(self.dir / "kb.json")

    def test_groups_tree(self):
        a = self.s.create_group("订单系统")
        b = self.s.create_group("支付模块", parent=a["id"])
        self.assertEqual(self.s.group_path(b["id"]), "订单系统 › 支付模块")
        self.assertEqual(self.s.subtree(a["id"]), {a["id"], b["id"]})
        with self.assertRaises(ValueError):
            self.s.update_group(a["id"], parent=b["id"])  # 不能移到自己的子分组下
        self.s.update_group(b["id"], name="支付")
        self.assertEqual(self.s.group_path(b["id"]), "订单系统 › 支付")
        self.s.update_group(b["id"], parent=None)
        self.assertEqual(self.s.group_path(b["id"]), "支付")
        with self.assertRaises(ValueError):
            self.s.delete_group(DEFAULT_GROUP)

    def test_root_group_rename_ok_but_cannot_move(self):
        a = self.s.create_group("订单系统")  # 新分组默认挂在根目录下
        self.assertEqual(a["parent"], DEFAULT_GROUP)
        renamed = self.s.update_group(DEFAULT_GROUP, "新根目录", parent=None)  # 只改名 + "移到根目录" = 不动，允许
        self.assertEqual((renamed["name"], renamed["parent"]), ("新根目录", None))
        with self.assertRaises(ValueError):  # 根目录是唯一顶层，不能挂到别的分组下
            self.s.update_group(DEFAULT_GROUP, parent=a["id"])
        self.assertEqual(self.s.group_path(a["id"]), "订单系统")  # 路径不带根目录名

    def test_chunk_refcounts(self):
        doc1 = {"id": "d1", "group": DEFAULT_GROUP, "chunks": ["h1", "h2"]}
        doc2 = {"id": "d2", "group": DEFAULT_GROUP, "chunks": ["h2", "h3"]}
        self.s.add_doc(doc1, doc1["chunks"])
        self.s.add_doc(doc2, doc2["chunks"])
        self.assertEqual(self.s.chunk_count, 3)
        self.assertEqual(self.s.docs_for_chunk("h2"), {"d1", "d2"})
        self.assertEqual(self.s.remove_doc("d1"), ["h1"])  # h2 仍被 d2 引用
        self.assertEqual(self.s.remove_doc("d2"), ["h2", "h3"])
        self.assertEqual(self.s.chunk_count, 0)

    def test_lookup_document_resolves_markdown_links(self):
        g_docs = self.s.create_group("文档")
        g_other = self.s.create_group("其他")
        docs = {
            "a": ("docs/README.md", g_docs["id"]), "b": ("docs/guide/install.md", g_docs["id"]),
            "c": ("docs/guide/config.md", g_docs["id"]), "d": ("docs/guide/README.md", g_docs["id"]),
            "e": ("manual/config.md", g_other["id"]), "f": ("docs/guide/配置.md", g_docs["id"]),
        }
        for i, (name, group) in docs.items():
            self.s.add_doc({"id": i, "name": name, "group": group, "chunks": []}, [])

        def look(path, src="b"):
            return (self.s.lookup_document(path, src) or {}).get("id")

        self.assertEqual(look("config.md"), "c")  # 同目录
        self.assertEqual(look("./config"), "c")  # 省略扩展名
        self.assertEqual(look("../README.md"), "a")  # 上级目录
        self.assertEqual(look("../guide/"), "d")  # 指向目录 → 该目录下的 README.md
        self.assertEqual(look("/docs/README.md"), "a")  # 站点根相对路径
        self.assertEqual(look("CONFIG.MD?v=2"), "c")  # 大小写不敏感、忽略查询串
        self.assertEqual(look("%E9%85%8D%E7%BD%AE.md"), "f")  # 百分号转义的中文
        self.assertEqual(look("config.md", src="e"), "e")  # 优先同分组
        self.assertEqual(look("../../../README.md"), "d")  # 跑出扫描根 → 按文件名兜底，同目录优先
        self.assertIsNone(look("nope.md"))

    def test_delete_group_moves_or_removes(self):
        g = self.s.create_group("临时")
        sub = self.s.create_group("子", parent=g["id"])
        self.s.add_doc({"id": "d1", "group": sub["id"], "chunks": ["x"]}, ["x"])
        self.s.add_doc({"id": "d2", "group": g["id"], "chunks": ["y"]}, ["y"])
        self.s.delete_group(g["id"], move_docs_to=DEFAULT_GROUP)
        self.assertEqual({d["group"] for d in self.s.docs_in()}, {DEFAULT_GROUP})
        self.assertEqual(self.s.chunk_count, 2)
        g2 = self.s.create_group("删我")
        self.s.add_doc({"id": "d3", "group": g2["id"], "chunks": ["x", "z"]}, ["x", "z"])
        removed, orphans = self.s.delete_group(g2["id"])
        self.assertEqual([d["id"] for d in removed], ["d3"])
        self.assertEqual(orphans, ["z"])  # x 仍被 d1 引用

    def test_persistence_roundtrip(self):
        g = self.s.create_group("A")
        self.s.add_doc({"id": "d1", "group": g["id"], "chunks": ["h"]}, ["h"])
        self.s.save(force=True)
        s2 = Store(self.dir / "kb.json")
        self.assertEqual(s2.group_path(g["id"]), "A")
        self.assertTrue(s2.has_chunk("h"))
        self.assertEqual(s2.docs_for_chunk("h"), {"d1"})

    def test_resolve_group(self):
        a = self.s.create_group("订单系统")
        b = self.s.create_group("支付模块", parent=a["id"])
        self.assertEqual(self.s.resolve_group(b["id"]), b["id"])
        self.assertEqual(self.s.resolve_group("订单系统/支付模块"), b["id"])
        self.assertEqual(self.s.resolve_group("订单系统 › 支付模块"), b["id"])
        self.assertEqual(self.s.resolve_group("支付模块"), b["id"])
        root = self.s.create_group("支付模块")
        self.assertEqual(self.s.resolve_group("支付模块"), root["id"])  # 根级分组名即完整路径
        self.s.update_group(root["id"], parent=None)
        c = self.s.create_group("C")
        self.s.create_group("X", parent=a["id"])
        self.s.create_group("X", parent=c["id"])
        self.assertIsNone(self.s.resolve_group("X"))  # 不同父分组下重名且非完整路径 → 歧义
        self.assertEqual(self.s.resolve_group("C/X"), self.s.resolve_group("C › X"))
        self.assertIsNone(self.s.resolve_group("不存在"))

    def test_ignore_rules_default_and_persist(self):
        from app.gitignore import DEFAULT_IGNORE_RULES
        # 新建库：根目录没有自己的规则，生效规则回落到默认
        self.assertEqual(self.s.ignore_rules(), [])
        self.assertEqual(self.s.effective_ignore_rules(), DEFAULT_IGNORE_RULES.splitlines())
        self.s.set_ignore_rules(["*.dll", "*.pdb"])  # 省略 gid = 根目录
        s2 = Store(self.dir / "kb.json")
        self.assertEqual(s2.ignore_rules(), ["*.dll", "*.pdb"])  # 持久化往返
        self.assertEqual(s2.effective_ignore_rules(), ["*.dll", "*.pdb"])  # 省略 gid = 根目录
        self.assertEqual(s2.effective_ignore_rules("nonexistent"), DEFAULT_IGNORE_RULES.splitlines())  # 未知分组 → 默认

    def test_ignore_rules_per_group_inherit(self):
        """规则按分组存放：子分组没配置就继承父分组，一直向上到根目录；清除 = 恢复继承。"""
        self.s.set_ignore_rules(["*.dll"])  # 根目录
        proj = self.s.create_group("代码项目")
        docs = self.s.create_group("文档库")
        sub = self.s.create_group("支付模块", parent=proj["id"])
        self.assertEqual(self.s.ignore_rules(proj["id"]), [])  # 还没配置
        self.assertEqual(self.s.effective_ignore_rules(proj["id"]), ["*.dll"])  # 继承根目录
        self.s.set_ignore_rules(["*", "!*/", "!*.cs"], proj["id"])
        self.assertEqual(self.s.effective_ignore_rules(proj["id"]), ["*", "!*/", "!*.cs"])
        self.assertEqual(self.s.effective_ignore_rules(sub["id"]), ["*", "!*/", "!*.cs"])  # 子分组继承父分组
        self.assertEqual(self.s.effective_ignore_rules(docs["id"]), ["*.dll"])  # 兄弟分组不受影响
        self.assertEqual(self.s.effective_ignore_rules(), ["*.dll"])  # 根目录不受影响
        self.s.set_ignore_rules(["*.md"], docs["id"])
        self.assertEqual(self.s.effective_ignore_rules(docs["id"]), ["*.md"])
        self.s.set_ignore_rules([], proj["id"])  # 清除 → 恢复继承
        self.assertEqual(self.s.ignore_rules(proj["id"]), [])
        self.assertEqual(self.s.effective_ignore_rules(proj["id"]), ["*.dll"])
        self.assertEqual(self.s.effective_ignore_rules(sub["id"]), ["*.dll"])  # 子分组跟着恢复继承
        with self.assertRaises(ValueError):
            self.s.set_ignore_rules(["x"], "no-such-group")
        # 持久化往返
        s2 = Store(self.dir / "kb.json")
        self.assertEqual(s2.effective_ignore_rules(sub["id"]), ["*.dll"])
        self.assertEqual(s2.effective_ignore_rules(docs["id"]), ["*.md"])

    def test_scan_max_mb_per_group(self):
        """单文件大小上限同样按分组继承；0 = 清除。"""
        self.s.set_scan_settings(DEFAULT_GROUP, scan_max_mb=2)
        a = self.s.create_group("A")
        b = self.s.create_group("B", parent=a["id"])
        self.assertEqual(self.s.group(a["id"]).get("scan_max_mb"), None)  # 未设置
        self.s.set_scan_settings(a["id"], scan_max_mb=20)
        self.assertEqual(self.s.group(a["id"])["scan_max_mb"], 20.0)
        self.s.set_scan_settings(b["id"], ignore_rules=["*.log"], scan_max_mb=0)  # 0 = 清除上限，只写规则
        self.assertEqual(self.s.group(b["id"]).get("scan_max_mb"), None)
        self.assertEqual(self.s.ignore_rules(b["id"]), ["*.log"])

    def test_ignore_rules_migration_from_old_data(self):
        """旧版把规则放在 kb.json 顶层：用户改过的搬到根目录分组，没改过的（等于默认）不搬。"""
        import json
        from app.gitignore import DEFAULT_IGNORE_RULES

        def load_with(top_rules):
            old = {"version": 2, "encoder": None, "groups": {"default": {"id": "default", "name": "根目录", "parent": None}}, "docs": {}, "rates": {}}
            if top_rules is not None:
                old["ignore_rules"] = top_rules
            (self.dir / "kb.json").write_text(json.dumps(old), "utf-8")
            return Store(self.dir / "kb.json")

        s2 = load_with(None)  # 更老的数据：没有这个键
        self.assertEqual(s2.ignore_rules(), [])
        self.assertEqual(s2.effective_ignore_rules(), DEFAULT_IGNORE_RULES.splitlines())

        s3 = load_with(DEFAULT_IGNORE_RULES.splitlines())  # 旧版自动填充的默认值：不算用户改过
        self.assertEqual(s3.ignore_rules(), [])
        self.assertEqual(s3.effective_ignore_rules(), DEFAULT_IGNORE_RULES.splitlines())

        s4 = load_with(["*", "!*/", "!*.cs"])  # 用户改过的规则 → 搬到根目录
        self.assertEqual(s4.ignore_rules(), ["*", "!*/", "!*.cs"])
        self.assertEqual(s4.effective_ignore_rules(), ["*", "!*/", "!*.cs"])
        kid = s4.create_group("子分组")
        self.assertEqual(s4.effective_ignore_rules(kid["id"]), ["*", "!*/", "!*.cs"])  # 子分组继承迁移后的根目录规则
        self.assertNotIn("ignore_rules", s4.data)  # 顶层键不再保留


if __name__ == "__main__":
    unittest.main()
