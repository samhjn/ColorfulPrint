from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPolygonF, QTransform
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QMessageBox,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .i18n import tr
from .layout import PhotoLayout, PrintSettings, compose
from .printers import backend
from .widgets import button, label
from .workers import WorkQueue, make_preview


def _rect(r):
    return QRectF(r.x, r.y, r.width, r.height)


class SheetView(QWidget):
    panned = Signal(float, float)

    def __init__(self):
        super().__init__()
        self.page = self.area = self.preview = None
        self.photo = PhotoLayout()
        self.fill = False
        self.drag = self.image_key = self.turned_image = None
        self.setMinimumSize(245, 240)
        self.setAccessibleName(tr("Print layout preview"))

    def frame(self):
        if self.preview and self.area:
            return compose(self.preview.original_size, self.area, self.photo, self.fill)
        return None

    def sheet_transform(self):
        scale = min((self.width() - 38) / self.page.width, (self.height() - 38) / self.page.height)
        origin = QPointF((self.width() - scale * self.page.width) / 2,
                         (self.height() - scale * self.page.height) / 2)
        return origin, scale

    def rotated_preview(self, frame):
        image = self.preview.image
        key = (image.cacheKey(), frame.rotation)
        if self.image_key != key:
            self.turned_image = image.transformed(QTransform().rotate(frame.rotation)) if frame.rotation else image
            self.image_key = key
        return self.turned_image

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#404443"))
        if self.page:
            page = self.page
            origin, scale = self.sheet_transform()
            p.translate(origin)
            p.scale(scale, scale)
            sheet = QRectF(0, 0, page.width, page.height)
            p.fillRect(sheet, QColor("#ccd2ce"))
            p.fillRect(_rect(page.printable).intersected(sheet), Qt.GlobalColor.white)
            frame = self.frame()
            if frame:
                image = self.rotated_preview(frame)
                w, h = frame.size
                sx, sy = image.width() / w, image.height() / h
                x0, y0, x1, y1 = frame.pixel_box
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(_rect(frame.dest), image, QRectF(x0 * sx, y0 * sy, (x1 - x0) * sx, (y1 - y0) * sy))
            if self.area:
                p.setPen(QPen(QColor("#718479"), 0, Qt.PenStyle.DashLine))
                p.drawRect(_rect(self.area))
            # This marks the driver's portrait top. Feed order is tray-specific.
            mark = 7 / scale
            edge = page.portrait_top
            if edge:
                center, direction = {"top": (QPointF(page.width / 2, 0), QPointF(0, -1)),
                                     "left": (QPointF(0, page.height / 2), QPointF(-1, 0)),
                                     "right": (QPointF(page.width, page.height / 2), QPointF(1, 0))}[edge]
                base = center + direction * (mark * 1.6)
                side = QPointF(-direction.y(), direction.x()) * mark
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor("#a9e1bd"))
                p.drawPolygon(QPolygonF([center + direction / scale, base + side, base - side]))
        p.end()

    def mousePressEvent(self, event):
        frame = self.frame()
        if event.button() == Qt.MouseButton.LeftButton and self.fill and frame:
            origin, scale = self.sheet_transform()
            if _rect(frame.dest).contains((event.position() - origin) / scale):
                self.drag = (event.position(), self.photo, frame, scale)
                self.setCursor(Qt.CursorShape.ClosedHandCursor)
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.drag:
            start, photo, frame, scale = self.drag
            delta = (event.position() - start) / scale
            self.panned.emit(*frame.pan(photo, delta.x(), delta.y()))
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.drag and event.button() == Qt.MouseButton.LeftButton:
            self.mouseMoveEvent(event)
            self.drag = None
            self.setCursor(Qt.CursorShape.OpenHandCursor if self.fill else Qt.CursorShape.ArrowCursor)
            event.accept()
            return
        super().mouseReleaseEvent(event)


class CropMap(QWidget):
    """Show the full, upright-in-layout photo and move its crop window."""

    def __init__(self, sheet):
        super().__init__()
        self.sheet = sheet
        self.grab_offset = None
        self.setMinimumHeight(80)
        self.setMaximumHeight(180)
        self.setAccessibleName(tr("Original image and crop frame"))

    def boxes(self, frame):
        w, h = frame.size
        scale = min((self.width() - 10) / w, (self.height() - 10) / h)
        image = QRectF((self.width() - w * scale) / 2, (self.height() - h * scale) / 2, w * scale, h * scale)
        x0, y0, x1, y1 = frame.pixel_box
        crop = QRectF(image.x() + x0 * scale, image.y() + y0 * scale, (x1 - x0) * scale, (y1 - y0) * scale)
        return image, crop

    def paintEvent(self, event):
        frame = self.sheet.frame()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("#e4e8e4"))
        if frame:
            image, crop = self.boxes(frame)
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(image, self.sheet.rotated_preview(frame))
            outside = QPainterPath()
            outside.addRect(image)
            outside.addRect(crop)
            p.fillPath(outside, QColor(12, 22, 17, 150))
            p.setPen(QPen(QColor("#e3ffe9"), 2))
            p.drawRect(crop)
        p.end()

    def position_crop(self, point):
        frame = self.sheet.frame()
        if not frame or self.grab_offset is None:
            return
        image, crop = self.boxes(frame)
        top_left = point - self.grab_offset - image.topLeft()

        def position(offset, travel, current):
            return max(0.0, min(1.0, offset / travel)) if travel > 1e-8 else current

        self.sheet.panned.emit(position(top_left.x(), image.width() - crop.width(), self.sheet.photo.anchor_x),
                               position(top_left.y(), image.height() - crop.height(), self.sheet.photo.anchor_y))

    def mousePressEvent(self, event):
        frame = self.sheet.frame()
        if event.button() == Qt.MouseButton.LeftButton and self.sheet.fill and frame:
            image, crop = self.boxes(frame)
            point = event.position()
            if image.contains(point):
                self.grab_offset = point - crop.topLeft() if crop.contains(point) else crop.center() - crop.topLeft()
                self.position_crop(point)
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.grab_offset is not None:
            self.position_crop(event.position())
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.grab_offset is not None:
            self.position_crop(event.position())
            self.grab_offset = None
        else:
            super().mouseReleaseEvent(event)


class PrintDialog(QDialog):
    def __init__(self, parent, paths, recipe, display, photo_layouts=None, previous=None):
        super().__init__(parent)
        self.setWindowTitle(tr("Print settings"))
        self.resize(890, 580)
        self.paths, self.recipe, self.display = paths, recipe, display
        self.photos = [(photo_layouts or {}).get(path, PhotoLayout()) for path in paths]
        self.previous = previous
        self.before_apply = None
        self.normal_margin = 5
        self.printer = self.page = self.output_file = None
        self.geometry_error = self.preview_error = ""
        self.loading = self.syncing = False
        self.device_work = WorkQueue(self)
        self.device_work.delivered.connect(self.device_ready)
        self.page_work = WorkQueue(self)
        self.page_work.delivered.connect(self.geometry_ready)
        self.preview_work = WorkQueue(self)
        self.preview_work.delivered.connect(self.preview_ready)

        outer = QVBoxLayout(self)
        columns = QHBoxLayout()
        left = QVBoxLayout()
        self.sheet = SheetView()
        self.sheet.panned.connect(self.pan)
        left.addWidget(self.sheet, 1)
        self.photo_info = label("", "muted")
        self.photo_info.setWordWrap(True)
        left.addWidget(self.photo_info)
        nav = QHBoxLayout()
        self.images = QComboBox()
        self.images.setAccessibleName(tr("Current photo"))
        self.images.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for i, path in enumerate(paths, 1):
            self.images.addItem(f"{i} / {len(paths)}   {path.name}", path)
        self.prev_btn = button(tr("Previous"), lambda: self.images.setCurrentIndex(self.index - 1), "small")
        self.next_btn = button(tr("Next"), lambda: self.images.setCurrentIndex(self.index + 1), "small")
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.images, 1)
        nav.addWidget(self.next_btn)
        left.addLayout(nav)
        columns.addLayout(left, 3)
        tabs = QTabWidget()
        tabs.setMinimumWidth(320)
        tabs.addTab(self._paper_tab(), tr("Paper and feed"))
        tabs.addTab(self._photo_tab(), tr("Crop each photo"))
        columns.addWidget(tabs, 2)
        outer.addLayout(columns, 1)
        self.notice = label(tr("Finding printers…"), "muted")
        self.notice.setWordWrap(True)
        outer.addWidget(self.notice)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(button(tr("Cancel"), self.reject))
        self.send = button(tr("Print"), self.confirm, "primary")
        self.send.setEnabled(False)
        buttons.addWidget(self.send)
        outer.addLayout(buttons)

        self.devices.currentIndexChanged.connect(self.choose_device)
        for combo in (self.papers, self.orientation, self.medium, self.source):
            combo.currentIndexChanged.connect(self.load_geometry)
        self.borderless.toggled.connect(self.change_borderless)
        self.margin.valueChanged.connect(self.refresh_sheet)
        self.copies.valueChanged.connect(self.refresh_sheet)
        self.images.currentIndexChanged.connect(self.load_preview)
        self.load_preview()
        self.device_work.submit("list", lambda: backend().queues())

    @property
    def index(self):
        return self.images.currentIndex()

    def _paper_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.devices, self.papers, self.medium, self.source = (QComboBox() for _ in range(4))
        for combo in (self.devices, self.papers, self.medium, self.source):
            combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preferences_btn = button(tr("Driver properties…"), self.preferences)
        self.preferences_btn.setEnabled(False)
        self.orientation = QComboBox()
        self.orientation.addItems([tr("Portrait"), tr("Landscape")])
        self.borderless = QCheckBox(tr("Borderless printing"))
        self.margin = QDoubleSpinBox()
        self.margin.setRange(0, 200)
        self.margin.setDecimals(1)
        self.margin.setValue(self.normal_margin)
        self.margin.setSuffix(" mm")
        self.copies = QSpinBox()
        self.copies.setRange(1, 99)
        form.addRow(tr("Printer"), self.devices)
        form.addRow(tr("Paper size"), self.papers)
        form.addRow(tr("Paper source"), self.source)
        form.addRow(tr("Media type"), self.medium)
        form.addRow("", self.preferences_btn)
        form.addRow(tr("Page orientation"), self.orientation)
        form.addRow("", self.borderless)
        form.addRow(tr("Margins"), self.margin)
        form.addRow(tr("Copies of the batch"), self.copies)
        layout.addLayout(form)
        self.edge_info = label("", "muted")
        self.edge_info.setWordWrap(True)
        layout.addWidget(self.edge_info)
        layout.addStretch()
        note = label(tr("Print ICC · {name}\nUse the media and driver quality settings used to create this profile.",
                        name=self.recipe.output().name), "muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        return tab

    def _photo_tab(self):
        tab = QWidget()
        layout = QVBoxLayout(tab)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self.mode, self.rotation = QComboBox(), QComboBox()
        self.mode.addItems([tr("Paper default · Fit"), tr("Fit entire photo"), tr("Fill and crop")])
        for title, angle in ((tr("Auto · Rotate clockwise"), "auto-cw"), (tr("Auto · Rotate counterclockwise"), "auto-ccw"),
                             (tr("Keep original orientation"), 0), (tr("90° clockwise"), 90),
                             (tr("Rotate 180°"), 180), (tr("90° counterclockwise"), 270)):
            self.rotation.addItem(title, angle)
        self.zoom = QSpinBox()
        self.zoom.setRange(100, 400)
        self.zoom.setSingleStep(5)
        self.zoom.setSuffix("%")
        self.anchor_x, self.anchor_y = QDoubleSpinBox(), QDoubleSpinBox()
        for spin in (self.anchor_x, self.anchor_y):
            spin.setRange(0, 100)
            spin.setDecimals(1)
            spin.setSingleStep(1)
            spin.setSuffix("%")
        for title, control in ((tr("Photo layout"), self.mode), (tr("Photo orientation"), self.rotation), (tr("Crop zoom"), self.zoom),
                               (tr("Horizontal position"), self.anchor_x), (tr("Vertical position"), self.anchor_y)):
            form.addRow(title, control)
        layout.addLayout(form)
        hint = label(tr("To adjust a filled photo, drag it on the left or move the crop frame in the original image below."), "muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QHBoxLayout()
        row.addWidget(button(tr("Reset this photo"), self.reset_photo))
        self.apply_btn = button(tr("Apply to all photos"), self.apply_all)
        self.apply_btn.setEnabled(len(self.paths) > 1)
        row.addWidget(self.apply_btn)
        layout.addLayout(row)
        layout.addWidget(label(tr("Original image crop"), "field"))
        self.crop_map = CropMap(self.sheet)
        layout.addWidget(self.crop_map, 1)
        self.mode.currentIndexChanged.connect(lambda i: self.edit_photo(fill=(None, False, True)[i]))
        self.rotation.currentIndexChanged.connect(self.change_rotation)
        self.zoom.valueChanged.connect(lambda v: self.edit_photo(zoom=v / 100))
        self.anchor_x.valueChanged.connect(lambda v: self.edit_photo(anchor_x=v / 100))
        self.anchor_y.valueChanged.connect(lambda v: self.edit_photo(anchor_y=v / 100))
        return tab

    def sync_photo(self):
        photo = self.photos[self.index]
        self.syncing = True
        self.mode.setCurrentIndex(0 if photo.fill is None else 2 if photo.fill else 1)
        turn = photo.rotation if photo.rotation is not None else ("auto-cw" if photo.auto_clockwise else "auto-ccw")
        self.rotation.setCurrentIndex(self.rotation.findData(turn))
        self.zoom.setValue(round(photo.zoom * 100))
        self.anchor_x.setValue(photo.anchor_x * 100)
        self.anchor_y.setValue(photo.anchor_y * 100)
        self.syncing = False

    def change_rotation(self):
        angle = self.rotation.currentData()
        if angle in ("auto-cw", "auto-ccw"):
            self.edit_photo(rotation=None, auto_clockwise=angle == "auto-cw")
        else:
            self.edit_photo(rotation=angle)

    def edit_photo(self, **changes):
        if not self.syncing:
            edited = replace(self.photos[self.index], **changes)
            if self.photos[self.index] != edited:
                self.photos[self.index] = edited
                self.before_apply = None
                self.apply_btn.setText(tr("Apply to all photos"))
                self.refresh_sheet()

    def pan(self, x, y):
        self.edit_photo(anchor_x=x, anchor_y=y)
        self.sync_photo()

    def reset_photo(self):
        self.before_apply = None
        self.apply_btn.setText(tr("Apply to all photos"))
        self.photos[self.index] = PhotoLayout()
        self.sync_photo()
        self.refresh_sheet()

    def apply_all(self):
        if self.before_apply is None:
            self.before_apply = tuple(self.photos)
            self.photos[:] = [self.photos[self.index]] * len(self.paths)
            self.apply_btn.setText(tr("Undo apply to all"))
        else:
            self.photos[:] = self.before_apply
            self.before_apply = None
            self.apply_btn.setText(tr("Apply to all photos"))
            self.sync_photo()
        self.refresh_sheet()

    def load_preview(self):
        self.preview_work.clear()
        self.sheet.drag = self.sheet.preview = None
        self.crop_map.grab_offset = None
        self.preview_error = ""
        self.sync_photo()
        self.prev_btn.setEnabled(self.index > 0)
        self.next_btn.setEnabled(self.index + 1 < len(self.paths))
        self.refresh_sheet()
        path = self.paths[self.index]
        self.preview_work.submit(path, make_preview, path, self.recipe, self.display, True, 900)

    def preview_ready(self, key, result, error):
        self.sheet.preview, self.preview_error = result, str(error)
        self.images.setToolTip(self.preview_error or str(key))
        self.refresh_sheet()

    def choose_device(self):
        self.device_work.clear()
        self.page_work.clear()
        self.printer = self.page = None
        self.geometry_error = ""
        self.preferences_btn.setEnabled(False)
        self.loading = True
        for combo in (self.papers, self.medium, self.source):
            combo.clear()
        self.loading = False
        self.refresh_sheet()
        name = self.devices.currentText()
        if name:
            self.notice.setText(tr("Reading paper sizes and sources…"))
            previous = self.previous[0] if self.previous and self.previous[0].name == name else None
            def read_printer():
                printer = backend().Printer(name)
                if previous and hasattr(printer, "restore_preferences"):
                    printer.restore_preferences(previous)
                return printer
            self.device_work.submit("printer", read_printer)

    def device_ready(self, key, result, error):
        if error:
            self.geometry_error = str(error)
            self.refresh_sheet()
            return
        if key == "list":
            names, default = result
            if not names:
                self.geometry_error = tr("No printers found. Add a print queue and reopen this window.")
                self.refresh_sheet()
                return
            if self.previous and self.previous[0].name in names:
                default = self.previous[0].name
            with QSignalBlocker(self.devices):
                self.devices.addItems(names)
                self.devices.setCurrentIndex(max(0, self.devices.findText(default)))
            self.choose_device()
            return
        self.printer = result
        self.loading = True
        self.preferences_btn.setEnabled(hasattr(result, "preferences"))
        locale = self.locale()
        for paper in result.papers:
            width = locale.toString(float(paper.width), "g", 6)
            height = locale.toString(float(paper.height), "g", 6)
            title = f"{paper.label}  ({width} × {height} mm)"
            self.papers.addItem(title, paper)
            self.papers.setItemData(self.papers.count() - 1, title, Qt.ItemDataRole.ToolTipRole)
        for combo, choices in ((self.medium, result.media_types), (self.source, result.sources)):
            combo.addItem(tr("Use driver settings"), "")
            for value, title in choices:
                combo.addItem(title, value)
            combo.setEnabled(bool(choices))
        saved = self.previous[1] if self.previous and self.previous[0].name == result.name else None
        self.apply_driver_defaults(saved)
        if saved:
            self.borderless.setChecked(saved.borderless)
            self.margin.setValue(saved.margin)
            self.copies.setValue(saved.copies)
        self.loading = False
        if result.papers:
            self.load_geometry()
        else:
            self.geometry_error = tr("This print queue did not report any available paper sizes.")
            self.refresh_sheet()

    def apply_driver_defaults(self, saved=None):
        paper_key = saved.paper.key if saved else self.printer.default_paper
        matching = [i for i in range(self.papers.count()) if self.papers.itemData(i).key == paper_key]
        if matching:
            self.papers.setCurrentIndex(next((i for i in matching if saved and self.papers.itemData(i) == saved.paper),
                                             matching[0]))
        self.orientation.setCurrentIndex(int(saved.landscape if saved else self.printer.default_landscape))
        for combo, value in ((self.source, saved.source if saved else self.printer.default_source),
                             (self.medium, saved.media_type if saved else self.printer.default_medium)):
            combo.setCurrentIndex(max(0, combo.findData(value)))

    def preferences(self):
        try:
            if self.printer.preferences(int(self.winId()), self.settings()):
                self.loading = True
                self.apply_driver_defaults()
                self.loading = False
                self.load_geometry()
        except Exception as exc:
            QMessageBox.warning(self, tr("Printer driver"), str(exc))

    def change_borderless(self, checked):
        if checked:
            self.normal_margin = self.margin.value()
        with QSignalBlocker(self.margin):
            self.margin.setValue(0 if checked else self.normal_margin)
        self.margin.setEnabled(not checked)
        self.mode.setItemText(0, tr("Paper default · Fill and crop") if checked else tr("Paper default · Fit"))
        self.load_geometry()

    def settings(self, include_photos=True):
        borderless = self.borderless.isChecked()
        return PrintSettings(self.papers.currentData(), bool(self.orientation.currentIndex()),
                             self.margin.value(), fill=borderless, copies=self.copies.value(),
                             media_type=self.medium.currentData() if self.medium.currentIndex() >= 0 else "",
                             source=self.source.currentData() if self.source.currentIndex() >= 0 else "",
                             borderless=borderless, photos=tuple(self.photos) if include_photos else ())

    def load_geometry(self):
        if self.loading:
            return
        self.page_work.clear()
        self.page = self.sheet.drag = None
        self.crop_map.grab_offset = None
        self.geometry_error = ""
        self.refresh_sheet()
        if self.printer and self.papers.currentData():
            self.notice.setText(tr("Reading printable area from driver…"))
            self.page_work.submit("page", self.printer.geometry, self.settings(False))

    def geometry_ready(self, key, result, error):
        self.page, self.geometry_error = result, str(error)
        self.refresh_sheet()

    def refresh_sheet(self):
        locale = self.locale()

        def decimal(value):
            return locale.toString(float(value), "f", 1)

        settings = self.settings(False)
        photo = self.photos[self.index]
        fill = settings.fill if photo.fill is None else photo.fill
        self.sheet.page, self.sheet.photo, self.sheet.fill = self.page, photo, fill
        self.sheet.area = None
        self.edge_info.clear()
        self.send.setEnabled(False)
        note = self.geometry_error
        if self.page:
            left, top, right, bottom = self.page.margins
            edge = tr(
                "Hardware margins (mm)  Left {left}   Top {top}   Right {right}   Bottom {bottom}",
                left=decimal(left), top=decimal(top), right=decimal(right), bottom=decimal(bottom))
            if self.page.portrait_top:
                edge += tr("\nThe green marker shows the top edge in portrait orientation. Follow the tray diagram when loading paper.")
            if settings.borderless and self.page.borderless:
                edge += tr("\nThe driver may enlarge the image slightly to eliminate white edges.")
            elif settings.margin == 0 and not self.page.borderless:
                edge += tr("\nThe light gray border in the preview is the driver’s non-printable area.")
            self.edge_info.setText(edge)
            try:
                self.sheet.area = settings.area(self.page)
                a = self.sheet.area
                note = tr(
                    "Image area {width} × {height} mm  ·  Photos: {photos}  ·  Copies: {copies}",
                    width=decimal(a.width), height=decimal(a.height), photos=len(self.paths), copies=settings.copies)
                self.send.setEnabled(self.sheet.preview is not None)
            except ValueError as exc:
                note = str(exc)
                if settings.borderless and not self.page.borderless:
                    self.sheet.area = self.page.area(0)
                    if hasattr(self.printer, "preferences"):
                        note += tr(" You can also enable borderless printing in Driver properties.")
        if self.preview_error:
            note = f"{self.paths[self.index].name} — {self.preview_error}"
        if note:
            self.notice.setText(note)
        frame = self.sheet.frame()
        for control in (self.zoom, self.anchor_x, self.anchor_y):
            control.setEnabled(fill)
        if frame:
            x0, y0, x1, y1 = frame.pixel_box
            keep = (x1 - x0) * (y1 - y0) / (frame.size[0] * frame.size[1])
            angle = {0: tr("Original orientation"), 90: tr("90° clockwise"),
                     180: tr("Rotate 180°"), 270: tr("90° counterclockwise")}[frame.rotation]
            info = tr(
                "{angle}  ·  {keep}{percent} retained  ·  {width} × {height} px",
                angle=angle, keep=decimal(100 * keep), percent=locale.percent(), width=x1 - x0, height=y1 - y0)
            for axis, gap in ((tr("left and right"), frame.dest.x - self.sheet.area.x),
                              (tr("top and bottom"), frame.dest.y - self.sheet.area.y)):
                if gap >= 0.05:
                    info += tr("  ·  Extra space {axis}: {gap} mm per side", axis=axis, gap=decimal(gap))
            self.photo_info.setText(info)
        else:
            self.photo_info.setText(tr("Loading photo…") if not self.sheet.preview and not self.preview_error else "")
        if not self.sheet.drag:
            self.sheet.setCursor(Qt.CursorShape.OpenHandCursor if fill and frame else Qt.CursorShape.ArrowCursor)
        self.sheet.update()
        self.crop_map.update()

    def confirm(self):
        if not self.send.isEnabled():
            return
        if self.printer.file_port:
            name = self.printer.name.lower()
            suffix = ".pdf" if "pdf" in name else ".oxps" if "xps" in name else ".prn"
            filename, _ = QFileDialog.getSaveFileName(self, tr("Print output file"), f"ColorfulPrint{suffix}",
                                                       tr("Print files") + f" (*{suffix})")
            if not filename:
                return
            self.output_file = Path(filename)
        self.accept()

    def done(self, code):
        for work in (self.device_work, self.page_work, self.preview_work):
            work.stop()
        super().done(code)
