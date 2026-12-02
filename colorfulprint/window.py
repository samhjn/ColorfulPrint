from pathlib import Path

from PySide6.QtCore import QLocale, QSignalBlocker, QSize, Qt, QTimer
from PySide6.QtGui import (
    QAction,
    QGuiApplication,
    QIcon,
    QKeySequence,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .color import INTENTS, Curve, Intent, Recipe
from .dialogs import JobDialog, PrintDialog, ProfileDialog, choose_profile
from .i18n import LANGUAGES, Message, error_text, save_preference, saved_preference, set_language, tr, tr_noop
from .jobs import Cancelled, export_proofs, print_batch
from .printers import NATIVE_RASTER_FORMATS
from .profiles import (
    Profile,
    read_profile,
    srgb,
    window_display_profile,
    working_spaces,
)
from .widgets import EmptyView, ImageView, Plot, TextBindings, app_icon, button, label, rule
from .workers import WorkQueue, make_preview

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".webp", ".bmp"}


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.texts = TextBindings()
        self.texts.bind(self.setWindowTitle, "ColorfulPrint · ICC Print Studio")
        self.setWindowIcon(app_icon())
        self.setAcceptDrops(True)
        self.resize(1220, 800)
        self.setMinimumSize(845, 535)
        self.items = {}
        self.photo_layouts = {}
        self.last_print = None
        self.current_source = None
        self.preview_caption = ""
        self.preview_error = ""
        self.thumb_errors = {}
        self.system_profile = None
        self.display_error = ""
        self.icc_dir = None
        self.preview_work = WorkQueue(self)
        self.thumb_work = WorkQueue(self)
        self.preview_work.delivered.connect(self.preview_ready)
        self.thumb_work.delivered.connect(self.thumb_ready)
        self.reload_timer = QTimer(self)
        self.reload_timer.setSingleShot(True)
        self.reload_timer.setInterval(100)
        self.reload_timer.timeout.connect(self.refresh_all)
        root = QWidget()
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self.header())
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(1)
        splitter.addWidget(self.queue_panel())
        splitter.addWidget(self.view_panel())
        splitter.addWidget(self.color_panel())
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([220, 680, 310])
        outer.addWidget(splitter, 1)
        self.language = QComboBox()
        self.texts.bind(self.language.setAccessibleName, "Language")
        self.texts.bind(self.language.setToolTip, "Language")
        self.texts.item(self.language, "Follow system", "system")
        for code, native_name in LANGUAGES.items():
            self.language.addItem(native_name, code)
        self.language.setCurrentIndex(self.language.findData(saved_preference()))
        self.language.currentIndexChanged.connect(self.change_language)
        language_label = self.texts.label("Language")
        language_label.setBuddy(self.language)
        self.statusBar().addPermanentWidget(language_label)
        self.statusBar().addPermanentWidget(self.language)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().showMessage(tr("Ready"))
        for shortcut, func in [(QKeySequence.StandardKey.Open, self.open_images),
                               (QKeySequence.StandardKey.Print, self.start_print)]:
            action = QAction(self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(func)
            self.addAction(action)
        shortcut = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.queue)
        shortcut.setContext(Qt.ShortcutContext.WidgetShortcut)
        shortcut.activated.connect(self.remove_current)
        self.update_actions()

    def change_language(self, index):
        preference = self.language.itemData(index)
        save_preference(preference)
        set_language(preference)
        self.setLocale(QLocale())
        self.texts.refresh()
        self.update_display_label()
        self.update_actions()
        self.update_preview_labels()
        with QSignalBlocker(self.queue):
            for path, error in self.thumb_errors.items():
                self.items[path].setToolTip(f"{path}\n{error}")
        self.statusBar().showMessage(tr("Ready"))

    def header(self):
        header = QFrame()
        header.setObjectName("header")
        row = QHBoxLayout(header)
        row.setContentsMargins(15, 10, 15, 10)
        icon = label("")
        icon.setPixmap(self.windowIcon().pixmap(32, 32))
        row.addWidget(icon)
        row.addWidget(label("ColorfulPrint", "brand"))
        row.addStretch()
        row.addWidget(self.texts.button("Import images…", self.open_images))
        self.export_btn = self.texts.button("Export proofs…", self.start_export)
        self.print_btn = self.texts.button("Print…", self.start_print, "primary")
        row.addWidget(self.export_btn)
        row.addWidget(self.print_btn)
        return header

    def queue_panel(self):
        panel = QWidget()
        panel.setObjectName("panel")
        panel.setMinimumWidth(150)
        panel.setMaximumWidth(430)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 15, 10, 10)
        layout.addWidget(self.texts.label("Image queue", "heading"))
        self.counter = label("", "muted")
        layout.addWidget(self.counter)
        self.queue = QListWidget()
        self.queue.setAcceptDrops(False)
        self.queue.setIconSize(QSize(54, 48))
        self.queue.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.queue.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.queue.currentItemChanged.connect(self.request_preview)
        self.queue.itemChanged.connect(self.update_actions)
        layout.addWidget(self.queue, 1)
        row = QHBoxLayout()
        row.setSpacing(3)
        row.addWidget(self.texts.button("Select all", lambda: self.check_all(True), "small"))
        row.addWidget(self.texts.button("Deselect all", lambda: self.check_all(False), "small"))
        self.remove_btn = self.texts.button("Remove", self.remove_current, "small")
        row.addWidget(self.remove_btn)
        layout.addLayout(row)
        return panel

    def view_panel(self):
        panel = QWidget()
        panel.setMinimumWidth(256)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        options = QHBoxLayout()
        options.setContentsMargins(9, 7, 9, 7)
        self.image_btn = self.texts.button("Image preview", self.settings_changed, "small")
        self.proof_btn = self.texts.button("Soft proof", self.settings_changed, "small")
        self.fit_btn = self.texts.button("Fit", self.change_zoom, "small")
        self.actual_btn = button("100%", self.change_zoom, "small")
        for pair in ((self.image_btn, self.proof_btn), (self.fit_btn, self.actual_btn)):
            group = QButtonGroup(panel)
            for btn in pair:
                btn.setCheckable(True)
                group.addButton(btn)
                options.addWidget(btn)
            pair[0].setChecked(True)
            options.addStretch()
        self.texts.bind(self.actual_btn.setToolTip, "View at original pixel size. Drag to pan.")
        layout.addLayout(options)
        self.stack = QStackedWidget()
        self.empty = EmptyView(self.texts)
        self.empty.openRequested.connect(self.open_images)
        self.view = ImageView()
        self.view_note = label("", "muted")
        self.view_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.view_note.setWordWrap(True)
        self.view_note.setStyleSheet("background:#303332; color:#e8eee8; padding:20px")
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.view_note)
        layout.addWidget(self.stack, 1)
        self.metadata = label("", "muted")
        self.metadata.setContentsMargins(10, 5, 10, 5)
        self.metadata.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.metadata.setWordWrap(True)
        layout.addWidget(self.metadata)
        return panel

    def profile_field(self, layout, title, role):
        layout.addWidget(self.texts.label(title, "field"))
        row = QHBoxLayout()
        combo = QComboBox()
        combo.setMinimumContentsLength(10)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        row.addWidget(combo, 1)
        load = self.texts.button("Load…", lambda: self.browse_role(role), "small")
        self.texts.bind(lambda name: load.setAccessibleName(tr("Load {title}", title=name)), title)
        row.addWidget(load)
        layout.addLayout(row)
        return combo

    def color_panel(self):
        panel = QWidget()
        panel.setObjectName("panel")
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(13, 14, 13, 12)
        layout.setSpacing(7)
        row = QHBoxLayout()
        row.addWidget(self.texts.label("Color management", "heading"))
        row.addStretch()
        row.addWidget(self.texts.button("ICC viewer", self.inspect, "small"))
        layout.addLayout(row)
        self.output_combo = self.profile_field(layout, tr_noop("Printer / paper ICC"), "printer")
        self.texts.item(self.output_combo, "Select a printer ICC profile", None)
        self.source_combo = self.profile_field(layout, tr_noop("Source ICC for untagged images"), "source")
        self.texts.bind(self.source_combo.setToolTip, "An embedded ICC takes priority. This setting applies to images without an embedded profile.")
        for name, profile in working_spaces().items():
            self.texts.item(self.source_combo, name, profile)
        self.display_combo = self.profile_field(layout, tr_noop("Display ICC"), "display")
        self.display_combo.addItem(tr("System display · sRGB fallback"), srgb())
        self.display_combo.addItem("sRGB", srgb())
        self.intent = QComboBox()
        for name, intent in INTENTS.items():
            self.texts.item(self.intent, name, int(intent))
        layout.addWidget(self.texts.label("Rendering intent", "field"))
        layout.addWidget(self.intent)
        self.bpc = QCheckBox()
        self.texts.bind(self.bpc.setText, "Black point compensation")
        self.bpc.setChecked(True)
        self.paper_white = QCheckBox()
        self.texts.bind(self.paper_white.setText, "Simulate paper white")
        self.texts.bind(self.paper_white.setToolTip, "Use absolute colorimetric rendering to simulate paper white in the soft proof.")
        flags = QHBoxLayout()
        flags.addWidget(self.bpc)
        flags.addWidget(self.paper_white)
        layout.addLayout(flags)
        layout.addSpacing(5)
        layout.addWidget(rule())
        row = QHBoxLayout()
        row.addWidget(self.texts.label("Tone curve", "heading"))
        row.addStretch()
        row.addWidget(self.texts.button("Reset", self.reset_curve, "small"))
        layout.addLayout(row)
        self.curve_plot = Plot()
        self.curve_plot.setFixedHeight(86)
        layout.addWidget(self.curve_plot)
        self.sliders, self.values = [], []
        for name, initial in ((tr_noop("Shadows"), 64), (tr_noop("Midtones"), 128), (tr_noop("Highlights"), 192)):
            line = QHBoxLayout()
            name_label = self.texts.label(name, "field")
            line.addWidget(name_label)
            slider = QSlider(Qt.Orientation.Horizontal)
            self.texts.bind(slider.setAccessibleName, name)
            slider.setRange(0, 255)
            slider.setValue(initial)
            value = label(str(initial))
            value.setFixedWidth(25)
            self.sliders.append(slider)
            self.values.append(value)
            line.addWidget(slider, 1)
            line.addWidget(value)
            layout.addLayout(line)
            slider.valueChanged.connect(self.curve_changed)
        self.update_curve()
        layout.addStretch()
        for combo in (self.output_combo, self.source_combo, self.display_combo, self.intent):
            combo.currentIndexChanged.connect(self.settings_changed)
        self.bpc.toggled.connect(self.settings_changed)
        self.paper_white.toggled.connect(self.settings_changed)
        scroll = QScrollArea()
        scroll.setMinimumWidth(246)
        scroll.setMaximumWidth(430)
        scroll.setWidgetResizable(True)
        scroll.setWidget(panel)
        return scroll

    def attach_screen(self):
        handle = self.windowHandle()
        if handle:
            handle.screenChanged.connect(self.detect_display)
            self.detect_display(handle.screen())

    def detect_display(self, screen):
        profile = None
        detail = ""
        try:
            if screen and QGuiApplication.platformName() in ("windows", "cocoa"):
                profile = window_display_profile(int(self.winId()), screen.name())
                if profile:
                    profile.check_role("display")
        except Exception as exc:
            detail = error_text(exc)
            profile = None
        self.system_profile, self.display_error = profile, detail
        self.display_combo.setItemData(0, profile or srgb())
        self.update_display_label()
        if self.display_combo.currentIndex() == 0:
            self.settings_changed()

    def update_display_label(self):
        name = tr("System · {name}", name=self.system_profile) if self.system_profile else tr("System display · sRGB fallback")
        self.display_combo.setItemText(0, name)
        self.display_combo.setItemData(0, str(self.display_error or name), Qt.ItemDataRole.ToolTipRole)

    def update_curve(self):
        curve = Curve(*(s.value() for s in self.sliders))
        self.curve_plot.set_points(((x / 255, y / 255) for x, y in curve.points()), True)
        for slider, value in zip(self.sliders, self.values):
            value.setText(str(slider.value()))

    def curve_changed(self):
        self.update_curve()
        self.settings_changed()

    def reset_curve(self):
        for slider, value in zip(self.sliders, (64, 128, 192)):
            with QSignalBlocker(slider):
                slider.setValue(value)
        self.curve_changed()

    def recipe(self):
        return Recipe(self.source_combo.currentData(), self.output_combo.currentData(),
                      Intent(self.intent.currentData()), self.bpc.isChecked(),
                      self.paper_white.isChecked(), Curve(*(s.value() for s in self.sliders)))

    def open_images(self):
        patterns = " ".join(f"*{ext} *{ext.upper()}" for ext in sorted(IMAGE_EXTENSIONS))
        filters = f'{tr("Images")} ({patterns});;{tr("All files")} (*)'
        paths, _ = QFileDialog.getOpenFileNames(self, tr("Import images"), "", filters)
        self.add_paths([Path(path) for path in paths])

    def add_paths(self, paths):
        new = []
        skipped = 0
        with QSignalBlocker(self.queue):
            for file in paths:
                path = Path(file).resolve()
                if path in self.items:
                    continue
                if path.suffix.lower() not in IMAGE_EXTENSIONS or not path.is_file():
                    skipped += 1
                    continue
                item = QListWidgetItem(path.name)
                item.setData(Qt.ItemDataRole.UserRole, path)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                item.setToolTip(str(path))
                item.setSizeHint(QSize(100, 55))
                self.items[path] = item
                self.queue.addItem(item)
                new.append(path)
        if self.queue.currentRow() < 0 and self.queue.count():
            self.queue.setCurrentRow(0)
        if not self.reload_timer.isActive():
            for path in new:
                self.request_thumb(path)
        self.update_actions()
        if new or skipped:
            message = tr("Images added: {count}", count=len(new))
            if skipped:
                message += tr(" · Unsupported files skipped: {skipped}", skipped=skipped)
            self.statusBar().showMessage(message)

    def checked_paths(self):
        return [path for path, item in self.items.items() if item.checkState() == Qt.CheckState.Checked]

    def update_actions(self):
        count = len(self.checked_paths())
        profile = self.output_combo.currentData()
        self.counter.setText(tr("Images: {total}  ·  Selected: {count}", total=len(self.items), count=count))
        self.proof_btn.setEnabled(profile is not None)
        self.paper_white.setEnabled(profile is not None)
        self.remove_btn.setEnabled(bool(self.items))
        self.export_btn.setEnabled(bool(count and profile))
        printable = profile is not None and profile.mode in NATIVE_RASTER_FORMATS
        self.print_btn.setEnabled(bool(count and printable))
        hint = tr("Select images and load a printer ICC profile for the paper.")
        self.export_btn.setToolTip(tr("Export selected images as sRGB proof PNGs") if count and profile else hint)
        self.print_btn.setToolTip(tr("This print backend accepts RGB device data.") if profile and not printable
                                  else tr("Print selected images") if count and profile else hint)

    def check_all(self, checked):
        with QSignalBlocker(self.queue):
            for item in self.items.values():
                item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self.update_actions()

    def remove_current(self):
        row = self.queue.currentRow()
        if row >= 0:
            path = self.queue.item(row).data(Qt.ItemDataRole.UserRole)
            del self.items[path]
            self.thumb_errors.pop(path, None)
            self.photo_layouts.pop(path, None)
            self.queue.takeItem(row)
            self.update_actions()

    def browse_role(self, role):
        try:
            chosen = choose_profile(self, self.icc_dir)
            if chosen:
                file, profile = chosen
                self.use_profile(role, file, profile)
        except (ValueError, OSError) as exc:
            QMessageBox.warning(self, tr("Could not load ICC profile"), str(exc))

    def use_profile(self, role: str, file: Path, profile: Profile):
        profile.check_role(role)
        combo = {"printer": self.output_combo, "source": self.source_combo, "display": self.display_combo}[role]
        index = next((i for i in range(combo.count()) if combo.itemData(i) is profile), -1)
        if index < 0:
            combo.addItem(file.name, profile)
            index = combo.count() - 1
            combo.setItemData(index, f"{profile.name}\n{file}", Qt.ItemDataRole.ToolTipRole)
        self.icc_dir = file.parent
        combo.setCurrentIndex(index)
        if role == "printer":
            self.proof_btn.setChecked(True)
        self.settings_changed()
        self.statusBar().showMessage(tr(
            "Loaded {name}  ·  ICC v{version}  ·  {space}",
            name=profile.name, version=profile.version, space=profile.space))

    def inspect(self):
        choices = []
        for name, profile in ((tr("Printer"), self.output_combo.currentData()),
                              (tr("Current image"), self.current_source),
                              (tr("Monitor"), self.display_combo.currentData()),
                              (tr("Fallback source"), self.source_combo.currentData())):
            if profile:
                choices.append((f"{name} · {profile.name}", profile))
        viewer = ProfileDialog(self, choices)
        viewer.exec()
        viewer.deleteLater()

    def settings_changed(self):
        if self.output_combo.currentData() is None:
            self.image_btn.setChecked(True)
        self.preview_work.clear()
        self.thumb_work.clear()
        self.update_actions()
        self.reload_timer.start()

    def refresh_all(self):
        self.request_preview()
        for path in self.items:
            self.request_thumb(path)

    def request_thumb(self, path):
        self.thumb_work.submit(path, make_preview, path, self.recipe(), self.display_combo.currentData(),
                              self.proof_btn.isChecked(), 96)

    def thumb_ready(self, path, result, error):
        item = self.items.get(path)
        if not item:
            return
        if error:
            self.thumb_errors[path] = error
        else:
            self.thumb_errors.pop(path, None)
        with QSignalBlocker(self.queue):
            icon = QIcon()
            if result:
                pixmap = QPixmap.fromImage(result.image)
                icon.addPixmap(pixmap)
                icon.addPixmap(pixmap, QIcon.Mode.Selected)
            item.setIcon(icon)
            item.setToolTip(f"{path}\n{error}" if error else str(path))
            item.setText(f"⚠  {path.name}" if error else path.name)

    def change_zoom(self):
        self.view.fit = self.fit_btn.isChecked()
        self.request_preview()

    def request_preview(self):
        self.preview_work.clear()
        self.current_source = None
        self.preview_error = ""
        item = self.queue.currentItem()
        if not item:
            self.stack.setCurrentWidget(self.empty)
            self.view.canvas.clear()
            self.preview_caption = ""
            self.update_preview_labels()
            return
        path = item.data(Qt.ItemDataRole.UserRole)
        self.preview_caption = path.name
        self.metadata.setToolTip(str(path))
        self.stack.setCurrentWidget(self.view_note)
        self.update_preview_labels()
        edge = 1700 if self.fit_btn.isChecked() else None
        self.preview_work.submit(path, make_preview, path, self.recipe(), self.display_combo.currentData(),
                                 self.proof_btn.isChecked(), edge)

    def preview_ready(self, path, result, error):
        if error:
            self.preview_error = error
            self.stack.setCurrentWidget(self.view_note)
            self.update_preview_labels()
            return
        self.current_source = result.source
        self.stack.setCurrentWidget(self.view)
        self.view.set_image(result.image)
        width, height = result.original_size
        basis = Message("Embedded") if result.embedded else Message("Fallback")
        self.preview_caption = Message("{filename}   ·   {width} × {height} px   ·   ICC ({basis}): {name}",
                                       filename=path.name, width=width, height=height, basis=basis, name=result.source)
        self.update_preview_labels()

    def update_preview_labels(self):
        self.metadata.setText(str(self.preview_caption))
        if self.stack.currentWidget() is self.view_note:
            self.view_note.setText(f"{self.preview_caption}\n\n{self.preview_error}" if self.preview_error
                                   else tr("Generating preview…"))

    def start_export(self):
        paths = self.checked_paths()
        if not self.export_btn.isEnabled():
            return
        directory = QFileDialog.getExistingDirectory(self, tr("Choose proof output folder"))
        if not directory:
            return
        recipe = self.recipe()
        dialog = JobDialog(self, tr("Batch proof export"),
                           lambda progress: export_proofs(paths, recipe, Path(directory), progress))
        try:
            result = dialog.run()
            message = tr("Exported to {directory} · Proofs: {count}", count=len(result.written), directory=directory)
            if result.cancelled:
                message += tr(" · Remaining images cancelled")
            if result.errors:
                box = QMessageBox(QMessageBox.Icon.Warning, tr("Proof export"), tr(
                    "{message}\nFailed: {count}",
                    message=message, count=len(result.errors)), parent=self)
                box.setDetailedText("\n".join(result.errors))
                box.exec()
            self.statusBar().showMessage(message)
        except Exception as exc:
            QMessageBox.warning(self, tr("Export failed"), str(exc))
        finally:
            dialog.deleteLater()

    def start_print(self):
        if not self.print_btn.isEnabled():
            self.statusBar().showMessage(self.print_btn.toolTip())
            return
        paths, recipe = self.checked_paths(), self.recipe()
        dialog = PrintDialog(self, paths, recipe, self.display_combo.currentData(), self.photo_layouts, self.last_print)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            dialog.deleteLater()
            return
        printer, settings, output = dialog.printer, dialog.settings(), dialog.output_file
        self.photo_layouts.update(zip(paths, settings.photos))
        self.last_print = (printer, settings)
        dialog.deleteLater()
        job = JobDialog(self, tr("Batch printing"),
                        lambda progress: print_batch(paths, recipe, printer, settings, progress, output))
        try:
            receipt = job.run()
            self.statusBar().showMessage(tr("Submitted to {receipt}", receipt=receipt))
        except Cancelled:
            self.statusBar().showMessage(tr("Print job cancelled"))
        except Exception as exc:
            QMessageBox.warning(self, tr("Print failed"), str(exc))
        finally:
            job.deleteLater()

    def dragEnterEvent(self, event):
        if any(url.isLocalFile() for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = []
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                continue
            path = Path(url.toLocalFile())
            if path.suffix.lower() in {".icc", ".icm"}:
                try:
                    self.use_profile("printer", path, read_profile(path.read_bytes()))
                except (ValueError, OSError) as exc:
                    QMessageBox.warning(self, tr("Could not load printer ICC profile"), str(exc))
            else:
                paths.append(path)
        self.add_paths(paths)
        event.acceptProposedAction()

    def closeEvent(self, event):
        self.reload_timer.stop()
        self.preview_work.stop()
        self.thumb_work.stop()
        super().closeEvent(event)
