"""背景工作執行緒

所有耗時工作 探測 縮圖 分析 辨識 都走 QThreadPool
GUI 執行緒永不阻塞 支援進度回報與取消
"""
from __future__ import annotations

import inspect
import threading
import traceback

from PySide6.QtCore import QObject, QRunnable, Signal


class WorkerSignals(QObject):
    result = Signal(object)
    error = Signal(str)
    progress = Signal(int, str)
    finished = Signal()


class FunctionWorker(QRunnable):
    """在背景執行任意函式

    若函式接受 progress_callback 或 cancel_event 參數會自動傳入
    progress_callback(percent:int, message:str)
    cancel_event 為 threading.Event 函式應定期檢查 is_set()
    """

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self.fn = fn
        self.args = args
        self.kwargs = kwargs
        self.signals = WorkerSignals()
        self.cancel_event = threading.Event()
        # 由呼叫端持有參照直到 finished 避免訊號物件在發送途中被回收
        self.setAutoDelete(False)

    def cancel(self) -> None:
        self.cancel_event.set()

    @property
    def cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def _emit_progress(self, percent, message=""):
        try:
            self.signals.progress.emit(max(0, min(100, int(percent))), str(message))
        except Exception:
            pass

    def run(self) -> None:
        try:
            kwargs = dict(self.kwargs)
            try:
                params = inspect.signature(self.fn).parameters
                accepts_kwargs = any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values()
                )
            except (TypeError, ValueError):
                params, accepts_kwargs = {}, False
            if "progress_callback" in params and "progress_callback" not in kwargs:
                kwargs["progress_callback"] = self._emit_progress
            if "cancel_event" in params and "cancel_event" not in kwargs:
                kwargs["cancel_event"] = self.cancel_event
            if accepts_kwargs:
                kwargs.setdefault("progress_callback", self._emit_progress)
                kwargs.setdefault("cancel_event", self.cancel_event)
            result = self.fn(*self.args, **kwargs)
            if not self.cancel_event.is_set():
                self.signals.result.emit(result)
        except Exception as exc:  # noqa: BLE001 錯誤一律回報 GUI 不讓執行緒崩潰
            traceback.print_exc()
            self.signals.error.emit(str(exc) or exc.__class__.__name__)
        finally:
            try:
                self.signals.finished.emit()
            except RuntimeError:
                pass


# 具名工廠 讓呼叫端意圖清楚 實作皆為 FunctionWorker
def probe_worker(fn, *args, **kwargs) -> FunctionWorker:
    return FunctionWorker(fn, *args, **kwargs)


def thumbnail_worker(fn, *args, **kwargs) -> FunctionWorker:
    return FunctionWorker(fn, *args, **kwargs)


def analysis_worker(fn, *args, **kwargs) -> FunctionWorker:
    return FunctionWorker(fn, *args, **kwargs)


def transcribe_worker(fn, *args, **kwargs) -> FunctionWorker:
    return FunctionWorker(fn, *args, **kwargs)
