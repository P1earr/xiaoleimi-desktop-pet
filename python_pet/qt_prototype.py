"""Experimental Qt window from before the native WPF migration."""

import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QPoint, QRect, Qt, QTimer, QUrl
from PySide6.QtGui import QCursor, QDesktopServices, QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
    QMessageBox, QPushButton, QSystemTrayIcon, QToolButton, QVBoxLayout, QWidget,
)

from .animation import CELL_HEIGHT, CELL_WIDTH, Animation
from .codex import Codex, thread_id
from .windows import foreground_fullscreen, motion_enabled, single_instance


FLAGS = Qt.WindowType
PLAIN = Qt.TextFormat.PlainText


class TaskPanel(QDialog):
    def __init__(self, pet):
        super().__init__(pet, FLAGS.Tool | FLAGS.WindowStaysOnTopHint)
        self.pet = pet
        self.setWindowTitle("小蕾米 · Codex")
        self.resize(420, 280)
        self.tasks = QListWidget()
        self.tasks.setWordWrap(True)
        self.tasks.currentItemChanged.connect(self.selection_changed)
        self.tasks.itemDoubleClicked.connect(self.open_selected)
        self.status = QLabel()
        self.status.setTextFormat(PLAIN)
        self.status.setWordWrap(True)
        self.draft = QLineEdit(placeholderText="给 Codex 发一条消息")
        self.draft.returnPressed.connect(self.submit)
        self.send = QPushButton("发送")
        self.send.clicked.connect(self.submit)
        self.follow = QPushButton("续聊")
        self.follow.clicked.connect(self.begin_follow)
        self.open = QPushButton("打开会话")
        self.open.clicked.connect(self.open_selected)
        self.stop = QPushButton("停止")
        self.stop.clicked.connect(self.stop_selected)
        self.new = QPushButton("新会话")
        self.new.clicked.connect(self.reset_target)
        self.target = None
        self.rows = []

        actions = QHBoxLayout()
        for button in (self.new, self.open, self.follow, self.stop):
            actions.addWidget(button)
        composer = QHBoxLayout()
        composer.addWidget(self.draft, 1)
        composer.addWidget(self.send)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tasks)
        layout.addLayout(actions)
        layout.addLayout(composer)
        layout.addWidget(self.status)
        self.selection_changed()

    def set_rows(self, rows):
        if rows == self.rows:
            self.selection_changed()
            return
        selected = self.selected()
        self.rows = rows
        self.tasks.clear()
        for row in rows:
            text = f"{row.label} · {row.title}"
            if row.detail:
                text += "\n" + " ".join(row.detail.split())[:155]
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, row)
            self.tasks.addItem(item)
            if selected and row.id == selected.id:
                self.tasks.setCurrentItem(item)
        self.selection_changed()

    def selected(self):
        item = self.tasks.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def selection_changed(self, *_):
        row = self.selected()
        busy = self.draft.isReadOnly()
        job = self.pet.active_job(row)
        self.open.setEnabled(bool(row))
        self.follow.setEnabled(bool(row and not busy and (job or row.status not in {"working", "approval"})))
        self.stop.setEnabled(bool(job and not job.control))
        self.new.setEnabled(not busy)
        self.send.setEnabled(not busy)

    def open_selected(self, *_):
        if row := self.selected():
            self.pet.open_codex(row)

    def begin_follow(self):
        self.target = self.selected()
        self.draft.setPlaceholderText(f"继续「{self.target.title}」")
        self.draft.setFocus()

    def reset_target(self):
        self.target = None
        self.draft.setPlaceholderText("给 Codex 发一条消息")
        self.draft.setFocus()

    def stop_selected(self):
        if job := self.pet.active_job(self.selected()):
            self.pet.control(job, "stop")

    def submit(self):
        text = self.draft.text().strip()
        if not text or self.draft.isReadOnly():
            return
        target = self.target
        if target:
            target = next((row for row in self.rows if row.id == target.id), target)
            if job := self.pet.active_job(target):
                self.pet.control(job, "follow", text)
                return
            if target.status in {"working", "approval"}:
                self.status.setText("这条会话正在 Codex 中运行，当前草稿已保留。")
                return
        try:
            self.pet.jobs.append(self.pet.codex.start_turn(text, target))
        except OSError:
            self.status.setText("无法启动 Codex，当前草稿已保留。")
            return
        self.waiting("正在提交给 Codex…")

    def waiting(self, message):
        self.draft.setReadOnly(True)
        self.selection_changed()
        self.status.setText(message)

    def receipt(self, success, message):
        self.draft.setReadOnly(False)
        if success:
            self.draft.clear()
        self.status.setText(message)
        self.selection_changed()


class DesktopPet(QWidget):
    def __init__(self, codex):
        super().__init__(None, FLAGS.Tool | FLAGS.FramelessWindowHint | FLAGS.WindowStaysOnTopHint | FLAGS.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setFixedSize(120, 140)
        self.codex = codex
        self.animation = Animation(next_frame=monotonic() + 14)
        self.jobs = []
        self.rows = []
        self.quota_job = None
        self.manually_hidden = False
        self.press = None
        self.last_position = None
        self.frame = (0, 0)
        self.motion = motion_enabled()
        self.atlas = QImage(str(codex.home / "pets" / "xiaolemi" / "spritesheet.webp"))
        if self.atlas.width() != 1536 or self.atlas.height() not in {1872, 2288}:
            self.atlas = QImage()
        self.frames = {}
        self.panel = TaskPanel(self)
        self.notice = QPushButton(None)
        self.notice.setWindowFlags(FLAGS.Tool | FLAGS.FramelessWindowHint | FLAGS.WindowStaysOnTopHint | FLAGS.WindowDoesNotAcceptFocus)
        self.notice.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.notice.setFixedSize(278, 48)
        self.notice.setStyleSheet(
            "QPushButton { background: #fff5f8; color: #47323e; border: 1px solid #e4cad5; "
            "border-radius: 12px; padding: 5px 12px; text-align: left; }"
        )
        self.notice.clicked.connect(self.open_notice)
        self.quota = QLabel()
        self.quota.setTextFormat(PLAIN)
        self.quota.setWordWrap(True)
        self.quota_panel = QDialog(self, FLAGS.Tool | FLAGS.WindowStaysOnTopHint)
        self.quota_panel.setWindowTitle("Codex 额度")
        self.quota_panel.resize(290, 140)
        layout = QVBoxLayout(self.quota_panel)
        layout.addWidget(self.quota)
        refresh = QPushButton("刷新")
        refresh.clicked.connect(self.show_quota)
        layout.addWidget(refresh)

        self.menu = QMenu(self)
        self.menu.addAction("打开 Codex", lambda: self.open_codex())
        self.menu.addAction("任务与会话", self.show_panel)
        self.menu.addAction("查看 Codex 额度", self.show_quota)
        self.toggle = self.menu.addAction("隐藏桌宠", self.toggle_hidden)
        self.menu.addSeparator()
        self.menu.addAction("退出桌宠", self.quit)
        icon = self.image_at(0, 0)
        if icon.isNull():
            icon = self.style().standardIcon(self.style().StandardPixmap.SP_ComputerIcon).pixmap(32, 32)
        self.tray = QSystemTrayIcon(QIcon(icon), self)
        self.tray.setToolTip("小蕾米 · Codex")
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self.tray_activated)
        self.tray.show()

        self.dock = QToolButton(self)
        self.dock.setText("会话")
        self.dock.setGeometry(31, 110, 58, 25)
        self.dock.setStyleSheet("QToolButton { background: #fff5f8; color: #47323e; border: 1px solid #e4cad5; border-radius: 8px; padding: 2px; }")
        self.dock.clicked.connect(self.show_panel)
        self.dock.hide()
        bounds = QApplication.primaryScreen().availableGeometry()
        self.move(bounds.right() - self.width() - 35, bounds.bottom() - self.height() - 20)

        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="codex-pet")
        self.snapshot = None
        self.next_snapshot = 0
        self.timer = QTimer(self, interval=35)
        self.timer.timeout.connect(self.render_frame)
        self.timer.start()
        self.status_timer = QTimer(self, interval=250)
        self.status_timer.timeout.connect(self.update_status)
        self.status_timer.start()

    def image_at(self, row, column):
        key = row, column
        if key not in self.frames:
            self.frames[key] = QPixmap.fromImage(self.atlas.copy(column * CELL_WIDTH, row * CELL_HEIGHT, CELL_WIDTH, CELL_HEIGHT))
        return self.frames[key]

    def render_frame(self):
        if not self.isVisible():
            return
        point = self.mapFromGlobal(QCursor.pos())
        now = monotonic()
        look = self.animation.pointer(point.x() - 60, point.y() - 46, now, self.motion and self.press is None)
        frame = self.animation.advance(now) if not look else look
        if frame[0] >= 9 and self.atlas.height() != 2288:
            frame = self.animation.advance(now)
        if frame != self.frame:
            self.frame = frame
            self.update()
        self.dock.setVisible(QRect(4, 0, 112, 140).contains(point) or self.panel.isVisible())

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        frame = self.image_at(*self.frame)
        if frame.isNull():
            painter.drawText(QRect(0, 0, 120, 105), Qt.AlignmentFlag.AlignCenter, "小蕾米")
        else:
            painter.drawPixmap(QRect(11, 0, 98, 106), frame)

    def moveEvent(self, event):
        super().moveEvent(event)
        if hasattr(self, "notice"):
            self.position_notice()

    def position_notice(self):
        bounds = self.screen().availableGeometry()
        x = self.x() + (self.width() - self.notice.width()) // 2
        y = self.y() - self.notice.height() - 7 if self.y() > bounds.center().y() else self.y() + self.height() + 7
        self.notice.move(max(bounds.left(), min(x, bounds.right() - self.notice.width() + 1)), y)

    def update_notice(self, row):
        if not row or not self.isVisible() or self.panel.isVisible():
            self.notice.hide()
            return
        title = " ".join(row.title.split())[:24]
        detail = " ".join(row.detail.split())[:36]
        text = f"{row.label} · {title}\n{detail}" if detail else f"{row.label} · {title}"
        self.notice.setText(text.replace("&", "&&"))
        self.position_notice()
        self.notice.show()

    def open_notice(self):
        if self.rows:
            self.open_codex(self.rows[0])

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press = self.last_position = event.globalPosition().toPoint()
            self.drag_offset = event.position().toPoint()

    def mouseMoveEvent(self, event):
        if self.press is None or not (event.buttons() & Qt.MouseButton.LeftButton):
            return
        point = event.globalPosition().toPoint()
        if not self.animation.dragging and (point - self.press).manhattanLength() < QApplication.startDragDistance():
            return
        self.animation.dragging = True
        horizontal = point.x() - self.last_position.x()
        if horizontal:
            self.animation.set_state("left" if horizontal < 0 else "right", monotonic())
        self.last_position = point
        screen = QApplication.screenAt(point) or QApplication.primaryScreen()
        bounds = screen.availableGeometry()
        target = point - self.drag_offset
        self.move(max(bounds.left(), min(target.x(), bounds.right() - self.width() + 1)),
                  max(bounds.top(), min(target.y(), bounds.bottom() - self.height() + 1)))

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.press is None:
            return
        dragged = self.animation.dragging
        self.press = None
        self.animation.dragging = False
        if dragged:
            self.animation.set_state(self.animation.rest, monotonic())
        else:
            if self.animation.state != "completed":
                self.animation.set_state("wave", monotonic())
            self.open_codex(self.rows[0] if self.rows else None)

    def contextMenuEvent(self, event):
        self.menu.popup(event.globalPos())

    def show_near_pet(self, widget):
        bounds = self.screen().availableGeometry()
        x = min(bounds.right() - widget.width() + 1, self.x() + (self.width() - widget.width()) // 2)
        y = self.y() - widget.height() - 8 if self.y() > bounds.center().y() else self.y() + self.height() + 8
        widget.move(QPoint(max(bounds.left(), x), max(bounds.top(), min(y, bounds.bottom() - widget.height() + 1))))
        widget.show()
        widget.raise_()
        widget.activateWindow()

    def show_panel(self):
        self.notice.hide()
        self.show_near_pet(self.panel)
        self.panel.draft.setFocus()

    def open_codex(self, row=None):
        target = f"codex://threads/{row.id}" if row else "codex://threads/new"
        if not QDesktopServices.openUrl(QUrl(target)):
            self.panel.status.setText("无法打开 Codex 会话。")
            self.show_panel()
        elif row:
            try:
                self.codex.mark_read(row)
            except OSError:
                self.panel.status.setText("会话已打开，暂时无法更新已读状态。")

    def toggle_hidden(self):
        self.manually_hidden = not self.manually_hidden
        self.toggle.setText("显示桌宠" if self.manually_hidden else "隐藏桌宠")
        self.update_visibility()

    def tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick and self.manually_hidden:
            self.toggle_hidden()

    def update_visibility(self):
        show = not self.manually_hidden and not foreground_fullscreen()
        if show:
            if not self.isVisible():
                self.show()
        else:
            if self.animation.dragging:
                self.animation.dragging = False
                self.animation.set_state(self.animation.rest, monotonic())
            self.press = None
            self.panel.hide()
            self.quota_panel.hide()
            self.notice.hide()
            self.hide()

    def active_job(self, row):
        if row:
            return next((job for job in self.jobs if job.key == row.key and job.process.poll() is None), None)
        return None

    def control(self, job, action, text=""):
        if job.control:
            return
        try:
            job.send_control(action, text)
        except OSError:
            self.panel.status.setText("操作未提交，请重试。")
            return
        if action == "follow":
            self.panel.waiting("正在发送跟进…")
        self.panel.selection_changed()

    def update_status(self):
        self.motion = motion_enabled()
        self.update_visibility()
        now = monotonic()
        if self.snapshot and self.snapshot.done():
            try:
                self.rows = self.snapshot.result()
            except (OSError, ValueError):
                pass
            self.snapshot = None
            self.panel.set_rows(self.rows)
            self.dock.setText(f"会话 {len(self.rows)}" if self.rows else "会话")
        if self.snapshot is None and now >= self.next_snapshot:
            self.snapshot = self.executor.submit(self.codex.snapshots)
            self.next_snapshot = now + 0.5
        row = self.rows[0] if self.rows else None
        self.update_notice(row)
        self.animation.task(row.status if row else "idle", row.key if row else None, now)
        self.update_jobs()

    def update_jobs(self):
        for job in self.jobs[:]:
            exited = job.process.poll() is not None
            if not job.received:
                receipt = job.read("receipt.json")
                if receipt or exited:
                    job.received = True
                    session_id = thread_id(receipt.get("threadId"))
                    if receipt.get("status") == "started" and session_id:
                        job.key = session_id, receipt.get("turnId")
                        self.panel.receipt(True, "会话已开始。")
                    else:
                        self.panel.receipt(False, "发送失败，草稿已保留。" + str(receipt.get("detail", "")))
            if job.control:
                request, action = job.control
                reply = job.read("control-result.json")
                if reply.get("id") == request or exited:
                    ok = reply.get("id") == request and reply.get("status") == "ok"
                    job.control = None
                    if action == "follow":
                        self.panel.receipt(ok, "跟进已发送。" if ok else "跟进未发送，草稿已保留。")
                    else:
                        self.panel.status.setText("任务已停止。" if ok else "停止操作未生效。")
            if exited:
                job.directory.cleanup()
                self.jobs.remove(job)
        job = self.quota_job
        if job and job.process.poll() is not None:
            result = job.read("result.json")
            lines = ["缓存结果，非实时"] if result.get("status") == "stale" else []
            for window in result.get("windows", []):
                period = "主要" if window.get("period") == "primary" else "次要"
                reset_at = window.get("resetAt")
                reset = f" · {datetime.fromtimestamp(reset_at):%m-%d %H:%M} 重置" if reset_at else ""
                lines.append(f"{window.get('bucket') or period} · 剩余 {window.get('remaining')}%{reset}")
            self.quota.setText("\n".join(lines) or ("请先登录 Codex。" if result.get("status") == "login" else "暂时无法读取额度。"))
            job.directory.cleanup()
            self.quota_job = None

    def show_quota(self):
        self.show_near_pet(self.quota_panel)
        if not self.quota_job:
            try:
                self.quota_job = self.codex.start_quota()
                self.quota.setText("正在查询…")
            except OSError:
                self.quota.setText("无法启动额度查询。")

    def quit(self):
        if self.jobs or self.quota_job:
            QMessageBox.information(self.panel, "小蕾米", "桌宠还有操作正在运行，请等它结束后再退出。")
            return
        if self.panel.draft.text().strip():
            reply = QMessageBox.question(self.panel, "小蕾米", "还有未发送的草稿，仍要退出吗？")
            if reply != QMessageBox.StandardButton.Yes:
                return
        self.executor.shutdown(wait=False, cancel_futures=True)
        QApplication.quit()


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    codex = Codex(Path(__file__).resolve().parent.parent)
    with single_instance(codex.key) as acquired:
        if not acquired:
            QMessageBox.information(None, "小蕾米", "这个项目已有桌宠在运行。请先从托盘退出当前桌宠，再启动 Python 版。")
            return 0
        pet = DesktopPet(codex)
        pet.update_visibility()
        return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
