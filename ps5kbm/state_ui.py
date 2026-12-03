"""自动切换编辑面板（状态机版）：状态 = 映射模式，转换 = 带条件的边。

入口只有一个：映射页「自动切换」那一行的「编辑状态机…」（``open_editor``）。

面板分四块：

1. **状态图**（只读）：自动布局画状态方块与转换箭头，当前状态高亮，点箭头选中那条转换；
2. **状态**（左）：每个映射模式一行（初始标记 / 最短停留 / 出边数），底部一行「任意状态」；
3. **转换**（中）：选中状态的出边列表，点一行选中它；上方是新建 / 复制 / 上移 / 下移 / 删除；
4. **详情**（右）：选中转换的来源 / 目标 / 名称 / 去抖 / 上升沿 / 启用 + 条件树 + 读法。

只负责「长什么样、点了之后改哪份数据」：数据判定在 ``state_machine.py``，条件语言在
``signal_rules.py``，纯数据操作在 ``state_editing.py``。面板直接改
``app._config.state_machine``，改完调 ``app._machine_changed(message, scopes=...)``
（重建状态机 + 写回当前预设 + 按需重画）。

重画的粒度是本模块最要紧的性能点：整棵条件树约 190 个控件，重建一次 0.6~1 秒（全在界面
线程上，等于点一下卡一下）。所以：

- 改前缀 / 按钮 / 秒数这类纯数据 → 控件本来就显示新值，只更新底部「读法」那一行；
- 增删 / 换类型 → 只重画那个分组（``_refresh_group`` / ``_append_child_row``）；
- 找不到对应容器才退回整棵详情（``_render_detail``），正确性优先。
"""

from __future__ import annotations

import tkinter as tk

import customtkinter as ctk

from . import signal_rules as SR
from . import state_editing as SE
from . import state_machine as SM
from . import theme as T
from .ui_widgets import (
    build_card,
    bulk_build,
    font,
    ghost_button,
    primary_button,
    secondary_button,
)

LAMP_INTERVAL_MS = 300
SMALL_ENTRY_WIDTH = 56
TYPE_MENU_WIDTH = 110
WINDOW_WIDTH = 1040
WINDOW_HEIGHT = 880
GRAPH_HEIGHT = 150
NODE_WIDTH = 118
NODE_HEIGHT = 46


# ---------------------------------------------------------------- 弹窗入口
def open_editor(app):
    """打开（或提到最前）自动切换编辑面板；已经开着就直接复用。"""
    window = getattr(app, "_state_window", None)
    if window is not None:
        try:
            if window.winfo_exists():
                window.deiconify()
                window.lift()
                window.focus_force()
                return window
        except Exception:  # noqa: BLE001 - 窗口已被销毁
            pass
    window = ctk.CTkToplevel(app.root)
    window.title("自动切换 · 状态机")
    window.geometry(f"{WINDOW_WIDTH}x{WINDOW_HEIGHT}")
    window.configure(fg_color=T.BG)
    window.minsize(900, 680)
    # 跟着主窗口走：主窗最小化/关闭时不留一个孤立的编辑窗
    try:
        window.transient(app.root)
    except Exception:  # noqa: BLE001 - 某些平台不支持
        pass
    app._state_window = window
    window.protocol("WM_DELETE_WINDOW", lambda: close_editor(app))
    page = build_state_page(app, window)
    page.pack(fill="both", expand=True, padx=T.S4, pady=T.S4)
    try:
        window.after(60, window.focus_force)
    except Exception:  # noqa: BLE001
        pass
    return window


def close_editor(app) -> None:
    """关闭面板：停掉实时灯，控件交给 Tk 销毁。

    这里必须把**所有**指向面板内控件的引用清空：面板是可以反复开关的，
    留着上一次的引用，下次重开时 ``winfo_children()`` 会报
    ``TclError: bad window path name``（表现为开出一个空白窗口）。
    """
    window = getattr(app, "_state_window", None)
    app._state_window = None
    app._state_lamp_job = None
    app._state_list = None
    app._state_edges = None
    app._state_detail = None
    app._state_canvas = None
    app._state_header_label = None
    app._state_header_row = None
    app._state_enable_box = None
    app._state_toolbar_hint = None
    app._state_summary_label = None
    app._state_groups = {}
    app._state_lamps = {}
    app._fact_lamps = {}
    app._graph_state = None
    if window is not None:
        try:
            window.destroy()
        except Exception:  # noqa: BLE001 - 已经销毁过
            pass


def window_alive(app) -> bool:
    """面板现在开着吗（关闭后所有刷新都要变成空操作）。"""
    window = getattr(app, "_state_window", None)
    if window is None:
        return False
    try:
        return bool(window.winfo_exists())
    except Exception:  # noqa: BLE001
        return False


# ---------------------------------------------------------------- 面板骨架
def build_state_page(app, parent) -> ctk.CTkFrame:
    page = ctk.CTkFrame(parent, fg_color=T.BG, corner_radius=0)

    card = build_card(
        page,
        "状态机",
        "状态就是映射模式；转换是从一个状态到另一个状态的箭头，箭头上挂条件。"
        "引擎只看「当前状态的出边」：条件成立并保持「去抖」秒就走过去；"
        "没有成立的出边就停在这个状态。改完立即保存并生效。",
    )
    card.pack(fill="x", pady=(0, T.S2))
    header = ctk.CTkFrame(card, fg_color="transparent")
    header.pack(fill="x", padx=T.S4, pady=(T.S2, 0))
    app._state_header_label = ctk.CTkLabel(
        header, text="", font=font(T.SM, bold=True), text_color=T.TEXT
    )
    app._state_header_label.pack(side="left")
    app._state_enable_var = ctk.BooleanVar(value=bool(app._config.auto_switch))
    app._state_enable_box = ctk.CTkCheckBox(
        header,
        text="启用自动切换",
        variable=app._state_enable_var,
        command=app.toggle_auto_switch,
        font=font(T.XS),
        text_color=T.TEXT_DIM,
        fg_color=T.ACCENT,
        hover_color=T.ACCENT_HOVER,
        border_color=T.BORDER,
        checkbox_width=16,
        checkbox_height=16,
    )
    app._state_enable_box.pack(side="right")
    # 这一行在 build 时建好，_render_header 只清空重填：
    # 懒加载会在「关掉再打开」时留下上一次窗口的已销毁控件引用
    app._state_header_row = ctk.CTkFrame(card, fg_color="transparent")
    app._state_header_row.pack(fill="x", padx=T.S4, pady=(T.S2, 0))

    # 顶部工具条：管「状态」（状态 = 映射模式，键位在映射页改）
    toolbar = ctk.CTkFrame(card, fg_color="transparent")
    toolbar.pack(fill="x", padx=T.S4, pady=(T.S2, T.S3))
    primary_button(
        toolbar, "＋ 新建状态", lambda: _add_state(app), width=110, height=30
    ).pack(side="left")
    secondary_button(
        toolbar, "重命名状态", lambda: _rename_state(app), width=96, height=30
    ).pack(side="left", padx=T.S2)
    secondary_button(
        toolbar, "删除状态", lambda: _delete_state(app), width=84, height=30
    ).pack(side="left")
    app._state_toolbar_hint = ctk.CTkLabel(
        toolbar,
        text="状态 = 映射模式：新建会复制当前选中状态的键位（键位在「映射」页改）",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
    )
    app._state_toolbar_hint.pack(side="right")

    graph_card = build_card(page, "状态图", "只读预览 · 点箭头选中转换，点方块选中状态")
    graph_card.pack(fill="x", pady=(0, T.S2))
    app._state_canvas = tk.Canvas(
        graph_card,
        height=GRAPH_HEIGHT,
        bg=T.SURFACE,
        highlightthickness=0,
        bd=0,
    )
    app._state_canvas.pack(fill="x", padx=T.S3, pady=(T.S1, T.S3))

    body = ctk.CTkFrame(page, fg_color="transparent")
    body.pack(fill="both", expand=True)

    left = ctk.CTkFrame(body, fg_color=T.SURFACE, corner_radius=T.R_LG, width=224)
    left.pack(side="left", fill="y")
    left.pack_propagate(False)
    app._state_list = ctk.CTkScrollableFrame(
        left, fg_color="transparent", corner_radius=0, width=208
    )
    app._state_list.pack(fill="both", expand=True, padx=T.S1, pady=T.S1)

    right = ctk.CTkFrame(body, fg_color="transparent")
    right.pack(side="left", fill="both", expand=True, padx=(T.S2, 0))

    edges_card = build_card(right, "转换", "选中状态的出边；同一状态的多条边越靠上越先判定")
    edges_card.pack(fill="x", pady=(0, T.S2))
    # 转换工具条放在「转换」这一块里：增删的是转换，不是状态
    edge_tools = ctk.CTkFrame(edges_card, fg_color="transparent")
    edge_tools.pack(fill="x", padx=T.S2, pady=(0, T.S1))
    primary_button(
        edge_tools, "＋ 新建转换", lambda: _add_transition(app), width=110, height=28
    ).pack(side="left")
    secondary_button(
        edge_tools, "复制", lambda: _clone_transition(app), width=56, height=28
    ).pack(side="left", padx=T.S2)
    secondary_button(
        edge_tools, "上移", lambda: _move_transition(app, -1), width=56, height=28
    ).pack(side="left")
    secondary_button(
        edge_tools, "下移", lambda: _move_transition(app, 1), width=56, height=28
    ).pack(side="left", padx=(T.S2, 0))
    secondary_button(
        edge_tools, "删除", lambda: _delete_transition(app), width=56, height=28
    ).pack(side="left", padx=T.S2)
    app._state_edges = ctk.CTkScrollableFrame(
        edges_card, fg_color="transparent", corner_radius=0, height=104
    )
    app._state_edges.pack(fill="x", padx=T.S2, pady=(0, T.S2))

    detail_card = build_card(right, "转换详情")
    detail_card.pack(fill="both", expand=True)
    app._state_detail = ctk.CTkScrollableFrame(
        detail_card, fg_color="transparent", corner_radius=0
    )
    app._state_detail.pack(fill="both", expand=True, padx=T.S2, pady=T.S2)

    _build_fact_lamps(app, page)
    app._state_groups: dict = {}
    app._state_summary_label = None
    _ensure_selection(app)
    refresh_state_page(app)
    _refresh_lamps(app)
    _tick_lamps(app)
    return page


def _build_fact_lamps(app, page) -> None:
    """底部一排信号灯：调条件时先看「这个信号现在亮不亮」。"""
    panel = ctk.CTkFrame(page, fg_color=T.SURFACE, corner_radius=T.R_LG)
    panel.pack(fill="x", pady=(T.S2, 0))
    head = ctk.CTkFrame(panel, fg_color="transparent")
    head.pack(fill="x", padx=T.S4, pady=(T.S2, 0))
    ctk.CTkLabel(head, text="实时信号", font=font(T.SM, bold=True), text_color=T.TEXT).pack(
        side="left"
    )
    ctk.CTkLabel(
        head,
        text="亮 = 这个信号现在成立（没连主机时全灭）",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
    ).pack(side="left", padx=T.S2)

    wrap = ctk.CTkFrame(panel, fg_color="transparent")
    wrap.pack(fill="x", padx=T.S4, pady=(T.S1, T.S2))
    app._fact_lamps: dict[str, ctk.CTkLabel] = {}
    for index, (label_text, _node) in enumerate(SR.sample_conditions()):
        cell = ctk.CTkFrame(wrap, fg_color="transparent")
        cell.grid(row=index // 4, column=index % 4, sticky="w", padx=(0, T.S4), pady=1)
        lamp = ctk.CTkLabel(cell, text="●", width=14, font=font(T.XS), text_color=T.TEXT_FAINT)
        lamp.pack(side="left")
        ctk.CTkLabel(
            cell, text=label_text, font=font(T.XS), text_color=T.TEXT_DIM
        ).pack(side="left", padx=(T.S1, 0))
        app._fact_lamps[label_text] = lamp


# ---------------------------------------------------------------- 刷新
def refresh_state_page(app, scopes=None) -> None:
    """重画面板。``scopes`` 决定重画哪几块：``None`` = 全画。

    ``graph`` 只画状态图（切模式时每 300ms 才可能变一次，不跟详情一起重画）；
    ``list`` 重画状态列表 + 出边列表；``detail`` 重画整棵条件树（最贵）。
    """
    if not window_alive(app):
        return
    if getattr(app, "_state_refreshing", False):
        # 重画过程中控件销毁会触发 <FocusOut> → 提交 → 再要求重画：忽略掉这一层
        return
    wanted = {"header", "graph", "list", "detail"} if scopes is None else set(scopes)
    if not wanted:
        return
    app._state_refreshing = True
    try:
        with bulk_build(app.root):
            if "header" in wanted:
                _render_header(app)
            if "list" in wanted:
                _render_states(app)
                _render_edges(app)
            if "detail" in wanted:
                _render_detail(app)
            if "graph" in wanted:
                _render_graph(app)
    finally:
        app._state_refreshing = False


def _render_header(app) -> None:
    """顶部一行：当前预设 + 转换条数 + 初始状态 + 全局最短停留 + 启用开关。"""
    label = getattr(app, "_state_header_label", None)
    if label is None:
        return
    spec = app._config.state_machine
    preset = app._config.preset or "（未命名预设）"
    label.configure(text=f"预设「{preset}」· {len(spec.transitions)} 条转换")
    box = getattr(app, "_state_enable_box", None)
    if box is not None:
        app._state_enable_var.set(bool(app._config.auto_switch))

    row = getattr(app, "_state_header_row", None)
    if row is None:
        return
    for child in row.winfo_children():
        child.destroy()
    ctk.CTkLabel(row, text="初始状态", font=font(T.XS), text_color=T.TEXT_DIM).pack(
        side="left", padx=(0, T.S1)
    )
    _labels, mapping = _state_options(app)
    # mapping 是「显示名 → 值」，这里要反查：初始状态的值 → 显示名
    initial_label = next(
        (text for text, value in mapping.items() if value == ("state", spec.initial)),
        spec.initial,
    )
    initial_var = ctk.StringVar(value=initial_label)
    ctk.CTkOptionMenu(
        row,
        variable=initial_var,
        values=list(mapping.keys()) or [spec.initial],
        command=lambda value: _set_initial(app, mapping, value),
        width=130,
        height=26,
        corner_radius=T.R_SM,
        fg_color=T.SURFACE_HOVER,
        button_color=T.SURFACE_HOVER,
        button_hover_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.XS),
    ).pack(side="left")
    ctk.CTkLabel(
        row, text="  进入状态后最少停留", font=font(T.XS), text_color=T.TEXT_DIM
    ).pack(side="left", padx=(T.S3, T.S1))
    dwell_entry = ctk.CTkEntry(
        row,
        width=SMALL_ENTRY_WIDTH,
        height=26,
        corner_radius=T.R_SM,
        fg_color=T.SURFACE_HOVER,
        border_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.XS),
    )
    dwell_entry.insert(0, f"{float(spec.min_dwell):g}")
    dwell_entry.pack(side="left")
    _commit_on_edit(dwell_entry, lambda e=dwell_entry: _set_global_dwell(app, e.get()))
    ctk.CTkLabel(row, text="秒", font=font(T.XS), text_color=T.TEXT_FAINT).pack(
        side="left", padx=(T.S1, 0)
    )


def _state_options(app) -> tuple[list[str], dict[str, str]]:
    """状态下拉框的显示文本与映射：``("state", key)`` / ``("any", "*")``。"""
    labels: list[str] = []
    mapping: dict[str, str] = {}
    for name in app._config.modes:
        text = app._mode_label(name)
        labels.append(text)
        mapping[text] = ("state", name)
    return labels, mapping


def _make_row_clickable(widget, command, *, selected: bool) -> None:
    """让一整行都能点：递归绑点击 + 手型光标 + 悬停高亮（选中行描边更醒目）。

    为什么要递归：CTk 的控件是一堆内部 canvas / label 拼的，只给外框绑事件的话，
    点到内部的文字上就什么都不发生（表现就是「只有左边一小块能点」）。
    """
    base = T.ACCENT_SOFT if selected else T.SURFACE_HOVER
    try:
        widget.configure(
            fg_color=base,
            border_width=1 if selected else 0,
            border_color=T.ACCENT if selected else T.BORDER,
        )
    except Exception:  # noqa: BLE001 - 老版本 CTk 不支持改描边就退回只改底色
        pass
    depth = {"inside": 0}

    def refresh() -> None:
        if selected:
            return
        try:
            widget.configure(fg_color=T.BORDER if depth["inside"] > 0 else T.SURFACE_HOVER)
        except Exception:  # noqa: BLE001
            pass

    def enter(_event=None) -> None:
        depth["inside"] += 1
        refresh()

    def leave(_event=None) -> None:
        depth["inside"] = max(0, depth["inside"] - 1)
        refresh()

    def bind(node) -> None:
        for sequence, callback in (
            ("<Button-1>", lambda _event: command()),
            ("<Enter>", enter),
            ("<Leave>", leave),
        ):
            try:
                node.bind(sequence, callback)
            except Exception:  # noqa: BLE001 - 某些内部控件不支持绑定
                pass
        try:
            node.configure(cursor="hand2")
        except Exception:  # noqa: BLE001 - CTk 控件不认 cursor 就跳过
            pass
        for child in node.winfo_children():
            bind(child)

    bind(widget)


def _render_states(app) -> None:
    """左侧：每个映射模式一行（初始标记 / 最短停留 / 出边数），底部一行「任意状态」。"""
    frame = app._state_list
    for child in frame.winfo_children():
        child.destroy()
    spec = app._config.state_machine
    selected_state = app._edit_state
    for name in app._config.modes:
        outgoing = [item for item in spec.transitions if item.source == name]
        selected = name == selected_state
        row = ctk.CTkFrame(frame, fg_color=T.SURFACE_HOVER, corner_radius=T.R_MD)
        row.pack(fill="x", padx=2, pady=2)
        title = ctk.CTkLabel(
            row,
            text=app._mode_label(name),
            anchor="w",
            font=font(T.SM, bold=name == spec.initial),
            text_color=T.TEXT,
        )
        title.pack(side="left", padx=(T.S2, 0), pady=(T.S1, 0))
        ctk.CTkLabel(
            row,
            text=f"{len(outgoing)} 条出边 · 停留 ≥ {spec.dwell_for(name):g}s",
            font=font(T.XS),
            text_color=T.TEXT_FAINT,
        ).pack(side="right", padx=(0, T.S2), pady=(T.S1, 0))
        if name == spec.initial:
            ctk.CTkLabel(
                row, text="初始", font=font(T.XS), text_color=T.ACCENT
            ).pack(side="left", padx=(T.S1, 0), pady=(T.S1, 0))
        _make_row_clickable(
            row, lambda key=name: _select_state(app, key), selected=selected
        )

    any_out = [item for item in spec.transitions if item.from_any]
    selected = selected_state == SM.ANY_STATE
    any_row = ctk.CTkFrame(frame, fg_color=T.SURFACE_HOVER, corner_radius=T.R_MD)
    any_row.pack(fill="x", padx=2, pady=(T.S2, 2))
    any_title = ctk.CTkLabel(
        any_row, text="任意状态 *", anchor="w", font=font(T.SM), text_color=T.TEXT
    )
    any_title.pack(side="left", padx=(T.S2, 0), pady=T.S1)
    ctk.CTkLabel(
        any_row,
        text=f"{len(any_out)} 条出边",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
    ).pack(side="right", padx=(0, T.S2), pady=T.S1)
    _make_row_clickable(
        any_row, lambda: _select_state(app, SM.ANY_STATE), selected=selected
    )

    ctk.CTkLabel(
        frame,
        text="状态 = 映射模式。\n增删 / 改名用上方按钮；\n键位在「映射」页改。",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
        justify="left",
    ).pack(anchor="w", padx=T.S3, pady=(T.S2, T.S1))


def _render_edges(app) -> None:
    """中间：选中状态的出边列表（点一行选中它）。"""
    frame = app._state_edges
    for child in frame.winfo_children():
        child.destroy()
    app._state_lamps: dict[str, ctk.CTkLabel] = {}
    spec = app._config.state_machine
    state = app._edit_state
    outgoing = SE.transitions_from(spec, state)
    if state == SM.ANY_STATE:
        title = "任意状态的出边（从任何状态都可用）"
    else:
        title = f"「{app._mode_label(state)}」的出边"
    ctk.CTkLabel(
        frame, text=title, font=font(T.XS), text_color=T.TEXT_DIM, anchor="w"
    ).pack(fill="x", padx=T.S2, pady=(0, T.S1))
    if not outgoing:
        ctk.CTkLabel(
            frame,
            text="还没有出边：进了这个状态就出不来（除非手动切）。\n点上面「＋ 新建转换」加一条。",
            font=font(T.XS),
            text_color=T.TEXT_FAINT,
            justify="left",
        ).pack(anchor="w", padx=T.S3, pady=T.S2)
        return
    for transition in outgoing:
        selected = transition.id == app._edit_transition
        row = ctk.CTkFrame(frame, fg_color=T.SURFACE_HOVER, corner_radius=T.R_MD)
        row.pack(fill="x", padx=2, pady=1)
        lamp = ctk.CTkLabel(row, text="●", width=14, font=font(T.XS), text_color=T.TEXT_FAINT)
        lamp.pack(side="left", padx=(T.S2, 0), pady=T.S1)
        app._state_lamps[transition.id] = lamp
        arrow = "↻" if transition.source == transition.target else "→"
        name = ctk.CTkLabel(
            row,
            text=f"{_state_text(app, transition.source)} {arrow} "
            f"{app._mode_label(transition.target)}",
            anchor="w",
            font=font(T.SM),
            text_color=T.TEXT if transition.enabled else T.TEXT_FAINT,
        )
        name.pack(side="left", padx=(T.S1, 0), pady=T.S1)
        ctk.CTkLabel(
            row,
            text=transition.label,
            font=font(T.XS),
            text_color=T.TEXT_FAINT,
        ).pack(side="left", padx=(T.S2, 0), pady=T.S1)
        marks = f"{transition.hold:g}s"
        if transition.rising_edge:
            marks += " · 上升沿"
        ctk.CTkLabel(
            row, text=marks, font=font(T.XS), text_color=T.TEXT_FAINT
        ).pack(side="right", padx=(0, T.S2))
        _make_row_clickable(
            row, lambda tid=transition.id: _select(app, tid), selected=selected
        )


def _render_detail(app) -> None:
    frame = app._state_detail
    for child in frame.winfo_children():
        child.destroy()
    # 整棵条件树要重建：旧的「子条件容器」引用全部作废
    app._state_groups = {}
    app._state_summary_label = None
    transition = _selected_transition(app)
    spec = app._config.state_machine
    if transition is None:
        ctk.CTkLabel(
            frame,
            text="左边选一个状态，中间选一条出边开始编辑；或者点上面「＋ 新建转换」。",
            font=font(T.SM),
            text_color=T.TEXT_FAINT,
            justify="left",
        ).pack(anchor="w", padx=T.S2, pady=T.S2)
        return

    # 第一行：从哪个状态 → 到哪个状态（这是转换的身份）
    from_row = ctk.CTkFrame(frame, fg_color=T.SURFACE_HOVER, corner_radius=T.R_SM)
    from_row.pack(fill="x", padx=T.S2, pady=(0, T.S2))
    labels, mapping = _state_options(app)
    from_labels = [f"任意状态 *"] + labels
    from_map = {f"任意状态 *": ("any", SM.ANY_STATE), **mapping}
    to_labels = list(labels)

    def _pick(label_map, current, on_change, width):
        current_text = next(
            (text for text, value in label_map.items() if value == current), ""
        )
        var = ctk.StringVar(value=current_text or (next(iter(label_map), "")))
        ctk.CTkOptionMenu(
            from_row,
            variable=var,
            values=list(label_map.keys()) or [""],
            command=lambda value: on_change(app, label_map, value),
            width=width,
            height=28,
            corner_radius=T.R_SM,
            fg_color=T.SURFACE,
            button_color=T.SURFACE,
            button_hover_color=T.BORDER,
            text_color=T.TEXT,
            font=font(T.SM, bold=True),
        ).pack(side="left", pady=T.S2, padx=(T.S2, 0))

    ctk.CTkLabel(
        from_row, text="从", font=font(T.SM, bold=True), text_color=T.TEXT
    ).pack(side="left", padx=(T.S3, 0), pady=T.S2)
    _pick(
        from_map,
        ("any", SM.ANY_STATE)
        if transition.from_any
        else ("state", transition.source),
        _set_source,
        130,
    )
    ctk.CTkLabel(from_row, text="到", font=font(T.SM, bold=True), text_color=T.TEXT).pack(
        side="left", padx=(T.S1, 0), pady=T.S2
    )
    to_map = dict(mapping)
    _pick(to_map, ("state", transition.target), _set_target, 130)

    head = ctk.CTkFrame(frame, fg_color="transparent")
    head.pack(fill="x", padx=T.S2, pady=(0, T.S2))
    enabled_var = ctk.BooleanVar(value=bool(transition.enabled))
    ctk.CTkCheckBox(
        head,
        text="启用",
        variable=enabled_var,
        command=lambda: _set_enabled(app, bool(enabled_var.get())),
        font=font(T.XS),
        text_color=T.TEXT_DIM,
        fg_color=T.ACCENT,
        hover_color=T.ACCENT_HOVER,
        border_color=T.BORDER,
        checkbox_width=16,
        checkbox_height=16,
    ).pack(side="left")
    ctk.CTkLabel(head, text="名称", font=font(T.XS), text_color=T.TEXT_DIM).pack(
        side="left", padx=(T.S3, T.S1)
    )
    name_entry = ctk.CTkEntry(
        head,
        width=220,
        height=28,
        corner_radius=T.R_SM,
        fg_color=T.SURFACE_HOVER,
        border_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.SM),
    )
    name_entry.insert(0, transition.label)
    name_entry.pack(side="left")
    _commit_on_edit(name_entry, lambda: _set_label(app, name_entry.get()))

    timing_row = ctk.CTkFrame(frame, fg_color="transparent")
    timing_row.pack(fill="x", padx=T.S2, pady=(0, T.S2))
    ctk.CTkLabel(
        timing_row, text="去抖", font=font(T.XS), text_color=T.TEXT_DIM
    ).pack(side="left", padx=(0, T.S1))
    hold_entry = ctk.CTkEntry(
        timing_row,
        width=SMALL_ENTRY_WIDTH,
        height=28,
        corner_radius=T.R_SM,
        fg_color=T.SURFACE_HOVER,
        border_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.SM),
    )
    hold_entry.insert(0, f"{float(transition.hold):g}")
    hold_entry.pack(side="left")
    ctk.CTkLabel(timing_row, text="秒", font=font(T.XS), text_color=T.TEXT_FAINT).pack(
        side="left", padx=(T.S1, T.S3)
    )
    _commit_on_edit(hold_entry, lambda: _set_hold(app, hold_entry.get()))

    rising_var = ctk.BooleanVar(value=bool(transition.rising_edge))
    ctk.CTkCheckBox(
        timing_row,
        text="条件需先为假一次",
        variable=rising_var,
        command=lambda: _set_rising_edge(app, bool(rising_var.get())),
        font=font(T.XS),
        text_color=T.TEXT_DIM,
        fg_color=T.ACCENT,
        hover_color=T.ACCENT_HOVER,
        border_color=T.BORDER,
        checkbox_width=16,
        checkbox_height=16,
    ).pack(side="left")
    ctk.CTkLabel(
        timing_row,
        text="（勾上后：进入本状态时条件若已成立，要先变假一次才算数）",
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
    ).pack(side="left", padx=(T.S1, 0))

    problem = SE.transition_error(spec, transition, set(app._config.modes))
    if problem:
        ctk.CTkLabel(frame, text=f"⚠ {problem}", font=font(T.XS), text_color=T.WARN).pack(
            anchor="w", padx=T.S2, pady=(0, T.S1)
        )

    _section(
        frame,
        f"条件：连续成立「{transition.hold:g}」秒后，从「{_state_text(app, transition.source)}」"
        f"转到「{app._mode_label(transition.target)}」",
    )
    _render_tree(app, frame, transition.condition, (), transition.id)

    app._state_summary_label = ctk.CTkLabel(
        frame,
        text="读法：" + SE.summary(transition, lambda name: _state_text(app, name)),
        font=font(T.XS),
        text_color=T.TEXT_FAINT,
        wraplength=520,
        justify="left",
    )
    app._state_summary_label.pack(anchor="w", padx=T.S2, pady=(T.S3, T.S2))


def _section(frame, text: str) -> None:
    ctk.CTkLabel(
        frame, text=text, font=font(T.XS), text_color=T.TEXT_FAINT, anchor="w"
    ).pack(fill="x", padx=T.S2, pady=(T.S2, T.S1))


# ---------------------------------------------------------------- 状态图
def _render_graph(app) -> None:
    """只读状态图：状态方块 + 转换箭头；当前状态高亮，选中转换高亮。"""
    canvas = getattr(app, "_state_canvas", None)
    if canvas is None:
        return
    canvas.delete("all")
    spec = app._config.state_machine
    states = list(app._config.modes)
    if not states:
        return
    width = max(int(canvas.winfo_width()), 600)
    height = int(float(canvas.cget("height")) or GRAPH_HEIGHT)
    has_any = any(item.from_any for item in spec.transitions)
    columns = ([SM.ANY_STATE] if has_any else []) + states
    step = width / (len(columns) + 1)
    centers: dict[str, tuple[float, float]] = {}
    for index, name in enumerate(columns):
        x = step * (index + 1)
        y = height / 2
        centers[name] = (x, y)
        _draw_node(app, canvas, name, x, y)
    # 先画边，再画标签，标签压在线上
    for transition in spec.transitions:
        if transition.from_any:
            source_key = SM.ANY_STATE
        else:
            source_key = transition.source
        if source_key not in centers or transition.target not in centers:
            continue
        _draw_edge(app, canvas, transition, centers[source_key], centers[transition.target])


def _draw_node(app, canvas, name: str, x: float, y: float) -> None:
    spec = app._config.state_machine
    is_any = name == SM.ANY_STATE
    is_current = (not is_any) and app._machine.state == name
    is_selected = app._edit_state == name
    left, top = x - NODE_WIDTH / 2, y - NODE_HEIGHT / 2
    right, bottom = x + NODE_WIDTH / 2, y + NODE_HEIGHT / 2
    outline = T.ACCENT if is_current else (T.ACCENT_HOVER if is_selected else T.BORDER)
    canvas.create_rectangle(
        left,
        top,
        right,
        bottom,
        fill=T.SURFACE_HOVER,
        outline=outline,
        width=2 if (is_current or is_selected) else 1,
        tags=("node", f"state:{name}"),
    )
    text = "任意状态 *" if is_any else app._mode_label(name)
    canvas.create_text(
        x,
        y,
        text=text,
        fill=T.TEXT,
        font=font(T.SM, bold=is_current),
        tags=("node", f"state:{name}"),
    )
    if name == spec.initial:
        canvas.create_text(
            left + 4,
            top - 9,
            text="初始",
            anchor="w",
            fill=T.ACCENT,
            font=font(T.XS),
            tags=("node", f"state:{name}"),
        )
    if is_current:
        canvas.create_text(
            right - 4,
            top - 9,
            text="运行中",
            anchor="e",
            fill=T.OK,
            font=font(T.XS),
            tags=("node", f"state:{name}"),
        )
    canvas.tag_bind(
        f"state:{name}", "<Button-1>", lambda _event, key=name: _select_state(app, key)
    )
    # 悬停时换成手型光标，明示「这里能点」
    canvas.tag_bind(
        f"state:{name}", "<Enter>", lambda _event: canvas.configure(cursor="hand2")
    )
    canvas.tag_bind(
        f"state:{name}", "<Leave>", lambda _event: canvas.configure(cursor="")
    )


def _draw_edge(app, canvas, transition: SM.Transition, source_xy, target_xy) -> None:
    (sx, sy), (tx, ty) = source_xy, target_xy
    selected = transition.id == app._edit_transition
    color = T.ACCENT if selected else T.TEXT_FAINT
    if transition.source == transition.target:
        # 自环：从方块右上绕一圈
        x = sx + NODE_WIDTH / 2
        points = [
            x - 18,
            sy - NODE_HEIGHT / 2,
            x + 46,
            sy - NODE_HEIGHT / 2 - 26,
            x + 46,
            sy - NODE_HEIGHT / 2 + 10,
            x + 10,
            sy - NODE_HEIGHT / 2 + 2,
        ]
        canvas.create_line(*points, smooth=True, fill=color, width=2, arrow="last")
        label_x, label_y = x + 30, sy - NODE_HEIGHT / 2 - 34
    else:
        dx, dy = tx - sx, ty - sy
        distance = max((dx * dx + dy * dy) ** 0.5, 1.0)
        ux, uy = dx / distance, dy / distance
        # 法线方向：反向边走到另一侧，同向的多条边依次错开，别叠成一条
        nx, ny = -uy, ux
        spec = app._config.state_machine
        has_reverse = any(
            item.source == transition.target and item.target == transition.source
            for item in spec.transitions
        )
        same = [
            item
            for item in spec.transitions
            if (item.source, item.target) == (transition.source, transition.target)
        ]
        parallel = (same.index(transition) - (len(same) - 1) / 2) * 14 if same else 0.0
        offset = (26.0 if has_reverse else 0.0) + parallel
        start = (sx + ux * NODE_WIDTH / 2, sy + uy * (NODE_HEIGHT / 2))
        end = (tx - ux * NODE_WIDTH / 2, ty - uy * (NODE_HEIGHT / 2))
        mid = (
            (start[0] + end[0]) / 2 + nx * offset,
            (start[1] + end[1]) / 2 + ny * offset,
        )
        canvas.create_line(
            *start, *mid, *end, smooth=True, fill=color, width=2, arrow="last"
        )
        label_x = mid[0] + nx * (offset * 0.6 if has_reverse else -14)
        label_y = mid[1] + ny * (offset * 0.6 if has_reverse else -14)
    marks = f"{transition.label} · {transition.hold:g}s"
    if transition.rising_edge:
        marks += " ↑"
    text_id = canvas.create_text(
        label_x,
        label_y,
        text=marks,
        fill=T.TEXT if selected else T.TEXT_DIM,
        font=font(T.XS, bold=selected),
        tags=(f"edge:{transition.id}",),
    )
    box = canvas.bbox(text_id)
    if box:
        pad = 3
        rect = canvas.create_rectangle(
            box[0] - pad,
            box[1] - 1,
            box[2] + pad,
            box[3] + 1,
            fill=T.SURFACE,
            outline=color,
            tags=(f"edge:{transition.id}",),
        )
        canvas.tag_lower(rect, text_id)
    canvas.tag_bind(
        f"edge:{transition.id}",
        "<Button-1>",
        lambda _event, tid=transition.id: _select(app, tid),
    )
    canvas.tag_bind(
        f"edge:{transition.id}",
        "<Enter>",
        lambda _event: canvas.configure(cursor="hand2"),
    )
    canvas.tag_bind(
        f"edge:{transition.id}",
        "<Leave>",
        lambda _event: canvas.configure(cursor=""),
    )


# ---------------------------------------------------------------- 编辑动作
def _selected_transition(app) -> SM.Transition | None:
    return SE.find_transition(app._config.state_machine, app._edit_transition)


def _ensure_selection(app) -> None:
    spec = app._config.state_machine
    if not app._config.modes:
        app._edit_state = ""
        app._edit_transition = ""
        return
    if app._edit_state not in app._config.modes and app._edit_state != SM.ANY_STATE:
        app._edit_state = (
            spec.initial
            if spec.initial in app._config.modes
            else next(iter(app._config.modes))
        )
    if _selected_transition(app) is None:
        candidates = SE.transitions_from(spec, app._edit_state)
        app._edit_transition = candidates[0].id if candidates else ""


def _state_text(app, state: str) -> str:
    return "任意状态" if state == SM.ANY_STATE else app._mode_label(state)


def _select(app, transition_id: str) -> None:
    app._edit_transition = transition_id
    transition = _selected_transition(app)
    if transition is not None:
        app._edit_state = transition.source
    refresh_state_page(app, ("list", "detail", "graph"))


def _select_state(app, state: str) -> None:
    app._edit_state = state
    candidates = SE.transitions_from(app._config.state_machine, state)
    app._edit_transition = candidates[0].id if candidates else ""
    refresh_state_page(app, ("list", "detail", "graph"))


def _add_state(app) -> None:
    """新建状态 = 新建映射模式：复制当前选中状态的键位，然后选中它。"""
    base = None if app._edit_state in ("", SM.ANY_STATE) else app._edit_state
    name = app.add_mode(base_mode=base)
    if not name:
        return
    app._edit_state = name
    app._edit_transition = ""
    refresh_state_page(app)


def _rename_state(app) -> None:
    name = app._edit_state
    if name in ("", SM.ANY_STATE):
        _hint(app, "先选一个状态；「任意状态」不是真状态，不能改名")
        return
    if app.rename_mode(name):
        refresh_state_page(app)


def _delete_state(app) -> None:
    name = app._edit_state
    if name in ("", SM.ANY_STATE):
        _hint(app, "先选一个状态；「任意状态」不能删")
        return
    if not app.remove_mode(name):
        return
    _ensure_selection(app)
    refresh_state_page(app)


def _add_transition(app) -> None:
    spec = app._config.state_machine
    source = app._edit_state or app._config.state_machine.initial
    others = [name for name in app._config.modes if name != source]
    target = others[0] if others else (source if source in app._config.modes else "default")
    is_return = target == spec.initial
    transition = SE.new_transition(
        spec,
        source=source,
        target=target,
        hold=float(
            app._config.auto_release if is_return else app._config.auto_hold
        ),
        rising_edge=is_return,
    )
    app._edit_transition = transition.id
    app._machine_changed(
        f"已新建转换「{transition.label}」", scopes=("header", "list", "detail", "graph")
    )


def _clone_transition(app) -> None:
    transition = _selected_transition(app)
    if transition is None:
        _hint(app, "先选一条转换")
        return
    copy = SE.clone_transition(app._config.state_machine, transition)
    app._edit_transition = copy.id
    app._machine_changed(
        f"已复制转换「{copy.label}」", scopes=("header", "list", "detail", "graph")
    )


def _move_transition(app, delta: int) -> None:
    transition = _selected_transition(app)
    if transition is None:
        return
    spec = app._config.state_machine
    outgoing = SE.transitions_from(spec, transition.source)
    if len(outgoing) <= 1:
        return
    index = outgoing.index(transition)
    if SE.move_transition(spec, transition, delta) == index:
        return
    app._machine_changed("转换顺序已调整（越靠前越先判定）", scopes=("list", "graph"))


def _delete_transition(app) -> None:
    transition = _selected_transition(app)
    if transition is None:
        return
    SE.delete_transition(app._config.state_machine, transition)
    _ensure_selection(app)
    app._machine_changed(
        f"已删除转换「{transition.label}」",
        scopes=("header", "list", "detail", "graph"),
    )


def _set_enabled(app, enabled: bool) -> None:
    transition = _selected_transition(app)
    if transition is None:
        return
    transition.enabled = enabled
    app._machine_changed("转换已启用" if enabled else "转换已停用", scopes=("list", "graph"))


def _set_label(app, label: str) -> None:
    transition = _selected_transition(app)
    text = label.strip()
    if transition is None or not text or transition.label == text:
        return
    transition.label = text
    app._machine_changed("转换已改名", scopes=("list", "graph"))


def _set_source(app, mapping: dict, value: str) -> None:
    transition = _selected_transition(app)
    if transition is None:
        return
    picked = mapping.get(value)
    if picked is None:
        return
    source = SM.ANY_STATE if picked[0] == "any" else picked[1]
    if source == transition.source:
        return
    transition.source = source
    app._edit_state = source
    app._machine_changed(
        f"转换来源改为「{_state_text(app, source)}」", scopes=("list", "detail", "graph")
    )


def _set_target(app, mapping: dict, value: str) -> None:
    transition = _selected_transition(app)
    if transition is None:
        return
    picked = mapping.get(value)
    if picked is None or picked[1] == transition.target:
        return
    transition.target = picked[1]
    app._machine_changed(
        f"转换目标改为「{app._mode_label(picked[1])}」",
        scopes=("list", "detail", "graph"),
    )


def _set_hold(app, text: str) -> None:
    transition = _selected_transition(app)
    if transition is None:
        return
    seconds = SR.clamp_seconds(text)
    if abs(seconds - float(transition.hold)) < 1e-6:
        return
    transition.hold = seconds
    _refresh_summary(app)
    app._machine_changed(f"去抖：{seconds:g} 秒")


def _set_rising_edge(app, enabled: bool) -> None:
    transition = _selected_transition(app)
    if transition is None or transition.rising_edge == enabled:
        return
    transition.rising_edge = enabled
    _refresh_summary(app)
    app._machine_changed(
        "这条转换要求条件先为假一次" if enabled else "这条转换按电平判定",
        scopes=("list",),
    )


def _set_initial(app, mapping: dict, value: str) -> None:
    picked = mapping.get(value)
    if picked is None or picked[0] != "state":
        return
    spec = app._config.state_machine
    if spec.initial == picked[1]:
        return
    spec.initial = picked[1]
    app._machine_changed(
        f"初始状态改为「{app._mode_label(picked[1])}」",
        scopes=("header", "list", "graph"),
    )


def _set_global_dwell(app, text: str) -> None:
    spec = app._config.state_machine
    seconds = SR.clamp_seconds(text)
    if abs(seconds - float(spec.min_dwell)) < 1e-6:
        return
    spec.min_dwell = seconds
    app._machine_changed(f"最短停留：{seconds:g} 秒", scopes=("header", "list"))


def _tree_of(app, source: str) -> dict | None:
    """``source`` 就是转换 id：条件树挂在转换上。"""
    transition = SE.find_transition(app._config.state_machine, source)
    return None if transition is None else transition.condition


def _change_type(app, path: tuple, node_type: str, source: str) -> None:
    tree = _tree_of(app, source)
    node = _node_at(tree, path)
    if tree is None or node is None or node.get("type") == node_type:
        return
    new_node = SE.node_default(node_type)
    if not path:
        # 根节点换类型 = 整棵树换掉
        if not _replace_tree(app, source, new_node):
            return
        app._machine_changed(
            f"节点类型改为「{SR.NODE_LABELS.get(node_type, node_type)}」",
            scopes=("detail", "graph"),
        )
        return
    SE.set_node(tree, path, new_node)
    # 改类型会换掉这一行的所有字段：重画它所在的那一组（含它自己）
    local = _refresh_group(app, source, _parent_path(path))
    _refresh_summary(app)
    app._machine_changed(
        f"节点类型改为「{SR.NODE_LABELS.get(node_type, node_type)}」",
        scopes=() if local else ("detail",),
    )


def _replace_tree(app, source: str, node: dict) -> bool:
    """整棵树被换掉（根节点改类型）：只能改转换上的字段。"""
    transition = SE.find_transition(app._config.state_machine, source)
    if transition is None:
        return False
    transition.condition = node
    return True


def _refresh_summary(app) -> None:
    """底部「读法」那一行：纯数据改动只需要刷它。"""
    transition = _selected_transition(app)
    if transition is None:
        return
    label = getattr(app, "_state_summary_label", None)
    if label is not None:
        label.configure(text="读法：" + SE.summary(transition, lambda name: _state_text(app, name)))


def _section(frame, text: str) -> None:
    ctk.CTkLabel(
        frame, text=text, font=font(T.XS), text_color=T.TEXT_FAINT, anchor="w"
    ).pack(fill="x", padx=T.S2, pady=(T.S2, T.S1))


# ---------------------------------------------------------------- 条件树
def _render_tree(app, parent, root: dict, path: tuple, source: str) -> None:
    """渲染一棵条件树；``source`` 决定改完之后写回 enter 还是 leave。"""
    box = ctk.CTkFrame(parent, fg_color="transparent")
    box.pack(fill="x", padx=T.S2)
    _render_node(app, box, root, path, source)


def _render_node(app, parent, node: dict, path: tuple, source: str) -> None:
    row = ctk.CTkFrame(parent, fg_color=T.SURFACE_HOVER, corner_radius=T.R_SM)
    row.pack(fill="x", pady=1)

    type_ids = list(SR.NODE_LABELS)
    type_labels = [SR.NODE_LABELS[key] for key in type_ids]
    node_type = str(node.get("type", ""))
    type_var = ctk.StringVar(value=SR.NODE_LABELS.get(node_type, type_labels[0]))
    ctk.CTkOptionMenu(
        row,
        variable=type_var,
        values=type_labels,
        command=lambda value: _change_type(
            app, path, type_ids[type_labels.index(value)], source
        ),
        width=TYPE_MENU_WIDTH,
        height=26,
        corner_radius=T.R_XS,
        fg_color=T.SURFACE,
        button_color=T.SURFACE,
        button_hover_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.XS),
    ).pack(side="left", padx=(T.S1, T.S2), pady=T.S1)

    if node_type == "trigger":
        _render_trigger_fields(app, row, node, path, source)
    elif node_type == "button":
        _render_button_fields(app, row, node, path, source)
    elif node_type == "hold":
        entry = ctk.CTkEntry(
            row,
            width=SMALL_ENTRY_WIDTH,
            height=26,
            corner_radius=T.R_XS,
            fg_color=T.SURFACE,
            border_color=T.BORDER,
            text_color=T.TEXT,
            font=font(T.XS),
        )
        entry.insert(0, f"{float(node.get('seconds', 0)):g}")
        entry.pack(side="left", pady=T.S1)
        ctk.CTkLabel(row, text="秒", font=font(T.XS), text_color=T.TEXT_FAINT).pack(
            side="left", padx=(T.S1, 0)
        )
        _commit_on_edit(
            entry, lambda e=entry, p=path: _change_seconds(app, p, e.get(), source)
        )
    elif node_type in ("all", "any"):
        ghost_button(
            row, "＋条件", lambda p=path: _add_child(app, p, source), width=64, height=26
        ).pack(side="left", pady=T.S1)
        ctk.CTkLabel(
            row,
            text="满足其中任意几条" if node_type == "any" else "按书写顺序全部满足",
            font=font(T.XS),
            text_color=T.TEXT_FAINT,
        ).pack(side="left", padx=T.S2)

    if path:
        ghost_button(
            row, "×", lambda p=path: _remove_node(app, p, source), width=26, height=26
        ).pack(side="right", padx=(0, T.S1), pady=T.S1)

    slots = _child_slots(node, path)
    if not slots:
        getattr(app, "_state_groups", {}).pop((source, path), None)
        return
    inner = ctk.CTkFrame(parent, fg_color="transparent")
    inner.pack(fill="x", padx=(T.S4, 0))
    # 记住「这个节点下面的子条件画在哪个容器里」：增删一个子条件时只重画这一块，
    # 不用重建整棵条件树（整棵树 ~190 个控件，重建一次要 0.6~1 秒）。
    app._state_groups[(source, path)] = inner
    _render_children(app, inner, node, path, source)


def _render_children(app, inner, node: dict, path: tuple, source: str) -> None:
    """把一个节点的子条件 / 槽位画进 ``inner``（整树渲染与局部重画共用这一段）。"""
    for label_text, child_node, child_path in _child_slots(node, path):
        if label_text:
            ctk.CTkLabel(
                inner, text=label_text, font=font(T.XS), text_color=T.TEXT_FAINT
            ).pack(anchor="w")
        if child_node is None:
            ghost_button(
                inner,
                "＋ 添加",
                lambda p=child_path, s=source: _fill_empty_slot(app, p, s),
                width=64,
                height=24,
            ).pack(anchor="w", padx=(T.S2, 0), pady=1)
            continue
        _render_node(app, inner, child_node, child_path, source)


# ---------------------------------------------------------------- 局部重画
def _refresh_group(app, source: str, path: tuple) -> bool:
    """只重画某个节点下面的子条件；找不到容器（或控件已经没了）返回 False。

    调用方拿 False 时的做法是退回「重画整棵详情」——功能正确性永远优先于速度。
    """
    frame = getattr(app, "_state_groups", {}).get((source, tuple(path)))
    node = _node_at(_tree_of(app, source), path)
    if frame is None or node is None:
        return False
    try:
        if not frame.winfo_exists():
            return False
        with bulk_build(app.root):
            for child in frame.winfo_children():
                child.destroy()
            _render_children(app, frame, node, path, source)
    except Exception:  # noqa: BLE001 - 局部重画失败就退回整页重画
        return False
    return True


def _append_child_row(
    app, source: str, path: tuple, child: dict, child_path: tuple
) -> bool:
    """在分组末尾追加一行子条件。

    只有「追加到末尾」可以这么省：删除会让后面兄弟的路径整体前移，那种情况必须
    重画整组（见 ``_refresh_group``）。
    """
    frame = getattr(app, "_state_groups", {}).get((source, tuple(path)))
    if frame is None:
        return False
    try:
        if not frame.winfo_exists():
            return False
        with bulk_build(app.root):
            _render_node(app, frame, child, child_path, source)
    except Exception:  # noqa: BLE001
        return False
    return True



def _parent_path(path: tuple) -> tuple:
    """条件路径的父级：``children/下标`` 退两格，具名槽位退一格。"""
    if len(path) >= 2 and path[-2] == "children":
        return path[:-2]
    return path[:-1] if path else ()


def _child_slots(node: dict, path: tuple) -> list[tuple[str, dict | None, tuple]]:
    """这个节点下面要渲染哪些子节点（标签、节点或 None、路径）。"""
    node_type = str(node.get("type", ""))
    if node_type in ("all", "any"):
        return [
            ("", child, path + ("children", index))
            for index, child in enumerate(node.get("children") or [])
        ]
    if node_type == "not":
        return [("取反：", node.get("child"), path + ("child",))]
    if node_type == "hold":
        return [("条件：", node.get("child"), path + ("child",))]
    if node_type == "latch":
        return [
            ("置位（一旦成立就锁住）：", node.get("set"), path + ("set",)),
            ("清除（成立就解除锁存）：", node.get("clear"), path + ("clear",)),
        ]
    if node_type == "before":
        return [
            ("先出现：", node.get("first"), path + ("first",)),
            ("之后出现：", node.get("then"), path + ("then",)),
        ]
    return []



def _render_trigger_fields(app, row, node: dict, path: tuple, source: str) -> None:
    """扳机叶子：类型 + （自定义码）+ 参数前缀 + 作用侧。"""
    kind_ids = list(SR.TRIGGER_KINDS)
    kind_labels = [SR.TRIGGER_KINDS[key] for key in kind_ids]
    kind = str(node.get("kind", SR.TRIGGER_DEFAULT["kind"]))
    kind_var = ctk.StringVar(
        value=SR.TRIGGER_KINDS.get(kind, kind_labels[0])
    )
    ctk.CTkOptionMenu(
        row,
        variable=kind_var,
        values=kind_labels,
        command=lambda value: _change_trigger_kind(
            app, path, kind_ids[kind_labels.index(value)], source
        ),
        width=140,
        height=26,
        corner_radius=T.R_XS,
        fg_color=T.SURFACE,
        button_color=T.SURFACE,
        button_hover_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.XS),
    ).pack(side="left", padx=(0, T.S2), pady=T.S1)

    if kind == "custom":
        code_entry = ctk.CTkEntry(
            row,
            width=SMALL_ENTRY_WIDTH,
            height=26,
            corner_radius=T.R_XS,
            fg_color=T.SURFACE,
            border_color=T.BORDER,
            text_color=T.TEXT,
            font=font(T.XS),
        )
        code = node.get("code")
        code_entry.insert(0, f"{int(code):02x}" if isinstance(code, int) else "21")
        code_entry.pack(side="left", padx=(0, T.S2), pady=T.S1)
        _commit_on_edit(
            code_entry,
            lambda e=code_entry, p=path: _change_trigger_code(app, p, e.get(), source),
        )

    ctk.CTkLabel(row, text="前缀", font=font(T.XS), text_color=T.TEXT_FAINT).pack(
        side="left", padx=(0, T.S1)
    )
    prefix_entry = ctk.CTkEntry(
        row,
        width=SMALL_ENTRY_WIDTH,
        height=26,
        corner_radius=T.R_XS,
        fg_color=T.SURFACE,
        border_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.XS),
    )
    prefix_entry.insert(0, str(node.get("prefix", "") or ""))
    prefix_entry.pack(side="left", padx=(0, T.S2), pady=T.S1)
    _commit_on_edit(
        prefix_entry,
        lambda e=prefix_entry, p=path: _change_trigger_prefix(app, p, e.get(), source),
    )

    side_ids = list(SR.TRIGGER_SIDES)
    side_labels = [SR.TRIGGER_SIDES[key] for key in side_ids]
    side = str(node.get("side", SR.TRIGGER_DEFAULT["side"]))
    side_var = ctk.StringVar(value=SR.TRIGGER_SIDES.get(side, side_labels[0]))
    ctk.CTkOptionMenu(
        row,
        variable=side_var,
        values=side_labels,
        command=lambda value: _change_trigger_side(
            app, path, side_ids[side_labels.index(value)], source
        ),
        width=110,
        height=26,
        corner_radius=T.R_XS,
        fg_color=T.SURFACE,
        button_color=T.SURFACE,
        button_hover_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.XS),
    ).pack(side="left", pady=T.S1)


def _render_button_fields(app, row, node: dict, path: tuple, source: str) -> None:
    """按钮叶子：选哪个手柄按钮（具体绑到哪个键盘键由映射决定，规则不用管）。"""
    names = list(SR.BUTTON_LABELS)
    labels = [SR.BUTTON_LABELS[name] for name in names]
    current = str(node.get("name", SR.BUTTON_DEFAULT)).strip().upper()
    var = ctk.StringVar(
        value=SR.BUTTON_LABELS.get(current, labels[0])
    )
    ctk.CTkOptionMenu(
        row,
        variable=var,
        values=labels,
        command=lambda value: _change_button(
            app, path, names[labels.index(value)], source
        ),
        width=120,
        height=26,
        corner_radius=T.R_XS,
        fg_color=T.SURFACE,
        button_color=T.SURFACE,
        button_hover_color=T.BORDER,
        text_color=T.TEXT,
        font=font(T.XS),
    ).pack(side="left", pady=T.S1)
    ctk.CTkLabel(
        row, text="按下后 3 秒内为真", font=font(T.XS), text_color=T.TEXT_FAINT
    ).pack(side="left", padx=(T.S2, 0))


def _change_button(app, path: tuple, name: str, source: str) -> None:
    node = _node_at(_tree_of(app, source), path)
    if node is None or node.get("name") == name:
        return
    node["name"] = name
    _refresh_summary(app)
    app._machine_changed(f"按钮：{SR.BUTTON_LABELS.get(name, name)}")


def _change_trigger_kind(app, path: tuple, kind: str, source: str) -> None:
    node = _node_at(_tree_of(app, source), path)
    if node is None or node.get("kind") == kind:
        return
    node["kind"] = kind
    if kind == "custom" and not isinstance(node.get("code"), int):
        node["code"] = 0x21
    if kind == "off":
        node["prefix"] = ""
    # 类型会决定这一行多不多「类型码」输入框：重画它所在的那一组
    local = _refresh_group(app, source, _parent_path(path)) if path else False
    _refresh_summary(app)
    app._machine_changed(
        f"扳机类型：{SR.TRIGGER_KINDS.get(kind, kind)}",
        scopes=() if local else ("detail",),
    )


def _change_trigger_side(app, path: tuple, side: str, source: str) -> None:
    node = _node_at(_tree_of(app, source), path)
    if node is None or node.get("side") == side:
        return
    node["side"] = side
    _refresh_summary(app)
    app._machine_changed(f"作用侧：{SR.TRIGGER_SIDES.get(side, side)}")


def _change_trigger_prefix(app, path: tuple, text: str, source: str) -> None:
    node = _node_at(_tree_of(app, source), path)
    if node is None:
        return
    try:
        prefix = SR.normalize_prefix(text)
    except ValueError as exc:
        _hint(app, f"前缀不对：{exc}")
        return
    if prefix and str(node.get("kind", "")) == "off":
        _hint(app, "Off 没有参数，先换类型再加前缀")
        return
    if str(node.get("prefix", "") or "") == prefix:
        return
    node["prefix"] = prefix
    _refresh_summary(app)
    app._machine_changed(f"参数前缀：{prefix.upper() or '（无）'}")


def _change_trigger_code(app, path: tuple, text: str, source: str) -> None:
    node = _node_at(_tree_of(app, source), path)
    if node is None:
        return
    code = SR.parse_code(text)
    if code is None:
        _hint(app, "类型码要写成十六进制，例如 21")
        return
    if node.get("code") == code:
        return
    node["code"] = code
    _refresh_summary(app)
    app._machine_changed(f"类型码：0x{code:02X}")


def _change_seconds(app, path: tuple, text: str, source: str) -> None:
    node = _node_at(_tree_of(app, source), path)
    if node is None:
        return
    seconds = SR.clamp_seconds(text)
    if abs(float(node.get("seconds", 0)) - seconds) < 1e-6:
        return
    node["seconds"] = seconds
    _refresh_summary(app)
    app._machine_changed(f"持续时间：{seconds:g} 秒")


def _add_child(app, path: tuple, source: str) -> None:
    node = _node_at(_tree_of(app, source), path)
    if node is None:
        return
    children = node.setdefault("children", [])
    child = SE.node_default("trigger")
    children.append(child)
    # 追加到末尾不会挪动兄弟节点的路径，所以只建这一行
    local = _append_child_row(
        app, source, path, child, path + ("children", len(children) - 1)
    )
    _refresh_summary(app)
    app._machine_changed("已添加子条件", scopes=() if local else ("detail",))


def _remove_node(app, path: tuple, source: str) -> None:
    tree = _tree_of(app, source)
    if tree is None:
        return
    parent_path = _parent_path(path)
    before = _node_at(tree, parent_path)
    before_type = str(before.get("type", "")) if before is not None else ""
    if not SE.remove_node(tree, path):
        return
    # 删到一个分组空了：那个分组自己会被换成普通信号节点（引用已换新），行内容也变了
    after = _node_at(tree, parent_path)
    collapsed = after is None or str(after.get("type", "")) != before_type
    local = False if collapsed else _refresh_group(app, source, parent_path)
    _refresh_summary(app)
    app._machine_changed("已删除条件", scopes=() if local else ("detail",))


def _fill_empty_slot(app, path: tuple, source: str) -> None:
    tree = _tree_of(app, source)
    if tree is None or not SE.set_node(tree, path, SE.node_default("trigger")):
        return
    local = _refresh_group(app, source, _parent_path(path))
    _refresh_summary(app)
    app._machine_changed("已添加条件", scopes=() if local else ("detail",))


def _node_at(tree: dict | None, path: tuple) -> dict | None:
    if tree is None:
        return None
    node = tree
    for key in path:
        try:
            node = node[key]
        except (KeyError, IndexError, TypeError):
            return None
    return node if isinstance(node, dict) else None


def _commit_on_edit(widget, commit) -> None:
    """输入框：回车或失焦时提交（避免每敲一个字符就写一次盘）。"""
    widget.bind("<Return>", lambda event: commit())
    widget.bind("<FocusOut>", lambda event: commit())


def _hint(app, text: str) -> None:
    label = getattr(app, "_state_toolbar_hint", None)
    if label is not None:
        label.configure(text=text)



# ---------------------------------------------------------------- 实时灯
def _refresh_lamps(app) -> None:
    """事实灯 + 转换灯：事实看当前真假，转换灯看「这条边的条件现在成立」。"""
    try:
        snapshot = app._signals.snapshot()
        for fact_id, lamp in getattr(app, "_fact_lamps", {}).items():
            lamp.configure(text_color=T.OK if snapshot.get(fact_id) else T.TEXT_FAINT)
        status = {item.transition_id: item for item in app._machine.status()}
        for transition_id, lamp in getattr(app, "_state_lamps", {}).items():
            item = status.get(transition_id)
            lit = item is not None and item.active
            lamp.configure(text_color=T.OK if lit else T.TEXT_FAINT)
        # 当前状态变了：只重画状态图（canvas 上几十个图元，代价很小）
        state = app._machine.state
        if getattr(app, "_graph_state", None) != state:
            app._graph_state = state
            _render_graph(app)
    except Exception:  # noqa: BLE001 - 刷灯失败不能拖垮界面
        pass


def _tick_lamps(app) -> None:
    if getattr(app, "_closed", False) or not window_alive(app):
        app._state_lamp_job = None
        return
    _refresh_lamps(app)
    try:
        app._state_lamp_job = app.root.after(LAMP_INTERVAL_MS, lambda: _tick_lamps(app))
    except Exception:  # noqa: BLE001 - 关窗时 Tk 已经销毁
        app._state_lamp_job = None
