"""自动切模式的状态机：**状态 = 映射模式，转换 = 两个状态之间带条件的边**。

为什么用状态机（而不是「规则表 + 进入条件 / 退出条件」）：

* 旧模型里「谁在管当前模式」是隐式状态（``RuleEngine._armed``）。手动切模式时只有
  「那一刻进入条件刚好成立」才会接管，否则就没人负责退出——表现为「手动切到驾驶后
  下车不自动回默认」。状态机里当前状态就是当前模式，手动切 = 直接把状态设过去，
  出边照常生效，这个漏洞不存在；
* 旧模型的进入/退出条件是一对，而实际需求是「从 A 到 B 要满足什么」，一条边一件事，
  加第三个模式时不用再想「退出条件该写谁」；
* 出边可以有多条（按顺序先成立先走），也可以挂在「任意状态」上。

语义细节见 ``docs/plans/2026-12-04-自动切换改状态机.md``，要点：

1. 只评估**当前状态的出边** + ``from="*"`` 的全局出边（具体出边先于全局出边）；
2. 条件连续成立 ``hold`` 秒才允许转移；条件变假立即清零；
3. ``rising_edge=True`` 的边必须先观察到条件为假一次（防止手动切进去被当场打回）；
4. 进入某状态后 ``min_dwell`` 秒内不允许离开（默认 0.5s，可按状态覆盖）；
5. 每次转移都把**所有**转换的计时与条件内部状态（锁存 / 持续）清空。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .rule_engine import Rule
from .signal_rules import (
    DEFAULT_ENTER_HOLD_S,
    DEFAULT_LEAVE_DELAY_S,
    clamp_seconds,
    describe_condition,
    normalize_condition,
    parse_condition,
)

LOGGER = logging.getLogger(__name__)

# 「任意状态」的出边：from 写 "*" 时从任何状态都可用（UE 的 Any State）
ANY_STATE = "*"

# 进入状态后至少停留多久才允许离开（秒）。防「刚切进去就被出边打回」。
DEFAULT_MIN_DWELL_S = 0.5


# ---------------------------------------------------------------- 数据
@dataclass
class Transition:
    """一条转换：从 ``source`` 到 ``target``，满足 ``condition`` 并保持 ``hold`` 秒。

    ``condition`` 存**原始 JSON 节点**（写盘与界面编辑共用一份），引擎启动时再编译。
    """

    id: str
    label: str
    source: str  # 模式 key，或 ANY_STATE
    target: str  # 模式 key
    condition: dict = field(default_factory=dict)
    hold: float = DEFAULT_ENTER_HOLD_S
    rising_edge: bool = False
    enabled: bool = True

    @property
    def from_any(self) -> bool:
        return self.source == ANY_STATE

    def summary(self) -> str:
        return f"{describe_condition(self.condition)} 保持 {self.hold:g}s"


@dataclass
class StateMachineSpec:
    """整套状态机：初始状态、最短停留、转换列表。状态集合本身来自映射模式。"""

    initial: str = "default"
    min_dwell: float = DEFAULT_MIN_DWELL_S
    dwell: dict[str, float] = field(default_factory=dict)  # 每个状态覆盖的最短停留
    transitions: list[Transition] = field(default_factory=list)

    def dwell_for(self, state: str) -> float:
        return self.dwell.get(state, self.min_dwell)


@dataclass(frozen=True)
class TransitionDecision:
    """一次转移的结果（上层据此切模式）。``held`` = 条件连续成立了多久。"""

    transition_id: str
    transition_label: str
    source: str
    target: str
    held: float


@dataclass(frozen=True)
class TransitionStatus:
    """某条转换此刻的状态（界面画灯 / 画图用）。"""

    transition_id: str
    label: str
    source: str
    target: str
    active: bool  # 条件现在成立
    held: float  # 已连续成立多久（秒）

    @property
    def outgoing_from(self) -> str:
        return self.source


# ---------------------------------------------------------------- 读写
def transition_to_dict(transition: Transition) -> dict:
    data = {
        "id": transition.id,
        "label": transition.label,
        "from": transition.source,
        "to": transition.target,
        "hold": round(float(transition.hold), 3),
        "rising_edge": bool(transition.rising_edge),
        "enabled": bool(transition.enabled),
        "condition": transition.condition,
    }
    return data


def machine_to_dict(spec: StateMachineSpec) -> dict:
    data: dict = {
        "initial": spec.initial,
        "min_dwell": round(float(spec.min_dwell), 3),
        "transitions": [transition_to_dict(item) for item in spec.transitions],
    }
    if spec.dwell:
        data["states"] = {
            name: {"min_dwell": round(float(value), 3)}
            for name, value in spec.dwell.items()
        }
    return data


def parse_machine(raw) -> StateMachineSpec | None:
    """解析配置里的 ``state_machine``；不是对象则返回 None（交给旧 rules 迁移）。"""
    if not isinstance(raw, dict):
        return None
    initial = str(raw.get("initial") or "default").strip() or "default"
    spec = StateMachineSpec(
        initial=initial,
        min_dwell=clamp_seconds(raw.get("min_dwell", DEFAULT_MIN_DWELL_S)),
    )
    states = raw.get("states")
    if isinstance(states, dict):
        for name, item in states.items():
            if isinstance(item, dict) and "min_dwell" in item:
                spec.dwell[str(name)] = clamp_seconds(item["min_dwell"])
    seen: set[str] = set()
    for index, item in enumerate(raw.get("transitions") or [], start=1):
        if not isinstance(item, dict):
            LOGGER.warning("转换 #%d 不是对象，已忽略", index)
            continue
        target = str(item.get("to") or "").strip()
        source = str(item.get("from") or "").strip() or ANY_STATE
        if not target:
            LOGGER.warning("转换 #%d 没有目标状态，已忽略", index)
            continue
        try:
            condition = parse_condition(item.get("condition"))
        except ValueError as exc:
            LOGGER.warning("转换 #%d 的条件无效，已忽略：%s", index, exc)
            continue
        transition_id = str(item.get("id") or "").strip() or f"t{index}"
        if transition_id in seen:
            LOGGER.warning("转换 id 重复：%s，已忽略后一条", transition_id)
            continue
        seen.add(transition_id)
        spec.transitions.append(
            Transition(
                id=transition_id,
                label=str(item.get("label") or transition_id),
                source=ANY_STATE if source == ANY_STATE else source,
                target=target,
                condition=normalize_condition(item.get("condition")),
                hold=clamp_seconds(item.get("hold", DEFAULT_ENTER_HOLD_S)),
                rising_edge=bool(item.get("rising_edge", False)),
                enabled=bool(item.get("enabled", True)),
            )
        )
    return spec


def derive_from_rules(
    rules: list[Rule],
    *,
    initial: str = "default",
    modes: set[str] | None = None,
) -> StateMachineSpec:
    """把旧的「规则表」迁移成等价的转换（进入边 + 退出边）。

    退出边默认 ``rising_edge=True``：迁移后的行为要贴近旧版「手动切进去不会被
    立刻踢回来」的意图，同时修掉旧版「进入条件不成立就干脆不管」的缺陷。

    ``modes`` 给了就顺手过滤掉目标 / 来源不存在的转换（模式被删过）。
    条件非法、目标为空的规则直接丢弃并留 warning。
    """
    spec = StateMachineSpec(initial=initial)
    for rule in rules:
        if not rule.enabled:
            continue
        target = str(rule.target or "").strip()
        if not target:
            continue
        try:
            parse_condition(rule.enter)
        except ValueError as exc:
            LOGGER.warning("规则 %s 的进入条件无效，已跳过：%s", rule.id, exc)
            continue
        if modes is not None and target not in modes:
            LOGGER.warning("规则 %s 的目标模式不存在，已跳过", rule.id)
            continue
        spec.transitions.append(
            Transition(
                id=f"{rule.id}:enter",
                label=rule.label or rule.id,
                source=initial,
                target=target,
                condition=normalize_condition(rule.enter),
                hold=rule.enter_hold,
                rising_edge=False,
            )
        )
        if rule.leave is None:
            continue
        try:
            parse_condition(rule.leave)
        except ValueError as exc:
            LOGGER.warning("规则 %s 的退出条件无效，已跳过退出边：%s", rule.id, exc)
            continue
        spec.transitions.append(
            Transition(
                id=f"{rule.id}:leave",
                label=f"{rule.label or rule.id}（退出）",
                source=target,
                target=initial,
                condition=normalize_condition(rule.leave),
                hold=rule.leave_delay,
                rising_edge=True,
            )
        )
    return spec


# ---------------------------------------------------------------- 引擎
class _CompiledTransition:
    """一条转换 + 编译后的条件 + 计时状态。"""

    __slots__ = ("transition", "condition", "since", "seen_false", "active")

    def __init__(self, transition: Transition) -> None:
        self.transition = transition
        self.condition = parse_condition(transition.condition)
        self.since: float | None = None
        self.seen_false = False
        self.active = False

    def reset(self) -> None:
        self.since = None
        self.seen_false = False
        self.active = False
        self.condition.reset()


class ModeStateMachine:
    """模式状态机：每 100ms 被 ``update`` 一次，返回「该走哪条边」。

    只在界面线程使用（手动切模式也是投队列后在界面线程调用），因此不加锁。
    """

    def __init__(
        self,
        spec: StateMachineSpec,
        initial: str | None = None,
        valid_states: set[str] | None = None,
        *,
        now: float = 0.0,
    ) -> None:
        self._spec = spec
        self._valid = valid_states
        self._compiled: list[_CompiledTransition] = []
        self._state: str = ""
        self._state_since = now
        self._now = now
        self._compile(spec, initial or spec.initial, now)

    # ------------------------------------------------------------ 属性
    @property
    def spec(self) -> StateMachineSpec:
        return self._spec

    @property
    def state(self) -> str:
        return self._state

    @property
    def state_since(self) -> float:
        return self._state_since

    @property
    def dwell(self) -> float:
        return self._spec.dwell_for(self._state)

    def transitions(self) -> list[Transition]:
        return [item.transition for item in self._compiled]

    def outgoing(self, state: str | None = None) -> list[Transition]:
        """某个状态（默认当前状态）可用的出边：具体出边在前，Any State 出边在后。"""
        name = self._state if state is None else state
        specific = [
            item.transition
            for item in self._compiled
            if item.transition.enabled and item.transition.source == name
        ]
        generic = [
            item.transition
            for item in self._compiled
            if item.transition.enabled and item.transition.from_any
        ]
        return specific + generic

    def status(self) -> list[TransitionStatus]:
        return [
            TransitionStatus(
                transition_id=item.transition.id,
                label=item.transition.label,
                source=item.transition.source,
                target=item.transition.target,
                active=item.active,
                held=(0.0 if item.since is None else max(0.0, self._now - item.since)),
            )
            for item in self._compiled
        ]

    # ------------------------------------------------------------ 变更
    def set_spec(self, spec: StateMachineSpec, *, now: float) -> None:
        """换一套转换（编辑规则 / 换预设）：当前状态尽量保留，计时全部清零。"""
        keep = self._state
        self._spec = spec
        self._compile(spec, keep, now)

    def set_state(self, name: str, *, now: float, reason: str = "") -> bool:
        """直接进入某个状态（手动切模式 / 新会话 / 模式被删后回落）。

        状态机里「当前状态」就是当前映射模式，所以手动切换**不需要**任何「接管」逻辑：
        设过去之后，该状态的出边照常生效。
        """
        if not name or (self._valid is not None and name not in self._valid):
            return False
        if name == self._state:
            return False
        LOGGER.info(
            "状态：%s → %s（%s）", self._state or "-", name, reason or "手动切换"
        )
        self._enter_state(name, now)
        return True

    def reset(self, *, now: float, state: str | None = None) -> None:
        """新会话 / 停用自动切换：回到初始状态并把所有计时清零。"""
        self._enter_state(state or self._spec.initial, now)

    # ------------------------------------------------------------ 求值
    def update(self, now: float, facts) -> TransitionDecision | None:
        """判一次。返回要走的转换，或 None（停在当前状态）。"""
        self._now = now
        if not self._state:
            return None
        within_dwell = (now - self._state_since) < self._spec.dwell_for(self._state)
        for item in self._ordered_outgoing():
            transition = item.transition
            hot = bool(item.condition.evaluate(facts, now))
            item.active = hot
            if not hot:
                item.since = None
                item.seen_false = True
                continue
            if item.since is None:
                item.since = now
            if transition.rising_edge and not item.seen_false:
                continue
            if now - item.since < transition.hold:
                continue
            if within_dwell:
                continue
            held = now - item.since
            self._enter_state(transition.target, now)
            LOGGER.info(
                "状态：%s → %s（转换[%s] 成立 %.2fs）",
                transition.source,
                transition.target,
                transition.label,
                held,
            )
            return TransitionDecision(
                transition_id=transition.id,
                transition_label=transition.label,
                source=transition.source,
                target=transition.target,
                held=held,
            )
        return None

    # ------------------------------------------------------------ 内部
    def _ordered_outgoing(self) -> list[_CompiledTransition]:
        """当前可用出边：同状态出边按列表顺序，之后才是 Any State 出边。"""
        specific = [
            item
            for item in self._compiled
            if item.transition.enabled and item.transition.source == self._state
        ]
        generic = [
            item
            for item in self._compiled
            if item.transition.enabled and item.transition.from_any
        ]
        return specific + generic

    def _compile(self, spec: StateMachineSpec, state: str, now: float) -> None:
        compiled: list[_CompiledTransition] = []
        for transition in spec.transitions:
            if self._valid is not None:
                if transition.target not in self._valid:
                    LOGGER.warning(
                        "转换 %s 的目标状态不存在，已跳过", transition.id
                    )
                    continue
                if transition.source != ANY_STATE and transition.source not in self._valid:
                    LOGGER.warning("转换 %s 的来源状态不存在，已跳过", transition.id)
                    continue
            try:
                compiled.append(_CompiledTransition(transition))
            except ValueError as exc:
                LOGGER.warning("转换 %s 的条件无效，已跳过：%s", transition.id, exc)
        self._compiled = compiled
        start = state if (not self._valid or state in self._valid) else spec.initial
        if self._valid is not None and start not in self._valid:
            start = next(iter(sorted(self._valid)), "")
        self._state = start
        self._state_since = now
        self._now = now
        for item in self._compiled:
            item.reset()

    def _enter_state(self, name: str, now: float) -> None:
        self._state = name
        self._state_since = now
        self._now = now
        for item in self._compiled:
            item.reset()
