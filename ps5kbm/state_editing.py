"""状态机与条件树的**编辑操作**：新建 / 复制 / 挪转换、按路径换/删节点、校验。

这些函数是「编辑面板点了之后改哪份数据」的全部逻辑，纯数据操作（不碰 Tk、不做 IO），
所以能直接单测；``state_ui.py`` 只负责把按钮接到这里。

路径的表示：从条件树根节点开始的键/下标序列，例如 ``("children", 0)``、
``("set", "children", 1)``、``("child",)``。
"""

from __future__ import annotations

import copy as copy_module

from . import state_machine as SM
from .signal_rules import (
    BUTTON_DEFAULT,
    TRIGGER_DEFAULT,
    describe_condition,
    parse_condition,
)


# ---------------------------------------------------------------- 条件节点
def node_default(node_type: str) -> dict:
    """造一个该类型的默认节点（新建 / 换类型时用）。"""
    if node_type == "trigger":
        return {
            "type": "trigger",
            "kind": TRIGGER_DEFAULT["kind"],
            "prefix": TRIGGER_DEFAULT["prefix"],
            "side": TRIGGER_DEFAULT["side"],
        }
    if node_type == "button":
        return {"type": "button", "name": BUTTON_DEFAULT}
    if node_type in ("rumble", "haptics"):
        return {"type": node_type}
    if node_type in ("all", "any"):
        return {"type": node_type, "children": [node_default("trigger")]}
    if node_type == "not":
        return {"type": "not", "child": node_default("trigger")}
    if node_type == "hold":
        return {"type": "hold", "seconds": 0.5, "child": node_default("trigger")}
    if node_type == "latch":
        return {
            "type": "latch",
            "set": node_default("trigger"),
            "clear": node_default("trigger"),
        }
    if node_type == "before":
        return {
            "type": "before",
            "first": node_default("trigger"),
            "then": node_default("trigger"),
        }
    raise ValueError(f"未知节点类型：{node_type!r}")


def _parent_of(tree: dict, path: tuple):
    """按路径找到父容器（list 或 dict）与该节点自己的键。"""
    if not path:
        return None, None
    node = tree
    for key in path[:-1]:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            return None, None
    return node, path[-1]


def set_node(tree: dict, path: tuple, node: dict) -> bool:
    """把路径处的节点换成 ``node``；路径不存在返回 False。"""
    parent, key = _parent_of(tree, path)
    if isinstance(parent, list):
        if not isinstance(key, int) or not 0 <= key < len(parent):
            return False
        parent[key] = node
        return True
    if isinstance(parent, dict):
        if key not in parent:
            return False
        parent[key] = node
        return True
    return False


def remove_node(tree: dict, path: tuple) -> bool:
    """删掉路径处的节点。

    只允许删「兄弟列表」里的节点：单槽位（``not`` 的 ``child``、``latch`` 的 ``set``）
    删了树就残了，那种情况该改父节点的类型，而不是把子节点拿走。

    删到一个分组空了（比如「全部满足」只剩一个条件），就把这个分组自己换成普通信号
    节点——空分组编译不过，留着等于留一棵坏树。
    """
    parent, key = _parent_of(tree, path)
    if not isinstance(parent, list) or not isinstance(key, int):
        return False
    if not 0 <= key < len(parent):
        return False
    del parent[key]
    if not parent:
        _collapse_empty_group(tree, path[:-2])
    return True


def _collapse_empty_group(tree: dict, group_path: tuple) -> None:
    """把「子条件被删空」的分组节点换成一个普通信号节点。"""
    replacement = node_default("trigger")
    if not group_path:
        # 根节点就是那个分组：原地替换，让调用方手里的引用继续有效
        tree.clear()
        tree.update(replacement)
        return
    set_node(tree, group_path, replacement)


# ---------------------------------------------------------------- 转换
def find_transition(spec: SM.StateMachineSpec, transition_id: str) -> SM.Transition | None:
    for transition in spec.transitions:
        if transition.id == transition_id:
            return transition
    return None


def transitions_from(spec: SM.StateMachineSpec, source: str) -> list[SM.Transition]:
    """某个状态的出边（``source`` 可以是 ``"*"``）。"""
    return [item for item in spec.transitions if item.source == source]


def next_transition_id(spec: SM.StateMachineSpec, prefix: str = "t") -> str:
    existing = {item.id for item in spec.transitions}
    index = 1
    while f"{prefix}-{index}" in existing:
        index += 1
    return f"{prefix}-{index}"


def new_transition(
    spec: SM.StateMachineSpec,
    *,
    source: str,
    target: str,
    label: str = "",
    hold: float = 0.0,
    rising_edge: bool = False,
    condition: dict | None = None,
) -> SM.Transition:
    """在列表末尾加一条转换（条件默认是「扳机效果 阻力 两侧」）。"""
    transition = SM.Transition(
        id=next_transition_id(spec),
        label=label or f"转换 {len(spec.transitions) + 1}",
        source=source,
        target=target,
        condition=copy_module.deepcopy(condition)
        if condition is not None
        else node_default("trigger"),
        hold=hold,
        rising_edge=rising_edge,
    )
    spec.transitions.append(transition)
    return transition


def clone_transition(
    spec: SM.StateMachineSpec, transition: SM.Transition
) -> SM.Transition:
    """复制一条转换（条件树深拷贝，改副本不影响原件）。"""
    copy = SM.Transition(
        id=next_transition_id(spec, prefix="copy"),
        label=f"{transition.label}（副本）",
        source=transition.source,
        target=transition.target,
        condition=copy_module.deepcopy(transition.condition),
        hold=transition.hold,
        rising_edge=transition.rising_edge,
        enabled=transition.enabled,
    )
    spec.transitions.append(copy)
    return copy


def delete_transition(
    spec: SM.StateMachineSpec, transition: SM.Transition
) -> bool:
    for index, item in enumerate(spec.transitions):
        if item is transition or item.id == transition.id:
            del spec.transitions[index]
            return True
    return False


def move_transition(
    spec: SM.StateMachineSpec, transition: SM.Transition, delta: int
) -> int:
    """在同一来源状态的出边里上下挪一条，返回挪完之后它是这个来源里的第几条（0 基）。

    只跟同来源的兄弟交换位置：出边的判定顺序只在同一状态内才有意义，
    跨来源乱挪会让「列表顺序 = 优先级」这条规则变得难理解。
    挪不动（已经最前 / 最后）时返回原位置，方便调用方判断「有没有变」。
    """
    siblings = [
        index
        for index, item in enumerate(spec.transitions)
        if item.source == transition.source
    ]
    try:
        position = siblings.index(spec.transitions.index(transition))
    except ValueError:
        return -1
    target_position = position + delta
    if not 0 <= target_position < len(siblings):
        return position
    here, there = siblings[position], siblings[target_position]
    spec.transitions[here], spec.transitions[there] = (
        spec.transitions[there],
        spec.transitions[here],
    )
    return target_position


def summary(transition: SM.Transition, label_of=None) -> str:
    """一行「读法」：从哪到哪、什么条件、保持多久。"""
    label_of = label_of or (
        lambda name: "任意状态" if name == SM.ANY_STATE else name
    )
    text = (
        f"从「{label_of(transition.source)}」到「{label_of(transition.target)}」："
        f"{describe_condition(transition.condition)}，连续成立 {transition.hold:g} 秒后转移"
    )
    if transition.rising_edge:
        text += "（条件需先为假一次）"
    return text


def transition_error(
    spec: SM.StateMachineSpec, transition: SM.Transition, modes: set[str]
) -> str:
    """这条转换现在能不能跑；能跑返回空串，否则返回一句人话。

    编辑时用它做即时提示：坏转换在写盘后会被 ``parse_machine`` 丢掉，
    与其静默消失，不如当场告诉用户哪里不对。
    """
    if transition.target not in modes:
        return "目标状态不存在（模式被删了？）"
    if transition.source != SM.ANY_STATE and transition.source not in modes:
        return "来源状态不存在（模式被删了？）"
    try:
        parse_condition(transition.condition)
    except ValueError as exc:
        return f"条件无效：{exc}"
    return ""
