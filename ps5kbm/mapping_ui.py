"""映射页：预设 / 模式的切换与编辑，以及按键映射列表。

单独成模块，避免 ui_pages.py 越滚越大；这里只摆控件，业务逻辑在 app.py。
"""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from . import theme as T
from .keys import display_key
from .ui_common import describe_action, format_stick_keys
from .ui_widgets import (
    build_card,
    bulk_build,
    divider,
    font,
    secondary_button,
)


# ---------------------------------------------------------------- 映射页
def build_mapping_page(app, parent) -> ctk.CTkFrame:
    page = ctk.CTkFrame(parent, fg_color=T.BG, corner_radius=0)

    config_card = build_card(
        page,
        "预设与模式",
        "一个预设 = 整套按键（含所有模式）；选中下拉即生效，新建的预设映射为空",
    )
    config_card.pack(fill="x", pady=(0, T.S2))
    inner = ctk.CTkFrame(config_card, fg_color="transparent")
    inner.pack(fill="x", padx=T.S4, pady=(T.S2, T.S3))

    # 第一行：预设（整套配置）的切换 / 新建 / 删除
    preset_row = ctk.CTkFrame(inner, fg_color="transparent")
    preset_row.pack(fill="x")
    ctk.CTkLabel(
        preset_row, text="预设", font=font(T.XS), text_color=T.TEXT_DIM
    ).pack(side="left", padx=(0, T.S2))
    app._preset_box = ctk.CTkComboBox(
        preset_row,
        variable=app._preset_var,
        values=app._preset_values,
        width=140,
        height=30,
        corner_radius=T.R_SM,
        fg_color=T.SURFACE_HOVER,
        border_color=T.BORDER,
        button_color=T.SURFACE_HOVER,
        button_hover_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.SM),
        state="readonly",
        command=app.apply_preset,
    )
    app._preset_box.pack(side="left")
    secondary_button(preset_row, "新建预设", app.create_preset, width=88, height=30).pack(
        side="left", padx=T.S2
    )
    secondary_button(
        preset_row, "另存为…", app.save_as_preset, width=88, height=30
    ).pack(side="left")
    secondary_button(preset_row, "删除", app.remove_preset, width=60, height=30).pack(
        side="left", padx=T.S2
    )
    # 所有改动（映射 / 模式 / 滑条）都会即时写盘，这里只做提示，不再放"保存"按钮
    ctk.CTkLabel(
        preset_row,
        text="改动会自动保存",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
    ).pack(side="right")

    divider(inner)

    # 第二行：模式（预设内部的一套键位）的编辑与切换
    mode_row = ctk.CTkFrame(inner, fg_color="transparent")
    mode_row.pack(fill="x")
    ctk.CTkLabel(
        mode_row, text="编辑模式", font=font(T.XS), text_color=T.TEXT_DIM
    ).pack(side="left", padx=(0, T.S2))
    mode_labels, mode_map = app._mode_option_labels()
    app._mode_option_map = mode_map
    app._mode_var = tk.StringVar(value=app._mode_option_for(app._edit_mode))
    app._mode_box = ctk.CTkOptionMenu(
        mode_row,
        variable=app._mode_var,
        values=mode_labels,
        command=app.choose_mode,
        width=130,
        height=30,
        corner_radius=T.R_SM,
        fg_color=T.SURFACE_HOVER,
        button_color=T.SURFACE_HOVER,
        button_hover_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.SM),
    )
    app._mode_box.pack(side="left")
    secondary_button(mode_row, "新建", app.add_mode, width=56, height=30).pack(
        side="left", padx=T.S2
    )
    secondary_button(mode_row, "重命名", app.rename_mode, width=70, height=30).pack(
        side="left"
    )
    secondary_button(mode_row, "删除", app.remove_mode, width=56, height=30).pack(
        side="left", padx=T.S2
    )
    app._mode_switch_btn = secondary_button(
        mode_row,
        f"切换键 {display_key(app._config.mode_switch)}",
        app.set_mode_switch_key,
        width=120,
        height=30,
    )
    app._mode_switch_btn.pack(side="right")
    # 运行中的模式（只读徽标）：切模式不会动这一页，这里显示输入侧此刻在用的模式；
    # 点一下才把「编辑模式」切过去（那一下是你主动的，重画才有意义）
    app._live_mode_label = ctk.CTkLabel(
        mode_row,
        text="",
        height=28,
        corner_radius=T.R_SM,
        fg_color=T.SURFACE,
        text_color=T.TEXT_DIM,
        font=font(T.XS),
    )
    app._live_mode_label.pack(side="right", padx=T.S2)
    app._live_mode_label.bind("<Button-1>", lambda _event: app.follow_live_mode())
    refresh_live_mode(app)

    # 第三行：自动切换（状态机跟当前预设绑在一起，一个游戏一套）
    auto_row = ctk.CTkFrame(inner, fg_color="transparent")
    auto_row.pack(fill="x", pady=(T.S2, 0))
    ctk.CTkLabel(
        auto_row, text="自动切换", font=font(T.XS), text_color=T.TEXT_DIM
    ).pack(side="left", padx=(0, T.S2))
    app._auto_switch_var = tk.BooleanVar(value=bool(app._config.auto_switch))
    app._auto_switch_box = ctk.CTkCheckBox(
        auto_row,
        text="启用",
        variable=app._auto_switch_var,
        command=app.toggle_auto_switch,
        font=font(T.XS),
        text_color=T.TEXT_DIM,
        fg_color=T.ACCENT,
        hover_color=T.ACCENT_HOVER,
        border_color=T.BORDER,
        checkbox_width=16,
        checkbox_height=16,
    )
    app._auto_switch_box.pack(side="left")
    app._state_summary_label = ctk.CTkLabel(
        auto_row, text="", font=font(T.XS), text_color=T.TEXT_FAINT
    )
    app._state_summary_label.pack(side="left", padx=T.S3)
    secondary_button(
        auto_row,
        "编辑状态机…",
        lambda: app.open_state_editor(),
        width=96,
        height=28,
    ).pack(side="right")
    refresh_state_row(app)

    list_card = build_card(page, "按键映射", "双击或点编辑修改；支持单按钮、组合键、序列")
    list_card.pack(fill="both", expand=True)
    # CTkScrollableFrame 内部滚动条默认长度会把列表卡撑高，用固定高度的容器包一层；
    # 容器本身 fill+expand，实际显示时仍会随着页面剩余空间长高。
    holder = ctk.CTkFrame(list_card, fg_color="transparent", height=T.S8 * 3)
    holder.pack(fill="both", expand=True, padx=T.S1, pady=(T.S1, T.S1))
    holder.pack_propagate(False)
    app._mapping_list = ctk.CTkScrollableFrame(
        holder, fg_color="transparent", corner_radius=0
    )
    app._mapping_list.pack(fill="both", expand=True)

    bottom = ctk.CTkFrame(page, fg_color="transparent")
    bottom.pack(fill="x", pady=(T.S2, T.S2))
    secondary_button(bottom, "添加映射", app._add_mapping, width=110).pack(side="left")
    app._mapping_count_label = ctk.CTkLabel(
        bottom, text="共 0 条", font=font(T.XS), text_color=T.TEXT_FAINT
    )
    app._mapping_count_label.pack(side="left", padx=T.S3)
    ctk.CTkLabel(
        bottom,
        text="键名写法：w / space / esc / mouse_x1",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
    ).pack(side="right")

    stick_card = build_card(page)
    stick_card.pack(fill="x")
    keys_row = ctk.CTkFrame(stick_card, fg_color="transparent")
    keys_row.pack(fill="x", padx=T.S4, pady=T.S2)
    ctk.CTkLabel(
        keys_row, text="左摇杆", font=font(T.SM, bold=True), text_color=T.TEXT
    ).pack(side="left", padx=(0, T.S3))
    app._stick_keys_label = ctk.CTkLabel(
        keys_row,
        text=format_stick_keys(app._mode_cfg().keyboard_sticks),
        font=font(T.SM, mono=True),
        text_color=T.TEXT,
    )
    app._stick_keys_label.pack(side="left")
    secondary_button(keys_row, "编辑", app.edit_stick_keys, width=56, height=26).pack(
        side="right"
    )
    ctk.CTkLabel(
        keys_row,
        text="幅度用映射动作切换",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
    ).pack(side="right", padx=T.S3)
    return page


# 复用池上限：模式反复增删时池子里会攒下已经用不到的行，超过就整块重来一次
_MAPPING_POOL_MAX = 200


def refresh_mapping_list(app) -> None:
    """刷新映射列表：按「键位」复用行，切模式不再重建整张表。

    为什么必须复用：每条映射 6 个 CTk 控件，整块重建 22 条要 780ms，而且**页面
    隐藏时一样慢**（控件建了又销毁，看不看得见都得付这笔钱）。切模式只是换一套
    键位，同一个键位的行连键名 chip 都不变，留着只改动作文字即可；剩下的开销只有
    重新排版，实测 10ms 上下。
    """
    rows = app._binding_rows()
    if getattr(app, "_mapping_count_label", None) is not None:
        app._mapping_count_label.configure(text=f"共 {len(rows)} 条")
    _sync_mapping_rows(app, rows)


def _sync_mapping_rows(app, rows) -> None:
    """把列表同步成 ``rows``：缺的行补建，多的行收起来（不销毁，留给切回来时用）。"""
    pool: dict[str, _MappingRowView] = getattr(app, "_mapping_pool", None) or {}
    app._mapping_pool = pool
    if len(pool) > _MAPPING_POOL_MAX:
        _drop_mapping_rows(app)
        pool = app._mapping_pool = {}

    if not rows:
        for view in pool.values():
            view.frame.pack_forget()
        app._mapping_order = []
        _empty_hint(app).pack(fill="x", padx=T.S2, pady=T.S2)
        return
    _empty_hint(app).pack_forget()

    order = [source for source, _value in rows]
    wanted = set(order)
    with bulk_build(app.root):
        for source, value in rows:
            view = pool.get(source)
            if view is None:
                view = _build_mapping_row(app, source)
                pool[source] = view
            view.action.configure(text=describe_action(value))
        for source, view in pool.items():
            if source not in wanted:
                view.frame.pack_forget()
        if order != getattr(app, "_mapping_order", None):
            # pack 顺序就是显示顺序：新模式里键的集合与顺序都变了，按 rows 重铺一遍。
            # 顺序没变时不动（同模式下改一条映射不能把用户的滚动位置顶回去）。
            for source in order:
                frame = pool[source].frame
                frame.pack_forget()
                frame.pack(fill="x", padx=T.S2, pady=2)
            app._mapping_order = order


def _empty_hint(app) -> ctk.CTkFrame:
    """列表为空时的提示（建一次，靠 pack / pack_forget 显隐）。"""
    hint = getattr(app, "_mapping_empty_hint", None)
    if hint is None:
        hint = ctk.CTkFrame(app._mapping_list, fg_color=T.SURFACE, corner_radius=T.R_MD)
        ctk.CTkLabel(
            hint,
            text="还没有映射，点下面的「添加映射」开始",
            font=font(T.SM),
            text_color=T.TEXT_FAINT,
        ).pack(padx=T.S4, pady=T.S4)
        app._mapping_empty_hint = hint
    return hint


def _drop_mapping_rows(app) -> None:
    """销毁池子里所有行（池子超限时用）。"""
    for view in getattr(app, "_mapping_pool", {}).values():
        try:
            view.frame.destroy()
        except Exception:  # noqa: BLE001 - 控件已经销毁过就跳过
            pass
    app._mapping_pool = {}
    app._mapping_order = []


class _MappingRowView:
    """池子里的一行映射：整行 frame + 会被刷新的动作文字。"""

    __slots__ = ("frame", "chip", "action")

    def __init__(self, frame, chip, action) -> None:
        self.frame = frame
        self.chip = chip
        self.action = action


def _build_mapping_row(app, source: str) -> _MappingRowView:
    """建一条映射的行控件（不 pack，由 _sync_mapping_rows 决定显隐与顺序）。"""
    row = ctk.CTkFrame(app._mapping_list, fg_color=T.SURFACE, corner_radius=T.R_MD)

    is_mouse = source.startswith("mouse_")
    chip = ctk.CTkLabel(
        row,
        text=display_key(source),
        width=128,
        height=28,
        corner_radius=T.R_SM,
        fg_color=T.ACCENT_SOFT if is_mouse else T.SURFACE_HOVER,
        text_color=T.TEXT,
        font=font(T.SM, mono=not is_mouse),
    )
    chip.pack(side="left", padx=(T.S2, T.S2), pady=T.S1)

    action = ctk.CTkLabel(
        row,
        text="",
        anchor="w",
        font=font(T.SM),
        text_color=T.TEXT_DIM,
    )
    action.pack(side="left", fill="x", expand=True, pady=T.S1)

    ctk.CTkButton(
        row,
        text="×",
        width=28,
        height=28,
        corner_radius=T.R_SM,
        fg_color="transparent",
        hover_color=T.ERR,
        text_color=T.TEXT_FAINT,
        font=font(T.BASE),
        command=lambda name=source: app.remove_mapping(name),
    ).pack(side="right", padx=(0, T.S2), pady=T.S1)
    secondary_button(row, "编辑", lambda: app.edit_mapping(source), width=52, height=28).pack(
        side="right", padx=(0, T.S2), pady=T.S1
    )
    # 改键：把这条映射换到另一个键盘 / 鼠标键上，动作不动
    secondary_button(row, "改键", lambda: app.rebind_mapping(source), width=52, height=28).pack(
        side="right", padx=(0, T.S2), pady=T.S1
    )
    return _MappingRowView(row, chip, action)


def refresh_stick_keys(app) -> None:
    app._stick_keys_label.configure(
        text=format_stick_keys(app._mode_cfg().keyboard_sticks)
    )


def refresh_mode_ui(app) -> None:
    """同步模式下拉框的选项与当前编辑模式。"""
    labels, mapping = app._mode_option_labels()
    app._mode_option_map = mapping
    app._mode_var.set(app._mode_option_for(app._edit_mode))
    if getattr(app, "_mode_box", None) is not None:
        app._mode_box.configure(values=labels)
    if getattr(app, "_mode_switch_btn", None) is not None:
        app._mode_switch_btn.configure(
            text=f"切换键 {display_key(app._config.mode_switch)}"
        )
    refresh_live_mode(app)
    refresh_state_row(app)


def refresh_live_mode(app) -> None:
    """更新「运行中」徽标。

    只改这一个标签：切模式（手动 / 规则自动）走这里，配置页其余部分一概不动。
    `InputMapper.mode` 是无锁读，界面线程拿它不会跟 tick 线程抢锁。
    """
    label = getattr(app, "_live_mode_label", None)
    if label is None:
        return
    label.configure(text=f"运行中：{app._mode_label(app._mapper.mode)}")


def refresh_state_row(app) -> None:
    """同步「自动切换」那一行：开关状态与状态机摘要（跟着当前预设走）。"""
    summary = getattr(app, "_state_summary_label", None)
    if summary is None:
        return
    box = getattr(app, "_auto_switch_box", None)
    if box is not None:
        app._auto_switch_var.set(bool(app._config.auto_switch))
    spec = app._config.state_machine
    if not spec.transitions:
        summary.configure(text="这个预设还没有转换")
        return
    targets = "、".join(
        dict.fromkeys(
            f"「{app._mode_label(item.target)}」" for item in spec.transitions
        )
    )
    text = f"{len(spec.transitions)} 条转换 → {targets}"
    if not app._config.auto_switch:
        text += "（已停用）"
    summary.configure(text=text)
