"""Parallel Gerber rasterisation.

pygerber is pure Python, so threads can't render layers in parallel (GIL).
A pool of worker *processes* can: every layer renders at the same time and
a whole board takes about as long as its slowest layer.

The pool is created once and warmed up in the background at start-up, so
the import cost of pygerber in each worker is paid before the user opens a
file. Nothing in this module (or in what workers import) touches Qt.
"""

import logging
import os
from concurrent.futures import ProcessPoolExecutor, Future
from typing import Iterable, List, Optional, Sequence

from .layer_config import LayerInfo, LayerType

log = logging.getLogger(__name__)

_pool: Optional[ProcessPoolExecutor] = None


# Each worker is a full Python process; more than this costs memory without
# making a board render noticeably faster (boards rarely have > 8 big layers).
_MAX_WORKERS = 8

# Math-library thread pools inside each worker. Left alone, numpy's OpenBLAS
# starts one thread (with its own buffers) per CPU core in *every* worker —
# 8 workers x 20 cores = 160 threads — and runs out of memory. Workers only
# rasterise, so one thread each is plenty.
_THREAD_ENV = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
               "NUMEXPR_NUM_THREADS", "VECLIB_MAXIMUM_THREADS")


def worker_count() -> int:
    cpus = os.cpu_count() or 2
    return max(1, min(cpus - 1, _MAX_WORKERS))


def _exit_with_parent():
    """End this worker as soon as the app process is gone — also when the app
    is killed or crashes, which skips the normal pool shutdown and would
    otherwise leave the workers running (holding memory and locking files)."""
    import threading
    ppid = os.getppid()

    def watch():
        if os.name == "nt":
            import ctypes
            SYNCHRONIZE, INFINITE = 0x00100000, 0xFFFFFFFF
            k32 = ctypes.windll.kernel32
            h = k32.OpenProcess(SYNCHRONIZE, False, ppid)
            if not h:
                os._exit(0)                   # parent already gone
            k32.WaitForSingleObject(h, INFINITE)
            os._exit(0)
        else:
            import time
            while os.getppid() == ppid:
                time.sleep(2)
            os._exit(0)

    threading.Thread(target=watch, name="parent-watch", daemon=True).start()


def _init_worker():
    # Runs first in each new worker, before anything imports numpy, so the
    # math libraries start with a single thread.
    for k in _THREAD_ENV:
        os.environ[k] = "1"
    _exit_with_parent()
    # Quiet, and pay the pygerber import once per worker.
    logging.getLogger().setLevel(logging.ERROR)
    try:
        import pygerber.gerberx3.api  # noqa: F401
    except Exception:
        pass


def _warm(_: int) -> int:
    return os.getpid()


def get_pool() -> Optional[ProcessPoolExecutor]:
    """Shared pool, or None if worker processes can't be started here."""
    global _pool
    if _pool is None:
        try:
            _pool = ProcessPoolExecutor(max_workers=worker_count(),
                                        initializer=_init_worker)
        except Exception as e:   # e.g. restricted environment
            log.warning("Process pool unavailable, rendering serially: %s", e)
            _pool = None

    return _pool


def warm_up():
    """Start every worker now (non-blocking) so the first file opens fast."""
    pool = get_pool()
    if pool is not None:
        for i in range(worker_count()):
            pool.submit(_warm, i)


def shutdown():
    global _pool
    if _pool is not None:
        _pool.shutdown(wait=False, cancel_futures=True)
        _pool = None


def _render_job(info: LayerInfo, dpi: int):
    from .renderer import render_layer
    return render_layer(info, dpi)


def submit_render(infos: Sequence[LayerInfo], dpi: int) -> List[Future]:
    """One future per layer (result: RenderedLayer | None), or [] if there
    is no pool. Results carry a *copy* of the LayerInfo — map back by index."""
    pool = get_pool()
    if pool is None:
        return []
    try:
        return [pool.submit(_render_job, info, dpi) for info in infos]
    except Exception as e:   # broken pool (a worker died): rebuild next time
        log.warning("Process pool failed (%s); rendering serially", e)
        shutdown()
        return []


def render_many(infos: Sequence[LayerInfo], dpi: int) -> list:
    """Render layers in parallel; returns results in input order. Falls back
    to serial rendering in this process when the pool is unavailable."""
    from .renderer import render_layer
    futures = submit_render(infos, dpi)
    if not futures:
        return [render_layer(i, dpi) for i in infos]
    out = []
    for info, f in zip(infos, futures):
        try:
            rl = f.result()
        except Exception as e:
            log.warning("Parallel render failed for %s (%s); retrying here",
                        info.filename, e)
            rl = render_layer(info, dpi)
        if rl is not None:
            rl.info = info
        out.append(rl)
    return out
