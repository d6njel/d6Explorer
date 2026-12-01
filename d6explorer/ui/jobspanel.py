"""Knopf mit Kreisfortschritt und Liste der laufenden Vorgänge."""
from __future__ import annotations

import time

from PySide6.QtCore import QPoint, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QPainter, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QProgressBar, QToolButton, QVBoxLayout, QWidget

from ..util.format import format_duration
from . import icons

KEEP_FINISHED = 5
HIDE_AFTER_MS = 20_000


class JobRow(QWidget):
    def __init__(self, ctx, job):
        super().__init__()
        self.job = job
        self.title = QLabel()
        self.title.setText(self.title.fontMetrics().elidedText(job.title, Qt.TextElideMode.ElideMiddle, 300))
        self.title.setToolTip(job.title)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(6)
        self.bar.setRange(0, 0)
        self.detail = QLabel("Wartet …")
        self.detail.setEnabled(False)
        self.cancel = QToolButton()
        self.cancel.setIcon(icons.icon("dialog-cancel", "window-close"))
        self.cancel.setToolTip("Abbrechen")
        self.cancel.setAutoRaise(True)
        self.cancel.clicked.connect(lambda: ctx.jobs.cancel(job))
        left = QVBoxLayout()
        left.setSpacing(3)
        left.addWidget(self.title)
        left.addWidget(self.bar)
        left.addWidget(self.detail)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.addLayout(left, 1)
        layout.addWidget(self.cancel)

    def update_progress(self, fraction: float, detail: str) -> None:
        if fraction < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(fraction * 1000))
        elapsed = time.monotonic() - self.job.started_at
        if 0.02 < fraction < 1 and elapsed > 2:
            detail += f" – noch etwa {format_duration(elapsed * (1 - fraction) / fraction)}"
        self.detail.setText(self.detail.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideMiddle, 300))

    def finish(self, result) -> None:
        self.cancel.hide()
        self.bar.setRange(0, 1)
        self.bar.setValue(1 if result.ok else 0)
        if result.cancelled:
            text = "Abgebrochen"
        elif result.errors:
            text = f"Mit Fehlern beendet: {result.errors[0]}"
        else:
            text = result.summary or "Fertig"
        self.detail.setText(self.detail.fontMetrics().elidedText(text, Qt.TextElideMode.ElideMiddle, 300))
        self.detail.setToolTip("\n".join(result.errors) or text)


class JobsPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("JobsPopover")
        self.setMinimumWidth(360)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(12, 8, 12, 8)


class JobsButton(QToolButton):
    """Erscheint nur bei laufenden oder gerade beendeten Vorgängen."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.rows: dict = {}
        self.panel = JobsPanel(self)
        self.setToolTip("Vorgänge")
        self.setFixedSize(QSize(30, 30))
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.clicked.connect(self.show_panel)
        self._hide_timer = QTimer(self, singleShot=True, interval=HIDE_AFTER_MS)
        self._hide_timer.timeout.connect(self.clear_finished)
        ctx.jobs.job_added.connect(self._added)
        ctx.jobs.job_finished.connect(self._finished)
        for job in ctx.jobs.jobs():
            self._added(job)
        self.setVisible(bool(self.rows))

    def _added(self, job) -> None:
        row = JobRow(self.ctx, job)
        self.rows[job] = row
        self.panel.layout_.insertWidget(0, row)
        job.progress.connect(self._progress)
        self._hide_timer.stop()
        self.show()
        self.update()

    def _progress(self, fraction: float, detail: str) -> None:
        row = self.rows.get(self.sender())
        if row:
            row.update_progress(fraction, detail)
        self.update()

    def _finished(self, job, result) -> None:
        row = self.rows.get(job)
        if row:
            row.finish(result)
        done = [j for j in self.rows if j.result is not None]
        for old in done[:-KEEP_FINISHED]:
            self._remove(old)
        if len(done) == len(self.rows):
            self._hide_timer.start()
        self.update()

    def _remove(self, job) -> None:
        widget = self.rows.pop(job)
        widget.hide()
        widget.deleteLater()

    def clear_finished(self) -> None:
        """Der Knopf verschwindet kurz nach dem letzten Vorgang wieder."""
        if self.panel.isVisible():
            self._hide_timer.start()
            return
        for job in [j for j in self.rows if j.result is not None]:
            self._remove(job)
        if not self.rows:
            self.hide()

    def show_panel(self) -> None:
        self.panel.adjustSize()
        corner = self.mapToGlobal(QPoint(self.width(), self.height() + 4))
        self.panel.move(corner - QPoint(self.panel.width(), 0))
        self.panel.show()

    def progress_value(self) -> float | None:
        """Mittlerer Fortschritt der laufenden Vorgänge; None, wenn keiner läuft."""
        running = [job for job in self.rows if job.result is None]
        if not running:
            return None
        return sum(max(0.0, job.fraction) for job in running) / len(running)

    def paintEvent(self, _event) -> None:
        tokens = self.ctx.theme.tokens
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        ring = QRectF(6, 6, self.width() - 12, self.height() - 12)
        painter.setPen(QPen(tokens["border"], 3))
        painter.drawEllipse(ring)
        value = self.progress_value()
        failed = any(job.result is not None and job.result.errors for job in self.rows)
        color = tokens["danger"] if value is None and failed else tokens["accent"]
        painter.setPen(QPen(color, 3))
        if value is None:
            painter.drawEllipse(ring)
        else:
            painter.drawArc(ring, 90 * 16, -int(max(0.05, value) * 360 * 16))
