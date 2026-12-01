"""Rauchtest der Oberfläche (offscreen): Bedienung durchspielen und Screenshots erzeugen."""
import json
import os
import shutil
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QMimeData, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLineEdit

from tests.base import ROOT, app, wait_until

from d6explorer import paths
from d6explorer.app import AppContext, argument_uris, create_application, parse_arguments, start_locations
from d6explorer.core import clipboard, devices, trash
from d6explorer.core.devices import parse_lsblk
from d6explorer.core.jobs import Job, Question
from d6explorer.core.location import Location
from d6explorer.ui import contextmenu, dnd
from d6explorer.ui.dialogs import confirm
from d6explorer.ui.dialogs.batchrename import BatchRenameDialog
from d6explorer.ui.dialogs.compress import CompressDialog
from d6explorer.ui.dialogs.conflict import ConflictDialog
from d6explorer.ui.dialogs.connect import ConnectDialog
from d6explorer.ui.dialogs.error import ErrorDialog
from d6explorer.ui.dialogs.openwith import OpenWithDialog
from d6explorer.ui.dialogs.password import PasswordDialog
from d6explorer.ui.statusbar import selection_text

ARTIFACTS = ROOT / "tests" / "_artifacts"
NO_KEYS = Qt.KeyboardModifier.NoModifier


def picture(path: Path, first: str, second: str, width=640, height=420) -> None:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    painter = QPainter(image)
    gradient = QLinearGradient(0, 0, width, height)
    gradient.setColorAt(0, QColor(first))
    gradient.setColorAt(1, QColor(second))
    painter.fillRect(image.rect(), gradient)
    painter.setBrush(QColor("#ffffff"))
    painter.drawEllipse(width // 2 - 60, height // 2 - 60, 120, 120)
    painter.end()
    image.save(str(path))


def build_home() -> dict:
    home = paths.home()
    demo = home / "Dokumente" / "Projekte"
    demo.mkdir(parents=True, exist_ok=True)
    for name in ("Entwürfe", "Rechnungen", "Urlaub 2026"):
        (demo / name).mkdir(exist_ok=True)
    picture(demo / "Strandfoto.png", "#0a84ff", "#ffd60a")
    picture(demo / "Bergfoto.png", "#30d158", "#1c1c1e")
    picture(demo / "Abendfoto mit einem wirklich sehr langen Dateinamen 2026.png", "#ff375f", "#5e5ce6")
    (demo / "notizen.txt").write_text("Einkaufen\nBeamer einstellen\n" * 20)
    (demo / "skript.py").write_text('# Beispiel\ndef hallo(name="Welt"):\n    return f"Hallo {name}"  # Gruß\n')
    (demo / "Bericht.pdf").write_bytes(_pdf())
    (demo / ".versteckt").write_text("x")
    with zipfile.ZipFile(demo / "sicherung.zip", "w") as archive:
        archive.writestr("inhalt/datei.txt", "Archivinhalt")
    return {"demo": demo}


def _pdf() -> bytes:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QPdfWriter

    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    painter = QPainter(writer)
    painter.drawText(800, 800, "Bericht 2026")
    painter.end()
    buffer.close()
    return bytes(data)


def _node(name, kind="part", fstype=None, size=10**9, mounts=(), children=(), **extra):
    return {"name": name, "path": f"/dev/{name}", "type": kind, "size": size, "fstype": fstype,
            "label": extra.get("label"), "partlabel": None, "uuid": extra.get("uuid"),
            "mountpoints": list(mounts) or [None], "rm": extra.get("rm", False),
            "hotplug": extra.get("hotplug", False), "tran": extra.get("tran"), "model": None, "ro": False,
            "children": list(children)}


DEMO_LSBLK = json.dumps({"blockdevices": [
    _node("nvme0n1", "disk", tran="nvme", children=[
        _node("nvme0n1p1", fstype="vfat", size=629 * 10**6, mounts=["/boot/efi"]),
        _node("nvme0n1p2", fstype="btrfs", size=500 * 10**9, mounts=["/home", "/"], uuid="u2"),
        _node("nvme0n1p3", fstype="ntfs", size=500 * 10**9, label="Daten", uuid="u3")]),
    _node("sda", "disk", tran="usb", rm=True, hotplug=True, children=[
        _node("sda1", fstype="vfat", label="USB-Stick", size=32 * 10**9, mounts=["/run/media/demo/USB-Stick"])])]})


class GuiSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ARTIFACTS.mkdir(exist_ok=True)
        app()
        cls.app = create_application(["d6explorer-test"])
        shutil.rmtree(paths.home() / "Dokumente" / "Projekte", ignore_errors=True)
        trash.empty_all()
        cls.demo = build_home()["demo"]
        cls.ctx = AppContext(cls.app, background_services=False)
        cls.ctx.settings.set("restore_tabs", False)
        cls.ctx.tags.set_tag([str(cls.demo / "Strandfoto.png")], "red", True)
        for color in ("red", "blue", "green", "orange"):
            cls.ctx.tags.set_tag([str(cls.demo / "Entwürfe")], color, True)
        cls.ctx.tags.set_tag([str(cls.demo / "notizen.txt")], "blue", True)
        cls.ctx.bookmarks.add(str(cls.demo), "Projekte")
        cls.fake_devices = None
        if os.environ.get("D6X_DEMO_DEVICES") == "1":
            # Für veröffentlichte Screenshots: erfundene Laufwerke statt der echten des Rechners.
            cls.fake_devices = mock.patch.object(devices, "list_devices", return_value=parse_lsblk(DEMO_LSBLK))
            cls.fake_devices.start()
        cls.ctx.monitor.refresh()  # echtes lsblk, nur lesend
        cls.window = cls.ctx.new_window([Location.file(cls.demo)])
        cls.window.resize(1180, 760)
        cls.errors = []
        cls.ctx.crashed.connect(cls.errors.append)

    @classmethod
    def tearDownClass(cls):
        for window in list(cls.ctx.windows):
            window.close()
        cls.ctx.shutdown()
        cls.ctx.app.setStyleSheet("")
        cls.ctx.app.setPalette(QPalette())
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        if cls.fake_devices:
            cls.fake_devices.stop()
        shutil.rmtree(cls.demo, ignore_errors=True)
        trash.empty_all()

    def setUp(self):
        self.pane = self.window.current_pane()
        while self.window.tabs.count() > 1:
            self.window.close_tab(1)
        self.pane = self.window.current_pane()
        self.pane.stop_search()
        self.go(self.demo)
        self.ctx.settings.set("view_mode", "icons")

    # -- Hilfen
    def loaded(self, pane=None):
        pane = pane or self.window.current_pane()
        self.assertTrue(wait_until(lambda: not pane.loading and not pane.model.loading_pending, 30))
        QTest.qWait(60)

    def go(self, path):
        self.pane.navigate(path if isinstance(path, Location) else Location.file(path))
        self.loaded(self.pane)

    def idle(self):
        self.assertTrue(wait_until(lambda: not self.ctx.jobs.jobs(), 30))
        QTest.qWait(400)

    def names(self, pane=None):
        return [e.name for e in (pane or self.pane).model.entries()]

    def select(self, *names):
        self.pane.select_paths([str(self.demo / n) for n in names])

    def shot(self, name, widget=None):
        QTest.qWait(250)
        target = widget or self.window
        self.assertTrue(target.grab().save(str(ARTIFACTS / f"{name}.png")), name)

    # -- Tests
    def test_01_views_and_themes(self):
        for theme in ("light", "dark"):
            self.ctx.settings.set("theme_mode", theme)
            self.assertEqual(self.ctx.theme.tokens["is_dark"], theme == "dark")
            for mode in ("icons", "list", "details"):
                self.ctx.settings.set("view_mode", mode)
                self.assertEqual(self.pane.view_mode, mode)
                self.select("Strandfoto.png", "notizen.txt")
                self.window.activateWindow()
                QTest.qWait(500)
                self.shot(f"{mode}-{theme}")
                self.assertEqual(sorted(e.name for e in self.pane.selected_entries()),
                                 ["Strandfoto.png", "notizen.txt"])
        self.ctx.settings.set("accent", "#e93d9c")
        self.assertEqual(self.ctx.theme.tokens["accent"].name(), "#e93d9c")
        self.shot("accent-dark")
        self.ctx.settings.set("accent", "system")
        self.ctx.settings.set("theme_mode", "system")
        self.shot("system-theme")
        self.ctx.settings.set("theme_mode", "light")

    def test_01b_icons_available(self):
        from d6explorer.ui import icons

        for name in ("folder", "user-home", "user-trash", "go-previous", "go-next", "edit-find",
                     "view-list-icons", "application-menu", "media-eject", "drive-harddisk", "text-x-python",
                     "network-workgroup", "document-open-recent", "window-close"):
            self.assertFalse(icons.icon(name).pixmap(32, 32).isNull(), name)

    def test_02_listing_sort_hidden_filter_status(self):
        self.assertEqual(self.names()[:3], ["Entwürfe", "Rechnungen", "Urlaub 2026"])
        self.assertNotIn(".versteckt", self.names())
        self.ctx.settings.set("show_hidden", True)
        self.assertIn(".versteckt", self.names())
        self.ctx.settings.set("show_hidden", False)
        self.ctx.settings.set("sort_key", "size")
        self.ctx.settings.set("sort_desc", True)
        files = [e for e in self.pane.model.entries() if not e.is_dir]
        self.assertEqual([e.size for e in files], sorted((e.size for e in files), reverse=True))
        self.ctx.settings.set("sort_key", "name")
        self.ctx.settings.set("sort_desc", False)
        self.window.actions_by_name["filter"].trigger()
        self.pane.filter_edit.setText("foto")
        self.assertEqual(len(self.names()), 3)
        self.pane.set_category("image", "Bilder")
        self.assertEqual(len(self.names()), 3)
        self.pane.filter_edit.setText("gibtsnicht")
        self.assertEqual(self.names(), [])
        self.assertTrue(self.pane.placeholder.isVisible())
        self.pane.close_filter()
        self.assertEqual(len(self.names()), 10)
        self.assertTrue(wait_until(lambda: " belegt (" in self.window.statusbar.usage_label.text()))
        self.assertIn(" von ", self.window.statusbar.usage_label.text())
        self.assertEqual(self.window.statusbar.info.text(), "10 Elemente")
        self.select("notizen.txt")
        self.assertRegex(self.window.statusbar.info.text(), r"^10 Elemente, 1 ausgewählt \(\d")
        self.pane.select_all()
        self.assertIn("3 Ordner, 7 Dateien ausgewählt", self.window.statusbar.info.text())
        self.assertEqual(selection_text(1, [], True), "1 Treffer")
        self.window.actions_by_name["statusbar"].trigger()
        self.assertFalse(self.window.statusbar.isVisible())
        self.window.actions_by_name["statusbar"].trigger()

    def test_03_navigation_history_tabs_split_pathbar(self):
        self.pane.activate([self.pane.model.entry(0)])
        self.loaded()
        self.assertEqual(self.pane.location.path, str(self.demo / "Entwürfe"))
        self.assertTrue(self.pane.placeholder.isVisible())
        self.assertEqual(self.pane.placeholder.text_label.text(), "Ordner ist leer")
        self.shot("empty-folder")
        self.window.actions_by_name["back"].trigger()
        self.loaded()
        self.assertEqual(self.pane.location.path, str(self.demo))
        self.pane.go_forward()
        self.loaded()
        self.pane.go_up()
        self.loaded()
        self.assertEqual([e.name for e in self.pane.selected_entries()], ["Entwürfe"])
        self.assertEqual(self.window.header.path_bar.labels(),
                         ["⌂ Persönlicher Ordner", "Dokumente", "Projekte"])

        bar = self.window.header.path_bar
        self.window.actions_by_name["location"].trigger()
        self.assertIs(bar.currentWidget(), bar.edit)
        bar.edit.setText("~/Downloads")
        bar._accept()
        self.loaded()
        self.assertEqual(self.pane.location.path, str(paths.home() / "Downloads"))
        bar.start_edit()
        QTest.keyClick(bar.edit, Qt.Key.Key_Escape)
        self.assertIs(bar.currentWidget(), bar.bar)

        self.go(self.demo / "gibt-es-nicht")
        self.assertEqual(self.pane.error, "Ordner existiert nicht mehr")
        self.assertTrue(self.pane.placeholder.button.isVisible())
        self.shot("error-folder")
        self.pane.placeholder.button.click()
        self.loaded()
        self.assertEqual(self.pane.location.path, str(paths.home() / "Downloads"))

        self.window.actions_by_name["new_tab"].trigger()
        self.assertEqual(self.window.tabs.count(), 2)
        self.window.current_pane().navigate(Location.file(self.demo))
        self.loaded()
        self.shot("two-tabs")
        self.window.cycle_tab(1)
        self.assertEqual(self.window.tabs.currentIndex(), 0)
        self.window.close_tab(1)
        self.window.actions_by_name["split"].trigger()
        self.assertEqual(self.window.tabs.currentWidget().count(), 2)
        self.loaded()
        self.shot("split-view")
        self.window.actions_by_name["split"].trigger()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertEqual(self.window.tabs.currentWidget().count(), 1)

    def test_04_search(self):
        self.window.actions_by_name["search"].trigger()
        self.pane.searchbar.set_text("foto")
        self.assertTrue(wait_until(lambda: self.pane.location.scheme == "search"))
        self.loaded()
        self.assertTrue(wait_until(lambda: len(self.names()) == 3), self.names())
        self.assertTrue(wait_until(lambda: "Treffer" in self.pane.searchbar.status_label.text()))
        self.assertEqual(self.window.statusbar.info.text(), "3 Treffer")
        self.ctx.settings.set("view_mode", "details")
        self.shot("search-details")
        self.pane.searchbar.set_chip("size", "<1MB")
        self.pane.searchbar.set_chip("tag", "red")
        self.assertTrue(wait_until(lambda: self.names() == ["Strandfoto.png"]), self.names())
        self.shot("search-chips")
        self.pane.searchbar.set_chip("tag", "")
        self.pane.searchbar.set_chip("size", "")
        self.pane.searchbar.set_text("foto größe:riesig")
        self.assertTrue(wait_until(lambda: not self.pane.searchbar.error_label.isHidden()))
        self.pane.searchbar.set_text("gibtsnichtxyz")
        self.assertTrue(wait_until(lambda: self.pane.placeholder.isVisible()))
        self.pane.searchbar.set_text("")
        self.assertTrue(wait_until(lambda: self.pane.location.scheme == "file"))
        self.assertFalse(self.pane.searchbar.isHidden())
        self.pane.stop_search()
        self.ctx.settings.set("view_mode", "icons")
        self.loaded()
        QTest.keyClicks(self.pane.view, "sk")
        self.assertFalse(self.pane.searchbar.isHidden(), "Tippen startet die Suche")
        self.assertTrue(wait_until(lambda: self.names() == ["skript.py"]), self.names())
        self.pane.escape()
        self.assertTrue(self.pane.searchbar.isHidden())

    def test_05_tags_view_and_shortcuts(self):
        self.go(Location("tag", "red"))
        self.assertEqual(sorted(self.names()), ["Entwürfe", "Strandfoto.png"])
        self.assertEqual(self.names()[0], "Entwürfe")
        self.ctx.settings.set("view_mode", "details")
        self.shot("tag-view")
        self.ctx.settings.set("view_mode", "icons")
        self.go(self.demo)
        self.select("Bergfoto.png")
        self.window.actions_by_name["tag_green"].trigger()
        path = str(self.demo / "Bergfoto.png")
        self.assertEqual(self.ctx.tags.tags_for(path), ("green",))
        self.assertTrue(wait_until(lambda: self.pane.model.entry(self.pane.model.row_of(path)).tags == ("green",)))
        self.window.actions_by_name["undo"].trigger()
        self.idle()
        self.assertEqual(self.ctx.tags.tags_for(path), ())
        labels = self.ctx.settings.get("tag_labels")
        labels["red"] = "Wichtig"
        self.ctx.settings.set("tag_labels", labels)
        self.assertIn("Wichtig", [r.label for r in self.window.sidebar.rows("tags")])
        self.ctx.settings.set("tag_hidden", ["gray"])
        self.assertEqual(len(self.window.sidebar.rows("tags")), 6)
        labels["red"] = "Rot"
        self.ctx.settings.set("tag_labels", labels)
        self.ctx.settings.set("tag_hidden", [])

    def test_06_context_menus(self):
        self.select("sicherung.zip")
        menu = self.window.context_menu(self.pane, True)
        texts = [a.text().split("\t")[0] for a in menu.actions()]
        for wanted in ("Hier entpacken", "In eigenen Ordner entpacken", "Entpacken nach …", "Komprimieren …",
                       "In den Papierkorb", "Endgültig löschen …", "Eigenschaften", "Umbenennen"):
            self.assertIn(wanted, texts)
        menu.popup(self.window.mapToGlobal(QPoint(420, 80)))
        self.shot("context-menu", menu)
        menu.close()
        self.select("notizen.txt")
        texts = [a.text().split("\t")[0] for a in self.window.context_menu(self.pane, True).actions()]
        self.assertNotIn("Hier entpacken", texts)
        self.assertIn("Öffnen mit …", texts)
        self.select("Bergfoto.png", "notizen.txt")
        texts = [a.text().split("\t")[0] for a in self.window.context_menu(self.pane, True).actions()]
        self.assertIn("Mehrere umbenennen …", texts)
        self.pane.selection_model.clearSelection()
        background = self.window.context_menu(self.pane, False)
        texts = [a.text().split("\t")[0] for a in background.actions()]
        for wanted in ("Neuer Ordner", "Neue Datei", "Einfügen", "Terminal hier öffnen"):
            self.assertIn(wanted, texts)
        for menu_name in ("menu", "view_menu"):
            menu = getattr(self.window.header, menu_name)
            menu.aboutToShow.emit()
            self.assertGreater(len(menu.actions()), 4)
        sidebar = self.window.sidebar
        for row in sidebar.rows():
            sidebar.row_menu(row)

    def test_07_file_operations_through_window(self):
        work = self.demo / "Rechnungen"
        self.go(work)
        self.window.actions_by_name["new_folder"].trigger()
        self.idle()
        self.assertTrue(wait_until(lambda: self.pane.view.findChild(QLineEdit) is not None), "Inline-Umbenennen")
        editor = self.pane.view.findChild(QLineEdit)
        editor.setText("2026")
        QTest.keyClick(editor, Qt.Key.Key_Return)
        self.assertTrue(wait_until(lambda: (work / "2026").is_dir()))
        self.idle()
        self.go(self.demo)
        self.select("notizen.txt")
        self.window.actions_by_name["copy"].trigger()
        self.go(work)
        self.window.actions_by_name["paste"].trigger()
        self.idle()
        self.assertTrue((work / "notizen.txt").exists())
        self.assertEqual(self.ctx.tags.tags_for(str(work / "notizen.txt")), ("blue",))
        self.assertTrue(wait_until(lambda: "notizen.txt" in self.names()))
        self.shot("toast-after-copy")
        self.assertTrue(self.window.current_pane().toast.isVisible())
        self.pane.select_paths([str(work / "notizen.txt")])
        self.window.actions_by_name["cut"].trigger()
        self.assertIn(str(work / "notizen.txt"), self.ctx.cut_paths)
        self.shot("cut-transparent")
        self.go(work / "2026")
        self.window.actions_by_name["paste"].trigger()
        self.idle()
        self.assertTrue((work / "2026" / "notizen.txt").exists())
        self.assertIsNone(clipboard.get_files(), "Nach Ausschneiden + Einfügen geleert")
        self.window.actions_by_name["undo"].trigger()
        self.idle()
        self.assertTrue((work / "notizen.txt").exists())
        self.go(work)
        self.pane.select_paths([str(work / "notizen.txt")])
        self.window.actions_by_name["trash"].trigger()
        self.idle()
        self.assertFalse((work / "notizen.txt").exists())
        self.go(Location("trash"))
        self.assertEqual(self.names(), ["notizen.txt"])
        self.assertTrue(self.pane.trash_bar.isVisible())
        self.ctx.settings.set("view_mode", "details")
        self.shot("trash-view")
        self.pane.select_all()
        self.pane.restore_button.click()
        self.idle()
        self.assertTrue((work / "notizen.txt").exists())
        self.ctx.settings.set("view_mode", "icons")
        self.go(work)
        self.pane.select_paths([str(work / "notizen.txt")])
        with mock.patch.object(confirm, "ask", return_value=False):
            self.window.actions_by_name["delete"].trigger()
        self.assertTrue((work / "notizen.txt").exists(), "Ohne Bestätigung wird nicht gelöscht")
        with mock.patch.object(confirm, "ask", return_value=True):
            self.window.actions_by_name["delete"].trigger()
        self.idle()
        self.assertFalse((work / "notizen.txt").exists())
        shutil.rmtree(work / "2026")

    def test_08_drag_and_drop(self):
        work = self.demo / "Urlaub 2026"
        source = self.demo / "ziehen.txt"
        source.write_text("z")
        self.addCleanup(lambda: shutil.rmtree(work / "ziel", ignore_errors=True))
        self.assertEqual(dnd.determine_action([str(source)], str(work), NO_KEYS), "move")
        self.assertEqual(dnd.determine_action([str(source)], str(work), Qt.KeyboardModifier.ControlModifier), "copy")
        both = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier
        self.assertEqual(dnd.determine_action([str(source)], str(work), both), "link")
        self.assertEqual(dnd.usable_sources([str(source)], str(self.demo)), [])
        self.assertEqual(dnd.usable_sources([str(work)], str(work)), [])
        self.pane.handle_drop([str(source)], str(work), Qt.KeyboardModifier.ControlModifier, False, QPoint())
        self.idle()
        self.assertTrue(source.exists() and (work / "ziehen.txt").exists())
        (work / "ziel").mkdir()
        self.window.drop_files([str(source)], str(work / "ziel"), NO_KEYS, False, QPoint())
        self.idle()
        self.assertFalse(source.exists())
        with mock.patch.object(dnd, "ask_action", return_value=None):
            self.window.drop_files([str(work / "ziehen.txt")], str(work / "ziel"), NO_KEYS, True, QPoint())
        self.assertTrue((work / "ziehen.txt").exists())
        (work / "ziehen.txt").unlink()
        # Seitenleiste: Tag, Papierkorb, Favoriten
        sidebar = self.window.sidebar
        data = clipboard.build_mime([str(work / "ziel" / "ziehen.txt")], False)
        tag_row = next(r for r in sidebar.rows("tags") if r.data == "yellow")
        self.assertEqual(sidebar.drop_zone(tag_row, data, QPoint(20, 16)), "into")
        sidebar.perform_drop(tag_row, "into", data, NO_KEYS, QPoint())
        self.assertEqual(self.ctx.tags.tags_for(str(work / "ziel" / "ziehen.txt")), ("yellow",))
        folder = clipboard.build_mime([str(work / "ziel")], False)
        favorite = sidebar.rows("favorites")[0]
        self.assertEqual(sidebar.drop_zone(favorite, folder, QPoint(20, 2)), "above")
        self.assertEqual(sidebar.drop_zone(favorite, folder, QPoint(20, 16)), "into")
        sidebar.perform_drop(favorite, "above", folder, NO_KEYS, QPoint())
        self.assertEqual(self.ctx.bookmarks.items[0]["path"], str(work / "ziel"))
        self.ctx.bookmarks.move(str(work / "ziel"), 2)
        self.assertEqual(self.ctx.bookmarks.items[1]["path"], str(work / "ziel"))
        self.ctx.bookmarks.rename(str(work / "ziel"), "Ablage")
        self.assertIn("Ablage", [r.label for r in sidebar.rows("favorites")])
        self.ctx.bookmarks.remove(str(work / "ziel"))
        trash_row = next(r for r in sidebar.rows("places") if r.kind == "trash")
        sidebar.perform_drop(trash_row, "into", data, NO_KEYS, QPoint())
        self.idle()
        self.assertFalse((work / "ziel" / "ziehen.txt").exists())
        self.assertEqual(sidebar.drop_zone(trash_row, QMimeData(), QPoint()), "")
        trash.empty_all()

    def test_09_dialogs_properties_preview_batch(self):
        for theme in ("light", "dark"):
            self.ctx.settings.set("theme_mode", theme)
            self.select("Strandfoto.png")
            QTest.keyClick(self.pane.view, Qt.Key.Key_Space)
            preview = self.window.preview_window
            self.assertTrue(wait_until(lambda: preview.kind == "image"), preview.kind)
            self.shot(f"preview-image-{theme}", preview)
            preview.load(str(self.demo / "skript.py"))
            self.assertTrue(wait_until(lambda: preview.kind == "text"))
            self.shot(f"preview-code-{theme}", preview)
            preview.load(str(self.demo / "Bericht.pdf"))
            self.assertTrue(wait_until(lambda: preview.kind == "image"), preview.kind)
            self.shot(f"preview-pdf-{theme}", preview)
            preview.load(str(self.demo / "sicherung.zip"))
            self.assertTrue(wait_until(lambda: preview.kind == "info"))
            QTest.keyClick(preview, Qt.Key.Key_Escape)
            self.assertFalse(preview.isVisible())

            dialog = self.window.show_properties([str(self.demo)])
            self.assertTrue(wait_until(lambda: dialog.size_label.text().endswith("Ordner")))
            self.shot(f"properties-folder-{theme}", dialog)
            dialog.reject()
            dialog = self.window.show_properties([str(self.demo / "Strandfoto.png")])
            self.assertTrue(wait_until(lambda: "Byte" in dialog.size_label.text()))
            self.shot(f"properties-file-{theme}", dialog)
            dialog.reject()

            files = [str(self.demo / n) for n in ("Bergfoto.png", "Strandfoto.png")]
            batch = BatchRenameDialog(self.window, files)
            self.assertFalse(batch.ok_button.isEnabled())
            batch.pattern.setText("Urlaub {n:03}")
            self.assertTrue(batch.ok_button.isEnabled())
            self.assertEqual(batch.table.item(0, 1).text(), "Urlaub 001.png")
            batch.show()
            self.shot(f"batchrename-{theme}", batch)
            batch.pattern.setText("gleich")
            self.assertFalse(batch.ok_button.isEnabled())
            batch.close()

            conflict = ConflictDialog(self.window, {
                "source": files[0], "target": files[1], "kind": "file",
                "allowed": ("replace", "skip", "keep_both"), "suggestion": "Strandfoto (2).png"})
            conflict.show()
            self.shot(f"conflict-{theme}", conflict)
            self.assertEqual(sorted(conflict.buttons), ["cancel", "keep_both", "replace", "skip"])
            self.assertTrue(conflict.buttons["skip"].isDefault())
            conflict.buttons["keep_both"].click()
            self.assertEqual(conflict.reply(), {"action": "keep_both", "apply_all": False,
                                                "name": "Strandfoto (2).png"})
            settings = self.window.show_settings()
            for page in range(settings.pages.count()):
                settings.pages.setCurrentIndex(page)
                self.shot(f"settings-{page}-{theme}", settings)
            settings.reject()
        self.ctx.settings.set("theme_mode", "light")
        shortcuts = self.window.show_shortcuts()
        self.shot("shortcuts", shortcuts)
        shortcuts.reject()
        for dialog in (ErrorDialog(self.window, "/x/y", "Zugriff verweigert"), PasswordDialog(self.window, "a.7z"),
                       CompressDialog(self.window, "paket"), OpenWithDialog(self.window, "text/plain"),
                       ConnectDialog(self.window, "smb://server/x")):
            dialog.show()
            QTest.qWait(50)
            dialog.reject()
        self.assertIsNone(PasswordDialog(self.window, "a").value())
        box, _yes = confirm.build(self.window, "Wirklich?", accept="Löschen", destructive=True)
        self.assertEqual(box.defaultButton().text().replace("&", ""), "Abbrechen")

    def test_10_job_questions_errors_and_archives(self):
        class Asking(Job):
            def execute(job):
                job.reply = job.ask(Question("confirm", {"text": "?", "detail": "", "accept": "Ja"}))
                job.error("Absichtlicher Fehler")

        with mock.patch.object(confirm, "ask", return_value=True):
            job = Asking("Testvorgang")
            self.window.run_job(job)
            self.idle()
        self.assertIs(job.reply, True)
        self.assertEqual(job.result.errors, ["Absichtlicher Fehler"])
        self.window.header.jobs.show_panel()
        self.shot("jobs-panel", self.window.header.jobs.panel)
        self.window.header.jobs.panel.hide()
        self.shot("error-report")
        for widget in self.app.topLevelWidgets():
            if widget.isVisible() and widget.windowTitle() == "Testvorgang":
                widget.close()
        self.select("sicherung.zip")
        self.window.extract([str(self.demo / "sicherung.zip")], "subfolder")
        self.idle()
        self.assertEqual((self.demo / "sicherung" / "inhalt" / "datei.txt").read_text(), "Archivinhalt")
        shutil.rmtree(self.demo / "sicherung")

    def test_11_devices_without_real_actions(self):
        stick = devices.Device("id", "/dev/fake", label="STICK", size=16 * 10**9, fstype="vfat",
                               mountpoints=(str(self.demo / "Urlaub 2026"),), removable=True, transport="usb",
                               drive_path="/dev/fakedrive")
        sleeping = devices.Device("id2", "/dev/fake2", label="Aus", size=10**12, fstype="ntfs")
        before = self.ctx.monitor.devices
        self.ctx.monitor.devices = [stick, sleeping]
        self.ctx.monitor.devices_changed.emit(self.ctx.monitor.devices)
        rows = self.window.sidebar.rows("devices")
        self.assertEqual([r.label for r in rows], ["STICK", "Aus"])
        self.assertIsNotNone(rows[0].button)
        self.shot("devices")
        self.go(stick.mountpoint)
        called = []
        self.window.eject_device(stick, lambda d: called.append(d) or "„STICK“ kann jetzt sicher entfernt werden.")
        self.assertTrue(wait_until(lambda: called and "sicher entfernt" in self.pane.toast.label.toolTip()))
        self.loaded()
        self.assertEqual(self.pane.location.path, str(paths.home()), "Tabs verlassen das Gerät")
        busy = mock.patch.object(self.ctx.jobs, "busy_paths", return_value={stick.mountpoint + "/datei"})
        with busy, mock.patch.object(self.window, "_warn") as warn:
            self.window.eject_device(stick, lambda d: called.append("nein"))
        warn.assert_called_once()
        self.assertEqual(len(called), 1)
        self.ctx.monitor.devices = before
        self.ctx.monitor.devices_changed.emit(before)

    def test_12_large_folder_never_blocks(self):
        big = self.demo / "viele"
        big.mkdir()
        self.addCleanup(shutil.rmtree, big, True)
        for number in range(20_000):
            os.close(os.open(big / f"datei {number:05}.txt", os.O_CREAT | os.O_WRONLY, 0o644))
        gaps, last = [], [time.monotonic()]

        def tick():
            now = time.monotonic()
            gaps.append(now - last[0])
            last[0] = now

        timer = QTimer()
        timer.timeout.connect(tick)
        results = {}
        for mode in ("icons", "list", "details"):
            self.ctx.settings.set("view_mode", mode)
            self.go(self.demo)
            gaps.clear()
            last[0] = time.monotonic()
            timer.start(10)
            started = time.monotonic()
            self.pane.navigate(Location.file(big))
            self.loaded()
            QTest.qWait(300)
            timer.stop()
            results[mode] = (max(gaps), time.monotonic() - started)
            self.assertEqual(self.pane.model.rowCount(), 20_000)
        print("\n20.000 Dateien (längste Blockade, Gesamtzeit):",
              {k: (f"{a * 1000:.0f} ms", f"{b:.1f} s") for k, (a, b) in results.items()})
        for mode, (gap, _total) in results.items():
            self.assertLess(gap, 0.2, mode)
        self.assertEqual(self.names()[:2], ["datei 00000.txt", "datei 00001.txt"])

    def test_13_command_line_and_session(self):
        arguments = parse_arguments(["Dokumente", "--select", str(self.demo / "notizen.txt"), "--new-window"])
        previous = os.getcwd()
        os.chdir(paths.home())
        try:
            uris = argument_uris(arguments)
        finally:
            os.chdir(previous)
        self.assertEqual(uris[0], "file://" + str(paths.home()) + "/Dokumente")
        self.assertTrue(uris[1].startswith("select:file://"))
        before = len(self.ctx.windows)
        self.ctx.open_uris(uris, True)
        self.assertEqual(len(self.ctx.windows), before + 1)
        second = self.ctx.windows[-1]
        self.assertEqual(second.tabs.count(), 2)
        pane = second.tabs.widget(1).active
        self.loaded(pane)
        self.assertTrue(wait_until(lambda: [e.name for e in pane.selected_entries()] == ["notizen.txt"]))
        self.ctx.show_items([Location.file(self.demo / "skript.py").to_uri()], "")
        self.ctx.show_folders([Location.file(self.demo).to_uri()], "")
        second.close()
        self.ctx.settings.set("restore_tabs", True)
        self.window.save_state()
        self.assertEqual([loc.path for loc in start_locations(self.ctx.settings)], [str(self.demo)])
        self.ctx.settings.set("restore_tabs", False)
        self.assertEqual(start_locations(self.ctx.settings)[0].path, str(paths.home()))

    def test_14_virtual_locations(self):
        self.go(Location("recent"))
        self.assertTrue(self.pane.placeholder.isVisible())
        self.go(Location("network"))
        self.assertIn("Keine Netzwerkfreigaben", self.pane.placeholder.text_label.text())
        self.shot("network-empty")

    def test_15_invalid_utf8_names(self):
        folder = self.demo / "Urlaub 2026"
        broken = os.fsdecode(b"kaputt\xff.txt")
        directory = folder / os.fsdecode(b"ordner\xfe")
        directory.mkdir()
        (folder / broken).write_text("x")
        self.addCleanup(shutil.rmtree, directory, True)
        self.go(folder)
        self.assertIn(broken, self.names())
        for mode in ("icons", "list", "details"):
            self.ctx.settings.set("view_mode", mode)
            self.pane.select_paths([str(folder / broken)])
            QTest.qWait(150)
        self.window.set_tag([str(folder / broken)], "red", True)
        self.assertEqual(self.ctx.tags.tags_for(str(folder / broken)), ("red",))
        self.window.rename(self.pane, str(folder / broken), "heil.txt")
        self.idle()
        self.assertTrue((folder / "heil.txt").exists())
        self.go(directory)
        self.assertEqual(self.pane.location.path, str(directory))
        self.window.add_bookmarks([str(directory)])
        QTest.qWait(150)
        self.ctx.bookmarks.remove(str(directory))
        (folder / "heil.txt").unlink()
        self.ctx.settings.set("view_mode", "icons")

    def test_16_live_updates_and_kde_accent(self):
        folder = self.demo / "Urlaub 2026"
        self.go(folder)
        fresh = folder / "von-aussen.txt"
        fresh.write_text("x")
        self.assertTrue(wait_until(lambda: "von-aussen.txt" in self.names()), "neue Datei erscheint")
        fresh.unlink()
        self.assertTrue(wait_until(lambda: "von-aussen.txt" not in self.names()))
        kdeglobals = paths.xdg_config_home() / "kdeglobals"
        self.addCleanup(lambda: kdeglobals.unlink(missing_ok=True))
        self.ctx.settings.set("theme_mode", "dark")
        replacement = kdeglobals.with_name("kdeglobals.neu")
        replacement.write_text("[General]\nAccentColor=200,10,120\n")
        replacement.replace(kdeglobals)
        self.assertTrue(wait_until(lambda: self.ctx.theme.tokens["accent"].name() == "#c80a78"),
                        self.ctx.theme.tokens["accent"].name())
        applied = []
        self.ctx.theme.theme_changed.connect(lambda: applied.append(1))
        for mode in ("system", "light"):
            self.ctx.settings.set("theme_mode", mode)
            QTest.qWait(500)
            applied.clear()
            QTest.qWait(900)
            self.assertEqual(applied, [], f"keine Aktualisierungsschleife im Modus {mode}")
        # Das Plattformtheme überschreibt die manuelle Palette: sie wird wiederhergestellt.
        wanted = self.ctx.app.palette().color(QPalette.ColorRole.Window).name()
        foreign = QPalette(self.ctx.app.palette())
        foreign.setColor(QPalette.ColorRole.Window, QColor("#123456"))
        self.ctx.app.setPalette(foreign)
        self.assertTrue(wait_until(
            lambda: self.ctx.app.palette().color(QPalette.ColorRole.Window).name() == wanted))

    def test_17_trashed_items_not_in_tag_view(self):
        victim = self.demo / "weg.txt"
        victim.write_text("x")
        self.ctx.tags.set_tag([str(victim)], "purple", True)
        self.window.trash_paths([str(victim)])
        self.idle()
        self.go(Location("tag", "purple"))
        self.assertEqual(self.names(), [])
        trash.empty_all()

    def test_18_created_column_and_size_limit(self):
        import threading

        from d6explorer.ui.dialogs.properties import measure
        from d6explorer.ui.filemodel import FileModel

        self.ctx.settings.set("view_mode", "details")
        entry = self.pane.model.entry(self.pane.model.row_of(str(self.demo / "notizen.txt")))
        self.assertRegex(FileModel.text(entry, "created"), r"^Heute, \d\d:\d\d$")
        dialog = self.window.show_properties([str(self.demo / "notizen.txt")])
        self.assertTrue(wait_until(lambda: "Byte" in dialog.size_label.text()))
        dialog.reject()
        *_numbers, complete = measure([str(self.demo)], threading.Event(), lambda *_a: None, timeout=1e-9)
        self.assertFalse(complete)
        self.assertTrue(measure([str(self.demo)], threading.Event(), lambda *_a: None)[3])
        self.ctx.settings.set("view_mode", "icons")

    def test_19_remaining_screens_in_both_themes(self):
        self.addCleanup(self.ctx.settings.set, "theme_mode", "light")
        victim = self.demo / "alt.txt"
        victim.write_text("x")
        self.window.trash_paths([str(victim)])
        self.idle()
        for theme in ("light", "dark"):
            self.ctx.settings.set("theme_mode", theme)
            self.ctx.settings.set("view_mode", "icons")
            self.go(self.demo)
            self.select("Strandfoto.png", "Entwürfe")
            self.window.toast("3 Elemente in den Papierkorb verschoben", "Rückgängig", self.window.undo)
            self.shot(f"selection-toast-{theme}")
            self.pane.toast.hide()
            self.window.start_search()
            self.pane.searchbar.set_text("foto")
            self.assertTrue(wait_until(lambda: len(self.names()) == 3))
            self.shot(f"search-{theme}")
            self.pane.stop_search()
            self.loaded()
            self.go(Location("tag", "red"))
            self.shot(f"tags-{theme}")
            self.go(Location("trash"))
            self.ctx.settings.set("view_mode", "details")
            self.shot(f"trash-{theme}")
            self.ctx.settings.set("view_mode", "icons")
            self.go(self.demo)
            self.window.toggle_split()
            self.loaded()
            self.window.current_pane().navigate(Location.file(self.demo / "Rechnungen"))
            self.loaded()
            self.shot(f"split-{theme}")
            self.window.toggle_split()
            self.pane = self.window.current_pane()
            self.go(self.demo)
            self.select("sicherung.zip")
            menu = self.window.context_menu(self.pane, True)
            menu.popup(self.window.mapToGlobal(QPoint(420, 80)))
            self.shot(f"menu-{theme}", menu)
            menu.close()
        trash.empty_all()
        victim.unlink(missing_ok=True)

    def test_20_result_lists_show_their_columns(self):
        header = self.pane.views["details"].header()
        from d6explorer.ui.filemodel import COLUMNS

        for location, column in ((Location("trash"), "orig_path"), (Location("tag", "red"), "location"),
                                 (Location("recent"), "location")):
            self.go(self.demo)
            self.assertEqual(self.pane.view_mode, "icons")
            self.go(location)
            self.assertEqual(self.pane.view_mode, "details", location.scheme)
            self.assertFalse(header.isSectionHidden(COLUMNS.index(column)), column)
        self.window.actions_by_name["view_icons"].trigger()
        self.assertEqual(self.pane.view_mode, "icons", "Strg+1 gilt auch in Ergebnislisten")
        self.go(self.demo)
        self.assertEqual(self.pane.view_mode, "icons")
        self.window.start_search()
        self.pane.searchbar.set_text("foto")
        self.assertTrue(wait_until(lambda: self.pane.location.scheme == "search"))
        self.assertEqual(self.pane.view_mode, "details")
        self.pane.stop_search()
        self.loaded()
        self.assertEqual(self.pane.view_mode, "icons")

    def test_21_tags_reachable_and_drawn_once(self):
        from PySide6.QtGui import QFontMetrics

        from d6explorer.ui import delegate

        def check_circles(context):
            circles = self.window.sidebar.rows("tags")
            self.assertEqual(len(circles), 7)
            for number, circle in enumerate(circles):
                self.assertEqual(circle.visibleRegion().boundingRect(), circle.rect(), (context, circle.label))
                for other in circles[number + 1:]:
                    self.assertFalse(circle.geometry().intersects(other.geometry()),
                                     (context, circle.label, other.label))

        # Schon ein frisch geöffnetes Fenster muss die Kreise richtig anordnen.
        fresh = self.ctx.new_window([Location.file(self.demo)])
        fresh.resize(1180, 760)
        QTest.qWait(300)
        shown, self.window = self.window, fresh
        try:
            check_circles("neues Fenster")
        finally:
            self.window = shown
            fresh.close()
        check_circles("laufendes Fenster")
        # Mit fünf Laufwerken passen bei 1180x760 alle Abschnitte ohne Scrollen.
        real = self.ctx.monitor.devices
        self.addCleanup(self.ctx.monitor.devices_changed.emit, real)
        self.ctx.monitor.devices_changed.emit(
            [devices.Device(f"j{n}", f"/dev/typ{n}", label=f"Laufwerk {n}", size=10**12, fstype="ext4")
             for n in range(5)])
        QTest.qWait(200)
        for row in self.window.sidebar.rows():
            self.assertEqual(row.visibleRegion().boundingRect(), row.rect(), row.label)
        self.ctx.monitor.devices_changed.emit(real)
        # Auch mit vielen Geräten bleiben alle Farbkreise bei 1180x760 ohne Scrollen sichtbar.
        many = [devices.Device(f"i{n}", f"/dev/fake{n}", label=f"Platte {n}", size=10**12, fstype="ext4")
                for n in range(14)]
        self.ctx.monitor.devices_changed.emit(many)
        for width in (220, 150):
            self.window.splitter.setSizes([width, 1180 - width])
            QTest.qWait(150)
            check_circles(width)
        self.window.splitter.setSizes([220, 960])
        circles = self.window.sidebar.rows("tags")
        QTest.mouseClick(circles[0], Qt.MouseButton.LeftButton)
        self.loaded()
        self.assertEqual((self.pane.location.scheme, self.pane.location.path), ("tag", "red"))
        self.assertTrue(circles[0].selected)
        section = self.window.sidebar.sections["tags"]
        section.header.click()
        self.assertTrue(section.body.isHidden())
        section.header.click()
        self.assertFalse(section.body.isHidden())

        metrics = QFontMetrics(self.window.font())
        self.assertEqual(delegate.more_text(("red",) * 3), "")
        self.assertEqual(delegate.more_text(("red",) * 7), "+4")
        widths = [delegate.dots_width(("red",) * n, metrics) for n in range(8)]
        self.assertEqual(widths[:4], [0, 11, 18, 25])
        self.assertEqual(widths[4], 25 + delegate.MORE_GAP + metrics.horizontalAdvance("+1"))

        # Details: Punkte nur in der Tags-Spalte, ohne Spalte neben dem Namen.
        self.go(self.demo)
        self.ctx.settings.set("view_mode", "details")
        calls = []
        original = delegate.paint_dots
        columns = self.ctx.settings.get("details_columns")
        self.addCleanup(self.ctx.settings.set, "details_columns", columns)
        for wanted, expected in ((columns, 3), ([c for c in columns if c != "tags"], 3)):
            self.ctx.settings.set("details_columns", wanted)
            QTest.qWait(100)
            calls.clear()
            with mock.patch.object(delegate, "paint_dots",
                                   lambda painter, x, *rest: (calls.append(x), original(painter, x, *rest))):
                self.pane.view.viewport().grab()
            self.assertEqual(len(calls), expected, wanted)
        self.ctx.settings.set("details_columns", columns)
        self.ctx.settings.set("view_mode", "icons")

    def test_99_no_crashes(self):
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
