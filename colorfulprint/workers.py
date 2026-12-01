from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QImage

from .color import Recipe, load_image, render_preview
from .i18n import error_text
from .profiles import Profile
from .widgets import as_qimage


class WorkQueue(QObject):
    """Drop obsolete results when the user switches image, settings or printer."""
    delivered = Signal(object, object, object)
    _finished = Signal(int, object, object, object)

    def __init__(self, parent=None, threads=1):
        super().__init__(parent)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(threads)
        self.generation = 0
        self._finished.connect(self._deliver, Qt.ConnectionType.QueuedConnection)

    def clear(self):
        self.generation += 1
        self.pool.clear()

    def submit(self, key, fn, *args):
        generation = self.generation

        def compute():
            try:
                value, error = fn(*args), ""
            except Exception as exc:
                value, error = None, error_text(exc)
            self._finished.emit(generation, key, value, error)

        self.pool.start(compute)

    @Slot(int, object, object, object)
    def _deliver(self, generation, key, value, error):
        if generation == self.generation:
            self.delivered.emit(key, value, error)

    def stop(self):
        self.clear()
        self.pool.waitForDone()


@dataclass
class Preview:
    image: QImage
    original_size: tuple[int, int]
    source: Profile
    embedded: bool


def _read_sample(path, fallback, edge, file_version):
    # file_version keys the cache on the current file's timestamp and byte length.
    return load_image(path, fallback, edge)


_thumbnail_source = lru_cache(maxsize=96)(_read_sample)
_detail_source = lru_cache(maxsize=3)(_read_sample)


def make_preview(path: Path, recipe: Recipe, display: Profile, proof: bool, edge: int | None) -> Preview:
    if edge is None:
        source = load_image(path, recipe.fallback)
    else:
        stat = path.stat()
        cached = _thumbnail_source if edge <= 128 else _detail_source
        source = cached(path, recipe.fallback, edge, (stat.st_mtime_ns, stat.st_size))
    image = render_preview(source, recipe, display, proof)
    return Preview(as_qimage(image), source.size, source.profile, source.embedded)
