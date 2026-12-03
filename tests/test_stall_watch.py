"""界面卡死看门狗的单测：阈值、限流、恢复、状态描述、写入失败。"""

from __future__ import annotations

import os
import tempfile
import unittest

from ps5kbm import stall_watch


class _FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class UiStallWatchdogTests(unittest.TestCase):
    def _make(self, **kwargs) -> tuple["stall_watch.UiStallWatchdog", _FakeClock, list[str]]:
        base = os.path.join(os.path.dirname(__file__), "_tmp")
        os.makedirs(base, exist_ok=True)
        tmp = tempfile.mkdtemp(prefix="stall-", dir=base)
        path = os.path.join(tmp, "ui-stall.log")
        clock = _FakeClock()
        dumps: list[str] = []

        def fake_dump(handle) -> None:
            dumps.append("dump")
            handle.write("（假的线程栈）\n")

        watchdog = stall_watch.UiStallWatchdog(
            path,
            clock=clock,
            dump_traceback=fake_dump,
            **kwargs,
        )
        return watchdog, clock, dumps

    def test_no_dump_before_threshold(self) -> None:
        watchdog, clock, dumps = self._make(stall_seconds=3.0)
        clock.advance(2.9)
        self.assertFalse(watchdog.check_once())
        self.assertEqual(dumps, [])

    def test_dump_at_threshold(self) -> None:
        watchdog, clock, dumps = self._make(stall_seconds=3.0)
        clock.advance(3.2)
        self.assertTrue(watchdog.check_once())
        self.assertEqual(len(dumps), 1)
        with open(watchdog._path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("3.2 秒没有心跳", text)
        self.assertIn("第 1 份", text)
        self.assertIn("假的线程栈", text)

    def test_dump_interval_limits_repeats(self) -> None:
        watchdog, clock, dumps = self._make(
            stall_seconds=3.0, dump_interval_s=5.0, max_dumps=3
        )
        clock.advance(3.1)
        self.assertTrue(watchdog.check_once())
        clock.advance(1.0)  # 还没到 5 秒间隔
        self.assertFalse(watchdog.check_once())
        clock.advance(5.0)
        self.assertTrue(watchdog.check_once())
        self.assertEqual(len(dumps), 2)

    def test_max_dumps_per_stall(self) -> None:
        watchdog, clock, dumps = self._make(
            stall_seconds=1.0, dump_interval_s=0.1, max_dumps=2
        )
        for _ in range(6):
            clock.advance(1.0)
            watchdog.check_once()
        self.assertEqual(len(dumps), 2)

    def test_beat_resets_stall_counter(self) -> None:
        watchdog, clock, dumps = self._make(
            stall_seconds=1.0, dump_interval_s=0.1, max_dumps=2
        )
        clock.advance(1.5)
        watchdog.check_once()
        watchdog.beat()  # 界面又活了
        clock.advance(1.5)  # 新的卡死
        self.assertTrue(watchdog.check_once())
        self.assertEqual(len(dumps), 2)

    def test_state_in_header(self) -> None:
        watchdog, clock, _dumps = self._make(
            stall_seconds=1.0, state=lambda: "捕获中 · 已连接 · 模式 driving"
        )
        clock.advance(2.0)
        watchdog.check_once()
        with open(watchdog._path, encoding="utf-8") as handle:
            text = handle.read()
        self.assertIn("捕获中 · 已连接 · 模式 driving", text)

    def test_state_error_still_writes_dump(self) -> None:
        def broken() -> str:
            raise RuntimeError("读不到状态")

        watchdog, clock, dumps = self._make(stall_seconds=1.0, state=broken)
        clock.advance(2.0)
        self.assertTrue(watchdog.check_once())
        self.assertEqual(len(dumps), 1)
        with open(watchdog._path, encoding="utf-8") as handle:
            self.assertIn("读不到状态", handle.read())

    def test_write_failure_does_not_raise(self) -> None:
        clock = _FakeClock()
        watchdog = stall_watch.UiStallWatchdog(
            os.path.join("Z:", "nope", "ui-stall.log"),
            stall_seconds=1.0,
            clock=clock,
            dump_traceback=lambda handle: None,
        )
        clock.advance(2.0)
        self.assertFalse(watchdog.check_once())

    def test_last_gap_reports_elapsed(self) -> None:
        watchdog, clock, _dumps = self._make()
        clock.advance(1.25)
        self.assertAlmostEqual(watchdog.last_gap(), 1.25, places=3)


if __name__ == "__main__":
    unittest.main()
