"""冒烟：状态机编辑面板能不能建起来、增删转换 / 改条件 / 改最短停留是否正常。

用法：``.venv\\Scripts\\python.exe tools\\smoke_state_ui.py``
会打开一个真窗口跑一遍，最后把面板截图存成 ``.state-editor.png``（临时文件，可删）。
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

import customtkinter as ctk  # noqa: E402

from ps5kbm import state_editing as SE  # noqa: E402
from ps5kbm import state_ui  # noqa: E402
from ps5kbm.app import Ps5KbmApp  # noqa: E402

PIL_PYTHON = r"C:\Users\Administrator\AppData\Local\Programs\Python\Python310\python.exe"

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass


def pump(root, seconds: float) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        time.sleep(0.02)


root = ctk.CTk()
app = Ps5KbmApp(root)
root.update()
app._visible_pages = lambda: {"connect", "mapping", "run"}
app._update_nav()
app.show_page("mapping")
pump(root, 0.3)

problems: list[str] = []
spec = app._config.state_machine
print("初始转换：", [(t.source, t.target, t.hold, t.rising_edge) for t in spec.transitions])

window = state_ui.open_editor(app)
pump(root, 0.5)
print("面板已打开：", state_ui.window_alive(app))
print("状态图图元数：", len(app._state_canvas.find_all()))
print("状态列表行数：", len(app._state_list.winfo_children()))
print("出边行数：", len(app._state_edges.winfo_children()))


def _find_state_row(name: str):
    for row in app._state_list.winfo_children():
        for child in row.winfo_children():
            try:
                if child.cget("text") == name:
                    return row
            except Exception:  # noqa: BLE001 - 有些子控件没有 text
                continue
    return None


def _deepest_with_binding(node):
    """找一个绑了 <Button-1> 的最深子控件（模拟「点到文字上」）。"""
    for child in node.winfo_children():
        deeper = _deepest_with_binding(child)
        if deeper is not None:
            return deeper
    try:
        if node.bind("<Button-1>"):
            return node
    except Exception:  # noqa: BLE001
        return None
    return None


# ① 整行可点：点「驾驶」那一行右侧的文字，也应该把状态切过去
row = _find_state_row("驾驶")
if row is None:
    problems.append("找不到「驾驶」状态行")
else:
    target = row.winfo_children()[-1]  # 右侧那条「N 条出边 · 停留 ≥ …」
    # CTk 控件外面还有一层 canvas / label，真正的点击会落到最里面那个控件上
    hit = _deepest_with_binding(target) or target
    hit.event_generate("<Button-1>", x=2, y=2)
    pump(root, 0.3)
    print("点状态行右侧文字后 → 选中状态：", app._edit_state)
    if app._edit_state != "driving":
        problems.append(f"整行点击没生效：{app._edit_state}")
    fresh = _find_state_row("驾驶")  # 刷新后行是新建的，重新拿
    cursors = []
    stack = [fresh] if fresh is not None else []
    while stack:
        node = stack.pop()
        try:
            cursors.append(str(node.cget("cursor")))
        except Exception:  # noqa: BLE001
            pass
        try:
            stack.extend(node.winfo_children())
        except Exception:  # noqa: BLE001 - 控件被销毁
            pass
    print("行内手型光标控件数：", cursors.count("hand2"), "/", len(cursors))
    if "hand2" not in cursors:
        problems.append("行内没有手型光标")

# ② 选中转换要看得出来（底色 + 描边）
state_ui._select(app, spec.transitions[0].id)
pump(root, 0.3)
edge_row = None
for candidate in app._state_edges.winfo_children():
    deep = _deepest_with_binding(candidate)
    if deep is not None and "驾驶" in str(
        [c.cget("text") for c in candidate.winfo_children() if hasattr(c, "cget")]
    ):
        edge_row = candidate
print("选中转换：", app._edit_transition)
if edge_row is not None:
    try:
        print("选中行底色：", edge_row.cget("fg_color"), "| 描边：", edge_row.cget("border_width"))
    except Exception as exc:  # noqa: BLE001
        print("查不到行样式：", exc)

# ① 新建转换：从当前选中的状态出发
state_ui._add_transition(app)
pump(root, 0.4)
print("新建后转换数：", len(spec.transitions), "| 选中：", app._edit_transition)
if len(spec.transitions) != 3:
    problems.append(f"新建转换后数量不对：{len(spec.transitions)}")

# ② 改条件类型（根节点换成「全部满足」）
selected = SE.find_transition(spec, app._edit_transition)
if selected is None:
    problems.append("新建的转换没被选中")
else:
    state_ui._change_type(app, (), "all", selected.id)
    pump(root, 0.4)
    print("条件根类型：", selected.condition.get("type"))
    if selected.condition.get("type") != "all":
        problems.append("改条件类型没生效")

# ③ 切到「任意状态」分组再删掉刚建的
state_ui._select_state(app, "*")
pump(root, 0.3)
print("任意状态出边数：", len(SE.transitions_from(spec, "*")))
state_ui._select(app, selected.id)
pump(root, 0.3)
state_ui._delete_transition(app)
pump(root, 0.4)
print("删除后转换数：", len(spec.transitions))
if len(spec.transitions) != 2:
    problems.append(f"删除转换后数量不对：{len(spec.transitions)}")

# ④ 改全局最短停留
state_ui._set_global_dwell(app, "0.8")
pump(root, 0.3)
print("最短停留：", spec.min_dwell)
if abs(spec.min_dwell - 0.8) > 1e-6:
    problems.append("最短停留没生效")

# ⑤ 新建状态 / 删除状态（输入框与确认框打桩，否则会卡在模态框上）
from unittest import mock  # noqa: E402

before_modes = len(app._config.modes)
with mock.patch.object(ctk, "CTkInputDialog") as dialog_cls:
    dialog_cls.return_value.get_input.return_value = "冒烟状态"
    state_ui._add_state(app)
    pump(root, 0.3)
print("新建状态后：模式数", len(app._config.modes), "| 选中", app._edit_state)
if len(app._config.modes) != before_modes + 1:
    problems.append(f"新建状态没生效：{len(app._config.modes)}")
if app._edit_state not in app._config.modes:
    problems.append(f"新建后没有选中新状态：{app._edit_state}")
with mock.patch("tkinter.messagebox.askyesno", return_value=True):
    state_ui._delete_state(app)
    pump(root, 0.3)
print("删除状态后：模式数", len(app._config.modes))
if len(app._config.modes) != before_modes:
    problems.append(f"删除状态没生效：{len(app._config.modes)}")

# ⑥ 「任意状态」不允许增删改名
state_ui._select_state(app, "*")
pump(root, 0.2)
state_ui._delete_state(app)
state_ui._rename_state(app)
print("对「任意状态」点了删除/改名：模式数仍为", len(app._config.modes))

# 截图前选回一条真实转换（并把提示恢复成默认文案），这样截出来是正常编辑态
if spec.transitions:
    state_ui._select(app, spec.transitions[0].id)
app._state_toolbar_hint.configure(
    text="状态 = 映射模式：新建会复制当前选中状态的键位（键位在「映射」页改）"
)
pump(root, 0.3)

# 截图核对布局：先把这个窗口顶到最前，否则截到的是盖在它上面的窗口
window = app._state_window
try:
    window.deiconify()
    window.attributes("-topmost", True)
    window.lift()
    window.focus_force()
except Exception:  # noqa: BLE001 - 取前端失败也不影响冒烟结论
    pass
pump(root, 0.4)
subprocess.run(
    [PIL_PYTHON, os.path.join("tools", "capture_window.py"), ".state-editor.png", "自动切换 · 状态机"],
    stdout=subprocess.DEVNULL,
    stderr=subprocess.DEVNULL,
    check=False,
)
try:
    window.attributes("-topmost", False)
except Exception:  # noqa: BLE001
    pass
print("截图：", os.path.exists(".state-editor.png"))

# ⑦ 关掉再打开：面板是可以反复开关的，重开不能引用上一次窗口里已销毁的控件
state_ui.close_editor(app)
pump(root, 0.2)
window = state_ui.open_editor(app)
pump(root, 0.5)
again_children = len(app._state_list.winfo_children()) if app._state_list else 0
print("关掉再打开：面板活着 =", state_ui.window_alive(app), "| 状态行数 =", again_children)
if not state_ui.window_alive(app):
    problems.append("重开面板失败")
if again_children == 0:
    problems.append("重开面板后是空白（没有状态行）")

state_ui.close_editor(app)
pump(root, 0.2)
app._stop_ui_heartbeat()
root.destroy()
print("问题：", problems or "无")
