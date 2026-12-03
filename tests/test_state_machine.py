"""状态机单测：状态 = 映射模式，转换 = 带条件的边（不依赖网络与输入设备）。"""

from __future__ import annotations

import unittest

from ps5kbm import config as config_module
from ps5kbm import mode_signals
from ps5kbm import rule_engine as RE
from ps5kbm import state_machine as SM
from ps5kbm.signal_rules import DEFAULT_ENTER_HOLD_S

from test_signal_rules import FakeFacts, button, make_rule, trig_key


def trig(kind: str = "resistance", side: str = "both", prefix: str = "") -> dict:
    return {"type": "trigger", "kind": kind, "side": side, "prefix": prefix}


def trans(
    tid: str = "t1",
    source: str = "default",
    target: str = "driving",
    condition: dict | None = None,
    hold: float = 0.0,
    rising_edge: bool = False,
    enabled: bool = True,
) -> SM.Transition:
    return SM.Transition(
        id=tid,
        label=tid,
        source=source,
        target=target,
        condition=condition or trig(),
        hold=hold,
        rising_edge=rising_edge,
        enabled=enabled,
    )


def machine(*transitions: SM.Transition, initial: str = "default", dwell: float = 0.0):
    spec = SM.StateMachineSpec(
        initial=initial,
        min_dwell=dwell,
        transitions=list(transitions),
    )
    return SM.ModeStateMachine(spec, valid_states={"default", "driving"})


def push_resistance(facts: FakeFacts, on: bool = True) -> None:
    facts.set_trigger(trig_key("resistance", "", "both"), on)


def push_off_right(facts: FakeFacts, on: bool = True) -> None:
    facts.set_trigger(trig_key("off", "", "right"), on)


class BasicTransitionTests(unittest.TestCase):
    def test_条件成立就转移(self):
        engine = machine(trans())
        facts = FakeFacts()
        push_resistance(facts)
        decision = engine.update(0.1, facts)
        self.assertIsNotNone(decision)
        self.assertEqual(decision.target, "driving")
        self.assertEqual(engine.state, "driving")

    def test_条件不成立就停在原地(self):
        engine = machine(trans())
        self.assertIsNone(engine.update(0.1, FakeFacts()))
        self.assertEqual(engine.state, "default")

    def test_去抖_hold_要连续成立(self):
        engine = machine(trans(hold=0.3))
        facts = FakeFacts()
        push_resistance(facts)
        self.assertIsNone(engine.update(0.1, facts))
        self.assertIsNone(engine.update(0.3, facts))  # 才 0.2s
        decision = engine.update(0.4, facts)  # 0.3s
        self.assertIsNotNone(decision)

    def test_条件中断后重新计时(self):
        engine = machine(trans(hold=0.3))
        facts = FakeFacts()
        push_resistance(facts)
        engine.update(0.1, facts)
        push_resistance(facts, False)
        engine.update(0.2, facts)  # 断一次
        push_resistance(facts)
        engine.update(0.25, facts)
        self.assertIsNone(engine.update(0.45, facts))  # 0.2s < 0.3s
        self.assertIsNotNone(engine.update(0.56, facts))

    def test_只看当前状态的出边(self):
        """驾驶的出边条件成立，但当前在默认：不该跳过去。"""
        engine = machine(
            trans("t1", "default", "driving", trig("resistance")),
            trans("t2", "driving", "default", trig("off", "right")),
        )
        facts = FakeFacts()
        push_off_right(facts)
        self.assertIsNone(engine.update(0.1, facts))
        self.assertEqual(engine.state, "default")

    def test_多条出边按列表顺序先成立先走(self):
        engine = machine(
            trans("t1", "default", "driving", trig("resistance")),
            trans("t2", "default", "driving", trig("off", "right")),
        )
        facts = FakeFacts()
        push_resistance(facts)
        push_off_right(facts)
        decision = engine.update(0.1, facts)
        self.assertEqual(decision.transition_id, "t1")

    def test_停用的转换不参与(self):
        engine = machine(trans(enabled=False))
        facts = FakeFacts()
        push_resistance(facts)
        self.assertIsNone(engine.update(0.1, facts))

    def test_一帧只走一条边(self):
        """进入新状态后，新状态的出边要从零计时（最短停留期也算）。"""
        engine = machine(
            trans("t1", "default", "driving", trig("resistance")),
            trans("t2", "driving", "default", trig("off", "right")),
            dwell=0.5,
        )
        facts = FakeFacts()
        push_resistance(facts)
        push_off_right(facts)
        # 初始状态也有最短停留（dwell=0.5），所以第一帧要等它过去
        self.assertIsNone(engine.update(0.4, facts))
        self.assertEqual(engine.update(0.6, facts).transition_id, "t1")
        # 已进入 driving：t2 的条件成立，但最短停留期还没过
        self.assertIsNone(engine.update(0.7, facts))
        self.assertIsNone(engine.update(0.9, facts))
        self.assertIsNotNone(engine.update(1.2, facts))


class AnyStateTests(unittest.TestCase):
    def test_任意状态的出边从任何状态都可用(self):
        engine = machine(
            trans("t1", "default", "driving", trig("resistance")),
            trans("any-off", SM.ANY_STATE, "default", trig("off", "right")),
        )
        facts = FakeFacts()
        push_resistance(facts)
        engine.update(0.1, facts)
        self.assertEqual(engine.state, "driving")
        push_resistance(facts, False)
        push_off_right(facts)
        decision = engine.update(0.2, facts)
        self.assertEqual(decision.transition_id, "any-off")

    def test_具体出边优先于任意状态出边(self):
        engine = machine(
            trans("specific", "driving", "default", trig("off", "right")),
            trans("any", SM.ANY_STATE, "default", trig("off", "right")),
        )
        engine.set_state("driving", now=0.0)
        facts = FakeFacts()
        push_off_right(facts)
        decision = engine.update(0.1, facts)
        self.assertEqual(decision.transition_id, "specific")


class RisingEdgeTests(unittest.TestCase):
    def test_上升沿要求先看到一次不成立(self):
        engine = machine(
            trans("leave", "driving", "default", trig("off", "right"), rising_edge=True)
        )
        engine.set_state("driving", now=0.0)
        facts = FakeFacts()
        push_off_right(facts)  # 条件「已经」成立，但没见过假
        for step in range(1, 20):
            self.assertIsNone(engine.update(step * 0.1, facts))
        self.assertEqual(engine.state, "driving")

    def test_上升沿在条件变假一次之后才生效(self):
        engine = machine(
            trans("leave", "driving", "default", trig("off", "right"), rising_edge=True)
        )
        engine.set_state("driving", now=0.0)
        facts = FakeFacts()
        push_off_right(facts)
        engine.update(0.1, facts)  # 见到成立但不算
        push_off_right(facts, False)
        engine.update(0.2, facts)  # 记下「假过一次」
        push_off_right(facts)
        self.assertIsNotNone(engine.update(0.3, facts))


class MinDwellTests(unittest.TestCase):
    def test_最短停留期内不许离开(self):
        engine = machine(
            trans("leave", "driving", "default", trig("off", "right")), dwell=0.5
        )
        engine.set_state("driving", now=0.0)
        facts = FakeFacts()
        push_off_right(facts)
        self.assertIsNone(engine.update(0.2, facts))
        self.assertIsNone(engine.update(0.4, facts))
        self.assertIsNotNone(engine.update(0.6, facts))

    def test_可以按状态覆盖最短停留(self):
        spec = SM.StateMachineSpec(
            initial="default",
            min_dwell=0.1,
            dwell={"driving": 1.0},
            transitions=[trans("leave", "driving", "default", trig("off", "right"))],
        )
        engine = SM.ModeStateMachine(spec, valid_states={"default", "driving"})
        engine.set_state("driving", now=0.0)
        facts = FakeFacts()
        push_off_right(facts)
        self.assertIsNone(engine.update(0.5, facts))
        self.assertIsNotNone(engine.update(1.1, facts))


class StateResetTests(unittest.TestCase):
    def test_转移后所有边计时清零(self):
        engine = machine(
            trans("t1", "default", "driving", trig("resistance"), hold=0.0),
            trans("t2", "driving", "default", trig("resistance"), hold=0.3),
        )
        facts = FakeFacts()
        push_resistance(facts)
        engine.update(0.1, facts)
        self.assertEqual(engine.state, "driving")
        self.assertIsNone(engine.update(0.2, facts))  # 出边重新计时

    def test_转移会清掉条件内部锁存(self):
        """停在别的状态时锁存会冻结：不清的话，回到原状态会凭旧锁存立刻重触发。"""
        latch = {
            "type": "latch",
            "set": trig("resistance"),
            "clear": trig("off", "right"),
        }
        engine = machine(
            trans("t1", "default", "driving", latch, hold=0.0),
            trans("t2", "driving", "default", trig("off", "right"), hold=0.0),
        )
        facts = FakeFacts()
        push_resistance(facts)
        engine.update(0.1, facts)
        self.assertEqual(engine.state, "driving")
        # 下车：两侧阻力消失、右侧无效果 → 回默认
        push_resistance(facts, False)
        push_off_right(facts)
        engine.update(0.2, facts)
        self.assertEqual(engine.state, "default")
        # 现在两侧阻力也不成立了。如果锁存没被清，它会凭旧锁存立刻再切回驾驶；
        # 清掉之后置位条件为假 → 不该切。
        push_off_right(facts, False)
        self.assertIsNone(engine.update(0.3, facts))
        self.assertEqual(engine.state, "default")

    def test_手动切进后出边照常生效(self):
        """这就是「手动切到驾驶后下车不回来」的复现用例：修好后必须能回来。"""
        engine = machine(
            trans("t1", "default", "driving", trig("resistance")),
            trans("t2", "driving", "default", trig("off", "right"), hold=0.5),
        )
        facts = FakeFacts()
        push_off_right(facts)  # 手动切进时退出条件「就是」成立的
        engine.set_state("driving", now=0.0, reason="手动切进")
        self.assertEqual(engine.state, "driving")
        self.assertIsNone(engine.update(0.1, facts))
        self.assertIsNone(engine.update(0.5, facts))  # 才 0.4s
        decision = engine.update(0.65, facts)  # 0.55s
        self.assertIsNotNone(decision)
        self.assertEqual(engine.state, "default")

    def test_set_state_不接受未知状态(self):
        engine = machine(trans())
        self.assertFalse(engine.set_state("不存在", now=0.0))
        self.assertEqual(engine.state, "default")

    def test_set_spec_保留当前状态(self):
        engine = machine(trans())
        facts = FakeFacts()
        push_resistance(facts)
        engine.update(0.1, facts)
        engine.set_spec(machine(trans(hold=1.0)).spec, now=0.2)
        self.assertEqual(engine.state, "driving")

    def test_目标状态不存在时编译阶段就丢弃(self):
        spec = SM.StateMachineSpec(
            initial="default",
            transitions=[trans("t1", "default", "ghost")],
        )
        engine = SM.ModeStateMachine(spec, valid_states={"default", "driving"})
        self.assertEqual(engine.transitions(), [])
        facts = FakeFacts()
        push_resistance(facts)
        self.assertIsNone(engine.update(0.1, facts))


class StatusTests(unittest.TestCase):
    def test_状态列表反映条件与持续时间(self):
        engine = machine(trans("t1", hold=1.0))
        facts = FakeFacts()
        push_resistance(facts)
        self.assertIsNone(engine.update(1.0, facts))  # 去抖 1s 还没到
        self.assertIsNone(engine.update(1.5, facts))
        status = engine.status()
        self.assertEqual(len(status), 1)
        self.assertEqual(status[0].transition_id, "t1")
        self.assertTrue(status[0].active)
        self.assertAlmostEqual(status[0].held, 0.5)


class MigrationTests(unittest.TestCase):
    def _rules(self) -> list[RE.Rule]:
        return [
            make_rule(
                "gta6",
                target="driving",
                enter=trig("resistance"),
                leave=trig("off", "right"),
                hold=0.3,
                delay=0.5,
            )
        ]

    def test_规则迁移成进入边与退出边(self):
        spec = SM.derive_from_rules(self._rules(), modes={"default", "driving"})
        self.assertEqual(len(spec.transitions), 2)
        enter, leave = spec.transitions
        self.assertEqual((enter.source, enter.target), ("default", "driving"))
        self.assertEqual(enter.hold, 0.3)
        self.assertFalse(enter.rising_edge)
        self.assertEqual((leave.source, leave.target), ("driving", "default"))
        self.assertEqual(leave.hold, 0.5)
        self.assertTrue(leave.rising_edge)

    def test_没有退出条件就只生成进入边(self):
        rules = [make_rule("r", target="driving", enter=trig("resistance"), leave=None)]
        spec = SM.derive_from_rules(rules)
        self.assertEqual(len(spec.transitions), 1)

    def test_目标模式不存在就跳过(self):
        spec = SM.derive_from_rules(self._rules(), modes={"default", "driving", "x"})
        self.assertEqual(len(spec.transitions), 2)
        spec = SM.derive_from_rules(self._rules(), modes={"default"})
        self.assertEqual(spec.transitions, [])

    def test_多条规则的顺序保持(self):
        rules = [
            make_rule("a", target="driving", enter=trig("resistance")),
            make_rule("b", target="driving", enter=button()),
        ]
        spec = SM.derive_from_rules(rules)
        self.assertEqual([item.id for item in spec.transitions], ["a:enter", "b:enter"])

    def test_迁移后的机器能完成上下车(self):
        engine = SM.ModeStateMachine(
            SM.derive_from_rules(self._rules()), valid_states={"default", "driving"}
        )
        facts = FakeFacts()
        push_resistance(facts)
        engine.update(0.1, facts)
        engine.update(0.5, facts)  # 进入边去抖 0.3s
        self.assertEqual(engine.state, "driving")
        push_resistance(facts, False)
        push_off_right(facts)  # 右侧无效果：进入退出边时它已经是真，需要先假一次
        engine.update(0.6, facts)
        engine.update(0.8, facts)
        self.assertEqual(engine.state, "driving")
        push_off_right(facts, False)
        engine.update(0.9, facts)  # 假一次，上升沿满足
        push_off_right(facts)
        engine.update(1.0, facts)
        decision = engine.update(1.6, facts)  # 0.6s ≥ 退出边去抖 0.5s
        self.assertIsNotNone(decision)
        self.assertEqual(engine.state, "default")


class ParseTests(unittest.TestCase):
    def test_读写往返(self):
        raw = {
            "initial": "default",
            "min_dwell": 0.5,
            "states": {"driving": {"min_dwell": 1.0}},
            "transitions": [
                {
                    "id": "t1",
                    "label": "上车",
                    "from": "default",
                    "to": "driving",
                    "hold": 0.3,
                    "rising_edge": False,
                    "enabled": True,
                    "condition": trig("resistance"),
                },
                {
                    "id": "t2",
                    "label": "下车",
                    "from": "driving",
                    "to": "default",
                    "hold": 0.5,
                    "rising_edge": True,
                    "condition": trig("off", "right"),
                },
            ],
        }
        spec = SM.parse_machine(raw)
        self.assertEqual(spec.initial, "default")
        self.assertEqual(spec.dwell_for("driving"), 1.0)
        self.assertEqual(len(spec.transitions), 2)
        again = SM.parse_machine(SM.machine_to_dict(spec))
        self.assertEqual(SM.machine_to_dict(spec), SM.machine_to_dict(again))

    def test_不是对象返回_None(self):
        self.assertIsNone(SM.parse_machine(None))
        self.assertIsNone(SM.parse_machine([]))

    def test_坏转换被跳过(self):
        raw = {
            "transitions": [
                {"id": "a", "to": "", "condition": trig()},
                {"id": "b", "to": "driving", "condition": {"type": "magic"}},
                {"id": "c", "to": "driving", "condition": trig()},
                {"id": "c", "to": "driving", "condition": trig()},
            ]
        }
        spec = SM.parse_machine(raw)
        self.assertEqual([item.id for item in spec.transitions], ["c"])

    def test_from_缺省等于任意状态(self):
        spec = SM.parse_machine(
            {"transitions": [{"id": "a", "to": "default", "condition": trig()}]}
        )
        self.assertEqual(spec.transitions[0].source, SM.ANY_STATE)

    def test_默认去抖沿用全局默认(self):
        spec = SM.parse_machine(
            {"transitions": [{"id": "a", "to": "default", "condition": trig()}]}
        )
        self.assertEqual(spec.transitions[0].hold, DEFAULT_ENTER_HOLD_S)


class DefaultsTests(unittest.TestCase):
    def test_默认最短停留是半秒(self):
        self.assertEqual(SM.DEFAULT_MIN_DWELL_S, 0.5)
        spec = SM.StateMachineSpec()
        self.assertEqual(spec.dwell_for("any"), 0.5)

    def test_迁移默认_from_初始状态(self):
        rules = [make_rule("r", target="driving", enter=trig("resistance"))]
        spec = SM.derive_from_rules(rules, initial="默认")
        self.assertEqual(spec.transitions[0].source, "默认")
        self.assertEqual(SM.DEFAULT_LEAVE_DELAY_S, 1.2)




def mode_signals_block(kind: int, *params: int) -> bytes:
    """造一块 11 字节的扳机效果块。"""
    body = list(params)[:10]
    body += [0] * (10 - len(body))
    return bytes([kind] + body)


class BuiltinPresetTests(unittest.TestCase):
    """拿内置预设那条真实规则（旧格式自动迁移）跑一遍上下车。

    这条用例的价值：预设 JSON 改了、迁移写错了、扳机匹配错了，都会立刻红，
    不用上真机才发现。
    """

    def setUp(self) -> None:
        # 只读内置预设：用户目录的同名预设会覆盖内置版，
        # 拿它做基准会让测试随本机数据红绿不定（2026-12-02 实际发生过）。
        raw = config_module.load_builtin_preset("gta6")
        self.spec = SM.derive_from_rules(
            RE.parse_rules(raw.get("rules")),
            initial="default",
            modes={"default", "driving"},
        )
        self.assertEqual(len(self.spec.transitions), 2, "gta6 应该有进入 / 退出两条边")
        self.watcher = mode_signals.SignalWatcher()
        self.engine = SM.ModeStateMachine(
            self.spec, valid_states={"default", "driving"}
        )

    def _tick(self, now: float):
        return self.engine.update(now, self.watcher)

    def _foot(self):
        self.watcher.feed_trigger_effect(
            mode_signals_block(0x05), mode_signals_block(0x05)
        )

    def _in_car(self):
        unit = mode_signals_block(0x21, 0xFF, 0x03)
        self.watcher.feed_trigger_effect(unit, unit)

    def _run_until_switch(self, start: float, limit: float = 5.0):
        now = start
        while now <= start + limit:
            decision = self._tick(now)
            if decision is not None:
                return decision, now
            now = round(now + 0.1, 3)
        return None, now

    def test_enter_vehicle_switches_to_driving(self):
        self._foot()
        self._tick(0.0)
        self.assertIsNone(self._tick(0.1))
        self._in_car()
        decision, moment = self._run_until_switch(0.2)
        self.assertIsNotNone(decision, "进车后应该自动切驾驶")
        self.assertEqual(decision.target, "driving")
        self.assertEqual(self.engine.state, "driving")
        self.assertLess(moment, 2.0, "进车去抖 0.8 秒，不该拖太久")

    def test_parked_off_does_not_leave(self):
        """车里静止收到 Off（没按交互键）：不能切回默认。"""
        self._foot()
        self._tick(0.0)
        self._in_car()
        decision, moment = self._run_until_switch(0.1)
        self.assertEqual(decision.target, "driving")
        self._foot()
        for step in range(30):
            self.assertIsNone(self._tick(round(moment + 0.1 + step * 0.1, 3)))
        self.assertEqual(self.engine.state, "driving")

    def test_interact_and_off_returns_to_default(self):
        self._foot()
        self._tick(0.0)
        self._in_car()
        decision, moment = self._run_until_switch(0.1)
        self.assertEqual(decision.target, "driving")
        # 刚切进驾驶时还在车里：先让退出边看到一次「条件不成立」（上升沿要求）
        self.assertIsNone(self._tick(moment + 0.05))
        self.watcher.note_button("TRIANGLE", moment + 0.1)
        self._foot()
        decision, moment2 = self._run_until_switch(moment + 0.2)
        self.assertIsNotNone(decision, "按键 + Off 之后应该回默认")
        self.assertEqual(decision.target, "default")
        self.assertLess(moment2 - moment, 4.0)

    def test_spamming_interact_never_switches(self):
        """连按交互键（fffff）但不进车：一次都不切。"""
        self._foot()
        for step in range(40):
            now = round(step * 0.1, 3)
            if step % 3 == 0:
                self.watcher.note_button("TRIANGLE", now)
            self.assertIsNone(self._tick(now))
        self.assertEqual(self.engine.state, "default")


if __name__ == "__main__":
    unittest.main()
