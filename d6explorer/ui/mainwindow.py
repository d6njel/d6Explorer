"""Hauptfenster: Aufbau, Aktionen und Tastenkürzel."""
from __future__ import annotations

import logging
import os
import shutil

from PySide6.QtCore import QByteArray, QPoint, Qt
from PySide6.QtGui import QAction, QActionGroup, QKeySequence
from PySide6.QtWidgets import (QDialog, QFileDialog, QMainWindow, QMenu, QMessageBox, QSplitter, QVBoxLayout,
                               QWidget)

from .. import APP_NAME, VERSION, paths
from ..core import archives, clipboard, devices, mime, network
from ..core.archives import CompressJob, ExtractJob
from ..core.batchrename import BatchRenameJob
from ..core.fileops import (CopyJob, CreateFileJob, CreateFolderJob, DeleteJob, EmptyTrashJob, LinkJob, MoveJob,
                            RenameJob, RestoreJob, TrashJob)
from ..core.location import Location
from ..core.tags import ORDER as TAG_ORDER
from ..core.undo import UndoRecord
from ..util import fsutil, helpers
from ..util.format import display_name, format_count
from . import contextmenu, dnd, icons
from ..core import background
from .dialogs import confirm
from .dialogs.batchrename import BatchRenameDialog
from .dialogs.compress import CompressDialog
from .dialogs.connect import ConnectDialog
from .dialogs.openwith import OpenWithDialog
from .dialogs.properties import PropertiesDialog
from .dialogs.settings import SettingsDialog, ShortcutsDialog
from .headerbar import HeaderBar
from .pane import BrowserPane
from .preview import QuickPreview
from .sidebar import Sidebar
from .statusbar import StatusBar
from .tabs import TabPage, Tabs

log = logging.getLogger(__name__)

SORT_KEYS = (("name", "Name"), ("size", "Größe"), ("type", "Typ"), ("mtime", "Geändert"), ("tags", "Tags"))
VIEW_NAMES = (("icons", "Symbole"), ("list", "Liste"), ("details", "Details"))
THEMES = (("system", "System"), ("light", "Hell"), ("dark", "Dunkel"))
SAVABLE_SCHEMES = ("file", "trash", "tag", "recent")


class MainWindow(QMainWindow):
    def __init__(self, ctx, locations: list[Location] | None = None, select: list[str] | None = None):
        super().__init__()
        self.ctx = ctx
        self.actions_by_name: dict[str, QAction] = {}
        self._dialogs: set = set()
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 720)

        self.header = HeaderBar(ctx)
        self.sidebar = Sidebar(ctx, self)
        self.tabs = Tabs()
        self.statusbar = StatusBar(ctx)
        self.preview_window = QuickPreview(ctx, self)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setObjectName("MainSplitter")
        self.splitter.addWidget(self.sidebar)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(1, False)
        self.splitter.setHandleWidth(1)
        width = ctx.settings.get("sidebar_width")
        self.splitter.setSizes([width, max(300, self.width() - width)])

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.header)
        layout.addWidget(self.splitter, 1)
        layout.addWidget(self.statusbar)
        self.setCentralWidget(central)
        self.statusbar.setVisible(ctx.settings.get("show_statusbar"))

        self._create_actions()
        self._connect_widgets()
        geometry = ctx.settings.get("window_geometry")
        if geometry:
            self.restoreGeometry(QByteArray.fromBase64(geometry.encode("ascii")))

        for number, location in enumerate(locations or [Location.file(paths.home())]):
            self.open_tab(location, switch=number == 0, select=select if number == 0 else None)
        self.current_pane().view.setFocus()

    # ------------------------------------------------------------ Aufbau
    def _action(self, name: str, text: str, callback, shortcuts=(), icon_name: str = "",
                checkable: bool = False) -> QAction:
        action = QAction(text, self)
        if icon_name:
            action.setIcon(icons.icon(icon_name))
        action.setShortcuts([QKeySequence(s) for s in shortcuts])
        action.setCheckable(checkable)
        action.triggered.connect(lambda checked=False: callback(checked) if checkable else callback())
        self.addAction(action)
        self.actions_by_name[name] = action
        return action

    def _create_actions(self) -> None:
        a = self._action
        settings = self.ctx.settings
        a("new_window", "Neues Fenster", lambda: self.ctx.new_window([self.current_pane().location]),
          ["Ctrl+N"], "window-new")
        a("new_tab", "Neuer Tab", lambda: self.open_tab(self.current_pane().location), ["Ctrl+T"], "tab-new")
        a("close_tab", "Tab schließen", lambda: self.close_tab(self.tabs.currentIndex()), ["Ctrl+W"], "tab-close")
        a("next_tab", "Nächster Tab", lambda: self.cycle_tab(1), ["Ctrl+Tab"])
        a("previous_tab", "Voriger Tab", lambda: self.cycle_tab(-1), ["Ctrl+Shift+Tab", "Ctrl+Shift+Backtab"])
        a("quit", "Beenden", self.ctx.quit, ["Ctrl+Q"], "application-exit")
        a("new_folder", "Neuer Ordner", self.new_folder, ["Ctrl+Shift+N"], "folder-new")
        a("copy", "Kopieren", lambda: self.copy_selection(False), ["Ctrl+C"], "edit-copy")
        a("cut", "Ausschneiden", lambda: self.copy_selection(True), ["Ctrl+X"], "edit-cut")
        a("paste", "Einfügen", self.paste, ["Ctrl+V"], "edit-paste")
        a("paste_link", "Als Verknüpfung einfügen", self.paste_link, ["Ctrl+Shift+V"])
        a("undo", "Rückgängig", self.undo, ["Ctrl+Z"], "edit-undo")
        a("rename", "Umbenennen", self.rename_selection, ["F2"], "edit-rename")
        a("trash", "In den Papierkorb", self.trash_selection, ["Del"], "user-trash")
        a("delete", "Endgültig löschen", lambda: self.delete_paths(self._selected_files()), ["Shift+Del"])
        a("select_all", "Alles auswählen", lambda: self.current_pane().select_all(), ["Ctrl+A"])
        a("search", "Suchen", self.start_search, ["Ctrl+F"], "edit-find")
        a("filter", "Schnellfilter", lambda: self.current_pane().open_filter(), ["Ctrl+I"], "view-filter")
        a("location", "Pfad eingeben", self.header.path_bar.start_edit, ["Ctrl+L"])
        a("reload", "Neu laden", lambda: self.current_pane().reload(), ["F5"], "view-refresh")
        a("hidden", "Versteckte Dateien anzeigen", lambda on: settings.set("show_hidden", on), ["Ctrl+H"],
          checkable=True)
        a("statusbar", "Statusleiste anzeigen", lambda on: settings.set("show_statusbar", on), checkable=True)
        for number, (mode, label) in enumerate(VIEW_NAMES, start=1):
            a(f"view_{mode}", label, lambda mode=mode: self.choose_view(mode), [f"Ctrl+{number}"])
        a("zoom_in", "Vergrößern", lambda: self.current_pane().zoom(1), ["Ctrl++", "Ctrl+="], "zoom-in")
        a("zoom_out", "Verkleinern", lambda: self.current_pane().zoom(-1), ["Ctrl+-"], "zoom-out")
        a("zoom_reset", "Normalgröße", lambda: self.current_pane().zoom(0), ["Ctrl+0"], "zoom-original")
        a("properties", "Eigenschaften", self.properties_selection, ["Alt+Return", "Alt+Enter"],
          "document-properties")
        a("bookmark", "Zu Favoriten hinzufügen", self.bookmark_selection, ["Ctrl+D"], "bookmark-new")
        a("back", "Zurück", lambda: self.current_pane().go_back(), ["Alt+Left"])
        a("forward", "Vorwärts", lambda: self.current_pane().go_forward(), ["Alt+Right"])
        a("up", "Übergeordneter Ordner", lambda: self.current_pane().go_up(), ["Alt+Up"], "go-up")
        a("terminal", "Terminal hier öffnen", lambda: self.open_terminal(), ["F4"], "utilities-terminal")
        a("split", "Geteilte Ansicht", self.toggle_split, ["F3"], "view-split-left-right")
        for number, color in enumerate(TAG_ORDER, start=1):
            a(f"tag_{color}", f"Tag {number}", lambda color=color: self.toggle_tag(color), [f"Ctrl+Alt+{number}"])
        a("tag_clear", "Tags entfernen", lambda: self.clear_tags(self._selected_files()), ["Ctrl+Alt+0"])
        a("settings", "Einstellungen …", self.show_settings, ["Ctrl+,"], "configure")
        a("shortcuts", "Tastenkürzel", self.show_shortcuts, ["Ctrl+F1"], "preferences-desktop-keyboard")
        a("about", f"Über {APP_NAME}", self.show_about, icon_name="help-about")
        self._sync_actions()

    def _sync_actions(self) -> None:
        self.actions_by_name["hidden"].setChecked(self.ctx.settings.get("show_hidden"))
        self.actions_by_name["statusbar"].setChecked(self.ctx.settings.get("show_statusbar"))

    def _connect_widgets(self) -> None:
        header = self.header
        header.back.clicked.connect(lambda: self.current_pane().go_back())
        header.forward.clicked.connect(lambda: self.current_pane().go_forward())
        header.back_menu.aboutToShow.connect(self._fill_history)
        header.search.clicked.connect(self._search_clicked)
        header.view_menu.aboutToShow.connect(self._fill_view_menu)
        header.menu.aboutToShow.connect(self._fill_main_menu)
        header.path_bar.navigate.connect(lambda location: self.current_pane().navigate(location))
        header.path_bar.open_new_tab.connect(self.open_tab)
        header.path_bar.dropped.connect(self.drop_files)
        header.path_bar.edit_closed.connect(lambda: self.current_pane().view.setFocus())
        self.sidebar.navigate.connect(lambda location: self.current_pane().navigate(location))
        self.sidebar.open_new_tab.connect(self.open_tab)
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.dropped.connect(self._dropped_on_tab)
        self.splitter.splitterMoved.connect(
            lambda position, _i: self.ctx.settings.set("sidebar_width", max(150, position)))
        self.ctx.settings.changed.connect(self._setting_changed)
        self.ctx.monitor.devices_changed.connect(self._devices_changed)

    def _setting_changed(self, key: str) -> None:
        if key == "show_statusbar":
            self.statusbar.setVisible(self.ctx.settings.get(key))
        if key in ("show_hidden", "show_statusbar"):
            self._sync_actions()

    def _devices_changed(self, _devices) -> None:
        if self.tabs.count():
            self.header.path_bar.set_location(self.current_pane().location)
            self.statusbar.refresh_usage()

    def choose_view(self, mode: str) -> None:
        self.ctx.settings.set("view_mode", mode)
        # Auch wenn die Einstellung gleich blieb (Ergebnisliste zeigt gerade Details).
        self.current_pane().set_view_mode(mode)

    # ------------------------------------------------------------ Menüs
    def _fill_history(self) -> None:
        menu = self.header.back_menu
        menu.clear()
        pane = self.current_pane()
        history = pane.history
        for index in range(history.index - 1, max(-1, history.index - 16), -1):
            label = history.items[index].location.display_name()
            menu.addAction(label).triggered.connect(lambda _c=False, index=index: pane.go_to_history(index))

    def add_view_submenus(self, menu: QMenu) -> None:
        view = menu.addMenu(icons.icon("view-list-icons"), "Ansicht")
        for mode, _label in VIEW_NAMES:
            action = self.actions_by_name[f"view_{mode}"]
            action.setCheckable(True)
            action.setChecked(self.current_pane().view_mode == mode)
            view.addAction(action)
        self._add_sort_entries(menu.addMenu(icons.icon("view-sort", "view-sort-ascending"), "Sortierung"))

    def _add_sort_entries(self, menu: QMenu) -> None:
        settings = self.ctx.settings
        pane = self.current_pane()
        group = QActionGroup(menu)
        for key, label in SORT_KEYS:
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(pane.sort_parameters()[0] == key)
            group.addAction(action)
            action.triggered.connect(lambda _c=False, key=key: pane.sort_by_column(key)
                                     if pane.location.scheme in ("search", "recent")
                                     else settings.set("sort_key", key))
        menu.addSeparator()
        direction = QActionGroup(menu)
        for descending, label in ((False, "Aufsteigend"), (True, "Absteigend")):
            action = menu.addAction(label)
            action.setCheckable(True)
            action.setChecked(settings.get("sort_desc") == descending)
            direction.addAction(action)
            action.triggered.connect(lambda _c=False, value=descending: settings.set("sort_desc", value))
        menu.addSeparator()
        folders = menu.addAction("Ordner zuerst")
        folders.setCheckable(True)
        folders.setChecked(settings.get("folders_first"))
        folders.triggered.connect(lambda on: settings.set("folders_first", on))

    def _fill_view_menu(self) -> None:
        menu = self.header.view_menu
        menu.clear()
        for mode, _label in VIEW_NAMES:
            action = self.actions_by_name[f"view_{mode}"]
            action.setCheckable(True)
            action.setChecked(self.current_pane().view_mode == mode)
            menu.addAction(action)
        menu.addSeparator()
        self._add_sort_entries(menu.addMenu(icons.icon("view-sort", "view-sort-ascending"), "Sortieren nach"))
        zoom = menu.addMenu(icons.icon("zoom-in"), "Zoom")
        for name in ("zoom_in", "zoom_out", "zoom_reset"):
            zoom.addAction(self.actions_by_name[name])
        menu.addAction(self.actions_by_name["hidden"])
        menu.addAction(self.actions_by_name["filter"])

    def _fill_main_menu(self) -> None:
        menu = self.header.menu
        menu.clear()
        for name in ("new_window", "new_tab", "new_folder", "undo"):
            menu.addAction(self.actions_by_name[name])
        menu.addSeparator()
        menu.addAction(self.actions_by_name["hidden"])
        menu.addAction(self.actions_by_name["statusbar"])
        menu.addAction(self.actions_by_name["split"])
        self.add_view_submenus(menu)
        theme = menu.addMenu(icons.icon("preferences-desktop-theme"), "Theme")
        group = QActionGroup(theme)
        for mode, label in THEMES:
            action = theme.addAction(label)
            action.setCheckable(True)
            action.setChecked(self.ctx.settings.get("theme_mode") == mode)
            group.addAction(action)
            action.triggered.connect(lambda _c=False, mode=mode: self.ctx.settings.set("theme_mode", mode))
        menu.addSeparator()
        for name in ("settings", "shortcuts", "about", "quit"):
            menu.addAction(self.actions_by_name[name])

    # ------------------------------------------------------------ Tabs
    def _create_pane(self) -> BrowserPane:
        pane = BrowserPane(self.ctx, self)
        pane.location_changed.connect(self._pane_changed)
        pane.selection_changed.connect(self._selection_changed)
        pane.focused.connect(self._pane_focused)
        pane.preview_requested.connect(self.preview)
        pane.context_menu_requested.connect(self.show_context_menu)
        return pane

    def open_tab(self, location: Location, switch: bool = True, select: list[str] | None = None) -> BrowserPane:
        if location.scheme == "search" or location.scheme == "network" and "://" in location.path:
            location = Location.file(paths.home())
        pane = self._create_pane()
        page = TabPage(pane)
        index = self.tabs.addTab(page, location.display_name())
        if switch:
            self.tabs.setCurrentIndex(index)
        pane.navigate(location, select=select)
        return pane

    def close_tab(self, index: int) -> None:
        if self.tabs.count() <= 1:
            self.close()
            return
        page = self.tabs.widget(index)
        for pane in page.panes():
            pane.shutdown()
        self.tabs.removeTab(index)
        page.deleteLater()

    def cycle_tab(self, step: int) -> None:
        if self.tabs.count():
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + step) % self.tabs.count())

    def toggle_split(self) -> None:
        page = self.tabs.currentWidget()
        if page.count() == 2:
            other = next(p for p in page.panes() if p is not page.active)
            other.shutdown()
            other.setParent(None)
            other.deleteLater()
        else:
            location = page.active.location
            pane = self._create_pane()
            page.addWidget(pane)
            page.setSizes([page.width() // 2, page.width() // 2])
            pane.navigate(location if location.scheme != "search" else Location.file(paths.home()))
            page.active = pane
            pane.view.setFocus()
        self._update_header()

    def current_pane(self) -> BrowserPane:
        page = self.tabs.currentWidget()
        return page.active if page else None

    def panes(self) -> list[BrowserPane]:
        return self.tabs.panes()

    def _tab_changed(self, _index: int) -> None:
        if self.tabs.currentWidget() is not None:
            self._update_header()
            self.current_pane().view.setFocus()

    def _pane_focused(self, pane) -> None:
        page = self.tabs.currentWidget()
        if page is not None and pane in page.panes() and page.active is not pane:
            page.active = pane
            self._update_header()

    def _pane_changed(self, pane) -> None:
        for index, page in enumerate(self.tabs.pages()):
            if page.active is pane:
                title = pane.location.display_name()
                if pane.location.scheme == "tag":
                    title = f"Tag: {self.ctx.settings.get('tag_labels').get(pane.location.path, pane.location.path)}"
                self.tabs.setTabText(index, title.replace("&", "&&"))
                self.tabs.setTabToolTip(index, display_name(pane.location.path) if pane.location.is_file else title)
        if pane is self.current_pane():
            self._update_header()

    def _update_header(self) -> None:
        pane = self.current_pane()
        if pane is None or pane.location is None:
            return
        page = self.tabs.currentWidget()
        for other in page.panes():
            other.set_marker(page.count() > 1, other is pane)
        location = pane.location
        shown = location
        if location.scheme == "tag":
            shown = Location("tag", self.ctx.settings.get("tag_labels").get(location.path, location.path))
        self.header.path_bar.set_location(shown)
        self.header.back.setEnabled(pane.history.can_back() or location.scheme == "search")
        self.header.forward.setEnabled(pane.history.can_forward())
        self.header.search.setChecked(not pane.searchbar.isHidden())
        self.setWindowTitle(f"{shown.display_name()} – {APP_NAME}")
        self.sidebar.set_current(location)
        self.statusbar.show_pane(pane)
        self.statusbar.set_usage_path(self._usage_path(pane))

    def _usage_path(self, pane) -> str:
        """Laufwerk des aktuellen Pfads; bei virtuellen Orten das der Auswahl bzw. Home."""
        if pane.location.is_file:
            return pane.location.path
        if pane.location.scheme in ("tag", "search", "recent"):
            selected = pane.selected_paths()
            if selected:
                return os.path.dirname(selected[0])
        return str(paths.home())

    def _selection_changed(self, pane) -> None:
        if pane is not self.current_pane():
            return
        self.statusbar.show_pane(pane)
        if not pane.location.is_file and pane.location.scheme != "network":
            usage = self._usage_path(pane)
            if usage != self.statusbar._path:
                self.statusbar.set_usage_path(usage)

    def _dropped_on_tab(self, index: int, dropped, modifiers, right: bool, position: QPoint) -> None:
        self.tabs.widget(index).active.handle_drop(dropped, None, modifiers, right, position)

    def _search_clicked(self) -> None:
        pane = self.current_pane()
        if pane.searchbar.isHidden():
            pane.start_search()
        else:
            pane.stop_search()
        self.header.search.setChecked(not pane.searchbar.isHidden())

    def start_search(self) -> None:
        self.current_pane().start_search()
        self.header.search.setChecked(True)

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.BackButton:
            self.current_pane().go_back()
        elif event.button() == Qt.MouseButton.ForwardButton:
            self.current_pane().go_forward()
        else:
            super().mousePressEvent(event)

    def show_context_menu(self, pane, position: QPoint, on_item: bool) -> None:
        self._pane_focused(pane)
        menu = self.context_menu(pane, on_item)
        menu.exec(position)
        menu.deleteLater()

    def context_menu(self, pane, on_item: bool) -> QMenu:
        entries = pane.selected_entries()
        if on_item and entries:
            return contextmenu.file_menu(self, pane, entries)
        return contextmenu.background_menu(self, pane)

    # ------------------------------------------------------------ Vorgänge
    def toast(self, text: str, action: str = "", callback=None) -> None:
        self.current_pane().toast.show_message(text, action, callback)

    def run_job(self, job, on_done=None) -> None:
        job.owner = self
        job.on_done = on_done
        self.ctx.submit(job)

    def _selected_files(self) -> list[str]:
        return [e.path for e in self.current_pane().selected_entries() if not e.extra.get("pseudo")]

    def copy_selection(self, cut: bool) -> None:
        pane = self.current_pane()
        files = self._selected_files()
        if not files:
            return
        if cut and pane.location.scheme == "trash":
            self.toast("Im Papierkorb bitte „Wiederherstellen“ verwenden")
            return
        clipboard.set_files(files, cut)
        self.ctx.update_cut_paths()
        verb = "ausgeschnitten" if cut else "kopiert"
        self.toast(f"{format_count(len(files))} {verb}")

    def paste(self, destination: str | None = None) -> None:
        found = clipboard.get_files()
        destination = destination or self.current_pane().current_directory()
        if not found:
            return
        if not destination:
            self.toast("Hier kann nichts eingefügt werden")
            return
        files, cut = found
        job = (MoveJob if cut else CopyJob)(files, destination)

        def done(result):
            if cut and result.ok:
                clipboard.clear()
                self.ctx.update_cut_paths()

        self.run_job(job, done)

    def paste_link(self) -> None:
        found = clipboard.get_files()
        destination = self.current_pane().current_directory()
        if found and destination:
            self.run_job(LinkJob(found[0], destination))

    def undo(self) -> None:
        job = self.ctx.undo.undo()
        if job is None:
            self.toast("Nichts rückgängig zu machen")
            return
        self.run_job(job)

    def trash_selection(self) -> None:
        files = self._selected_files()
        if self.current_pane().location.scheme == "trash":
            self.delete_paths(files)
        else:
            self.trash_paths(files)

    def trash_paths(self, files: list[str]) -> None:
        if not files:
            return
        if self.ctx.settings.get("confirm_trash") and not confirm.ask(
                self, f"{format_count(len(files))} in den Papierkorb verschieben?", accept="Verschieben"):
            return
        self.run_job(TrashJob(files))

    def delete_paths(self, files: list[str]) -> None:
        if not files:
            return
        what = f"„{display_name(os.path.basename(files[0]))}“" if len(files) == 1 else format_count(len(files))
        if self.ctx.settings.get("confirm_delete") and not confirm.ask(
                self, f"{what} endgültig löschen?", "Dies kann nicht rückgängig gemacht werden.",
                "Endgültig löschen", destructive=True):
            return
        self.run_job(DeleteJob(files))

    def restore_selected(self, pane) -> None:
        items = [e.extra["trash_item"] for e in pane.selected_entries() if "trash_item" in e.extra]
        if not items:
            self.toast("Bitte zuerst Elemente auswählen")
            return
        self.run_job(RestoreJob(items))

    def empty_trash(self) -> None:
        if confirm.ask(self, "Den Papierkorb leeren?", "Alle Elemente darin werden endgültig gelöscht.",
                       "Papierkorb leeren", destructive=True):
            self.run_job(EmptyTrashJob())

    def _create(self, job) -> None:
        pane = self.current_pane()
        directory = pane.current_directory()

        def done(result):
            # Der Tab kann inzwischen geschlossen oder woanders sein.
            if result.ok and job.results and pane in self.panes() and pane.current_directory() == directory:
                pane.edit_when_present(job.results[0])

        job.select_results = False  # stattdessen direkt umbenennen
        self.run_job(job, done)

    def new_folder(self) -> None:
        directory = self.current_pane().current_directory()
        if directory:
            self._create(CreateFolderJob(directory))

    def new_file(self, name: str, template: str | None = None) -> None:
        directory = self.current_pane().current_directory()
        if directory:
            self._create(CreateFileJob(directory, name, template))

    def rename_selection(self) -> None:
        pane = self.current_pane()
        files = self._selected_files()
        if pane.location.scheme == "trash" or not files:
            return
        if len(files) == 1:
            pane.rename_selected()
        else:
            self.batch_rename(files)

    def rename(self, pane, path: str, name: str) -> None:
        self.run_job(RenameJob(path, name))

    def batch_rename(self, files: list[str]) -> None:
        dialog = BatchRenameDialog(self, files)
        if dialog.exec():
            self.run_job(BatchRenameJob(dialog.entries))

    def create_links(self, files: list[str]) -> None:
        self.run_job(LinkJob(files, os.path.dirname(files[0])))

    def add_bookmarks(self, folders: list[str]) -> None:
        for folder in folders:
            if os.path.isdir(folder):
                self.ctx.bookmarks.add(folder)

    def bookmark_selection(self) -> None:
        pane = self.current_pane()
        folders = [e.path for e in pane.selected_entries() if e.is_dir and not e.extra.get("pseudo")]
        if not folders and pane.current_directory():
            folders = [pane.current_directory()]
        self.add_bookmarks(folders)

    # -- Tags
    def _apply_tags(self, function, title: str) -> None:
        try:
            previous = function()
        except (OSError, ValueError) as error:
            self.toast(f"Tags konnten nicht geändert werden: {error}")
            return
        if previous:
            self.ctx.undo.push(UndoRecord("tag", previous, title))

    def set_tag(self, files: list[str], color: str, on: bool) -> None:
        if files and self.ctx.tags is not None:
            label = self.ctx.settings.get("tag_labels")[color]
            self._apply_tags(lambda: self.ctx.tags.set_tag(files, color, on), f"Tag „{label}“")

    def toggle_tag(self, color: str) -> None:
        files = self._selected_files()
        if not files or self.ctx.tags is None:
            return
        found = self.ctx.tags.tags_for_many(files)
        self.set_tag(files, color, not all(color in found.get(f, ()) for f in files))

    def clear_tags(self, files: list[str]) -> None:
        if files and self.ctx.tags is not None:
            self._apply_tags(lambda: self.ctx.tags.clear(files), "Tags entfernt")

    # -- Drag & Drop
    def drop_files(self, dropped: list[str], folder: str, modifiers, right: bool, position: QPoint) -> None:
        sources = dnd.usable_sources(dropped, folder)
        if not sources or not os.path.isdir(folder):
            return
        action = dnd.ask_action(self, position) if right else dnd.determine_action(sources, folder, modifiers)
        if action:
            self.run_job(dnd.job_for(action, sources, folder))

    # -- Öffnen
    def open_with(self, entries: list) -> None:
        name = mime.entry_mime(entries[0])
        dialog = OpenWithDialog(self, name)
        if not dialog.exec() or dialog.selected_app() is None:
            return
        app = dialog.selected_app()
        if dialog.remember.isChecked():
            if shutil.which("xdg-mime"):
                background.run(lambda: mime.set_default_app(app.id, name))
            else:
                self.toast(helpers.install_hint("xdg-mime"))
        if not mime.open_with(app, [e.path for e in entries]):
            self.toast(f"„{app.name}“ konnte nicht gestartet werden")

    def open_terminal(self, directory: str | None = None) -> None:
        pane = self.current_pane()
        directory = directory or pane.current_directory()
        if directory and not mime.open_terminal(directory):
            self.toast("Kein Terminal gefunden. Bitte eines installieren, z. B. Konsole, "
                       "GNOME-Terminal oder xterm.")

    # -- Archive
    def extract(self, files: list[str], mode: str) -> None:
        self.run_job(ExtractJob([f for f in files if archives.archive_kind(f)], os.path.dirname(files[0]), mode))

    def extract_to(self, files: list[str]) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Entpacken nach", os.path.dirname(files[0]))
        if folder:
            self.run_job(ExtractJob(files, folder, "here"))

    def compress(self, files: list[str]) -> None:
        suggestion = archives.base_name(files[0]) if len(files) == 1 and os.path.isfile(files[0]) \
            else os.path.basename(files[0]) if len(files) == 1 else os.path.basename(os.path.dirname(files[0]))
        dialog = CompressDialog(self, display_name(suggestion or "Archiv"))
        if dialog.exec():
            name, fmt, password = dialog.values()
            self.run_job(CompressJob(files, os.path.dirname(files[0]), name, fmt, password))

    # -- Fenster
    def _keep(self, dialog) -> None:
        """Nicht-modalen Dialog anzeigen und bis zum Schließen festhalten."""
        self._dialogs.add(dialog)
        dialog.finished.connect(lambda _r: (self._dialogs.discard(dialog), dialog.deleteLater()))
        dialog.show()

    def show_properties(self, files: list[str]) -> PropertiesDialog | None:
        existing = [f for f in files if os.path.lexists(f)]
        if not existing:
            return None
        dialog = PropertiesDialog(self.ctx, self, existing)
        self._keep(dialog)
        return dialog

    def properties_selection(self) -> None:
        pane = self.current_pane()
        files = self._selected_files()
        if not files and pane.current_directory():
            files = [pane.current_directory()]
        self.show_properties(files)

    def preview(self, pane) -> None:
        if self.preview_window.isVisible():
            self.preview_window.close()
        elif not any(e.extra.get("pseudo") for e in pane.selected_entries()):
            self.preview_window.show_for(pane)

    def show_settings(self) -> SettingsDialog:
        dialog = SettingsDialog(self.ctx, self)
        self._keep(dialog)
        return dialog

    def show_shortcuts(self) -> ShortcutsDialog:
        dialog = ShortcutsDialog(self)
        self._keep(dialog)
        return dialog

    def show_about(self) -> None:
        QMessageBox.about(self, f"Über {APP_NAME}",
                          f"{APP_NAME} {VERSION}\nEin eigener Dateimanager mit Python und Qt (PySide6).")

    # -- Netzwerk
    def connect_server(self, url: str) -> None:
        dialog = ConnectDialog(self, url)
        dialog.connected.connect(self._server_connected)
        self._keep(dialog)

    def _server_connected(self, path: str) -> None:
        self.sidebar.build_network()
        self.sidebar.refresh_state()
        self.current_pane().navigate(Location.file(path))

    def open_network(self, pane, entry) -> None:
        url = entry.extra.get("url", entry.path)
        if "://" in url:
            self.connect_server(url)
        elif url.startswith("/"):
            pane.navigate(Location.file(url))
        else:
            pane.navigate(Location("network", url))

    def forget_server(self, url: str) -> None:
        network.remove_place(url)
        self.sidebar.build_network()
        self.current_pane().reload()

    def _warn(self, title: str, text: str) -> None:
        box = QMessageBox(QMessageBox.Icon.Warning, title, text, QMessageBox.StandardButton.Ok, self)
        box.setTextFormat(Qt.TextFormat.PlainText)
        self._keep(box)

    def disconnect_share(self, share: dict) -> None:
        self.ctx.release_path(share["path"])

        def done(message, error):
            if message or error:
                self._warn("Trennen", str(message or error))
            self.sidebar.refresh_state()

        background.run(lambda: network.disconnect(share), done)

    # -- Geräte
    def mount_device(self, device) -> None:
        self.toast(f"„{device.name}“ wird eingehängt …")

        def done(mountpoint, error):
            self.ctx.devices_dirty()
            if error:
                self._warn("Einhängen", str(error))
            else:
                self.current_pane().navigate(Location.file(mountpoint))

        background.run(lambda: devices.mount(device), done)

    def _release_device(self, device) -> bool:
        """Vorbereitung zum Aushängen; False, wenn noch ein Vorgang läuft."""
        point = device.mountpoint
        if point and any(fsutil.is_subpath(p, point) for p in self.ctx.jobs.busy_paths()):
            self._warn("Gerät wird benutzt", "Vorgang läuft noch. Bitte warten oder abbrechen.")
            return False
        if point:
            self.ctx.release_path(point)
        return True

    def eject_device(self, device, function=None) -> None:
        if not self._release_device(device):
            return
        function = function or devices.eject

        def done(message, error):
            self.ctx.devices_dirty()
            if error:
                self._warn("Auswerfen", str(error))
            else:
                self.toast(message or f"„{device.name}“ wurde ausgehängt.")

        background.run(lambda: function(device), done)

    def unmount_device(self, device) -> None:
        self.eject_device(device, devices.unmount)

    # ------------------------------------------------------------ Ende
    def save_state(self) -> None:
        settings = self.ctx.settings
        open_tabs = [page.active.location.to_uri() for page in self.tabs.pages()
                     if page.active.location.scheme in SAVABLE_SCHEMES]
        settings.set("last_tabs", open_tabs)
        settings.set("window_geometry", bytes(self.saveGeometry().toBase64()).decode("ascii"))

    def _open_question(self) -> QDialog | None:
        """Offener modaler Dialog dieses Fensters (Konflikt, Passwort, Bestätigung …)."""
        return next((d for d in self.findChildren(QDialog) if d.isVisible() and d.isModal()), None)

    def closeEvent(self, event) -> None:
        question = self._open_question()
        if question is not None:
            # Sonst würde der Dialog zerstört, während noch auf seine Antwort gewartet wird.
            question.raise_()
            question.activateWindow()
            event.ignore()
            return
        if not self.ctx.may_close(self):
            event.ignore()
            return
        try:
            self.save_state()
        except OSError:
            log.exception("Fensterzustand konnte nicht gespeichert werden")
        self.preview_window.close()
        for pane in self.panes():
            pane.shutdown()
        self.ctx.window_closed(self)
        event.accept()
