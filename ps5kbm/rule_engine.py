"""旧版「规则表」的数据结构与解析（只为读旧配置 / 迁移保留）。

自动切换现在跑的是状态机（``state_machine.py``）：**状态 = 映射模式，转换 = 带条件的边**。
这个模块只保留 ``Rule`` 与 ``parse_rules``，给 ``state_machine.derive_from_rules`` 把
老预设里的 ``rules``（进入条件 / 退出条件）迁移成转换用；新代码不要再往这里加东西。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from .signal_rules import (
    DEFAULT_ENTER_HOLD_S,
    DEFAULT_LEAVE_DELAY_S,
    clamp_seconds,
    normalize_condition,
    parse_condition,
)

LOGGER = logging.getLogger(__name__)


@dataclass
class Rule:
    """一条旧规则：进入条件成立切到 ``target``，退出条件成立回默认。

    ``enter`` / ``leave`` 都存**原始 JSON 节点**（不存编译后的对象）：写盘与界面编辑
    都用同一份数据，引擎启动时再编译，避免两套表示互相漂移。
    """

    id: str
    label: str
    target: str
    enabled: bool = True
    enter: dict = field(default_factory=dict)
    leave: dict | None = None
    enter_hold: float = DEFAULT_ENTER_HOLD_S
    leave_delay: float = DEFAULT_LEAVE_DELAY_S


def parse_rules(
    raw_list,
    hold: float = DEFAULT_ENTER_HOLD_S,
    delay: float = DEFAULT_LEAVE_DELAY_S,
) -> list[Rule]:
    """把配置里的 ``rules`` 解析成 ``Rule`` 列表；坏规则丢弃并留 warning。"""
    rules: list[Rule] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_list or [], start=1):
        if not isinstance(raw, dict):
            LOGGER.warning("规则 #%d 不是对象，已忽略", index)
            continue
        target = str(raw.get("target", "")).strip()
        if not target:
            LOGGER.warning("规则 #%d 没有目标模式，已忽略", index)
            continue
        enter = raw.get("enter")
        try:
            parse_condition(enter)
        except ValueError as exc:
            LOGGER.warning("规则 #%d 的进入条件无效，已忽略：%s", index, exc)
            continue
        leave = raw.get("leave")
        if leave is not None:
            try:
                parse_condition(leave)
            except ValueError as exc:
                LOGGER.warning("规则 #%d 的退出条件无效，已忽略退出条件：%s", index, exc)
                leave = None
        rule_id = str(raw.get("id", "")).strip() or f"rule-{index}"
        if rule_id in seen:
            LOGGER.warning("规则 id 重复：%s，已忽略后一条", rule_id)
            continue
        seen.add(rule_id)
        rules.append(
            Rule(
                id=rule_id,
                label=str(raw.get("label", "") or rule_id),
                target=target,
                enabled=bool(raw.get("enabled", True)),
                # 存规范化之后的条件树：老 fact 写法在这里自动升级，下次保存就写回新格式
                enter=normalize_condition(enter),
                leave=normalize_condition(leave) if isinstance(leave, dict) else None,
                enter_hold=clamp_seconds(raw.get("enter_hold", hold)),
                leave_delay=clamp_seconds(raw.get("leave_delay", delay)),
            )
        )
    return rules
