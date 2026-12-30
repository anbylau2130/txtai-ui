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
        default = DEFAULT_IGNORE_RULES.splitlines()
        self.assertEqual(self.s.ignore_rules(), default)  # 新建即默认规则
        self.s.set_ignore_rules(["*.dll", "*.pdb"])
        s2 = Store(self.dir / "kb.json")
        self.assertEqual(s2.ignore_rules(), ["*.dll", "*.pdb"])  # 持久化往返

    def test_ignore_rules_migration_from_old_data(self):
        import json
        old = {"version": 2, "encoder": None, "groups": {"default": {"id": "default", "name": "根目录", "parent": None}}, "docs": {}, "rates": {}}
        (self.dir / "kb.json").write_text(json.dumps(old), "utf-8")
        s2 = Store(self.dir / "kb.json")
        from app.gitignore import DEFAULT_IGNORE_RULES
        self.assertEqual(s2.ignore_rules(), DEFAULT_IGNORE_RULES.splitlines())  # 旧数据自动填充默认规则


if __name__ == "__main__":
    unittest.main()
