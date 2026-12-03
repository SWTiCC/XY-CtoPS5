"""切模式时的界面刷新范围：映射列表按「键位」复用行，且不重画规则面板。

两条都是「切模式别干没必要的活」：整块重建 22 条映射 780ms、重画规则面板 500ms，
而切模式是游戏里最频繁的操作（每次上车/下车都一次）。这里用替身控件测逻辑，不开 Tk。
"""

from __future__ import annotations

import contextlib
import unittest
from types import SimpleNamespace
from unittest import mock

from ps5kbm import mapping_ui


# ---------------------------------------------------------------- 替身控件
class _FakeFrame:
    """替身：只记显隐状态与销毁，不碰 Tcl。"""

    def __init__(self, name: str, log: list) -> None:
        self.name = name
        self.log = log
        self.packed = False
        self.destroyed = False

    def pack(self, **_kwargs) -> None:
        self.packed = True
        self.log.append(("pack", self.name))

    def pack_forget(self) -> None:
        self.packed = False

    def destroy(self) -> None:
        self.destroyed = True


class _FakeLabel:
    def __init__(self) -> None:
        self.text = ""

    def configure(self, **kwargs) -> None:
        if "text" in kwargs:
            self.text = kwargs["text"]


@contextlib.contextmanager
def _no_bulk_build(_root):
    """替身：真实 bulk_build 会碰 Tk 的 idle 队列。"""
    yield


class ModeSwitchUiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pack_log: list[tuple[str, str]] = []
        self.created: list[str] = []
        self.rows: list[tuple[str, object]] = []

        self.app = SimpleNamespace()
        self.app._mapping_list = object()
        self.app.root = object()
        self.app._mapping_count_label = _FakeLabel()
        self.app._binding_rows = lambda: list(self.rows)

        self._patches = [
            mock.patch.object(mapping_ui, "bulk_build", _no_bulk_build),
            mock.patch.object(mapping_ui, "describe_action", lambda value: f"动作{value}"),
            mock.patch.object(mapping_ui, "_build_mapping_row", self._build_row),
            mock.patch.object(mapping_ui, "_empty_hint", self._empty_hint),
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self) -> None:
        for patch in reversed(self._patches):
            patch.stop()

    # 替身工厂
    def _build_row(self, _app, source: str):
        self.created.append(source)
        return mapping_ui._MappingRowView(
            _FakeFrame(source, self.pack_log), object(), _FakeLabel()
        )

    def _empty_hint(self, app):
        hint = getattr(app, "_mapping_empty_hint", None)
        if hint is None:
            hint = app._mapping_empty_hint = _FakeFrame("hint", self.pack_log)
        return hint

    def _refresh(self, rows: list[tuple[str, object]]) -> None:
        self.rows = rows
        mapping_ui.refresh_mapping_list(self.app)

    def _pool(self) -> dict:
        return self.app._mapping_pool

    def _packed_names(self) -> list[str]:
        return [name for action, name in self.pack_log if action == "pack"]

    # ------------------------------------------------------------ 用例
    def test_首次同步按键位建行并显示条数(self):
        self._refresh([("a", 1), ("b", 2)])
        self.assertEqual(self.created, ["a", "b"])
        self.assertEqual(sorted(self._pool()), ["a", "b"])
        self.assertTrue(self._pool()["a"].frame.packed)
        self.assertEqual(self._pool()["b"].action.text, "动作2")
        self.assertEqual(self.app._mapping_count_label.text, "共 2 条")

    def test_同键位再刷新只改文字不重建(self):
        self._refresh([("a", 1), ("b", 2)])
        frame_before = self._pool()["a"].frame
        self._refresh([("a", 9), ("b", 2)])
        self.assertEqual(self.created, ["a", "b"])  # 没有新建
        self.assertIs(self._pool()["a"].frame, frame_before)  # 还是那一个控件
        self.assertEqual(self._pool()["a"].action.text, "动作9")

    def test_切模式只补差异行并收起其他行(self):
        self._refresh([("a", 1), ("b", 2), ("c", 3)])
        b_view = self._pool()["b"]
        self.pack_log.clear()

        self._refresh([("b", 5), ("c", 3), ("d", 4)])

        self.assertEqual(self.created, ["a", "b", "c", "d"])  # 只新建了 d
        self.assertFalse(self._pool()["a"].frame.packed)  # a 收起来了
        self.assertTrue(self._pool()["d"].frame.packed)  # d 补上了
        self.assertIs(self._pool()["b"], b_view)  # b 复用了同一个控件
        self.assertEqual(self._pool()["b"].action.text, "动作5")
        # 按新顺序铺开，收起来的行不会留在里面
        self.assertEqual(self._packed_names(), ["b", "c", "d"])

    def test_键位没变时不动排版(self):
        self._refresh([("a", 1), ("b", 2)])
        self.pack_log.clear()
        self._refresh([("a", 7), ("b", 2)])
        # 顺序没变就不重铺，否则用户正滚着的位置会被顶回去
        self.assertEqual(self._packed_names(), [])

    def test_列表为空时显示提示并收起所有行(self):
        self._refresh([("a", 1)])
        self._refresh([])
        self.assertFalse(self._pool()["a"].frame.packed)
        self.assertTrue(self.app._mapping_empty_hint.packed)

    def test_池子超上限时整块重建(self):
        with mock.patch.object(mapping_ui, "_MAPPING_POOL_MAX", 1):
            self._refresh([("a", 1), ("b", 2)])
            old_frames = [view.frame for view in self._pool().values()]
            self._refresh([("a", 1), ("b", 2)])
        self.assertTrue(all(frame.destroyed for frame in old_frames))
        self.assertEqual(self.created, ["a", "b", "a", "b"])


class RefreshModeUiTests(unittest.TestCase):
    """``_refresh_mode_ui`` 的重画范围：切模式不该顺带重画规则面板。"""

    def test_切模式不重画规则面板(self):
        from ps5kbm import app as app_module

        with (
            mock.patch.object(app_module.mapping_ui, "refresh_mode_ui"),
            mock.patch.object(app_module.mapping_ui, "refresh_mapping_list"),
            mock.patch.object(app_module.mapping_ui, "refresh_stick_keys"),
            mock.patch.object(app_module.state_ui, "window_alive", return_value=True),
            mock.patch.object(app_module.state_ui, "refresh_state_page") as refresh,
        ):
            app_module.Ps5KbmApp._refresh_mode_ui(SimpleNamespace())
            refresh.assert_not_called()
            # 增删 / 改名模式才需要：规则里显示着模式名
            app_module.Ps5KbmApp._refresh_mode_ui(SimpleNamespace(), state_editor=True)
            refresh.assert_called_once()


class ModeEventRoutingTests(unittest.TestCase):
    """运行时切模式（手动切换键 / 规则自动）只更新运行时显示，不许动配置页。"""

    LABELS = {"default": "默认", "driving": "驾驶"}

    def setUp(self):
        from ps5kbm import app as app_module

        self.app_module = app_module
        self.logs: list[str] = []
        self.overlay_texts: list[str] = []
        self.live_refreshed: list = []
        self.mode_ui_refreshed: list = []

        self.app = SimpleNamespace()
        self.app._edit_mode = "default"
        self.app._mapper = SimpleNamespace(mode="driving")
        self.app._mode_label = lambda name: self.LABELS.get(name, name)
        self.app._overlay = SimpleNamespace(set_mode_text=self.overlay_texts.append)
        self.app._append_log = self.logs.append
        # 切模式若去刷新配置页，这两个替身会立刻记下来（用例断言它们没被碰）
        self.app._refresh_mode_ui = lambda **kwargs: self.mode_ui_refreshed.append(kwargs)

        self._patches = [
            mock.patch.object(
                self.app_module.mapping_ui,
                "refresh_live_mode",
                self.live_refreshed.append,
            )
        ]
        for patch in self._patches:
            patch.start()

    def tearDown(self):
        for patch in reversed(self._patches):
            patch.stop()

    def test_切模式只更新覆盖层与徽标(self):
        self.app_module.Ps5KbmApp._apply_mode_event(self.app, "driving")
        self.assertEqual(self.app._edit_mode, "default")  # 编辑模式不被运行模式改写
        self.assertEqual(self.mode_ui_refreshed, [])  # 配置页一点没动
        self.assertEqual(self.overlay_texts, ["驾驶"])
        self.assertEqual(self.live_refreshed, [self.app])  # 只刷「运行中」徽标
        self.assertEqual(self.logs, ["切换到模式：驾驶"])

    def test_规则切换的原因写进日志(self):
        self.app_module.Ps5KbmApp._apply_mode_event(
            self.app, "driving", "规则切模式：「上车」成立 → 「驾驶」"
        )
        self.assertEqual(self.logs, ["规则切模式：「上车」成立 → 「驾驶」"])

    def test_点徽标才把编辑模式切到运行中的那个(self):
        self.app_module.Ps5KbmApp.follow_live_mode(self.app)
        self.assertEqual(self.app._edit_mode, "driving")
        self.assertEqual(self.mode_ui_refreshed, [{}])

    def test_编辑模式已是运行中时点徽标不做任何事(self):
        self.app._edit_mode = "driving"
        self.app_module.Ps5KbmApp.follow_live_mode(self.app)
        self.assertEqual(self.mode_ui_refreshed, [])


class ReloadMappingsTests(unittest.TestCase):
    """改配置只换映射表：不许拆钩子 / Raw Input / 捕获状态，也不许清规则引擎状态。"""

    LABELS = {"default": "默认", "driving": "驾驶"}

    def setUp(self):
        from ps5kbm import app as app_module

        self.app_module = app_module
        self.logs: list[str] = []
        self.overlay_texts: list[str] = []

        self.app = SimpleNamespace()
        self.app._config = SimpleNamespace()
        self.app._mapper = mock.Mock()
        self.app._mapper.mode = "default"
        self.app._overlay = SimpleNamespace(set_mode_text=self.overlay_texts.append)
        self.app._append_log = self.logs.append
        self.app._mode_label = lambda name: self.LABELS.get(name, name)
        # 模式集合变了才会重建自动切换（状态机）
        self.app._rebuild_auto_switch = mock.Mock()
        # 重装输入层的两个入口：这条路径一个都不许碰
        self.app._release_keyboard_side = mock.Mock()
        self.app._init_keyboard_side = mock.Mock()

        self._patch = mock.patch.object(self.app_module.mapping_ui, "refresh_live_mode")
        self._patch.start()

    def tearDown(self):
        self._patch.stop()

    def test_改映射只换映射表(self):
        self.app_module.Ps5KbmApp._reload_mappings(self.app)
        self.app._mapper.reload.assert_called_once_with(self.app._config)
        self.app._release_keyboard_side.assert_not_called()
        self.app._init_keyboard_side.assert_not_called()
        # 改一条键不该重置自动切换的计时 / 锁存状态
        self.app._rebuild_auto_switch.assert_not_called()

    def test_模式集合变了才重建自动切换(self):
        self.app_module.Ps5KbmApp._reload_mappings(self.app, modes_changed=True)
        self.app._rebuild_auto_switch.assert_called_once()

    def test_只改映射不重建自动切换(self):
        self.app_module.Ps5KbmApp._reload_mappings(self.app)
        self.app._rebuild_auto_switch.assert_not_called()

    def test_模式落回默认时同步覆盖层与日志(self):
        self.app._mapper.mode = "driving"

        def fake_reload(_config):
            self.app._mapper.mode = "default"

        self.app._mapper.reload.side_effect = fake_reload
        self.app_module.Ps5KbmApp._reload_mappings(self.app, modes_changed=True)
        self.assertEqual(self.overlay_texts, ["默认"])
        self.assertEqual(self.logs, ["当前模式已切到：默认"])

    def test_改摇杆方向键也走重载(self):
        app = SimpleNamespace()
        mode = SimpleNamespace(keyboard_sticks={})
        app._mode_cfg = lambda: mode
        app._reload_mappings = mock.Mock()
        app._persist = mock.Mock()
        app._append_log = mock.Mock()
        with mock.patch.object(self.app_module.mapping_ui, "refresh_stick_keys"):
            self.app_module.Ps5KbmApp._save_stick_keys(app, {"up": ["w"]})
        app._reload_mappings.assert_called_once_with()
        self.assertEqual(mode.keyboard_sticks, {"up": ["w"]})


if __name__ == "__main__":
    unittest.main()
