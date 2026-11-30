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
    path, _ = QFileDialog.getOpenFileName(parent, tr("打开 ICC 配置文件"), str(directory or system_icc_directory()),
                                          f'{tr("ICC 配置文件")} (*.icc *.icm *.ICC *.ICM);;{tr("所有文件")} (*)')
    if path:
        file = Path(path)
        return file, read_profile(file.read_bytes())
    return None


class ProfileDialog(QDialog):
    def __init__(self, parent, choices):
        super().__init__(parent)
        self.setWindowTitle(tr("ICC 查看器"))
        self.resize(550, 630)
        layout = QVBoxLayout(self)
        row = QHBoxLayout()
        self.choices = QComboBox()
        for title, profile in choices:
            self.choices.addItem(title, profile)
        row.addWidget(self.choices, 1)
        row.addWidget(button(tr("打开 ICC…"), self.browse))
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
        self.charts.addTab(self.gamut, tr("色域投影"))
        self.charts.addTab(self.plot, tr("灰阶明度 L*"))
        self.charts.currentChanged.connect(self.chart_caption)
        layout.addWidget(self.charts)
        self.caption = label("", "muted")
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)
        self.tags = QTableWidget(0, 3)
        self.tags.setHorizontalHeaderLabels([tr("ICC 标签"), tr("数据类型"), tr("字节数")])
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
            QMessageBox.warning(self, tr("无法读取 ICC"), str(exc))

    def refresh(self):
        profile = self.choices.currentData()
        classes = {"mntr": tr("显示"), "prtr": tr("输出"), "scnr": tr("输入"), "spac": tr("色彩空间"),
                   "link": tr("设备链接"), "abst": tr("抽象"), "nmcl": tr("专色")}
        self.title.setText(profile.name)
        kind = classes.get(profile.device_class, profile.device_class)
        self.details.setText(tr(
            "ICC v{version}  ·  {kind} ({device_class})  ·  {space} → {pcs} PCS  ·  {count} 个标签",
            version=profile.version, kind=kind, device_class=profile.device_class, space=profile.space,
            pcs=profile.pcs, count=len(profile.tags)))
        self.chart_notes = []
        try:
            self.gamut.samples = gamut_projection(profile)
            self.chart_notes.append(tr("坐标轴显示 D50 CIELAB a*、b* 的 −128 至 127 区间。各明度的采样点叠加显示。"))
        except ColorError as exc:
            self.gamut.samples = []
            self.chart_notes.append(str(exc))
        self.gamut.update()
        try:
            samples = neutral_lightness(profile)
            self.plot.set_points((i / 255, y / 100) for i, y in enumerate(samples))
            axis = tr("K 100% → 0%（CMY 为 0）") if profile.space == "CMYK" else tr("设备灰阶 0 → 255")
            self.chart_notes.append(tr("横轴为{axis}，纵轴为 PCS 明度 0 → 100。", axis=axis))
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
        self.note = label(tr("准备中…"))
        layout.addWidget(self.note)
        self.bar = QProgressBar()
        layout.addWidget(self.bar)
        self.cancel_button = button(tr("取消"), self.reject)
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
        self.note.setText(tr("正在结束当前步骤…"))
