"""字体缓存单测：同参数只创建一次（这是界面死锁的根因之一，见排查文档）。"""

from __future__ import annotations

import unittest
from unittest import mock

from ps5kbm import ui_widgets


class _FakeFont:
    """替身：不碰 Tcl，只记下创建参数。"""

    created: list[tuple] = []

    def __init__(self, family=None, size=None, weight=None, **_kwargs) -> None:
        type(self).created.append((family, size, weight))

    def __del__(self) -> None:  # 真 CTkFont 的析构会调 Tcl，这里不需要
        pass


class FontCacheTests(unittest.TestCase):
    def setUp(self) -> None:
        ui_widgets._FONT_CACHE.clear()
        _FakeFont.created = []
        self._patch = mock.patch.object(ui_widgets.ctk, "CTkFont", _FakeFont)
        self._patch.start()

    def tearDown(self) -> None:
        self._patch.stop()
        ui_widgets._FONT_CACHE.clear()

    def test_same_args_return_same_object(self):
        first = ui_widgets.font(12)
        second = ui_widgets.font(12)
        self.assertIs(first, second)
        self.assertEqual(len(_FakeFont.created), 1)

    def test_bold_and_mono_are_distinct(self):
        normal = ui_widgets.font(12)
        bold = ui_widgets.font(12, bold=True)
        mono = ui_widgets.font(12, mono=True)
        self.assertEqual(len({id(normal), id(bold), id(mono)}), 3)
        self.assertEqual(len(_FakeFont.created), 3)

    def test_size_and_family_passed_through(self):
        from ps5kbm import theme as T

        ui_widgets.font(T.XS, mono=True)
        self.assertEqual(
            _FakeFont.created[0],
            (T.FONT_MONO, T.XS, "normal"),
        )
        ui_widgets.font(T.SM, bold=True)
        self.assertEqual(_FakeFont.created[1], (T.FONT_FAMILY, T.SM, "bold"))

    def test_cache_survives_many_calls(self):
        for _ in range(50):
            ui_widgets.font(14, bold=True)
        self.assertEqual(len(_FakeFont.created), 1)


if __name__ == "__main__":
    unittest.main()
