from pathlib import Path
from threading import Event, Thread

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QMessageBox,
    QProgressBar,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
)

from .color import gamut_projection, neutral_lightness
from .i18n import tr
from .jobs import Cancelled
from .printdialog import PrintDialog as PrintDialog
from .profiles import ColorError, read_profile, system_icc_directory
from .widgets import GamutPlot, Plot, button, label


def choose_profile(parent, directory=None):
    path, _ = QFileDialog.getOpenFileName(parent, tr("Open ICC profile"), str(directory or system_icc_directory()),
                                          f'{tr("ICC profiles")} (*.icc *.icm *.ICC *.ICM);;{tr("All files")} (*)')
    if path:
        file = Path(path)
        return file, read_profile(file.read_bytes())
    return None


class ProfileDialog(QDialog):
    def __init__(self, parent, choices):
        super().__init__(parent)
        self.setWindowTitle(tr("ICC viewer"))
        self.resize(550, 630)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.choices = QComboBox()
        for title, profile in choices:
            self.choices.addItem(title, profile)
        row.addWidget(self.choices, 1)
        row.addWidget(button(tr("Open ICC…"), self.browse))
        layout.addLayout(row)
        self.title = label("", "heading")
        self.title.setWordWrap(True)
        self.details = label("", "muted")
        self.details.setWordWrap(True)
        layout.addWidget(self.title)
        layout.addWidget(self.details)
        self.charts = QTabWidget()
        self.gamut = GamutPlot()
        self.plot = Plot()
        self.charts.addTab(self.gamut, tr("Gamut projection"))
        self.charts.addTab(self.plot, tr("Grayscale lightness L*"))
        self.charts.currentChanged.connect(self.chart_caption)
        layout.addWidget(self.charts)
        self.caption = label("", "muted")
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        self.tags = QTableWidget(0, 3)
        self.tags.setHorizontalHeaderLabels([tr("ICC tag"), tr("Data type"), tr("Bytes")])
        self.tags.verticalHeader().hide()
        self.tags.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.tags.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.tags, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.choices.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def browse(self):
        try:
            choice = choose_profile(self)
            if choice:
                file, profile = choice
                self.choices.addItem(file.name, profile)
                self.choices.setCurrentIndex(self.choices.count() - 1)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, tr("Could not read ICC profile"), str(exc))

    def refresh(self):
        profile = self.choices.currentData()
        classes = {"mntr": tr("Display"), "prtr": tr("Output"), "scnr": tr("Input"), "spac": tr("Color space"),
                   "link": tr("Device link"), "abst": tr("Abstract"), "nmcl": tr("Named color")}
        self.title.setText(profile.name)
        kind = classes.get(profile.device_class, profile.device_class)
        self.details.setText(tr(
            "ICC v{version}  ·  {kind} ({device_class})  ·  {space} → {pcs} PCS  ·  Tags: {count}",
            version=profile.version, kind=kind, device_class=profile.device_class, space=profile.space,
            pcs=profile.pcs, count=len(profile.tags)))
        self.chart_notes = []
        try:
            self.gamut.samples = gamut_projection(profile)
            self.chart_notes.append(tr(
                "The D50 CIELAB a* and b* axes run from −128 to 127. Samples from all lightness levels are overlaid."))
        except ColorError as exc:
            self.gamut.samples = []
            self.chart_notes.append(str(exc))
        self.gamut.update()
        try:
            samples = neutral_lightness(profile)
            self.plot.set_points((i / 255, y / 100) for i, y in enumerate(samples))
            axis = tr("K 100% → 0% (CMY at 0)") if profile.space == "CMYK" else tr("Device gray 0 → 255")
            self.chart_notes.append(tr("Horizontal: {axis}. Vertical: PCS lightness from 0 to 100.", axis=axis))
        except ColorError as exc:
            self.plot.set_points([])
            self.chart_notes.append(str(exc))
        self.chart_caption()
        self.tags.setRowCount(len(profile.tags))
        for row, tag in enumerate(profile.tags):
            for col, value in enumerate((tag.name, tag.kind, str(tag.size))):
                self.tags.setItem(row, col, QTableWidgetItem(value))

    def chart_caption(self):
        self.caption.setText(self.chart_notes[self.charts.currentIndex()])


class JobDialog(QDialog):
    updated = Signal(int, int, str)
    completed = Signal(object, object)

    def __init__(self, parent, title, action):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(400)
        self.cancelled = Event()
        self.value = self.error = None
        layout = QVBoxLayout(self)
        self.note = label(tr("Preparing…"))
        layout.addWidget(self.note)
        self.bar = QProgressBar()
        layout.addWidget(self.bar)
        self.cancel_button = button(tr("Cancel"), self.reject)
        layout.addWidget(self.cancel_button, alignment=Qt.AlignmentFlag.AlignRight)
        self.updated.connect(self.update_progress)
        self.completed.connect(self.finish_job)

        def progress(index, total, message):
            if self.cancelled.is_set():
                raise Cancelled()
            self.updated.emit(index, total, message)

        def run():
            try:
                result = action(progress)
            except Exception as exc:
                self.completed.emit(None, exc)
            else:
                self.completed.emit(result, None)

        self.thread = Thread(target=run, name="ColorfulPrint job")

    def run(self):
        self.thread.start()
        self.exec()
        self.thread.join()
        if self.error:
            raise self.error
        return self.value

    @Slot(int, int, str)
    def update_progress(self, index, total, message):
        self.bar.setRange(0, total)
        self.bar.setValue(index)
        self.note.setText(message)

    @Slot(object, object)
    def finish_job(self, value, error):
        self.value, self.error = value, error
        self.accept()

    def reject(self):
        self.cancelled.set()
        self.cancel_button.setEnabled(False)
        self.note.setText(tr("Finishing the current step…"))
