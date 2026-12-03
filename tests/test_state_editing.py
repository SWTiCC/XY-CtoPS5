"""状态机编辑面板用到的纯数据操作：默认节点、路径替换/删除、转换增删改、校验。

面板本身要 Tk，测不了；这些函数才是「点了之后数据对不对」的关键，所以单独测。
"""

from __future__ import annotations

import unittest

from ps5kbm import signal_rules as SR
from ps5kbm import state_editing as SE
from ps5kbm import state_machine as SM


def trigger(kind: str = "resistance", prefix: str = "", side: str = "both") -> dict:
    return {"type": "trigger", "kind": kind, "prefix": prefix, "side": side}


def spec(*transitions) -> SM.StateMachineSpec:
    return SM.StateMachineSpec(initial="default", transitions=list(transitions))


def transition(
    tid: str = "t1",
    source: str = "default",
    target: str = "driving",
    condition: dict | None = None,
    hold: float = 0.3,
) -> SM.Transition:
    return SM.Transition(
        id=tid,
        label=tid,
        source=source,
        target=target,
        condition=condition or trigger(),
        hold=hold,
    )


class NodeDefaultTests(unittest.TestCase):
    """每种类型的默认节点都必须能编译——否则「加一个节点」当场就坏。"""

    def test_every_type_compiles(self):
        for node_type in SR.NODE_LABELS:
            with self.subTest(node_type=node_type):
                node = SE.node_default(node_type)
                self.assertEqual(node["type"], node_type)
                SR.parse_condition(node)

    def test_trigger_default(self):
        node = SE.node_default("trigger")
        self.assertEqual(node["kind"], SR.TRIGGER_DEFAULT["kind"])
        self.assertEqual(node["side"], SR.TRIGGER_DEFAULT["side"])
        self.assertEqual(node["prefix"], "")

    def test_latch_has_both_slots(self):
        node = SE.node_default("latch")
        self.assertEqual(node["set"]["type"], "trigger")
        self.assertEqual(node["clear"]["type"], "trigger")

    def test_unknown_type_raises(self):
        with self.assertRaises(ValueError):
            SE.node_default("magic")


class SetRemoveNodeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tree = {
            "type": "all",
            "children": [trigger(), trigger(side="left")],
        }

    def test_set_child_in_list(self):
        self.assertTrue(SE.set_node(self.tree, ("children", 1), trigger(side="right")))
        self.assertEqual(self.tree["children"][1]["side"], "right")

    def test_set_child_in_slot(self):
        tree = {"type": "not", "child": trigger()}
        self.assertTrue(SE.set_node(tree, ("child",), trigger(side="any")))
        self.assertEqual(tree["child"]["side"], "any")

    def test_set_missing_path_fails(self):
        self.assertFalse(SE.set_node(self.tree, ("children", 9), trigger()))
        self.assertFalse(SE.set_node(self.tree, ("set",), trigger()))
        self.assertFalse(SE.set_node(self.tree, (), trigger()))

    def test_remove_child(self):
        self.assertTrue(SE.remove_node(self.tree, ("children", 0)))
        self.assertEqual(len(self.tree["children"]), 1)

    def test_removing_last_child_collapses_group(self):
        """「全部满足」的条件被删光时，分组自己降级成一个普通叶子（空树编译不过）。"""
        self.assertTrue(SE.remove_node(self.tree, ("children", 0)))
        self.assertTrue(SE.remove_node(self.tree, ("children", 0)))
        self.assertEqual(self.tree["type"], "trigger")
        SR.parse_condition(self.tree)

    def test_cannot_remove_single_slot(self):
        tree = {"type": "not", "child": trigger()}
        self.assertFalse(SE.remove_node(tree, ("child",)))
        self.assertIn("child", tree)

    def test_nested_set_and_remove(self):
        tree = {
            "type": "latch",
            "set": {"type": "any", "children": [trigger()]},
            "clear": trigger(kind="off"),
        }
        path = ("set", "children", 0)
        self.assertTrue(SE.set_node(tree, path, trigger(prefix="ff03")))
        self.assertEqual(tree["set"]["children"][0]["prefix"], "ff03")
        self.assertTrue(SE.remove_node(tree, path))


class TransitionEditingTests(unittest.TestCase):
    def test_new_transition_has_unique_id_and_default_condition(self):
        machine = spec(transition("t-1"))
        created = SE.new_transition(machine, source="default", target="driving", hold=0.3)
        self.assertEqual(created.id, "t-2")
        self.assertEqual(created.label, "转换 2")
        self.assertEqual(created.target, "driving")
        self.assertEqual(created.hold, 0.3)
        SR.parse_condition(created.condition)
        self.assertEqual(len(machine.transitions), 2)

    def test_clone_is_deep_copy(self):
        original = transition("gta6", condition={"type": "all", "children": [trigger()]})
        machine = spec(original)
        copy = SE.clone_transition(machine, original)
        self.assertNotEqual(copy.id, original.id)
        self.assertIn("副本", copy.label)
        self.assertEqual(copy.condition, original.condition)
        copy.condition["children"][0]["side"] = "right"
        self.assertEqual(original.condition["children"][0]["side"], "both")

    def test_delete_transition(self):
        machine = spec(transition("a"), transition("b"))
        self.assertTrue(SE.delete_transition(machine, machine.transitions[0]))
        self.assertEqual([item.id for item in machine.transitions], ["b"])

    def test_move_only_among_same_source(self):
        """同来源的出边才谈得上顺序；跨来源的不动。返回的是「同来源里的第几条」。"""
        machine = spec(
            transition("a1", "default", "driving"),
            transition("b1", "driving", "default"),
            transition("a2", "default", "driving"),
        )
        # a1 在 default 组里下移一格：跟 a2 交换，整表里 a1 跑到最后
        self.assertEqual(SE.move_transition(machine, machine.transitions[0], 1), 1)
        self.assertEqual([item.id for item in machine.transitions], ["a2", "b1", "a1"])
        # a1 再上移一格：回到 default 组第一个
        self.assertEqual(SE.move_transition(machine, machine.transitions[2], -1), 0)
        self.assertEqual([item.id for item in machine.transitions], ["a1", "b1", "a2"])
        # a2 已经在 default 组最后：下移不动，返回原位置
        self.assertEqual(SE.move_transition(machine, machine.transitions[2], 1), 1)
        self.assertEqual([item.id for item in machine.transitions], ["a1", "b1", "a2"])

    def test_transitions_from(self):
        machine = spec(
            transition("a", "default", "driving"),
            transition("b", "driving", "default"),
            transition("c", SM.ANY_STATE, "default"),
        )
        self.assertEqual([item.id for item in SE.transitions_from(machine, "default")], ["a"])
        self.assertEqual(
            [item.id for item in SE.transitions_from(machine, SM.ANY_STATE)], ["c"]
        )

    def test_find_transition(self):
        machine = spec(transition("a"))
        self.assertIs(SE.find_transition(machine, "a"), machine.transitions[0])
        self.assertIsNone(SE.find_transition(machine, "missing"))


class SummaryAndErrorTests(unittest.TestCase):
    def test_summary_reads_like_a_sentence(self):
        item = transition("上车", target="driving")
        item.label = "上车"
        text = SE.summary(item, lambda name: {"default": "默认", "driving": "驾驶"}.get(name, name))
        self.assertIn("从「默认」到「驾驶」", text)
        self.assertIn("连续成立 0.3 秒", text)
        self.assertNotIn("先为假", text)
        item.rising_edge = True
        self.assertIn("先为假", SE.summary(item))

    def test_error_reports_problems(self):
        modes = {"default", "driving"}
        good = transition()
        self.assertEqual(SE.transition_error(spec(good), good, modes), "")

        ghost = transition(target="ghost")
        self.assertIn("目标状态", SE.transition_error(spec(ghost), ghost, modes))

        ghost_source = transition(source="ghost")
        self.assertIn("来源状态", SE.transition_error(spec(ghost_source), ghost_source, modes))

        bad = transition(condition={"type": "magic"})
        self.assertIn("条件无效", SE.transition_error(spec(bad), bad, modes))

        any_source = transition(source=SM.ANY_STATE)
        self.assertEqual(SE.transition_error(spec(any_source), any_source, modes), "")

    def test_new_transition_error_is_clean(self):
        machine = spec()
        created = SE.new_transition(machine, source="default", target="driving")
        self.assertEqual(
            SE.transition_error(machine, created, {"default", "driving"}), ""
        )


if __name__ == "__main__":
    unittest.main()
