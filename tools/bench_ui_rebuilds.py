"""诊断脚本：量一量「各页面整块重建」各要多少毫秒。

这些函数都在界面线程跑，耗时就是用户看到的卡顿。不连主机，只建界面。
"""

from __future__ import annotations

import ctypes
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import customtkinter as ctk  # noqa: E402

from ps5kbm import connect_ui, mapping_ui, state_ui  # noqa: E402
from ps5kbm.app import Ps5KbmApp  # noqa: E402

ROUNDS = 5


def timed(label: str, func) -> None:
    samples: list[float] = []
    for _ in range(ROUNDS):
        start = time.perf_counter()
        func()
        try:
            root.update_idletasks()
        except Exception:  # noqa: BLE001
            pass
        samples.append((time.perf_counter() - start) * 1000)
    print(f"{label:<28} 中位数 {statistics.median(samples):7.1f} ms")


def timed_mode_switch(label: str) -> None:
    """切模式时的映射列表刷新：每轮换一个模式，键位集合每次都变。

    这一项必须单独量：同一个模式连刷会走「只改文字」的路径，量不出跨模式的开销。
    """
    modes = list(app._config.modes)
    samples: list[float] = []
    for index in range(ROUNDS * 2):
        app._edit_mode = modes[index % len(modes)]
        start = time.perf_counter()
        mapping_ui.refresh_mapping_list(app)
        try:
            root.update_idletasks()
        except Exception:  # noqa: BLE001
            pass
        samples.append((time.perf_counter() - start) * 1000)
    print(f"{label:<28} 中位数 {statistics.median(samples):7.1f} ms")


try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:  # noqa: BLE001
    pass

ctk.set_default_color_theme("blue")
root = ctk.CTk()
app = Ps5KbmApp(root)
root.update()

timed("连接页 render", lambda: connect_ui.render(app))
timed("映射列表刷新（同键集）", lambda: mapping_ui.refresh_mapping_list(app))
timed_mode_switch("映射列表刷新（跨模式）")
timed(
    "切模式事件（徽标+日志）",
    lambda: app._apply_mode_event(app._config.current_mode, "bench 切模式"),
)
timed("摇杆方向键重建", lambda: mapping_ui.refresh_stick_keys(app))
timed("自动切换那一行", lambda: mapping_ui.refresh_state_row(app))
timed("模式下拉刷新", lambda: mapping_ui.refresh_mode_ui(app))
timed("切页面 运行", lambda: app.show_page("run"))
timed("切页面 映射", lambda: app.show_page("mapping"))

app.show_page("mapping")
app.open_state_editor()
root.update()
timed("状态机面板整页重画", lambda: state_ui.refresh_state_page(app))
timed("状态机面板（只刷状态图）", lambda: state_ui.refresh_state_page(app, ("graph",)))
timed("状态机面板（状态+出边）", lambda: state_ui.refresh_state_page(app, ("list",)))
timed("状态机面板（条件详情）", lambda: state_ui.refresh_state_page(app, ("detail",)))

# 收尾前先停心跳与看门狗：销毁几百个控件要好几秒，不停会在 ui-stall.log 里
# 写出「界面无响应」的假现场，干扰真机排查
app._stop_ui_heartbeat()
root.destroy()
