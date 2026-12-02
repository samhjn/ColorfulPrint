from functools import partial

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGraphicsScene,
    QGraphicsView,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .i18n import tr

STYLE = """
QWidget { color: #202c2a; font-size: 13px; }
QMainWindow, QDialog, QWidget#panel { background: #f8f9f7; }
QFrame#header, QWidget#panel { background: #fafbf9; }
QFrame#header { border-bottom: 1px solid #d5dcd6; }
QLabel#brand { font-size: 23px; font-weight: 700; }
QLabel#heading { font-size: 16px; font-weight: 650; }
QLabel#field { color: #53635e; font-size: 12px; }
QLabel#muted { color: #62716a; }
QLabel#error { color: #a13529; }
QPushButton, QComboBox, QSpinBox, QDoubleSpinBox {
    background: #fff; border: 1px solid #cbd3cd; border-radius: 5px; padding: 5px 9px; min-height: 19px;
}
QPushButton:hover { background: #ecf2ec; border-color: #839b8b; }
QPushButton:pressed, QPushButton:checked { background: #dbeae0; color: #194e3c; border-color: #779a86; }
QPushButton#primary { background: #245e49; border-color: #245e49; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #174a37; }
QPushButton:disabled, QPushButton#primary:disabled { background: #eff1ee; color: #8b978f; border-color: #dbe0da; }
QPushButton#small { padding: 3px 7px; min-height: 16px; }
QListWidget { background: #fafbf9; border: none; outline: 0; }
QListWidget::item { border-bottom: 1px solid #e3e8e2; padding: 5px 1px; }
QListWidget::item:selected { background: #dcece2; color: #133e2c; }
QComboBox { padding-right: 21px; }
QCheckBox { spacing: 7px; }
QSlider::groove:horizontal { background: #cfd7d0; height: 3px; border-radius: 1px; }
QSlider::handle:horizontal { width: 12px; margin: -5px 0; background: #2b674e; border-radius: 6px; }
QSplitter::handle { background: #d7ddd7; }
QScrollArea { border: 0; }
QProgressBar { border: 1px solid #cbd3cd; border-radius: 4px; text-align: center; }
QProgressBar::chunk { background: #8ab69b; }
QStatusBar { background: #eff2ed; color: #41514a; }
QTableWidget { background: white; gridline-color: #e4e9e3; border: 1px solid #d4ddd5; }
QHeaderView::section { background: #eaf0ea; padding: 4px; border: 0; }
QToolTip { color: #fff; background: #24342d; }
"""


def label(text, style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(style)
    return widget


def button(text, callback, style=""):
    widget = QPushButton(text)
    widget.setObjectName(style)
    widget.clicked.connect(callback)
    return widget


class TextBindings:
    """Reapply static widget labels in place when the user switches languages."""

    def __init__(self):
        self.entries = []

    def bind(self, setter, source):
        self.entries.append((setter, source))
        setter(tr(source))

    def refresh(self):
        for setter, source in self.entries:
            setter(tr(source))

    def label(self, source, style=""):
        widget = label("", style)
        self.bind(widget.setText, source)
        return widget

    def button(self, source, callback, style=""):
        widget = button("", callback, style)
        self.bind(widget.setText, source)
        return widget

    def item(self, combo, source, data):
        combo.addItem("", data)
        self.bind(partial(combo.setItemText, combo.count() - 1), source)


def rule():
    line = QFrame()
    line.setFrameShape(QFrame.Shape.HLine)
    line.setStyleSheet("color: #d5dcd5")
    return line


def app_icon() -> QIcon:
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#245e49"))
    p.drawRoundedRect(QRectF(1, 1, 62, 62), 14, 14)
    for x, y, color in [(12, 15, "#83c8bc"), (21, 23, "#e6bc8f"), (30, 31, "#f4f1dc")]:
        p.setBrush(QColor(color))
        p.drawRoundedRect(QRectF(x, y, 22, 20), 2, 2)
    p.end()
    return QIcon(pix)


def as_qimage(image) -> QImage:
    data = image.tobytes("raw", "RGB")
    return QImage(data, image.width, image.height, image.width * 3, QImage.Format.Format_RGB888).copy()


class Plot(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.points = []
        self.handles = False
        self.setMinimumHeight(82)

    def set_points(self, points, handles=False):
        self.points = list(points)
        self.handles = handles
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(self.rect()).adjusted(5, 5, -5, -5)
        p.fillRect(box, QColor("#f0f4ef"))
        p.setPen(QPen(QColor("#ced8cf"), 1))
        for step in range(5):
            x = box.left() + box.width() * step / 4
            y = box.top() + box.height() * step / 4
            p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        p.setPen(QPen(QColor("#9eaea0"), 1, Qt.PenStyle.DashLine))
        p.drawLine(box.bottomLeft(), box.topRight())
        coords = [QPointF(box.left() + x * box.width(), box.bottom() - y * box.height())
                  for x, y in self.points]
        if coords:
            path = QPainterPath(coords[0])
            for point in coords[1:]:
                path.lineTo(point)
            p.setPen(QPen(QColor("#206348"), 2))
            p.drawPath(path)
            if self.handles:
                p.setBrush(QColor("#fff"))
                for point in coords[1:-1]:
                    p.drawEllipse(point, 3.5, 3.5)
        p.end()


class GamutPlot(QWidget):
    def __init__(self):
        super().__init__()
        self.samples = []
        self.setMinimumHeight(165)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        side = max(1, min(self.width() - 60, self.height() - 26))
        box = QRectF((self.width() - side) / 2, 14, side, side)
        p.fillRect(box, QColor("#f1f4ef"))
        p.setPen(QPen(QColor("#cad3cb"), 1))
        for i in range(5):
            x = box.left() + i * side / 4
            y = box.top() + i * side / 4
            p.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            p.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
        p.setPen(Qt.PenStyle.NoPen)
        for a, b, color in self.samples:
            center = QPointF(box.left() + (a + 128) * side / 255, box.bottom() - (b + 128) * side / 255)
            p.setBrush(QColor(*color))
            p.drawEllipse(center, 2.2, 2.2)
        p.setPen(QColor("#45574a"))
        p.drawText(QPointF(box.right() + 4, box.center().y()), "a*")
        p.drawText(QPointF(box.center().x() + 3, box.top() - 2), "b*")
        p.end()


class ImageView(QGraphicsView):
    def __init__(self):
        super().__init__()
        self.canvas = QGraphicsScene(self)
        self.setScene(self.canvas)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setBackgroundBrush(QColor("#303332"))
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setAcceptDrops(False)
        self.viewport().setAcceptDrops(False)
        self.fit = True

    def set_image(self, image: QImage):
        self.canvas.clear()
        item = self.canvas.addPixmap(QPixmap.fromImage(image))
        item.setTransformationMode(Qt.TransformationMode.SmoothTransformation)
        self.canvas.setSceneRect(item.boundingRect())
        self.apply_zoom()

    def apply_zoom(self):
        if self.canvas.items():
            self.resetTransform()
            if self.fit:
                self.fitInView(self.canvas.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)
            else:
                scale = 1 / self.devicePixelRatioF()
                self.scale(scale, scale)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.fit:
            self.apply_zoom()


class EmptyView(QWidget):
    openRequested = Signal()

    def __init__(self, texts):
        super().__init__()
        self.setObjectName("empty")
        self.setStyleSheet(
            "QWidget#empty {background:#303332;} QLabel {color:#e8eee8; background:transparent;}"
            "QLabel#formats {color:#b8c3bc;font-size:12px;}"
        )
        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title = texts.label("Drop images here", "heading")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(title)
        types = label("JPEG  ·  PNG  ·  TIFF  ·  WebP  ·  BMP", "formats")
        types.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(types)
        layout.addSpacing(8)
        layout.addWidget(texts.button("Choose images…", self.openRequested.emit), alignment=Qt.AlignmentFlag.AlignCenter)
