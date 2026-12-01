"""Kontextmenüs für Dateien und den Ordnerhintergrund."""
from __future__ import annotations

import os
import shutil

from PySide6.QtCore import QSize
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QMenu, QToolButton, QWidget, QWidgetAction

from .. import paths
from ..core import archives, clipboard, network
from ..core.location import Location
from ..core.tags import ORDER as TAG_ORDER
from ..util import proc
from ..util.format import display_name
from . import icons


class TagRow(QWidget):
    """Sieben anklickbare Farbkreise; ein Haken zeigt gesetzte Tags."""

    def __init__(self, menu: QMenu, window, files: list[str]):
        super().__init__(menu)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 3, 10, 3)
        layout.setSpacing(2)
        found = window.ctx.tags.tags_for_many(files)
        labels = window.ctx.settings.get("tag_labels")
        hidden = window.ctx.settings.get("tag_hidden")
        self.buttons: dict[str, QToolButton] = {}
        for color in TAG_ORDER:
            if color in hidden:
                continue
            checked = all(color in found.get(p, ()) for p in files)
            button = QToolButton()
            button.setAutoRaise(True)
            button.setIcon(icons.tag_dot(color, 18, checked))
            button.setIconSize(QSize(18, 18))
            button.setToolTip(labels[color])
            button.clicked.connect(lambda _c=False, color=color, on=not checked: (
                menu.close(), window.set_tag(files, color, on)))
            self.buttons[color] = button
            layout.addWidget(button)
        layout.addStretch()


def _add(menu: QMenu, label: str, callback, icon_name: str = "", shortcut: str = "", enabled: bool = True):
    text = f"{label}\t{shortcut}" if shortcut else label
    action = menu.addAction(icons.icon(icon_name), text) if icon_name else menu.addAction(text)
    action.triggered.connect(lambda _c=False: callback())
    action.setEnabled(enabled)
    return action


def _open_in_dolphin(window, path: str) -> None:
    if not proc.spawn_detached("dolphin", ["--new-window", path]):
        window.toast("Dolphin konnte nicht gestartet werden")


def file_menu(window, pane, entries: list) -> QMenu:
    menu = QMenu(window)
    files = [e.path for e in entries]
    single = entries[0] if len(entries) == 1 else None
    scheme = pane.location.scheme

    if scheme == "trash":
        _add(menu, "Wiederherstellen", lambda: window.restore_selected(pane), "edit-undo")
        if single and single.is_dir:
            _add(menu, "Öffnen", lambda: pane.activate(entries), "document-open")
        menu.addSeparator()
        _add(menu, "Endgültig löschen …", lambda: window.delete_paths(files), "edit-delete", "Umschalt+Entf")
        menu.addSeparator()
        _add(menu, "Eigenschaften", lambda: window.show_properties(files), "document-properties", "Alt+Eingabe")
        return menu

    if single and single.extra.get("pseudo"):
        _add(menu, "Öffnen", lambda: pane.activate(entries), "document-open")
        url = single.extra.get("url", "")
        if any(p["url"] == url for p in network.load_places()):
            _add(menu, "Aus gespeicherten Orten entfernen", lambda: window.forget_server(url), "list-remove")
        return menu

    _add(menu, "Öffnen", lambda: pane.activate(entries), "document-open", "Eingabe")
    folders = [e for e in entries if e.is_dir]
    if folders:
        _add(menu, "In neuem Tab öffnen", lambda: pane.open_in_new_tabs(folders), "tab-new", "Strg+Eingabe")
        if single:
            _add(menu, "In neuem Fenster öffnen",
                 lambda: window.ctx.new_window([Location.file(single.path)]), "window-new")
    elif all(not e.is_dir for e in entries):
        _add(menu, "Öffnen mit …", lambda: window.open_with(entries), "system-run")
    if scheme in ("search", "tag", "recent") and single:
        _add(menu, "Ort öffnen", lambda: pane.navigate(
            Location.file(os.path.dirname(single.path)), select=[single.path]), "folder-open")
    menu.addSeparator()
    _add(menu, "Ausschneiden", lambda: window.copy_selection(True), "edit-cut", "Strg+X")
    _add(menu, "Kopieren", lambda: window.copy_selection(False), "edit-copy", "Strg+C")
    if single and single.is_dir:
        _add(menu, "In den Ordner einfügen", lambda: window.paste(single.path), "edit-paste",
             enabled=clipboard.get_files() is not None)
    _add(menu, "Pfad kopieren",
         lambda: QGuiApplication.clipboard().setText("\n".join(display_name(p) for p in files)), "edit-copy-path")
    menu.addSeparator()
    if single:
        _add(menu, "Umbenennen", pane.rename_selected, "edit-rename", "F2")
    else:
        _add(menu, "Mehrere umbenennen …", lambda: window.batch_rename(files), "edit-rename", "F2")
    _add(menu, "Verknüpfung erstellen", lambda: window.create_links(files), "insert-link")
    if folders and len(folders) == len(entries):
        _add(menu, "Zu Favoriten hinzufügen", lambda: window.add_bookmarks(files), "bookmark-new", "Strg+D")
    menu.addSeparator()

    if all(not e.is_dir and archives.archive_kind(e.path) for e in entries):
        _add(menu, "Hier entpacken", lambda: window.extract(files, "here"), "archive-extract")
        _add(menu, "In eigenen Ordner entpacken", lambda: window.extract(files, "subfolder"), "archive-extract")
        _add(menu, "Entpacken nach …", lambda: window.extract_to(files), "archive-extract")
    _add(menu, "Komprimieren …", lambda: window.compress(files), "archive-insert")
    menu.addSeparator()

    if window.ctx.tags is not None:
        action = QWidgetAction(menu)
        action.setDefaultWidget(TagRow(menu, window, files))
        menu.addAction(action)
        _add(menu, "Tags entfernen", lambda: window.clear_tags(files), "edit-clear", "Strg+Alt+0",
             enabled=bool(window.ctx.tags.tags_for_many(files)))
        menu.addSeparator()

    if single and single.is_dir:
        _add(menu, "Terminal hier öffnen", lambda: window.open_terminal(single.path), "utilities-terminal", "F4")
    if single and shutil.which("dolphin"):
        target = single.path if single.is_dir else os.path.dirname(single.path)
        _add(menu, "In Dolphin öffnen", lambda: _open_in_dolphin(window, target), "system-file-manager")
    _add(menu, "In den Papierkorb", lambda: window.trash_paths(files), "user-trash", "Entf")
    _add(menu, "Endgültig löschen …", lambda: window.delete_paths(files), "edit-delete", "Umschalt+Entf")
    menu.addSeparator()
    _add(menu, "Eigenschaften", lambda: window.show_properties(files), "document-properties", "Alt+Eingabe")
    return menu


def new_file_menu(menu: QMenu, window) -> None:
    submenu = menu.addMenu(icons.icon("document-new"), "Neue Datei")
    _add(submenu, "Leere Datei", lambda: window.new_file("Neue Datei"), "text-x-generic")
    _add(submenu, "Textdatei", lambda: window.new_file("Neue Textdatei.txt"), "text-plain")
    templates = paths.user_dirs().get("templates")
    if templates:
        try:
            names = sorted(n for n in os.listdir(templates)
                           if not n.startswith(".") and os.path.isfile(os.path.join(templates, n)))[:30]
        except OSError:
            names = []
        if names:
            submenu.addSeparator()
        for name in names:
            source = os.path.join(templates, name)
            _add(submenu, display_name(name).replace("&", "&&"),
                 lambda name=name, source=source: window.new_file(name, source), "document-new-from-template")


def background_menu(window, pane) -> QMenu:
    menu = QMenu(window)
    scheme = pane.location.scheme
    directory = pane.current_directory()
    if scheme == "trash":
        _add(menu, "Papierkorb leeren …", window.empty_trash, "trash-empty")
        return menu
    if directory:
        _add(menu, "Neuer Ordner", window.new_folder, "folder-new", "Strg+Umschalt+N")
        new_file_menu(menu, window)
        menu.addSeparator()
        has_files = clipboard.get_files() is not None
        _add(menu, "Einfügen", lambda: window.paste(), "edit-paste", "Strg+V", has_files)
        _add(menu, "Als Verknüpfung einfügen", window.paste_link, "insert-link", "Strg+Umschalt+V", has_files)
        menu.addSeparator()
    _add(menu, "Alles auswählen", pane.select_all, "edit-select-all", "Strg+A")
    _add(menu, "Neu laden", pane.reload, "view-refresh", "F5")
    menu.addSeparator()
    window.add_view_submenus(menu)
    menu.addAction(window.actions_by_name["hidden"])
    if directory:
        menu.addSeparator()
        _add(menu, "Terminal hier öffnen", lambda: window.open_terminal(directory), "utilities-terminal", "F4")
        if shutil.which("dolphin"):
            _add(menu, "In Dolphin öffnen", lambda: _open_in_dolphin(window, directory), "system-file-manager")
        _add(menu, "Zu Favoriten hinzufügen", lambda: window.add_bookmarks([directory]), "bookmark-new")
        menu.addSeparator()
        _add(menu, "Eigenschaften", lambda: window.show_properties([directory]), "document-properties")
    return menu
