"""界面线程卡死看门狗：界面卡住超过阈值就把**所有线程的 Python 栈**写进文件。

为什么需要：
    2026-12-02 一天里出现三次「未响应」（Windows 事件日志 AppHangB1：10:44、16:27、19:16），
    都是捕获中挂了一段时间之后。日志能证明**热键线程还活着、界面线程已经不干活**——
    按 F8 时热键线程记下了「捕获模式：关」，而界面线程那条 `capture = False` 再也没出现。
    事后没有栈，只能靠猜；这个模块就是让下一次卡死留下现场。

怎么判断卡死：
    界面线程每 250ms 调一次 `beat()`；看门狗线程每 0.5s 看一眼「上次心跳距今多久」。
    超过 `stall_seconds`（默认 3 秒）就判定卡死，写一份全线程栈。

为什么看门狗线程能工作：
    界面线程卡在 ctypes 调用里时 GIL 是释放的，看门狗线程能正常跑；
    如果连看门狗都跑不了，那说明是 GIL 级死锁（另一种病），文件里会只有上一次的头。

写文件的格式：
    每次卡死写一份「时间 + 状态 + 全线程栈」；同一次卡死最多写 `max_dumps` 份
    （间隔 `dump_interval_s`），避免界面卡死十分钟把日志刷到几百 MB。

线程安全：
    `beat()` 与 `state()` 都在界面线程调用；`state()` 只允许读普通属性，
    **绝不能碰 Tk**（它在看门狗线程里执行）。
"""

from __future__ import annotations

import faulthandler
import logging
import os
import threading
import time

_LOGGER = logging.getLogger(__name__)

DEFAULT_STALL_SECONDS = 3.0
DEFAULT_POLL_SECONDS = 0.5
DEFAULT_DUMP_INTERVAL_S = 5.0
DEFAULT_MAX_DUMPS = 6


class UiStallWatchdog:
    """盯界面线程心跳；卡住就落一份全线程栈。"""

    def __init__(
        self,
        path: str,
        stall_seconds: float = DEFAULT_STALL_SECONDS,
        poll_seconds: float = DEFAULT_POLL_SECONDS,
        dump_interval_s: float = DEFAULT_DUMP_INTERVAL_S,
        max_dumps: int = DEFAULT_MAX_DUMPS,
        state=None,
        clock=time.monotonic,
        dump_traceback=None,
    ) -> None:
        self._path = path
        self._stall_seconds = float(stall_seconds)
        self._poll_seconds = float(poll_seconds)
        self._dump_interval = float(dump_interval_s)
        self._max_dumps = int(max_dumps)
        self._state = state
        self._clock = clock
        self._dump_traceback = dump_traceback or self._default_dump
        self._last_beat = self._clock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        # 同一次卡死里已经写了几份、最后一次写的时刻
        self._dumps_in_stall = 0
        self._last_dump_at = 0.0

    # ------------------------------------------------------------ 生命周期
    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="ui-stall-watchdog", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.5)

    # ------------------------------------------------------------ 心跳
    def beat(self) -> None:
        """界面线程报一次「我还活着」。"""
        with self._lock:
            self._last_beat = self._clock()
            if self._dumps_in_stall:
                # 恢复过来了：下一次卡死重新计数
                _LOGGER.info("界面线程已恢复（卡死时写过 %d 份栈）", self._dumps_in_stall)
                self._dumps_in_stall = 0

    def last_gap(self) -> float:
        """上次心跳距今多少秒（界面线程自己用来发现「刚才卡了多久」）。"""
        with self._lock:
            return self._clock() - self._last_beat

    # ------------------------------------------------------------ 内部
    def _run(self) -> None:
        while not self._stop_event.wait(self._poll_seconds):
            self.check_once()

    def check_once(self) -> bool:
        """检查一次；真的写了栈返回 True（单测直接调这个，不用起线程）。"""
        with self._lock:
            gap = self._clock() - self._last_beat
            if gap < self._stall_seconds:
                return False
            if self._dumps_in_stall >= self._max_dumps:
                return False
            now = self._clock()
            if self._dumps_in_stall and now - self._last_dump_at < self._dump_interval:
                return False
            self._dumps_in_stall += 1
            self._last_dump_at = now
            sequence = self._dumps_in_stall
        return self._write_dump(gap, sequence)

    def _write_dump(self, gap: float, sequence: int) -> bool:
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        lines = [
            "=" * 72,
            f"[{stamp}] 界面线程已 {gap:.1f} 秒没有心跳（第 {sequence} 份）",
            f"状态：{self._describe_state()}",
            "=" * 72,
        ]
        try:
            parent = os.path.dirname(self._path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            with open(self._path, "a", encoding="utf-8", buffering=1) as handle:
                handle.write("\n".join(lines) + "\n")
                try:
                    self._dump_traceback(handle)
                except Exception as exc:  # noqa: BLE001 - 打栈失败也要留下头
                    handle.write(f"（打线程栈失败：{type(exc).__name__}: {exc}）\n")
                handle.flush()
        except OSError as exc:
            _LOGGER.warning("界面卡死栈写入失败：%s", exc)
            return False
        _LOGGER.warning(
            "界面线程已 %.1f 秒无响应（第 %d 份栈）；线程栈写入 %s",
            gap,
            sequence,
            self._path,
        )
        return True

    @staticmethod
    def _default_dump(handle) -> None:
        faulthandler.dump_traceback(file=handle, all_threads=True)

    def _describe_state(self) -> str:
        if self._state is None:
            return "（未提供）"
        try:
            return str(self._state())
        except Exception as exc:  # noqa: BLE001 - 状态描述失败不能影响打栈
            return f"（状态读取失败：{type(exc).__name__}: {exc}）"
