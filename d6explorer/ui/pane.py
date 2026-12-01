"""Ein Browserbereich: Ort, Datenquelle, Modell, Ansichten und Verlauf."""
from __future__ import annotations

import os
import shutil

from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QObject, QPoint, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton,
                               QStackedWidget, QToolButton, QVBoxLayout, QWidget)

from .. import paths
from ..core import mime, providers
from ..core.history import History
from ..core.location import Location
from ..core.watcher import DirWatcher
from ..util import fsutil, helpers
from ..util.format import display_name, format_size
from ..util.lifetime import keep_until_finished
from . import icons
from .filemodel import FileModel, sort_entries
from .searchbar import SearchBar
from .toast import Toast
from .views import DetailsView, IconView, ListView

VIEW_MODES = ("icons", "list", "details")
# Diese Orte brauchen ihre Zusatzspalten (Ort, Löschdatum) und öffnen daher als Details.
COLUMN_SCHEMES = ("trash", "search", "tag", "recent")
FILTER_CATEGORIES = (("Alle Typen", ""), ("Bilder", "image"), ("Videos", "video"), ("Audio", "audio"),
                     ("Dokumente", "document"), ("Archive", "archive"))


class ThumbnailStore(QObject):
    """Gemeinsamer Zwischenspeicher der fertigen Vorschaubilder."""

    updated = Signal()
    LIMIT = 3000

    def __init__(self, loader, parent=None):
        super().__init__(parent)
        self.loader = loader
        self._cache: dict[str, tuple] = {}
        self._wanted: dict[str, tuple] = {}
        loader.ready.connect(self._ready)

    def get(self, entry, size: int) -> QPixmap | None:
        if not self.loader.wants(entry):
            return None
        key = (entry.mtime, 128 if size <= 128 else 256)
        found = self._cache.get(entry.path)
        if found and found[0] == key:
            return found[1]
        self._wanted[entry.path] = key
        self.loader.request(entry.path, entry.mtime, size)
        return found[1] if found else None

    def clear_requests(self) -> None:
        self.loader.clear()

    def _ready(self, path, image) -> None:
        key = self._wanted.pop(path, None)
        if key is None:
            return
        if len(self._cache) >= self.LIMIT:
            for old in list(self._cache)[:self.LIMIT // 4]:
                del self._cache[old]
        self._cache[path] = (key, None if image.isNull() else QPixmap.fromImage(image))
        self.updated.emit()


class Placeholder(QWidget):
    """Hinweis in leeren oder nicht lesbaren Ordnern."""

    back = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("Placeholder")
        self.icon_label = QLabel()
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label = QLabel()
        self.text_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_label.setWordWrap(True)
        font = self.text_label.font()
        font.setPointSizeF(font.pointSizeF() * 1.35)
        self.text_label.setFont(font)
        self.button = QPushButton("Zurück")
        self.button.clicked.connect(self.back)
        layout = QVBoxLayout(self)
        layout.addStretch()
        layout.addWidget(self.icon_label)
        layout.addSpacing(8)
        layout.addWidget(self.text_label)
        layout.addWidget(self.button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch()
        self.hide()

    def show_message(self, icon_name: str, text: str, with_button: bool) -> None:
        self.icon_label.setPixmap(icons.icon(icon_name, "folder").pixmap(QSize(96, 96), self.devicePixelRatioF(),
                                                                        QIcon.Mode.Disabled))
        self.text_label.setText(text)
        self.button.setVisible(with_button)
        # Ohne Knopf Klicks und Ablegen an die Ansicht durchreichen.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, not with_button)
        self.show()
        self.raise_()


class BrowserPane(QWidget):
    location_changed = Signal(object)
    selection_changed = Signal(object)
    focused = Signal(object)
    preview_requested = Signal(object)
    context_menu_requested = Signal(object, QPoint, bool)

    def __init__(self, ctx, window, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.window_ref = window
        self.settings = ctx.settings
        self.theme = ctx.theme
        self.history = History()
        self.location: Location | None = None
        self.loading = False
        self.error = ""
        self.generation = 0
        self._providers: dict[str, providers.Provider] = {}
        self._provider: providers.Provider | None = None
        self._pending_select: list[str] = []
        self._pending_edit: str | None = None
        self._pending_scroll: int | None = None
        self._before_search: Location | None = None
        self._search_sort: tuple | None = None
        self._showing_results = False
        self._specials = mime.special_folders()

        self.model = FileModel(self)
        self.model.icon_provider = self.icon_for
        self.model.folder_size_text = self.folder_size_text
        self._size_sort_timer = QTimer(self, singleShot=True, interval=400)
        self._size_sort_timer.timeout.connect(self.model.resort)
        self.model.flushed.connect(self._after_flush)
        self.model.show_hidden = self.settings.get("show_hidden")
        self.selection_model = QItemSelectionModel(self.model, self)
        self.selection_model.selectionChanged.connect(self._selection_changed)

        self.watcher = DirWatcher(self)
        self.watcher.removed.connect(self._entries_removed)
        self.watcher.added.connect(self._entries_changed)
        self.watcher.changed.connect(self._entries_changed)
        self.watcher.gone.connect(self._folder_gone)

        self._build_widgets()
        self.settings.changed.connect(self._setting_changed)
        self.theme.theme_changed.connect(self._theme_changed)
        self.ctx.thumbnails.updated.connect(self._repaint)
        self.ctx.folder_sizes.updated.connect(self._folder_size_ready)
        if self.ctx.tags is not None:
            self.ctx.tags.changed.connect(self._tags_changed)

    def _build_widgets(self) -> None:
        self.searchbar = SearchBar(self.settings)
        self.searchbar.hide()
        self.searchbar.changed.connect(self._run_search)
        self.searchbar.closed.connect(self.stop_search)
        self.searchbar.to_results.connect(self._focus_results)

        self.trash_bar = QWidget()
        self.trash_bar.setObjectName("TrashBar")
        self.trash_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        trash_layout = QHBoxLayout(self.trash_bar)
        trash_layout.setContentsMargins(10, 6, 10, 6)
        trash_layout.addWidget(QLabel("Gelöschte Elemente"))
        trash_layout.addStretch()
        self.restore_button = QPushButton("Wiederherstellen")
        self.restore_button.clicked.connect(lambda: self.window_ref.restore_selected(self))
        self.empty_button = QPushButton("Papierkorb leeren")
        self.empty_button.clicked.connect(lambda: self.window_ref.empty_trash())
        trash_layout.addWidget(self.restore_button)
        trash_layout.addWidget(self.empty_button)
        self.trash_bar.hide()

        self.filter_bar = QWidget()
        self.filter_bar.setObjectName("FilterBar")
        self.filter_bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        filter_layout = QHBoxLayout(self.filter_bar)
        filter_layout.setContentsMargins(10, 6, 10, 6)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Schnellfilter: nur passende Namen anzeigen")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._filter_typed)
        self.category_button = QToolButton()
        self.category_button.setText("Alle Typen")
        self.category_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.category_button)
        for label, key in FILTER_CATEGORIES:
            menu.addAction(label).triggered.connect(lambda _c=False, k=key, t=label: self.set_category(k, t))
        self.category_button.setMenu(menu)
        close = QToolButton()
        close.setIcon(icons.icon("window-close"))
        close.setAutoRaise(True)
        close.clicked.connect(self.close_filter)
        filter_layout.addWidget(self.filter_edit, 1)
        filter_layout.addWidget(self.category_button)
        filter_layout.addWidget(close)
        self.filter_bar.hide()

        self.stack = QStackedWidget()
        self.views = {"icons": IconView(self), "list": ListView(self), "details": DetailsView(self)}
        for view in self.views.values():
            view.setModel(self.model)
            view.setSelectionModel(self.selection_model)
            self.stack.addWidget(view)
        self.placeholder = Placeholder(self.stack)
        self.placeholder.back.connect(self._leave_error)
        self.toast = Toast(self.stack)
        # Filter erst installieren, wenn alle darin benutzten Felder existieren.
        self.stack.installEventFilter(self)
        self.filter_edit.installEventFilter(self)
        for view in self.views.values():
            view.installEventFilter(self)

        # Zeigt in der geteilten Ansicht, welche Hälfte die Befehle erhält.
        self.marker = QFrame()
        self.marker.setObjectName("ActiveMarker")
        self.marker.setFixedHeight(3)
        self.marker.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.marker)
        layout.addWidget(self.searchbar)
        layout.addWidget(self.trash_bar)
        layout.addWidget(self.filter_bar)
        layout.addWidget(self.stack, 1)
        self._apply_icon_size()
        self.set_view_mode(self.settings.get("view_mode"))

    def set_marker(self, shown: bool, active: bool) -> None:
        self.marker.setVisible(shown)
        self.marker.setProperty("active", active)
        self.marker.style().unpolish(self.marker)
        self.marker.style().polish(self.marker)

    def eventFilter(self, watched, event) -> bool:
        kind = event.type()
        if watched is self.stack and kind == QEvent.Type.Resize:
            self.placeholder.setGeometry(self.stack.rect())
            self.toast.reposition()
        elif kind == QEvent.Type.FocusIn and watched in self.views.values():
            self.focused.emit(self)
        elif watched is self.filter_edit and kind == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.close_filter()
            return True
        return super().eventFilter(watched, event)

    # -- Darstellung
    @property
    def view(self):
        return self.stack.currentWidget()

    @property
    def view_mode(self) -> str:
        return self.view.mode

    @property
    def cut_paths(self) -> set:
        return self.ctx.cut_paths

    def icon_for(self, entry):
        name = mime.icon_name(entry, self._specials)
        if entry.broken:
            return icons.icon("emblem-unreadable", "dialog-warning")
        generic = "folder" if entry.is_dir else mime.generic_icon_name(mime.entry_mime(entry))
        return icons.icon(name, generic)

    def folder_size_text(self, entry) -> str:
        # Verknüpfungen und Netzlaufwerke werden nicht durchsucht.
        if entry.is_symlink or entry.extra.get("pseudo") or fsutil.is_network_fs(entry.path):
            return ""
        found = self.ctx.folder_sizes.get(entry.path)
        if found is None:
            return "…"
        size, complete = found
        entry.extra["tree_size"] = size
        return format_size(size) if complete else f"≥ {format_size(size)}"

    def _request_folder_sizes(self) -> None:
        """Zum Sortieren nach Größe werden alle Ordner gebraucht, nicht nur die sichtbaren."""
        if self.model.sort_key == "size":
            for entry in self.model.entries():
                if entry.is_dir:
                    self.folder_size_text(entry)

    def _folder_size_ready(self, path: str, result) -> None:
        row = self.model.row_of(path)
        if row < 0:
            return
        self.model.entry(row).extra["tree_size"] = result[0]
        if self.model.sort_key == "size" and not self._size_sort_timer.isActive():
            self._size_sort_timer.start()
        self._repaint()

    def thumbnail(self, entry, size: int):
        return self.ctx.thumbnails.get(entry, size)

    def _repaint(self) -> None:
        self.view.viewport().update()

    def _theme_changed(self) -> None:
        self._repaint()
        if self.placeholder.isVisible():
            self._update_placeholder()

    def _apply_icon_size(self) -> None:
        size = self.settings.get("icon_size")
        for view in self.views.values():
            view.set_icon_size(size)

    def set_view_mode(self, mode: str) -> None:
        mode = mode if mode in VIEW_MODES else "icons"
        selected = self.selected_paths()
        had_focus = self.stack.currentWidget() is not None and self.stack.currentWidget().hasFocus()
        view = self.views[mode]
        self.stack.setCurrentWidget(view)
        self.placeholder.raise_()
        self.toast.raise_()
        if mode == "details":
            view.apply_columns()
            view.show_sort_indicator(self.model.sort_key, self.model.descending)
        if selected:
            self.select_paths(selected)
        if had_focus:
            view.setFocus()

    def _choose_view(self) -> None:
        """Passende Ansicht beim Wechsel zwischen normalen Ordnern und Ergebnislisten."""
        wants_columns = self.location.scheme in COLUMN_SCHEMES
        if wants_columns == self._showing_results:
            return  # eine von Hand gewählte Ansicht bleibt innerhalb der Gruppe bestehen
        self._showing_results = wants_columns
        self.set_view_mode("details" if wants_columns else self.settings.get("view_mode"))

    def zoom(self, direction: int) -> None:
        size = self.settings.get("icon_size")
        self.settings.set("icon_size", max(32, min(256, size + 16 * direction)) if direction else 64)

    def _setting_changed(self, key: str) -> None:
        if key in ("icon_size", "sizes_in_all_views"):
            self._apply_icon_size()
            self._repaint()
        elif key == "view_mode":
            self.set_view_mode(self.settings.get(key))
        elif key == "show_hidden":
            if self.location is not None and self.location.scheme in ("file", "network"):
                self.model.set_filter(show_hidden=self.settings.get(key))
                self._after_flush()
        elif key in ("sort_key", "sort_desc", "folders_first"):
            self._search_sort = None
            self.apply_sort()
        elif key == "details_columns":
            self.views["details"].apply_columns()
        elif key in ("thumbnails", "thumb_max_mb"):
            self._repaint()

    # -- Sortierung
    def sort_parameters(self) -> tuple[str, bool, bool]:
        scheme = self.location.scheme if self.location else "file"
        if scheme in ("search", "recent"):
            if self._search_sort is None:
                return "relevance", False, False
            return (*self._search_sort, False)
        key = self.settings.get("sort_key")
        if scheme == "network":
            return "relevance", False, False
        return key, self.settings.get("sort_desc"), self.settings.get("folders_first")

    def apply_sort(self) -> None:
        key, descending, folders_first = self.sort_parameters()
        self.model.set_sort(key, descending, folders_first)
        self._request_folder_sizes()
        if self.view_mode == "details":
            self.view.show_sort_indicator(key, descending)

    def sort_by_column(self, column: str) -> None:
        key, descending, _folders = self.sort_parameters()
        descending = not descending if key == column else False
        if self.location and self.location.scheme in ("search", "recent"):
            self._search_sort = (column, descending)
            self.apply_sort()
            return
        self.settings.set("sort_key", column)
        self.settings.set("sort_desc", descending)
        self.apply_sort()

    # -- Navigation
    def current_directory(self) -> str | None:
        """Ordner, in den eingefügt oder neu angelegt werden kann."""
        if self.location and self.location.scheme == "file":
            return self.location.path
        return None

    def _remember_state(self) -> None:
        item = self.history.current
        if item and item.location == self.location:
            item.selected = self.selected_paths()
            item.scroll = self.view.verticalScrollBar().value()

    def navigate(self, location: Location, record: bool = True, select: list[str] | None = None,
                 keep_search: bool = False) -> None:
        if location.scheme == "network" and "://" in location.path:
            self.window_ref.connect_server(location.path)
            return
        if location.scheme == "file" and os.path.isfile(location.path):
            select = [location.path]
            location = Location.file(os.path.dirname(location.path))
        if not keep_search and location.scheme != "search" and not self.searchbar.isHidden():
            self.searchbar.reset()
            self.searchbar.hide()
        self._remember_state()
        if record and location.scheme != "search":
            self.history.push(location)
        self.location = location
        self._load(select)
        self.location_changed.emit(self)

    def _load(self, select: list[str] | None = None, scroll: int | None = None) -> None:
        location = self.location
        if self._provider is not None:
            self._provider.cancel()
        self.watcher.stop()
        self.ctx.thumbnails.clear_requests()
        self.ctx.folder_sizes.clear_requests()
        self.ctx.folder_sizes.invalidate()
        for view in self.views.values():
            view.drop_path = None
        self.generation += 1
        self.error = ""
        self.loading = True
        self._pending_select = list(select or [])
        self._pending_edit = None
        self._pending_scroll = scroll
        self._specials = mime.special_folders()
        self.model.clear()
        self.model.name_filter = ""
        self.model.category_filter = ""
        if location.scheme != "file":
            self.close_filter()
        else:
            self.filter_edit.blockSignals(True)
            self.filter_edit.clear()
            self.filter_edit.blockSignals(False)
            self.category_button.setText("Alle Typen")
        self.model.show_hidden = location.scheme in ("trash", "tag", "search", "recent") \
            or self.settings.get("show_hidden")
        self.apply_sort()
        self.trash_bar.setVisible(location.scheme == "trash")
        self._choose_view()
        self.views["details"].apply_columns()
        self.placeholder.hide()
        self.view.scrollToTop()
        self._provider = self._provider_for(location.scheme)
        if location.scheme != "search":
            key, descending, folders_first = self.sort_parameters()
            self._provider.sort = None if key == "relevance" else (
                lambda entries: sort_entries(entries, key, descending, folders_first))
        else:
            self.searchbar.set_busy(True)
        self._provider.start(location, self.generation)

    def _provider_for(self, scheme: str) -> providers.Provider:
        provider = self._providers.get(scheme)
        if provider is None:
            tags = self.ctx.tags
            if scheme == "search":
                provider = providers.SearchProvider(self.ctx.engine, tags)
                provider.status.connect(self._search_status)
            else:
                classes = {"file": providers.LocalDirProvider, "trash": providers.TrashProvider,
                           "tag": providers.TagProvider, "recent": providers.RecentProvider,
                           "network": providers.NetworkProvider}
                provider = classes[scheme](tags)
            provider.entries_added.connect(self._entries_added)
            provider.finished.connect(self._finished)
            self._providers[scheme] = provider
        return provider

    def _entries_added(self, generation: int, entries) -> None:
        if generation == self.generation:
            self.model.add_entries(entries)

    def _finished(self, generation: int, message: str) -> None:
        if generation != self.generation:
            return
        self.loading = False
        self.error = message
        if self.location.scheme == "search":
            self.searchbar.set_busy(False)
        if self.location.scheme == "file" and not message:
            decorate = None
            if self.ctx.tags is not None:
                tags = self.ctx.tags

                def decorate(_directory, entries):
                    found = tags.tags_for_many([e.path for e in entries])
                    for entry in entries:
                        entry.tags = found.get(entry.path, ())

            self.watcher.start(self.location.path, self.model.all_entries(), decorate)
        if not self.model.loading_pending:
            self._request_folder_sizes()
            self._after_flush()

    def _after_flush(self) -> None:
        if self._pending_select:
            present = [p for p in self._pending_select if self.model.row_of(p) >= 0]
            if present and (len(present) == len(self._pending_select) or not self.loading):
                self.select_paths(present)
                self._pending_select = []
        if self._pending_edit and self.model.row_of(self._pending_edit) >= 0:
            path, self._pending_edit = self._pending_edit, None
            self.select_paths([path])
            QTimer.singleShot(0, self, self.rename_selected)
        if self._pending_scroll is not None and not self.loading and not self.model.loading_pending:
            value, self._pending_scroll = self._pending_scroll, None
            QTimer.singleShot(30, self, lambda: self.view.verticalScrollBar().setValue(value))
        self._update_placeholder()
        self.selection_changed.emit(self)

    def _update_placeholder(self) -> None:
        if self.location is None or self.model.loading_pending or self.model.rowCount() \
                or self.loading and not self.error:
            self.placeholder.hide()
            return
        scheme = self.location.scheme
        if self.error:
            icon = "dialog-warning" if scheme == "file" else "folder-remote"
            self.placeholder.show_message(icon, self.error, scheme == "file")
            return
        if self.model.total():
            self.placeholder.show_message("view-filter", "Keine sichtbaren Elemente\n(versteckt oder gefiltert)",
                                          False)
            return
        icon, text = {
            "file": ("folder", "Ordner ist leer"), "trash": ("user-trash", "Papierkorb ist leer"),
            "tag": ("tag", "Keine Elemente mit diesem Tag"), "search": ("edit-find", "Keine Treffer"),
            "recent": ("document-open-recent", "Noch nichts verwendet"),
            "network": ("network-workgroup", "Keine Netzwerkfreigaben gefunden"),
        }[scheme]
        self.placeholder.show_message(icon, text, False)

    def reload(self) -> None:
        """Neu laden und Auswahl sowie Scrollposition behalten."""
        if self.location is None:
            return
        selected = self.selected_paths()
        scroll = self.view.verticalScrollBar().value()
        self.ctx.folder_sizes.invalidate()
        if self.location.scheme == "search":
            self._run_search()
            return
        self._load(selected, scroll)

    def refresh_after_job(self) -> None:
        if self.location is None:
            return
        self.ctx.folder_sizes.invalidate()
        self._repaint()
        if self.location.scheme == "file":
            if self.watcher.directory:
                self.watcher.refresh()
            else:
                self.reload()
        elif self.location.scheme in ("trash", "tag", "recent", "search"):
            self.reload()

    def _entries_removed(self, removed) -> None:
        self.model.remove_paths(removed)
        self._after_flush()
        if self.ctx.index is not None:
            self.ctx.index.observe([], list(removed))

    def _entries_changed(self, entries) -> None:
        if any(e.is_dir for e in entries):
            self.ctx.folder_sizes.invalidate()
        self.model.update_entries(entries)
        self._after_flush()
        if self.ctx.index is not None:
            self.ctx.index.observe([e.path for e in entries], [])

    def _folder_gone(self) -> None:
        self.watcher.stop()
        self.model.clear()
        self.error = "Ordner existiert nicht mehr"
        self.loading = False
        self._update_placeholder()

    def _leave_error(self) -> None:
        if self.history.can_back():
            self.go_back()
        else:
            self.navigate(Location.file(paths.home()))

    def _tags_changed(self, changed) -> None:
        if self.location is None:
            return
        if self.location.scheme == "tag":
            self.reload()
            return
        wanted = [e.path for e in self.model.all_entries()
                  if not changed or e.path in changed]
        found = self.ctx.tags.tags_for_many(wanted)
        self.model.set_tags({path: found.get(path, ()) for path in wanted})
        self.watcher.refresh()

    # -- Verlauf
    def _apply_history(self, item) -> None:
        if item is None:
            return
        if not self.searchbar.isHidden():
            self.searchbar.reset()
            self.searchbar.hide()
        self.location = item.location
        self._load(item.selected, item.scroll)
        self.location_changed.emit(self)

    def go_back(self) -> None:
        if self.location and self.location.scheme == "search":
            self.stop_search()
            return
        self._remember_state()
        self._apply_history(self.history.back())

    def go_forward(self) -> None:
        self._remember_state()
        self._apply_history(self.history.forward())

    def go_to_history(self, index: int) -> None:
        self._remember_state()
        self._apply_history(self.history.go(index))

    def go_up(self) -> None:
        if self.location is None:
            return
        if self.location.scheme != "file":
            self.navigate(Location.file(paths.home()))
            return
        current = self.location.path
        if current != "/":
            self.navigate(Location.file(os.path.dirname(current)), select=[current])

    # -- Auswahl
    def selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.selection_model.selectedIndexes()})

    def selected_entries(self) -> list:
        return [entry for row in self.selected_rows() if (entry := self.model.entry(row)) is not None]

    def selected_paths(self) -> list[str]:
        return [entry.path for entry in self.selected_entries()]

    def select_rows(self, rows: list[int]) -> None:
        selection = QItemSelection()
        for row in rows:
            index = self.model.index(row, 0)
            selection.select(index, index)
        flags = QItemSelectionModel.SelectionFlag.ClearAndSelect
        if self.view_mode == "details":
            flags |= QItemSelectionModel.SelectionFlag.Rows
        self.selection_model.select(selection, flags)
        if rows:
            current = self.model.index(rows[0], 0)
            self.selection_model.setCurrentIndex(current, QItemSelectionModel.SelectionFlag.NoUpdate)

    def select_paths(self, wanted: list[str]) -> None:
        rows = [row for row in (self.model.row_of(p) for p in wanted) if row >= 0]
        self.select_rows(rows)
        if rows:
            self.view.scrollTo(self.model.index(rows[0], 0), QAbstractItemView.ScrollHint.EnsureVisible)

    def select_when_present(self, wanted: list[str]) -> None:
        self._pending_select = list(wanted)
        QTimer.singleShot(0, self, self._after_flush)

    def edit_when_present(self, path: str) -> None:
        """Für "Neuer Ordner": sobald sichtbar, direkt umbenennen."""
        self._pending_edit = path
        self.watcher.refresh()
        QTimer.singleShot(0, self, self._after_flush)

    def select_all(self) -> None:
        self.select_rows(list(range(self.model.rowCount())))

    def _selection_changed(self, *_args) -> None:
        self.selection_changed.emit(self)
        self._repaint()

    def rename_selected(self) -> None:
        rows = self.selected_rows()
        if len(rows) != 1 or self.location.scheme in ("trash", "network"):
            return
        index = self.model.index(rows[0], 0)
        self.view.scrollTo(index)
        self.view.setFocus()
        self.view.edit(index)

    def rename_requested(self, path: str, name: str) -> None:
        self.window_ref.rename(self, path, name)

    # -- Öffnen
    def activate(self, entries: list) -> None:
        if not entries:
            return
        folders = [e for e in entries if e.is_dir]
        files = [e for e in entries if not e.is_dir]
        if len(entries) == 1 and entries[0].extra.get("pseudo"):
            self.window_ref.open_network(self, entries[0])
            return
        if len(entries) == 1 and folders:
            self.navigate(Location.file(folders[0].path))
            return
        broken = [e for e in files if e.broken]
        if broken:
            self.toast.show_message(f"„{display_name(broken[0].name)}“ ist eine defekte Verknüpfung")
        self.open_in_new_tabs(folders)
        if self.location.scheme == "trash":
            if files:
                self.toast.show_message("Bitte zuerst wiederherstellen, um die Datei zu öffnen")
            return
        usable = [e.path for e in files if not e.broken]
        if len(usable) <= 20:
            if not mime.open_default(usable):
                self.toast.show_message("Öffnen nicht möglich" if shutil.which("xdg-open")
                                        else helpers.install_hint("xdg-open"))
        else:
            self.toast.show_message("Bitte höchstens 20 Dateien gleichzeitig öffnen")

    def open_in_new_tabs(self, entries: list) -> None:
        for entry in [e for e in entries if e.is_dir and not e.extra.get("pseudo")][:10]:
            self.window_ref.open_tab(Location.file(entry.path), switch=False)

    # -- Ablegen
    def accepts_drop(self) -> bool:
        return self.location is not None and self.location.scheme in ("file", "trash", "tag")

    def handle_drop(self, dropped: list[str], folder: str | None, modifiers, right: bool, position: QPoint) -> None:
        if folder is None:
            scheme = self.location.scheme
            if scheme == "trash":
                self.window_ref.trash_paths(dropped)
                return
            if scheme == "tag":
                self.window_ref.set_tag(dropped, self.location.path, True)
                return
            folder = self.current_directory()
        if folder:
            self.window_ref.drop_files(dropped, folder, modifiers, right, position)

    # -- Suche
    def start_search(self, text: str = "") -> None:
        if self.location is None:
            return
        if self.searchbar.isHidden():
            self._before_search = self.location if self.location.scheme != "search" else None
            self.searchbar.reset()
            self.searchbar.show()
        self.searchbar.edit.setFocus()
        if text:
            # Schnell getippte Zeichen anhängen statt zu ersetzen.
            self.searchbar.set_text(self.searchbar.text() + text)

    def type_to_search(self, text: str) -> None:
        if self.location and self.location.scheme == "file":
            self.start_search(text)

    def _search_origin(self) -> Location:
        return self._before_search or Location.file(paths.home())

    def _run_search(self) -> None:
        if self.searchbar.isHidden():
            return
        if self.location.scheme != "search":
            self._before_search = self.location
        query = self.searchbar.build_query()
        if query.is_empty:
            self.searchbar.set_busy(False)
            self.searchbar.status_label.clear()
            if self.location.scheme == "search":
                self.navigate(self._search_origin(), record=False, keep_search=True)
            return
        origin = self._search_origin()
        scope = self.searchbar.scope()
        root = origin.path if origin.scheme == "file" else str(paths.home())
        provider = self._provider_for("search")
        provider.query = query
        self._search_sort = None
        self.navigate(Location.search(self.searchbar.text(), scope, root), record=False)

    def _search_status(self, generation: int, text: str) -> None:
        if generation == self.generation:
            self.searchbar.status_label.setText(text)

    def stop_search(self) -> None:
        if self.searchbar.isHidden():
            return
        self.searchbar.reset()
        self.searchbar.hide()
        if self.location.scheme == "search":
            self.navigate(self._search_origin(), record=False)
        self.view.setFocus()

    def _focus_results(self) -> None:
        self.view.setFocus()
        if not self.selected_rows() and self.model.rowCount():
            self.select_rows([0])

    # -- Filter
    def open_filter(self) -> None:
        if self.location.scheme != "file":
            return
        self.filter_bar.show()
        self.filter_edit.setFocus()

    def _filter_typed(self, text: str) -> None:
        self.model.set_filter(name=text)
        self._after_flush()

    def set_category(self, key: str, label: str) -> None:
        self.category_button.setText(label)
        self.model.set_filter(category=key)
        self._after_flush()

    def close_filter(self) -> None:
        if self.filter_bar.isHidden():
            return
        self.filter_bar.hide()
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self.category_button.setText("Alle Typen")
        self.model.set_filter(name="", category="")
        self._after_flush()
        self.view.setFocus()

    def escape(self) -> None:
        if not self.searchbar.isHidden():
            self.stop_search()
        elif not self.filter_bar.isHidden():
            self.close_filter()
        else:
            self.selection_model.clearSelection()

    def shutdown(self) -> None:
        self.generation += 1
        self.watcher.stop()
        for provider in self._providers.values():
            provider.cancel()
            keep_until_finished(provider, provider.threads)
