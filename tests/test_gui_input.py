"""Echte Eingabewege: Maus, Tastenkürzel, Rechtsklick und Ablegen als Qt-Ereignisse."""
import shutil
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent, QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent, QPalette
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLineEdit

from tests.base import app, wait_until

from d6explorer import paths
from d6explorer.app import AppContext, create_application
from d6explorer.core import clipboard, trash
from d6explorer.core.devices import Device
from d6explorer.core.location import Location
from d6explorer.ui.views import RIGHT_DRAG_MIME

LEFT, MIDDLE, NO = Qt.MouseButton.LeftButton, Qt.MouseButton.MiddleButton, Qt.KeyboardModifier.NoModifier
CTRL = Qt.KeyboardModifier.ControlModifier


class InputTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app()
        cls.app = create_application(["d6explorer-test"])
        cls.root = paths.home() / "eingaben"
        cls.ctx = AppContext(cls.app, background_services=False)
        cls.ctx.settings.set("theme_mode", "light")

    @classmethod
    def tearDownClass(cls):
        cls.ctx.shutdown()
        cls.app.setStyleSheet("")
        cls.app.setPalette(QPalette())
        shutil.rmtree(cls.root, ignore_errors=True)
        trash.empty_all()

    def setUp(self):
        shutil.rmtree(self.root, ignore_errors=True)
        (self.root / "ordner").mkdir(parents=True)
        (self.root / "andere").mkdir()
        (self.root / "bericht.txt").write_text("b")
        (self.root / "foto.png").write_text("kein bild")
        self.ctx.settings.set("view_mode", "icons")
        self.ctx.settings.set("show_hidden", False)
        self.window = self.ctx.new_window([Location.file(self.root)])
        self.window.resize(1100, 700)
        self.window.activateWindow()
        self.addCleanup(self.close_window)
        self.pane = self.window.current_pane()
        self.loaded()

    def close_window(self):
        self.window.close()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def loaded(self):
        pane = self.window.current_pane()
        self.assertTrue(wait_until(lambda: not pane.loading and not pane.model.loading_pending))
        QTest.qWait(120)

    def test_folder_sizes_shown_and_sortable(self):
        (self.root / "ordner" / "gross").write_bytes(b"x" * 5000)
        (self.root / "andere" / "klein").write_bytes(b"x" * 10)
        self.ctx.settings.set("view_mode", "details")
        self.window.close()
        self.window = self.ctx.new_window([Location.file(self.root)])
        self.window.resize(1100, 700)
        self.pane = self.window.current_pane()
        self.loaded()
        model = self.pane.model

        def text(name):
            return model.index(model.row_of(str(self.root / name)), 1).data()

        self.assertTrue(wait_until(lambda: text("ordner") == "5,0 KB" and text("andere") == "10 B"),
                        (text("ordner"), text("andere")))
        model.set_sort("size", True, True)
        self.assertEqual([e.name for e in model.entries()[:2]], ["ordner", "andere"])
        model.set_sort("size", False, True)
        self.assertEqual([e.name for e in model.entries()[:2]], ["andere", "ordner"])
        model.set_sort("name", False, True)
        QTest.qWait(100)
        self.window.grab().save(str(Path(__file__).parent / "_artifacts" / "folder-sizes.png"))

    def test_sizes_optional_in_icon_and_list_view(self):
        self.addCleanup(self.ctx.settings.set, "sizes_in_all_views", False)
        for mode in ("icons", "list"):
            self.ctx.settings.set("view_mode", mode)
            self.ctx.settings.set("sizes_in_all_views", False)
            before = self.pane.view.gridSize()
            self.ctx.settings.set("sizes_in_all_views", True)
            after = self.pane.view.gridSize()
            self.assertTrue(after.height() > before.height() or after.width() > before.width(), mode)
            QTest.qWait(400)
            self.window.grab().save(str(Path(__file__).parent / "_artifacts" / f"sizes-{mode}.png"))

    def test_sidebar_sections_can_be_dragged(self):
        default = ["places", "favorites", "devices", "network", "tags"]
        self.addCleanup(self.ctx.settings.set, "section_order", default)
        sidebar = self.window.sidebar
        QTest.qWait(150)

        def drag(key, target: QPoint):
            header = sidebar.sections[key].header
            start = QPoint(20, header.height() // 2)
            end = header.mapFromGlobal(sidebar.mapToGlobal(target))
            QTest.mousePress(header, LEFT, NO, start)
            for point in (start + QPoint(0, -15), end):
                move = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(header.mapToGlobal(point)),
                                   Qt.MouseButton.NoButton, LEFT, NO)
                QApplication.sendEvent(header, move)
            QTest.mouseRelease(header, LEFT, NO, end)
            QTest.qWait(150)

        collapsed = list(self.ctx.settings.get("collapsed_sections"))
        drag("tags", QPoint(40, 2))
        self.assertEqual(sidebar.section_order(), ["tags", "places", "favorites", "devices", "network"])
        self.assertEqual(self.ctx.settings.get("collapsed_sections"), collapsed)  # nicht zugeklappt
        top = sidebar.sections["tags"].mapTo(sidebar, QPoint(0, 0)).y()
        self.assertLess(top, sidebar.sections["places"].mapTo(sidebar, QPoint(0, 0)).y())
        self.assertFalse(sidebar.drop_line.isVisible())
        self.window.grab().save(str(Path(__file__).parent / "_artifacts" / "sidebar-order.png"))
        drag("tags", QPoint(40, sidebar.height() - 2))
        self.assertEqual(sidebar.section_order(), default)
        self.assertIs(sidebar.sections["tags"].parentWidget(), sidebar)  # wieder unten fest

    def test_sidebar_items_can_be_dragged(self):
        sidebar = self.window.sidebar
        self.addCleanup(sidebar.reset_order)
        sidebar.reset_order()
        QTest.qWait(150)

        def labels(name):
            return [row.label for row in sidebar.rows(name)]

        def drag(row, target_global):
            start = row.rect().center()
            end = row.mapFromGlobal(target_global)
            QTest.mousePress(row, LEFT, NO, start)
            for point in (start + QPoint(15, 0), end):
                move = QMouseEvent(QEvent.Type.MouseMove, QPointF(point), QPointF(row.mapToGlobal(point)),
                                   Qt.MouseButton.NoButton, LEFT, NO)
                QApplication.sendEvent(row, move)
            QTest.mouseRelease(row, LEFT, NO, end)
            QTest.qWait(150)

        before = labels("places")
        here = self.pane.location
        rows = sidebar.rows("places")
        drag(rows[-1], rows[0].mapToGlobal(QPoint(40, 3)))  # Papierkorb ganz nach oben
        self.assertEqual(labels("places"), [before[-1], *before[:-1]])
        self.assertEqual(self.window.current_pane().location, here)  # Ziehen ist kein Klick
        sidebar.build_places()
        self.assertEqual(labels("places")[0], before[-1])  # bleibt nach Neuaufbau
        row = sidebar.rows("places")[0]
        drag(row, self.window.mapToGlobal(QPoint(700, 300)))  # außerhalb: Abbruch
        self.assertEqual(labels("places")[0], before[-1])

        circles = sidebar.rows("tags")
        colors = [c.data for c in circles]
        drag(circles[3], circles[0].mapToGlobal(QPoint(3, 14)))
        self.assertEqual([c.data for c in sidebar.rows("tags")], [colors[3], *colors[:3], *colors[4:]])
        self.window.grab().save(str(Path(__file__).parent / "_artifacts" / "sidebar-items.png"))

        sidebar.reset_order()
        QTest.qWait(100)
        self.assertEqual(labels("places"), before)
        self.assertEqual([c.data for c in sidebar.rows("tags")], colors)

    def test_system_partitions_can_be_hidden(self):
        sidebar = self.window.sidebar
        old = self.ctx.monitor.devices
        self.addCleanup(setattr, self.ctx.monitor, "devices", old)
        self.addCleanup(self.ctx.settings.set, "hide_system_partitions", False)
        self.ctx.monitor.devices = [
            Device(id="a", dev_path="/dev/x1", label="Daten", fstype="ntfs", size=10**9),
            Device(id="b", dev_path="/dev/x2", label="Wiederherstellung", fstype="ntfs", size=10**9,
                   system_partition=True)]
        sidebar.build_devices()

        def action():
            menu = sidebar.background_menu()
            self.addCleanup(menu.deleteLater)
            return next(a for a in menu.actions() if a.text() == "Systempartitionen ausblenden")

        self.assertEqual([r.label for r in sidebar.rows("devices")], ["Daten", "Wiederherstellung"])
        self.assertFalse(action().isChecked())
        action().trigger()
        self.assertEqual([r.label for r in sidebar.rows("devices")], ["Daten"])
        self.assertTrue(action().isChecked())
        action().trigger()
        self.assertEqual(len(sidebar.rows("devices")), 2)
        # Rechtsklick auf freie Fläche erreicht dieses Menü.
        content = sidebar.scroll.widget()
        spot = QPoint(20, content.height() - 5)
        with mock.patch.object(type(sidebar), "background_menu") as menu:
            QApplication.sendEvent(content, QContextMenuEvent(
                QContextMenuEvent.Reason.Mouse, spot, content.mapToGlobal(spot)))
        menu.assert_called_once()

    def idle(self):
        self.assertTrue(wait_until(lambda: not self.ctx.jobs.jobs()))
        QTest.qWait(400)

    def center(self, name) -> QPoint:
        row = self.pane.model.row_of(str(self.root / name))
        self.assertGreaterEqual(row, 0, name)
        rect = self.pane.view.visualRect(self.pane.model.index(row, 0))
        if self.pane.view_mode == "details":
            return QPoint(rect.x() + 60, rect.center().y())
        return rect.center()

    def click(self, name, button=LEFT, modifiers=NO):
        QTest.mouseClick(self.pane.view.viewport(), button, modifiers, self.center(name))

    def key(self, key, modifiers=NO):
        self.pane.view.setFocus()
        QTest.keyClick(self.pane.view, key, modifiers)

    def selected(self):
        return sorted(e.name for e in self.pane.selected_entries())

    def drop(self, widget, position, files, modifiers=NO, right=False):
        """Spielt Eintreten, Bewegen und Loslassen eines Ziehvorgangs durch."""
        data = clipboard.build_mime([str(f) for f in files], False)
        if right:
            data.setData(RIGHT_DRAG_MIME, b"1")
        actions = Qt.DropAction.CopyAction | Qt.DropAction.MoveAction | Qt.DropAction.LinkAction
        enter = QDragEnterEvent(position, actions, data, LEFT, modifiers)
        QApplication.sendEvent(widget, enter)
        move = QDragMoveEvent(position, actions, data, LEFT, modifiers)
        QApplication.sendEvent(widget, move)
        event = QDropEvent(QPointF(position), actions, data, LEFT, modifiers)
        QApplication.sendEvent(widget, event)
        return move, event

    def test_selection_and_double_click_in_all_views(self):
        for mode in ("icons", "list", "details"):
            with self.subTest(mode):
                self.ctx.settings.set("view_mode", mode)
                self.pane.navigate(Location.file(self.root))
                self.loaded()
                self.pane.selection_model.clearSelection()
                self.click("bericht.txt")
                self.assertEqual(self.selected(), ["bericht.txt"])
                self.click("foto.png", modifiers=CTRL)
                self.assertEqual(self.selected(), ["bericht.txt", "foto.png"])
                self.key(Qt.Key.Key_A, CTRL)
                self.assertEqual(len(self.selected()), 4)
                position = self.center("ordner")
                QTest.mouseClick(self.pane.view.viewport(), LEFT, NO, position)
                QTest.mouseDClick(self.pane.view.viewport(), LEFT, NO, position)
                self.loaded()
                self.assertEqual(self.pane.location.path, str(self.root / "ordner"))
                self.key(Qt.Key.Key_Backspace)
                self.loaded()
                self.assertEqual(self.pane.location.path, str(self.root))

    def test_single_click_setting_and_enter_and_middle(self):
        self.click("ordner", MIDDLE)
        self.assertEqual(self.window.tabs.count(), 2)
        self.assertEqual(self.window.tabs.currentIndex(), 0)
        self.click("andere")
        self.key(Qt.Key.Key_Return, CTRL)
        self.assertEqual(self.window.tabs.count(), 3)
        self.key(Qt.Key.Key_Return)
        self.loaded()
        self.assertEqual(self.pane.location.path, str(self.root / "andere"))
        self.pane.go_back()
        self.loaded()
        self.ctx.settings.set("single_click", True)
        self.addCleanup(self.ctx.settings.set, "single_click", False)
        self.click("ordner")
        self.loaded()
        self.assertEqual(self.pane.location.path, str(self.root / "ordner"))

    def test_keyboard_shortcuts(self):
        self.assertTrue(wait_until(self.window.isActiveWindow))
        self.key(Qt.Key.Key_2, CTRL)
        self.assertEqual(self.pane.view_mode, "list")
        self.key(Qt.Key.Key_3, CTRL)
        self.assertEqual(self.pane.view_mode, "details")
        self.key(Qt.Key.Key_1, CTRL)
        self.assertEqual(self.pane.view_mode, "icons")
        size = self.ctx.settings.get("icon_size")
        self.key(Qt.Key.Key_Plus, CTRL)
        self.assertEqual(self.ctx.settings.get("icon_size"), size + 16)
        self.key(Qt.Key.Key_0, CTRL)
        self.assertEqual(self.ctx.settings.get("icon_size"), 64)
        (self.root / ".geheim").write_text("x")
        self.key(Qt.Key.Key_H, CTRL)
        self.assertTrue(self.ctx.settings.get("show_hidden"))
        self.assertTrue(wait_until(lambda: self.pane.model.row_of(str(self.root / ".geheim")) >= 0))
        self.key(Qt.Key.Key_H, CTRL)
        self.click("bericht.txt")
        self.key(Qt.Key.Key_1, CTRL | Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.ctx.tags.tags_for(str(self.root / "bericht.txt")), ("red",))
        self.key(Qt.Key.Key_0, CTRL | Qt.KeyboardModifier.AltModifier)
        self.assertEqual(self.ctx.tags.tags_for(str(self.root / "bericht.txt")), ())
        self.key(Qt.Key.Key_C, CTRL)
        self.assertEqual(clipboard.get_files(), ([str(self.root / "bericht.txt")], False))
        self.key(Qt.Key.Key_V, CTRL)
        self.idle()
        self.assertTrue((self.root / "bericht (Kopie).txt").exists())
        self.assertTrue(wait_until(lambda: self.selected() == ["bericht (Kopie).txt"]), self.selected())
        self.key(Qt.Key.Key_Z, CTRL)
        self.idle()
        self.assertFalse((self.root / "bericht (Kopie).txt").exists())
        self.click("bericht.txt")
        self.key(Qt.Key.Key_Delete)
        self.idle()
        self.assertFalse((self.root / "bericht.txt").exists())
        self.key(Qt.Key.Key_Z, CTRL)
        self.idle()
        self.assertTrue((self.root / "bericht.txt").exists())
        self.key(Qt.Key.Key_D, CTRL)
        self.assertTrue(self.ctx.bookmarks.contains(str(self.root)))
        self.ctx.bookmarks.remove(str(self.root))
        self.key(Qt.Key.Key_F, CTRL)
        self.assertFalse(self.pane.searchbar.isHidden())
        # Im Suchfeld wirken Entf und Strg+A auf den Text, nicht auf Dateien.
        edit = self.pane.searchbar.edit
        edit.setText("abc")
        QTest.keyClick(edit, Qt.Key.Key_A, CTRL)
        QTest.keyClick(edit, Qt.Key.Key_Delete)
        self.assertEqual(edit.text(), "")
        QTest.keyClick(edit, Qt.Key.Key_Escape)
        self.assertTrue(self.pane.searchbar.isHidden())
        self.key(Qt.Key.Key_L, CTRL)
        bar = self.window.header.path_bar
        self.assertIs(bar.currentWidget(), bar.edit)
        QTest.keyClick(bar.edit, Qt.Key.Key_Escape)
        self.key(Qt.Key.Key_Up, Qt.KeyboardModifier.AltModifier)
        self.loaded()
        self.assertEqual(self.pane.location.path, str(paths.home()))
        self.key(Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        self.loaded()
        self.assertEqual(self.pane.location.path, str(self.root))
        self.key(Qt.Key.Key_T, CTRL)
        self.assertEqual(self.window.tabs.count(), 2)
        self.window.current_pane().view.setFocus()
        QTest.keyClick(self.window.current_pane().view, Qt.Key.Key_W, CTRL)
        self.assertEqual(self.window.tabs.count(), 1)

    def test_inline_rename_selects_stem_and_refuses_overwrite(self):
        self.click("bericht.txt")
        self.key(Qt.Key.Key_F2)
        self.assertTrue(wait_until(lambda: self.pane.view.findChild(QLineEdit) is not None))
        editor = self.pane.view.findChild(QLineEdit)
        self.assertTrue(wait_until(lambda: editor.selectedText() == "bericht"), editor.selectedText())
        editor.setText("foto.png")
        with mock.patch("d6explorer.app.error_dialog.report") as report:
            QTest.keyClick(editor, Qt.Key.Key_Return)
            self.idle()
        self.assertIn("existiert bereits", report.call_args[0][2][0])
        self.assertEqual((self.root / "foto.png").read_text(), "kein bild")
        self.assertTrue((self.root / "bericht.txt").exists())

    def test_right_click_selects_and_opens_menu(self):
        self.click("bericht.txt")
        seen = []

        def record_and_close():
            menu = QApplication.activePopupWidget()
            seen.append([a.text().split("\t")[0] for a in menu.actions()])
            menu.close()

        for name in ("foto.png", None):
            position = self.center(name) if name else QPoint(600, 500)
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position,
                                      self.pane.view.viewport().mapToGlobal(position))
            QTimer.singleShot(150, record_and_close)
            QApplication.sendEvent(self.pane.view.viewport(), event)
        self.assertIn("Umbenennen", seen[0])
        self.assertIn("Neuer Ordner", seen[1])
        self.assertEqual(self.selected(), [])

    def test_drop_on_views(self):
        other = self.root / "andere"
        for mode in ("icons", "list", "details"):
            with self.subTest(mode):
                self.ctx.settings.set("view_mode", mode)
                QTest.qWait(150)
                source = self.root / f"{mode}.dat"
                source.write_text(mode)
                self.assertTrue(wait_until(lambda: self.pane.model.row_of(str(source)) >= 0))
                QTest.qWait(100)
                viewport = self.pane.view.viewport()
                move, drop = self.drop(viewport, self.center("ordner"), [source])
                self.assertTrue(move.isAccepted())
                self.assertEqual(drop.dropAction(), Qt.DropAction.CopyAction, "Quelle darf nichts löschen")
                self.idle()
                self.assertTrue((self.root / "ordner" / source.name).exists())
                self.assertFalse(source.exists(), "gleiches Laufwerk: verschieben")
                outside = other / f"von-{mode}.dat"
                outside.write_text("x")
                self.drop(viewport, QPoint(viewport.width() - 20, viewport.height() - 20), [outside], CTRL)
                self.idle()
                self.assertTrue(outside.exists() and (self.root / outside.name).exists(), "Strg: kopieren")

    def test_drop_own_folder_does_nothing_and_foreign_urls_ignored(self):
        viewport = self.pane.view.viewport()
        self.drop(viewport, QPoint(900, 500), [self.root / "bericht.txt"])
        self.drop(viewport, self.center("ordner"), [self.root / "ordner"])
        self.assertEqual(self.ctx.jobs.jobs(), [])
        from PySide6.QtCore import QMimeData, QUrl

        data = QMimeData()
        data.setUrls([QUrl("https://example.org/datei")])
        enter = QDragEnterEvent(QPoint(10, 10), Qt.DropAction.CopyAction, data, LEFT, NO)
        enter.ignore()
        QApplication.sendEvent(viewport, enter)
        self.assertFalse(enter.isAccepted())

    def test_right_drag_asks(self):
        source = self.root / "andere" / "r.dat"
        source.write_text("r")
        with mock.patch("d6explorer.ui.dnd.ask_action", return_value="link") as ask:
            self.drop(self.pane.view.viewport(), self.center("ordner"), [source], right=True)
            self.idle()
        ask.assert_called_once()
        self.assertTrue((self.root / "ordner" / "Verknüpfung zu r.dat").is_symlink())

    def test_drop_on_sidebar_tab_and_breadcrumb(self):
        sidebar = self.window.sidebar
        files = []
        for name in ("s.dat", "t.dat", "u.dat"):
            files.append(self.root / name)
            files[-1].write_text(name)
        row = next(r for r in sidebar.rows("places") if r.label == "Downloads")
        move, _drop = self.drop(row, QPoint(40, 16), [files[0]], CTRL)
        self.assertTrue(move.isAccepted())
        self.idle()
        copied = paths.home() / "Downloads" / "s.dat"
        self.assertTrue(copied.exists())
        copied.unlink()
        self.window.open_tab(Location.file(self.root / "andere"), switch=False)
        QTest.qWait(150)
        bar = self.window.tabs.tabBar()
        self.drop(bar, bar.tabRect(1).center(), [files[1]])
        self.idle()
        self.assertTrue((self.root / "andere" / "t.dat").exists())
        crumb = self.window.header.path_bar._crumbs[0]
        self.drop(crumb, QPoint(8, 8), [files[2]])
        self.idle()
        self.assertTrue((paths.home() / "u.dat").exists())
        (paths.home() / "u.dat").unlink()

    def test_new_folder_then_tab_closed_before_done(self):
        self.window.open_tab(Location.file(self.root / "andere"))
        self.window.actions_by_name["new_folder"].trigger()
        self.window.close_tab(self.window.tabs.currentIndex())
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        with mock.patch.object(self.ctx, "_show_crash") as crash:
            self.idle()
        crash.assert_not_called()
        self.assertTrue((self.root / "andere" / "Neuer Ordner").is_dir())

    def test_drag_mime_of_selection(self):
        self.click("bericht.txt")
        captured = []
        with mock.patch("d6explorer.ui.views.QDrag.exec", lambda drag, *_a: captured.append(
                clipboard.paths_from_mime(drag.mimeData()))):
            self.pane.view.startDrag(Qt.DropAction.CopyAction)
        self.assertEqual(captured, [[str(self.root / "bericht.txt")]])


if __name__ == "__main__":
    unittest.main()
