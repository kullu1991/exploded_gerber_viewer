import os
import sys

# Must be set before qtpy/__init__.py runs so it selects PyQt6
os.environ["QT_API"] = "pyqt6"
os.environ["FORCE_QT_API"] = "1"

# Render worker processes (multiprocessing children of the frozen exe) only
# rasterise Gerbers: keep their math libraries single-threaded and don't load
# Qt into them.
if "--multiprocessing-fork" in sys.argv:
    for _k in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
               "NUMEXPR_NUM_THREADS"):
        os.environ[_k] = "1"
else:
    # Pre-load PyQt6 core modules so qtpy's sys.modules check succeeds
    # even if the packaging.version import fails for any reason.
    try:
        import PyQt6.QtCore   # noqa: F401
        import PyQt6.QtGui    # noqa: F401
        import PyQt6.QtWidgets  # noqa: F401
    except Exception:
        pass
