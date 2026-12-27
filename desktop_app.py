#!/usr/bin/env python3
"""PyQt6 desktop controller app for triggering Sogou voice long-press via ADB."""

from __future__ import annotations

import atexit
import json
import os
import signal
import sys
import threading
import urllib.request
from typing import Callable

from PyQt6.QtCore import Qt, QEvent, QPoint, QRect, QRectF, QSize, QTimer, pyqtSignal, QObject
from PyQt6.QtGui import QAction, QColor, QFont, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from app_pkg.adb_controller import AdbConfigStore, AdbController, AdbDevice
from app_pkg.hotkey import GlobalHotkeyListener
from app_pkg.voice_orb import VoiceOrbOverlay

STYLE_SHEET = """
QMainWindow, QWidget#root, QWidget#miniRoot {
    background-color: #0b0d12;
    color: #f4f6fb;
    font-family: "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC", sans-serif;
    font-size: 13px;
}
QFrame#card {
    background-color: #131722;
    border: 1px solid #232a3b;
    border-radius: 16px;
}
QLabel {
    border: none;
    background: transparent;
    color: #e6ebf5;
}
QLabel#sectionTitle {
    font-size: 13.5px;
    font-weight: 700;
    color: #f4f6fb;
}
QLabel#hintLabel {
    color: #8490a8;
    font-size: 12px;
}
QCheckBox {
    color: #d6dceb;
    spacing: 8px;
}
QCheckBox::indicator {
    width: 17px;
    height: 17px;
    border-radius: 5px;
    border: 1px solid #394258;
    background: #0e1119;
}
QCheckBox::indicator:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4f8cff, stop:1 #6366f1);
    border-color: #6b9eff;
}
QComboBox, QSpinBox, QLineEdit {
    background-color: #0e1119;
    border: 1px solid #2c3448;
    border-radius: 9px;
    padding: 6px 10px;
    color: #f4f6fb;
    min-height: 22px;
}
QComboBox {
    padding-right: 30px;
}
QComboBox:hover {
    border-color: #465578;
}
QComboBox:focus, QSpinBox:focus, QLineEdit:focus {
    border-color: #4f8cff;
}
QComboBox QAbstractItemView {
    background-color: #131722;
    border: 1px solid #2c3448;
    color: #f4f6fb;
    selection-background-color: #24375a;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    border: none;
    width: 28px;
}
QComboBox::down-arrow {
    image: none;
    width: 0px;
    height: 0px;
}
QSpinBox::up-button, QSpinBox::down-button {
    width: 20px;
    border: none;
    background: transparent;
}
QSpinBox::up-button:hover, QSpinBox::down-button:hover {
    background: rgba(255, 255, 255, 0.08);
}
QPushButton {
    background-color: #1c2233;
    border: 1px solid #2f384e;
    border-radius: 9px;
    padding: 7px 13px;
    color: #edf1f8;
    font-weight: 500;
}
QPushButton:hover {
    background-color: #262e44;
    border-color: #424f6e;
}
QPushButton:disabled {
    color: #5b6478;
    background-color: #141824;
    border-color: #202636;
}
QPushButton#holdButton {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4f8cff, stop:1 #6366f1);
    border: 1px solid #7aa6ff;
    border-radius: 16px;
    color: #ffffff;
    font-size: 17px;
    font-weight: 700;
    padding: 17px 20px;
}
QPushButton#holdButton:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #5f97ff, stop:1 #7477f8);
}
QPushButton#holdButton:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #ff4d6d, stop:1 #ff6b4a);
    border-color: #ff8ea2;
}
QPushButton#holdButton:checked:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #ff607d, stop:1 #ff7c5f);
}
QPushButton#miniHoldBtn {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4f8cff, stop:1 #6366f1);
    border: 1px solid rgba(145, 184, 255, 0.55);
    border-radius: 19px;
    color: #ffffff;
    font-size: 13.5px;
    font-weight: 700;
    min-height: 36px;
    padding: 0px 15px;
}
QPushButton#miniHoldBtn:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #6298ff, stop:1 #7679f9);
}
QPushButton#miniHoldBtn:checked {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #ff4d6d, stop:1 #ff6b4a);
    border-color: rgba(255, 158, 175, 0.72);
}
QPushButton#miniHoldBtn:checked:hover {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #ff637f, stop:1 #ff7f62);
}
QPushButton#miniExpandBtn {
    background-color: rgba(255, 255, 255, 0.08);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 18px;
    color: #cdd5e6;
    font-size: 14px;
    font-weight: 600;
    min-width: 36px;
    max-width: 36px;
    min-height: 36px;
    max-height: 36px;
    padding: 0px;
}
QPushButton#miniExpandBtn:hover {
    background-color: rgba(255, 255, 255, 0.16);
    color: #ffffff;
}
QScrollArea {
    background: transparent;
    border: none;
}
QWidget#deviceListBody {
    background: transparent;
}
QFrame#deviceCard {
    background-color: #0e1119;
    border: 1px solid #262e42;
    border-radius: 12px;
}
QFrame#deviceCard:hover {
    border-color: #3f4d6e;
    background-color: #131826;
}
QFrame#deviceCard[selected="true"] {
    background-color: rgba(79, 140, 255, 0.12);
    border: 1.5px solid #4f8cff;
}
QPushButton#deviceSelectBtn {
    background-color: #1c2335;
    border: 1px solid #303a52;
    border-radius: 8px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
    color: #c7d1e6;
}
QPushButton#deviceSelectBtn:hover {
    background-color: #27314a;
    color: #ffffff;
}
QPushButton#deviceSelectBtn[selected="true"] {
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 #4f8cff, stop:1 #6366f1);
    border: 1px solid rgba(145, 184, 255, 0.6);
    color: #ffffff;
}
QPushButton#deviceDisconnectBtn {
    background: transparent;
    border: 1px solid rgba(255, 92, 119, 0.35);
    border-radius: 8px;
    padding: 4px 8px;
    font-size: 11.5px;
    color: #ff7c92;
}
QPushButton#deviceDisconnectBtn:hover {
    background: rgba(255, 92, 119, 0.14);
}
QSplitter::handle {
    background: transparent;
}
"""


def make_mic_icon(
    size: int = 36,
    *,
    color: str = "#ffffff",
    active: bool = False,
    bg_circle: str | None = None,
) -> QIcon:
    """Render a crisp vector microphone QIcon (with sound waves when active)."""
    px = size * 2  # 2x supersampling for HiDPI clarity
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)

    if bg_circle:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(bg_circle))
        p.drawEllipse(QRectF(2, 2, px - 4, px - 4))

    fg = QColor(color)
    stroke_w = max(2.2, px * 0.072)
    cx = px / 2.0

    # Mic capsule
    cap_w = px * 0.28
    cap_h = px * 0.44
    cap_top = px * 0.14
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(fg)
    p.drawRoundedRect(QRectF(cx - cap_w / 2.0, cap_top, cap_w, cap_h), cap_w / 2.0, cap_w / 2.0)

    # Cradle arc
    cradle_w = px * 0.48
    cradle_h = px * 0.44
    cradle_top = px * 0.24
    pen = QPen(fg, stroke_w, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawArc(
        QRectF(cx - cradle_w / 2.0, cradle_top, cradle_w, cradle_h),
        180 * 16,
        180 * 16,
    )

    # Stand stem and base
    stem_top = cradle_top + cradle_h
    stem_bot = px * 0.84
    p.drawLine(QPoint(int(round(cx)), int(round(stem_top))), QPoint(int(round(cx)), int(round(stem_bot))))
    base_half = px * 0.16
    p.drawLine(
        QPoint(int(round(cx - base_half)), int(round(stem_bot))),
        QPoint(int(round(cx + base_half)), int(round(stem_bot))),
    )

    # Sound waves when active (holding / speaking)
    if active:
        wave_pen = QPen(fg, max(1.7, stroke_w * 0.68), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
        p.setPen(wave_pen)
        wave_rx = px * 0.43
        wave_ry = px * 0.25
        wave_cy = px * 0.35
        p.drawArc(
            QRectF(cx - wave_rx, wave_cy - wave_ry, wave_rx * 2, wave_ry * 2),
            -32 * 16,
            64 * 16,
        )
        p.drawArc(
            QRectF(cx - wave_rx, wave_cy - wave_ry, wave_rx * 2, wave_ry * 2),
            148 * 16,
            64 * 16,
        )

    p.end()
    pm.setDevicePixelRatio(2.0)
    return QIcon(pm)


class WorkerSignals(QObject):
    devices_ready = pyqtSignal(list, str)
    screenshot_ready = pyqtSignal(bytes, str)
    hold_started = pyqtSignal(dict)
    hold_stopped = pyqtSignal(dict)
    action_done = pyqtSignal(str, bool)
    bridge_status = pyqtSignal(bool, str)
    hotkey_changed = pyqtSignal(bool)
    hotkey_status = pyqtSignal(bool, str)


class ScreenPreviewWidget(QLabel):
    """Displays a phone screenshot and emits real phone (x, y) coordinates on click."""

    coordinate_picked = pyqtSignal(int, int)

    def __init__(self) -> None:
        super().__init__()
        self._pixmap: QPixmap | None = None
        self._device_w = 1080
        self._device_h = 2400
        self._target_x = 540
        self._target_y = 2160
        self._draw_rect = QRect()

        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(280, 480)
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setStyleSheet(
            "background-color: #0e1119; border: 1px solid #232a3b; border-radius: 12px; color: #7e89a1; font-size: 13px;"
        )
        self.setText("点击「截取手机画面」\n然后在空格键上点一下即可自动填入坐标")

    def set_device_resolution(self, width: int, height: int) -> None:
        if width > 0 and height > 0:
            self._device_w = width
            self._device_h = height
            self.update()

    def set_target(self, x: int, y: int) -> None:
        self._target_x = max(0, int(x))
        self._target_y = max(0, int(y))
        self.update()

    def set_screenshot(self, png_bytes: bytes) -> None:
        img = QImage.fromData(png_bytes, "PNG")
        if img.isNull():
            return
        self._device_w = img.width()
        self._device_h = img.height()
        self._pixmap = QPixmap.fromImage(img)
        self.setText("")
        self.update()

    def clear_screenshot(self) -> None:
        self._pixmap = None
        self.setText("点击「截取手机画面」\n然后在空格键上点一下即可自动填入坐标")
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if self._pixmap is None or self._pixmap.isNull():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        scaled = self._pixmap.scaled(
            self.size().width() - 12,
            self.size().height() - 12,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        ox = (self.width() - scaled.width()) // 2
        oy = (self.height() - scaled.height()) // 2
        self._draw_rect = QRect(ox, oy, scaled.width(), scaled.height())
        painter.drawPixmap(self._draw_rect, scaled)

        # Draw crisp target crosshair
        if self._device_w > 0 and self._device_h > 0:
            px = ox + int(round((self._target_x / self._device_w) * scaled.width()))
            py = oy + int(round((self._target_y / self._device_h) * scaled.height()))

            painter.setPen(QPen(QColor(255, 255, 255, 235), 4))
            painter.drawEllipse(px - 13, py - 13, 26, 26)
            painter.setPen(QPen(QColor("#4f8cff"), 2.5))
            painter.drawEllipse(px - 13, py - 13, 26, 26)
            painter.drawLine(px - 20, py, px - 6, py)
            painter.drawLine(px + 6, py, px + 20, py)
            painter.drawLine(px, py - 20, px, py - 6)
            painter.drawLine(px, py + 6, px, py + 20)

            painter.setBrush(QColor("#ff4d6d"))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(px - 3, py - 3, 6, 6)

            badge = f"({self._target_x}, {self._target_y})"
            painter.setFont(QFont("Monospace", 9, QFont.Weight.Bold))
            bx = max(ox + 6, min(px + 18, ox + scaled.width() - 108))
            by = max(oy + 6, min(py - 12, oy + scaled.height() - 24))
            painter.setBrush(QColor(17, 21, 31, 228))
            painter.setPen(QPen(QColor(79, 140, 255, 160), 1))
            painter.drawRoundedRect(bx, by, 102, 20, 6, 6)
            painter.setPen(QColor("#f4f6fb"))
            painter.drawText(bx + 6, by + 14, badge)

        painter.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if (
            self._pixmap is None
            or self._draw_rect.isEmpty()
            or event.button() != Qt.MouseButton.LeftButton
        ):
            return
        pos = event.position().toPoint()
        if not self._draw_rect.contains(pos):
            return
        rx = (pos.x() - self._draw_rect.left()) / max(1, self._draw_rect.width())
        ry = (pos.y() - self._draw_rect.top()) / max(1, self._draw_rect.height())
        dx = int(round(max(0.0, min(1.0, rx)) * self._device_w))
        dy = int(round(max(0.0, min(1.0, ry)) * self._device_h))
        self.set_target(dx, dy)
        self.coordinate_picked.emit(dx, dy)


class MiniFloatingBar(QWidget):
    """Compact always-on-top floating pill that drags cleanly and avoids stealing focus."""

    expand_requested = pyqtSignal()
    toggle_requested = pyqtSignal(bool)
    position_changed = pyqtSignal(int, int)

    _DRAG_THRESHOLD = 6

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.X11BypassWindowManagerHint,
        )
        self.setObjectName("miniRoot")
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_X11DoNotAcceptFocus, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setStyleSheet(STYLE_SHEET)
        self._dragging = False
        self._drag_started_on_btn = False
        self._drag_origin_global = QPoint()
        self._drag_offset = QPoint()

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        self.drag_handle = QLabel("⋮⋮")
        self.drag_handle.setStyleSheet("color:#6f7b96; font-weight:700; padding:4px 5px;")
        self.drag_handle.setCursor(Qt.CursorShape.SizeAllCursor)
        self.drag_handle.setToolTip("按住拖动悬浮按钮位置")
        layout.addWidget(self.drag_handle)

        self.hold_btn = QPushButton(" 说话")
        self.hold_btn.setObjectName("miniHoldBtn")
        self.hold_btn.setCheckable(True)
        self.hold_btn.setIcon(make_mic_icon(24, color="#ffffff", active=False))
        self.hold_btn.setIconSize(QSize(21, 21))
        self.hold_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hold_btn.setToolTip("点击开启/松开长按说话，按住拖动可移动位置")
        layout.addWidget(self.hold_btn)

        # Install filters after both widgets exist to avoid AttributeError on ChildAdded events
        self.drag_handle.installEventFilter(self)
        self.hold_btn.installEventFilter(self)

        self._icon_off = make_mic_icon(24, color="#ffffff", active=False)
        self._icon_on = make_mic_icon(24, color="#ffffff", active=True)

        self.expand_btn = QPushButton("⤢")
        self.expand_btn.setObjectName("miniExpandBtn")
        self.expand_btn.setToolTip("展开完整控制面板")
        self.expand_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.expand_btn.clicked.connect(self.expand_requested.emit)
        layout.addWidget(self.expand_btn)

    def sync_hold_state(self, holding: bool, elapsed_sec: float = 0.0) -> None:
        self.hold_btn.blockSignals(True)
        self.hold_btn.setChecked(holding)
        self.hold_btn.setIcon(self._icon_on if holding else self._icon_off)
        if holding:
            self.hold_btn.setText(f" {elapsed_sec:04.1f}s")
        else:
            self.hold_btn.setText(" 说话")
        self.hold_btn.blockSignals(False)

    def _begin_drag(self, global_pos: QPoint, on_button: bool) -> None:
        self._dragging = False
        self._drag_started_on_btn = on_button
        self._drag_origin_global = global_pos
        self._drag_offset = global_pos - self.frameGeometry().topLeft()
        if not on_button:
            self._start_move(global_pos)

    def _start_move(self, global_pos: QPoint) -> bool:
        self._dragging = True
        app = QApplication.instance()
        # Native Wayland compositors ignore QWidget.move(); ask the compositor to move instead.
        if app is not None and app.platformName().lower().startswith("wayland"):
            wh = self.windowHandle()
            if wh is not None and wh.startSystemMove():
                self._drag_started_on_btn = False
                return True
        self.move(global_pos - self._drag_offset)
        return False

    def _finish_drag(self) -> None:
        was_dragging = self._dragging
        was_on_btn = self._drag_started_on_btn
        self._dragging = False
        self._drag_started_on_btn = False
        self._drag_origin_global = QPoint()

        if was_dragging:
            self.position_changed.emit(self.x(), self.y())
        elif was_on_btn:
            # Treat short tap on mic button as toggle click
            next_state = not self.hold_btn.isChecked()
            self.toggle_requested.emit(next_state)

    def eventFilter(self, obj, event) -> bool:  # noqa: N802
        if obj in (self.drag_handle, self.hold_btn):
            etype = event.type()
            on_btn = obj is self.hold_btn
            if etype == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._begin_drag(event.globalPosition().toPoint(), on_button=on_btn)
                return True
            if etype == QEvent.Type.MouseMove and (event.buttons() & Qt.MouseButton.LeftButton):
                gpos = event.globalPosition().toPoint()
                if not self._dragging:
                    dist = (gpos - self._drag_origin_global).manhattanLength()
                    if dist >= self._DRAG_THRESHOLD:
                        if self._start_move(gpos):
                            return True
                else:
                    self.move(gpos - self._drag_offset)
                return True
            if etype == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self._finish_drag()
                return True
        return super().eventFilter(obj, event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = QRectF(1, 1, self.width() - 2, self.height() - 2)
        radius = rect.height() / 2.0
        p.setBrush(QColor(17, 21, 31, 242))
        p.setPen(QPen(QColor(255, 255, 255, 42), 1.2))
        p.drawRoundedRect(rect, radius, radius)
        # Subtle inner active glow ring while speaking
        if self.hold_btn.isChecked():
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(QColor(255, 77, 109, 130), 1.4))
            p.drawRoundedRect(rect, radius, radius)
        p.end()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._begin_drag(event.globalPosition().toPoint(), on_button=False)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if (event.buttons() & Qt.MouseButton.LeftButton) and self._dragging:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._finish_drag()


class ChevronComboBox(QComboBox):
    """QComboBox with a crisp vector downward chevron drawn directly inside the right edge."""

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Subtle divider inside box before the chevron zone
        div_x = self.width() - 28
        p.setPen(QPen(QColor(255, 255, 255, 28), 1.0))
        p.drawLine(div_x, 8, div_x, self.height() - 8)

        # Crisp vector downward chevron
        cx = self.width() - 14.0
        cy = self.height() / 2.0
        color = QColor("#8cb8ff") if self.underMouse() or self.hasFocus() else QColor("#a8b4cc")
        pen = QPen(color, 1.9, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        path = QPainterPath()
        path.moveTo(cx - 4.5, cy - 2.0)
        path.lineTo(cx, cy + 2.8)
        path.lineTo(cx + 4.5, cy - 2.0)
        p.drawPath(path)
        p.end()


class DeviceCardWidget(QFrame):
    """Clickable ADB device row showing friendly model, link type, status, and saved coords."""

    selected = pyqtSignal(str)
    disconnect_requested = pyqtSignal(str)

    def __init__(self, dev: AdbDevice, *, is_selected: bool, coords: tuple[int, int]) -> None:
        super().__init__()
        self.serial = dev.serial
        self.setObjectName("deviceCard")
        self.setProperty("selected", is_selected)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        row = QHBoxLayout(self)
        row.setContentsMargins(10, 8, 9, 8)
        row.setSpacing(8)

        # Status dot
        if dev.state == "device":
            dot_color, state_text = "#34d399", "已授权"
        elif dev.state == "unauthorized":
            dot_color, state_text = "#fbbf24", "待授权"
        else:
            dot_color, state_text = "#ff5c77", dev.state

        dot = QLabel("●")
        dot.setStyleSheet(f"color:{dot_color}; font-size:10px; padding-top:2px;")
        dot.setFixedWidth(10)
        row.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)

        info_col = QVBoxLayout()
        info_col.setSpacing(2)

        top_line = QHBoxLayout()
        top_line.setSpacing(6)
        name_lbl = QLabel(dev.friendly_name)
        name_lbl.setStyleSheet("font-size:13.5px; font-weight:700; color:#f4f6fb;")
        top_line.addWidget(name_lbl)

        conn_badge = QLabel(dev.connection_type)
        conn_bg = "rgba(79,140,255,0.16)" if dev.connection_type == "USB" else "rgba(168,85,247,0.18)"
        conn_fg = "#8cb8ff" if dev.connection_type == "USB" else "#d2a8ff"
        conn_badge.setStyleSheet(
            f"background:{conn_bg}; color:{conn_fg}; font-size:10.5px; font-weight:600; "
            "padding:1px 6px; border-radius:6px;"
        )
        top_line.addWidget(conn_badge)
        top_line.addStretch(1)
        info_col.addLayout(top_line)

        res_str = f"{dev.width}×{dev.height}" if dev.width and dev.height else "未知"
        ver_str = f"Android {dev.android_version}" if dev.android_version else state_text
        sub_lbl = QLabel(f"{state_text} · {ver_str} · {res_str}")
        sub_lbl.setStyleSheet("font-size:11.5px; color:#8d98b0;")
        info_col.addWidget(sub_lbl)

        tail_lbl = QLabel(f"{dev.serial} · ({coords[0]}, {coords[1]})")
        tail_lbl.setStyleSheet("font-size:10.5px; color:#646f87;")
        info_col.addWidget(tail_lbl)

        row.addLayout(info_col, 1)

        right_col = QVBoxLayout()
        right_col.setSpacing(4)
        right_col.setAlignment(Qt.AlignmentFlag.AlignVCenter)

        pick_btn = QPushButton("✓ 输入源" if is_selected else "设为输入源")
        pick_btn.setObjectName("deviceSelectBtn")
        pick_btn.setProperty("selected", is_selected)
        pick_btn.setFixedWidth(84)
        pick_btn.clicked.connect(lambda: self.selected.emit(self.serial))
        right_col.addWidget(pick_btn)

        if dev.connection_type == "Wi-Fi":
            disc_btn = QPushButton("断开")
            disc_btn.setObjectName("deviceDisconnectBtn")
            disc_btn.setFixedWidth(84)
            disc_btn.clicked.connect(lambda: self.disconnect_requested.emit(self.serial))
            right_col.addWidget(disc_btn)

        row.addLayout(right_col)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.selected.emit(self.serial)
        super().mousePressEvent(event)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.adb = AdbController()
        self.cfg = AdbConfigStore()
        self.signals = WorkerSignals()
        self.devices: list[AdbDevice] = []
        self._selected_serial = ""
        self._last_device_signature: tuple = ()
        self._scan_in_flight = False
        self._hold_busy = False
        self._desired_hold: bool | None = None
        self._ptt_lock = threading.Lock()
        self._ptt_pending: bool | None = None
        self._ptt_sending = False
        self._closing = False
        self._quitting = False
        self._tray_hint_shown = False
        self.tray: QSystemTrayIcon | None = None
        self.hotkey = GlobalHotkeyListener(
            on_change=lambda active: self._safe_emit(self.signals.hotkey_changed, active),
            on_status=lambda ok, msg: self._safe_emit(self.signals.hotkey_status, ok, msg),
        )

        self.setWindowTitle("隔空输字 · 电脑 ADB 长按控制器")
        self._tray_icon_off = make_mic_icon(36, color="#ffffff", active=False, bg_circle="#4f8cff")
        self._tray_icon_on = make_mic_icon(36, color="#ffffff", active=True, bg_circle="#ff4d6d")
        self.setWindowIcon(self._tray_icon_off)
        self._main_mic_off = make_mic_icon(30, color="#ffffff", active=False)
        self._main_mic_on = make_mic_icon(30, color="#ffffff", active=True)
        self.resize(960, 740)
        self.setStyleSheet(STYLE_SHEET)

        self.mini_bar = MiniFloatingBar()
        self.mini_bar.expand_requested.connect(self._exit_mini_mode)
        self.mini_bar.toggle_requested.connect(self._on_hold_toggled)
        self.mini_bar.position_changed.connect(self._on_mini_pos_changed)

        self.voice_orb = VoiceOrbOverlay()

        self._build_ui()
        self._init_tray()
        self._wire_signals()

        self.elapsed_timer = QTimer(self)
        self.elapsed_timer.setInterval(120)
        self.elapsed_timer.timeout.connect(self._update_elapsed_label)
        self.elapsed_timer.start()

        self.bridge_timer = QTimer(self)
        self.bridge_timer.setInterval(4000)
        self.bridge_timer.timeout.connect(self._poll_bridge_status)
        self.bridge_timer.start()

        self.topmost_timer = QTimer(self)
        self.topmost_timer.setInterval(1200)
        self.topmost_timer.timeout.connect(self._keep_mini_on_top)
        self.topmost_timer.start()

        self.device_poll_timer = QTimer(self)
        self.device_poll_timer.setInterval(2500)
        self.device_poll_timer.timeout.connect(lambda: self._refresh_devices(silent=True))
        self.device_poll_timer.start()

        atexit.register(self._safe_release_sync)
        self._refresh_devices(force_meta=True)
        self._poll_bridge_status()
        if self.cfg.hotkey_enabled:
            self.hotkey.start()
        else:
            self._handle_hotkey_status(False, "全局快捷键 Alt+Shift 已关闭")

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)

        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        # Header
        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(1)
        title = QLabel("隔空输字 · ADB 长按语音控制器")
        title.setStyleSheet("font-size:18px; font-weight:700;")
        sub = QLabel("电脑端通过 ADB 模拟长按手机搜狗空格键，配合网页端实时同步文字至当前光标")
        sub.setObjectName("hintLabel")
        title_box.addWidget(title)
        title_box.addWidget(sub)
        header.addLayout(title_box, 1)

        self.bridge_badge = QLabel("同步服务检测中…")
        self.bridge_badge.setStyleSheet(
            "background:rgba(255,255,255,0.06); border:1px solid rgba(255,255,255,0.1); color:#a3adc2; padding:5px 12px; border-radius:13px; font-size:12px;"
        )
        header.addWidget(self.bridge_badge)

        self.mini_mode_btn = QPushButton("悬浮按钮模式")
        self.mini_mode_btn.clicked.connect(self._enter_mini_mode)
        header.addWidget(self.mini_mode_btn)
        outer.addLayout(header)

        # Splitter: left controls, right screenshot picker
        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter, 1)

        # Left Panel
        left_wrap = QWidget()
        left_layout = QVBoxLayout(left_wrap)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(12)

        # 1. Device Card (auto-detect dropdown + single active input-source card)
        dev_card = QFrame()
        dev_card.setObjectName("card")
        dl = QVBoxLayout(dev_card)
        dl.setContentsMargins(14, 12, 14, 12)
        dl.setSpacing(8)

        dt_row = QHBoxLayout()
        dt = QLabel("1. ADB 输入源设备")
        dt.setObjectName("sectionTitle")
        dt_row.addWidget(dt)
        self.dev_count_badge = QLabel("扫描中")
        self.dev_count_badge.setStyleSheet("font-size:11.5px; color:#8490a8;")
        dt_row.addWidget(self.dev_count_badge)
        dt_row.addStretch(1)
        dl.addLayout(dt_row)

        combo_row = QHBoxLayout()
        combo_row.setSpacing(6)
        self.device_combo = ChevronComboBox()
        self.device_combo.currentIndexChanged.connect(self._on_combo_changed)
        combo_row.addWidget(self.device_combo, 1)
        self.refresh_btn = QPushButton("刷新")
        self.refresh_btn.setFixedWidth(64)
        self.refresh_btn.clicked.connect(lambda: self._refresh_devices(force_meta=True))
        combo_row.addWidget(self.refresh_btn)
        dl.addLayout(combo_row)

        # Shows ONLY the currently selected device (never stacks multiple cards)
        self.selected_device_slot = QVBoxLayout()
        self.selected_device_slot.setContentsMargins(0, 0, 0, 0)
        self.selected_device_slot.setSpacing(0)
        dl.addLayout(self.selected_device_slot)

        wifi_row = QHBoxLayout()
        self.wifi_input = QLineEdit()
        self.wifi_input.setPlaceholderText("无线 ADB：192.168.1.x:5555")
        wifi_row.addWidget(self.wifi_input, 1)
        self.wifi_btn = QPushButton("无线连接")
        self.wifi_btn.clicked.connect(self._connect_wifi_adb)
        wifi_row.addWidget(self.wifi_btn)
        dl.addLayout(wifi_row)

        self.open_page_btn = QPushButton("USB 转发并在当前输入源手机打开输入页")
        self.open_page_btn.clicked.connect(self._open_mobile_via_usb)
        dl.addWidget(self.open_page_btn)
        left_layout.addWidget(dev_card)

        # 2. Coordinate Card
        coord_card = QFrame()
        coord_card.setObjectName("card")
        cl = QVBoxLayout(coord_card)
        cl.setContentsMargins(14, 12, 14, 12)
        cl.setSpacing(8)
        ct = QLabel("2. 长按坐标（搜狗空格键）")
        ct.setObjectName("sectionTitle")
        cl.addWidget(ct)

        grid = QGridLayout()
        grid.addWidget(QLabel("X 坐标 (px)"), 0, 0)
        self.x_spin = QSpinBox()
        self.x_spin.setRange(0, 8000)
        self.x_spin.valueChanged.connect(self._on_coord_spin_changed)
        grid.addWidget(self.x_spin, 0, 1)

        grid.addWidget(QLabel("Y 坐标 (px)"), 1, 0)
        self.y_spin = QSpinBox()
        self.y_spin.setRange(0, 8000)
        self.y_spin.valueChanged.connect(self._on_coord_spin_changed)
        grid.addWidget(self.y_spin, 1, 1)

        grid.addWidget(QLabel("长按方式"), 2, 0)
        self.mode_combo = ChevronComboBox()
        self.mode_combo.addItem("motionevent DOWN/UP（推荐·不限时）", "motionevent")
        self.mode_combo.addItem("swipe 长按（兼容旧机型）", "swipe")
        idx = self.mode_combo.findData(self.cfg.mode)
        if idx >= 0:
            self.mode_combo.setCurrentIndex(idx)
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        grid.addWidget(self.mode_combo, 2, 1)
        cl.addLayout(grid)

        coord_btns = QHBoxLayout()
        self.preset_btn = QPushButton("填入底部居中预设")
        self.preset_btn.clicked.connect(self._apply_bottom_center_preset)
        coord_btns.addWidget(self.preset_btn)
        self.tap_test_btn = QPushButton("轻点测试一次")
        self.tap_test_btn.clicked.connect(self._tap_test)
        coord_btns.addWidget(self.tap_test_btn)
        cl.addLayout(coord_btns)

        coord_hint = QLabel("坐标会自动按设备保存；也可直接在右侧手机截图中点一下空格键。")
        coord_hint.setObjectName("hintLabel")
        coord_hint.setWordWrap(True)
        cl.addWidget(coord_hint)
        left_layout.addWidget(coord_card)

        # 3. Main Hold Button Card
        hold_card = QFrame()
        hold_card.setObjectName("card")
        hl = QVBoxLayout(hold_card)
        hl.setContentsMargins(14, 14, 14, 14)
        hl.setSpacing(8)
        ht = QLabel("3. 语音长按开关")
        ht.setObjectName("sectionTitle")
        hl.addWidget(ht)

        self.target_source_label = QLabel("当前输入源：检测中…")
        self.target_source_label.setStyleSheet("font-size:12px; color:#8cb8ff; font-weight:600;")
        hl.addWidget(self.target_source_label)

        self.hold_btn = QPushButton("  开启长按说话")
        self.hold_btn.setObjectName("holdButton")
        self.hold_btn.setIcon(self._main_mic_off)
        self.hold_btn.setIconSize(QSize(28, 28))
        self.hold_btn.setCheckable(True)
        self.hold_btn.clicked.connect(self._on_hold_toggled)
        hl.addWidget(self.hold_btn)

        self.hotkey_check = QCheckBox("全局快捷键：按住 Alt + Shift 启动语音输入，松开即关闭")
        self.hotkey_check.setChecked(self.cfg.hotkey_enabled)
        self.hotkey_check.toggled.connect(self._on_hotkey_toggled)
        hl.addWidget(self.hotkey_check)

        self.terminal_mode_check = QCheckBox("终端兼容粘贴 (Ctrl+Shift+V · 支持 xfce4-terminal)")
        self.terminal_mode_check.setChecked(True)
        self.terminal_mode_check.toggled.connect(self._on_terminal_mode_toggled)
        hl.addWidget(self.terminal_mode_check)

        self.hotkey_status_label = QLabel("正在初始化 Alt+Shift 监听…")
        self.hotkey_status_label.setObjectName("hintLabel")
        hl.addWidget(self.hotkey_status_label)

        self.status_label = QLabel("就绪：打开开关或按住 Alt+Shift 即可发送长按指令，关闭/松开即停止。")
        self.status_label.setObjectName("hintLabel")
        self.status_label.setWordWrap(True)
        hl.addWidget(self.status_label)
        left_layout.addWidget(hold_card)

        # Latest synced text card
        sync_card = QFrame()
        sync_card.setObjectName("card")
        sl = QVBoxLayout(sync_card)
        sl.setContentsMargins(14, 10, 14, 10)
        sl.setSpacing(4)
        st = QLabel("最近同步到电脑的文字")
        st.setStyleSheet("font-size:12px; font-weight:600; color:#8490a8;")
        sl.addWidget(st)
        self.latest_text_label = QLabel("暂无")
        self.latest_text_label.setWordWrap(True)
        self.latest_text_label.setStyleSheet("font-size:13.5px; color:#f4f6fb;")
        sl.addWidget(self.latest_text_label)
        left_layout.addWidget(sync_card)
        left_layout.addStretch(1)

        splitter.addWidget(left_wrap)

        # Right Panel: Live Screenshot Coordinate Picker
        right_card = QFrame()
        right_card.setObjectName("card")
        rl = QVBoxLayout(right_card)
        rl.setContentsMargins(12, 12, 12, 12)
        rl.setSpacing(8)

        rt_row = QHBoxLayout()
        rt = QLabel("手机屏幕预览（点击选坐标）")
        rt.setObjectName("sectionTitle")
        rt_row.addWidget(rt, 1)
        self.shot_btn = QPushButton("截取手机画面")
        self.shot_btn.clicked.connect(self._take_screenshot)
        rt_row.addWidget(self.shot_btn)
        rl.addLayout(rt_row)

        self.preview = ScreenPreviewWidget()
        self.preview.coordinate_picked.connect(self._on_preview_picked)
        rl.addWidget(self.preview, 1)

        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([490, 460])

    def _wire_signals(self) -> None:
        self.signals.devices_ready.connect(self._handle_devices_ready)
        self.signals.screenshot_ready.connect(self._handle_screenshot_ready)
        self.signals.hold_started.connect(self._handle_hold_started)
        self.signals.hold_stopped.connect(self._handle_hold_stopped)
        self.signals.action_done.connect(self._handle_action_done)
        self.signals.bridge_status.connect(self._handle_bridge_status)
        self.signals.hotkey_changed.connect(self._handle_hotkey_changed)
        self.signals.hotkey_status.connect(self._handle_hotkey_status)

    def _run_bg(self, fn: Callable[[], None]) -> None:
        threading.Thread(target=fn, daemon=True).start()

    def _safe_emit(self, sig, *args) -> None:
        if self._closing:
            return
        try:
            sig.emit(*args)
        except RuntimeError:
            pass

    def _current_device(self) -> AdbDevice | None:
        if self._selected_serial:
            for d in self.devices:
                if d.serial == self._selected_serial:
                    return d
        return None

    def _update_target_source_summary(self) -> None:
        dev = self._current_device()
        if not dev:
            self.target_source_label.setText("当前输入源：未选择设备")
            self.target_source_label.setStyleSheet("font-size:12px; color:#ff7c92; font-weight:600;")
            self.mini_bar.hold_btn.setToolTip("未选择 ADB 输入源设备")
            return
        x, y = self.x_spin.value(), self.y_spin.value()
        if dev.state != "device":
            self.target_source_label.setText(f"当前输入源：{dev.friendly_name}（{dev.state}，待授权）")
            self.target_source_label.setStyleSheet("font-size:12px; color:#fbbf24; font-weight:600;")
        else:
            self.target_source_label.setText(
                f"当前输入源：{dev.friendly_name} [{dev.connection_type}] · 坐标 ({x}, {y})"
            )
            self.target_source_label.setStyleSheet("font-size:12px; color:#8cb8ff; font-weight:600;")
        self.mini_bar.hold_btn.setToolTip(
            f"输入源：{dev.friendly_name} ({x}, {y}) · 点击开关 / 按住拖动 / Alt+Shift 按住说话"
        )

    def _sync_device_combo(self) -> None:
        self.device_combo.blockSignals(True)
        self.device_combo.clear()
        for dev in self.devices:
            self.device_combo.addItem(dev.display_name, dev.serial)
        if self._selected_serial:
            idx = self.device_combo.findData(self._selected_serial)
            if idx >= 0:
                self.device_combo.setCurrentIndex(idx)
        self.device_combo.blockSignals(False)

    def _on_combo_changed(self, idx: int) -> None:
        if idx < 0:
            return
        serial = str(self.device_combo.itemData(idx) or "")
        if serial and serial != self._selected_serial:
            self._apply_selected_device(serial, announce=True)

    def _rebuild_device_cards(self) -> None:
        self._sync_device_combo()
        while self.selected_device_slot.count():
            item = self.selected_device_slot.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

        if not self.devices:
            empty = QLabel("未检测到设备，请插上 USB 并开启「USB 调试」或使用无线连接")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            empty.setStyleSheet(
                "color:#737e96; font-size:12px; padding:12px 8px; "
                "border:1px dashed #2c3448; border-radius:10px; background:#0e1119;"
            )
            self.selected_device_slot.addWidget(empty)
            self.dev_count_badge.setText("0 台设备")
            return

        ready_cnt = sum(1 for d in self.devices if d.state == "device")
        self.dev_count_badge.setText(f"已识别 {len(self.devices)} 台 · {ready_cnt} 台可用")

        dev = self._current_device()
        if not dev:
            return
        coords = self.cfg.get_coords(dev.serial, dev.width, dev.height)
        card = DeviceCardWidget(dev, is_selected=True, coords=coords)
        card.disconnect_requested.connect(self._disconnect_wifi_adb)
        self.selected_device_slot.addWidget(card)

    def _set_status(self, msg: str, error: bool = False) -> None:
        self.status_label.setText(msg)
        self.status_label.setStyleSheet(
            f"font-size:12px; color:{'#ff6b81' if error else '#9da7bd'};"
        )

    # ---- Device & Config ----
    def _refresh_devices(self, *, silent: bool = False, force_meta: bool = False) -> None:
        if self._scan_in_flight or self._closing:
            return
        if not self.adb.available():
            if not silent:
                self._set_status("未找到 adb，请确认 Android platform-tools 已安装。", error=True)
            return
        self._scan_in_flight = True
        if not silent:
            self.refresh_btn.setEnabled(False)
            self._set_status("正在扫描已连接的 ADB 设备…")

        def job() -> None:
            try:
                devs = self.adb.list_devices(force_refresh_meta=force_meta)
                self._safe_emit(self.signals.devices_ready, devs, "")
            except Exception as exc:
                self._safe_emit(self.signals.devices_ready, [], str(exc))

        self._run_bg(job)

    def _handle_devices_ready(self, devs: list[AdbDevice], err: str) -> None:
        self._scan_in_flight = False
        self.refresh_btn.setEnabled(True)
        if err:
            self._set_status(f"ADB 扫描失败：{err}", error=True)
            return

        sig = tuple((d.serial, d.state, d.width, d.height, d.friendly_name) for d in devs)
        prev_selected = self._selected_serial
        self.devices = devs

        # Choose active input source: keep current if still present, else saved last_serial, else first ready device
        serials = [d.serial for d in devs]
        if self._selected_serial and self._selected_serial in serials:
            new_serial = self._selected_serial
        elif self.cfg.last_serial and self.cfg.last_serial in serials:
            new_serial = self.cfg.last_serial
        else:
            ready = [d.serial for d in devs if d.state == "device"]
            new_serial = ready[0] if ready else (serials[0] if serials else "")

        changed_list = sig != self._last_device_signature
        changed_selection = new_serial != prev_selected
        self._last_device_signature = sig

        if not devs:
            if prev_selected and self.adb.is_holding:
                self._request_hold_state(False, source="设备断开")
            self._selected_serial = ""
            self._rebuild_device_cards()
            self._update_target_source_summary()
            if changed_list:
                self._set_status("未检测到手机，请插上 USB 并打开「USB 调试」，或使用无线连接。", error=True)
            return

        if changed_selection:
            self._apply_selected_device(new_serial, announce=bool(prev_selected))
        elif changed_list:
            self._rebuild_device_cards()
            self._update_target_source_summary()

    def _select_input_source(self, serial: str) -> None:
        if serial == self._selected_serial:
            return
        self._apply_selected_device(serial, announce=True)

    def _apply_selected_device(self, serial: str, *, announce: bool = True) -> None:
        if self.adb.is_holding:
            self._request_hold_state(False, source="切换设备")
        self._selected_serial = serial
        dev = self._current_device()
        if not dev:
            self._rebuild_device_cards()
            self._update_target_source_summary()
            return
        self.cfg.last_serial = dev.serial
        self.cfg.save()
        x, y = self.cfg.get_coords(dev.serial, dev.width, dev.height)
        self.x_spin.blockSignals(True)
        self.y_spin.blockSignals(True)
        if dev.width > 0:
            self.x_spin.setMaximum(max(dev.width, 8000))
        if dev.height > 0:
            self.y_spin.setMaximum(max(dev.height, 8000))
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self.x_spin.blockSignals(False)
        self.y_spin.blockSignals(False)
        self.preview.clear_screenshot()
        self.preview.set_device_resolution(dev.width, dev.height)
        self.preview.set_target(x, y)
        self._rebuild_device_cards()
        self._update_target_source_summary()
        if dev.state != "device":
            self._set_status(f"已选 {dev.friendly_name}（{dev.state}），请在手机允许 USB 调试授权。", error=True)
        elif announce or self.status_label.text().startswith("正在扫描"):
            self._set_status(f"已将「{dev.friendly_name}」设为当前 ADB 输入源，坐标 ({x}, {y})。")

    def _disconnect_wifi_adb(self, serial: str) -> None:
        if serial == self._selected_serial and self.adb.is_holding:
            self._request_hold_state(False, source="断开设备")
        self._set_status(f"正在断开 {serial}…")

        def job() -> None:
            try:
                msg = self.adb.disconnect_tcp(serial)
                self._safe_emit(self.signals.action_done, msg, True)
            except Exception as exc:
                self._safe_emit(self.signals.action_done, str(exc), False)

        self._run_bg(job)

    def _on_coord_spin_changed(self) -> None:
        x = self.x_spin.value()
        y = self.y_spin.value()
        self.preview.set_target(x, y)
        dev = self._current_device()
        if dev:
            self.cfg.set_coords(dev.serial, x, y)
            self._rebuild_device_cards()
            self._update_target_source_summary()

    def _on_preview_picked(self, x: int, y: int) -> None:
        self.x_spin.blockSignals(True)
        self.y_spin.blockSignals(True)
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self.x_spin.blockSignals(False)
        self.y_spin.blockSignals(False)
        dev = self._current_device()
        if dev:
            self.cfg.set_coords(dev.serial, x, y)
            self._rebuild_device_cards()
            self._update_target_source_summary()
        self._set_status(f"已选取并保存坐标：({x}, {y})")

    def _on_mode_changed(self) -> None:
        self.cfg.mode = str(self.mode_combo.currentData())
        self.cfg.save()

    def _apply_bottom_center_preset(self) -> None:
        dev = self._current_device()
        if not dev or dev.width <= 0 or dev.height <= 0:
            self._set_status("请先连接并刷新手机以获取分辨率。", error=True)
            return
        x = dev.width // 2
        y = int(round(dev.height * 0.90))
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self._set_status(f"已填入底部居中预设：({x}, {y})，建议截图微调至空格键正中。")

    def _connect_wifi_adb(self) -> None:
        addr = self.wifi_input.text().strip()
        if not addr:
            return
        self.wifi_btn.setEnabled(False)
        self._set_status(f"正在连接 {addr}…")

        def job() -> None:
            try:
                msg = self.adb.connect_tcp(addr)
                self.signals.action_done.emit(msg, True)
            except Exception as exc:
                self.signals.action_done.emit(str(exc), False)

        self._run_bg(job)

    def _open_mobile_via_usb(self) -> None:
        dev = self._current_device()
        if not dev or dev.state != "device":
            self._set_status("请先选择已授权的手机。", error=True)
            return
        port = self.cfg.bridge_port
        self.open_page_btn.setEnabled(False)

        def job() -> None:
            try:
                url = self.adb.setup_reverse_and_open(dev.serial, port=port)
                self.signals.action_done.emit(f"已建立 USB 转发并在手机打开：{url}", True)
            except Exception as exc:
                self.signals.action_done.emit(str(exc), False)

        self._run_bg(job)

    def _handle_action_done(self, msg: str, ok: bool) -> None:
        self.wifi_btn.setEnabled(True)
        self.open_page_btn.setEnabled(True)
        self.tap_test_btn.setEnabled(True)
        self._set_status(msg, error=not ok)
        if ok and ("connected" in msg.lower() or "disconnected" in msg.lower() or "断开" in msg):
            self._refresh_devices(force_meta=True)

    # ---- Screenshot & Tap ----
    def _take_screenshot(self) -> None:
        dev = self._current_device()
        if not dev or dev.state != "device":
            self._set_status("请先选择已授权的手机。", error=True)
            return
        self.shot_btn.setEnabled(False)
        self.shot_btn.setText("截图中…")

        def job() -> None:
            try:
                png = self.adb.screenshot_png(dev.serial)
                self.signals.screenshot_ready.emit(png, "")
            except Exception as exc:
                self.signals.screenshot_ready.emit(b"", str(exc))

        self._run_bg(job)

    def _handle_screenshot_ready(self, png: bytes, err: str) -> None:
        self.shot_btn.setEnabled(True)
        self.shot_btn.setText("截取手机画面")
        if err:
            self._set_status(err, error=True)
            return
        self.preview.set_screenshot(png)
        self.preview.set_target(self.x_spin.value(), self.y_spin.value())
        self._set_status("截图已更新：请直接点击图中搜狗空格键位置。")

    def _tap_test(self) -> None:
        dev = self._current_device()
        if not dev or dev.state != "device":
            self._set_status("请先选择已授权的手机。", error=True)
            return
        x, y = self.x_spin.value(), self.y_spin.value()
        self.tap_test_btn.setEnabled(False)

        def job() -> None:
            try:
                self.adb.tap(dev.serial, x, y)
                self.signals.action_done.emit(f"已向手机轻点 ({x}, {y})", True)
            except Exception as exc:
                self.signals.action_done.emit(str(exc), False)

        self._run_bg(job)

    # ---- Hold Toggle & Race-Free Reconciler ----
    def _on_terminal_mode_toggled(self, enabled: bool) -> None:
        if hasattr(self, "tray_term_action"):
            self.tray_term_action.blockSignals(True)
            self.tray_term_action.setChecked(enabled)
            self.tray_term_action.blockSignals(False)
        port = self.cfg.bridge_port

        def job() -> None:
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/settings",
                    data=json.dumps({"terminal_mode": bool(enabled)}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=2.0):
                    pass
                msg = (
                    "已开启终端粘贴模式 (Ctrl+Shift+V，兼容 xfce4-terminal 与浏览器)"
                    if enabled
                    else "已切换为普通粘贴模式 (Ctrl+V)"
                )
                self._safe_emit(self.signals.action_done, msg, True)
            except Exception as exc:
                self._safe_emit(self.signals.action_done, f"同步终端模式失败：{exc}", False)

        self._run_bg(job)

    def _notify_bridge_ptt(self, active: bool) -> None:
        """Broadcast Alt+Shift hold state to the local bridge server in strict order."""
        desired = bool(active)
        with self._ptt_lock:
            self._ptt_pending = desired
            if self._ptt_sending:
                return
            self._ptt_sending = True
        port = self.cfg.bridge_port

        def worker() -> None:
            while True:
                with self._ptt_lock:
                    val = self._ptt_pending
                    self._ptt_pending = None
                    if val is None:
                        self._ptt_sending = False
                        return
                try:
                    req = urllib.request.Request(
                        f"http://127.0.0.1:{port}/api/ptt",
                        data=json.dumps({"active": val}).encode("utf-8"),
                        headers={"Content-Type": "application/json"},
                        method="POST",
                    )
                    with urllib.request.urlopen(req, timeout=1.0):
                        pass
                except Exception:
                    pass

        self._run_bg(worker)

    def _on_hotkey_toggled(self, enabled: bool) -> None:
        self.cfg.hotkey_enabled = enabled
        if enabled:
            self.hotkey.start()
        else:
            self.hotkey.stop()
            self.voice_orb.set_active(False)
            self._notify_bridge_ptt(False)
            self._handle_hotkey_status(False, "全局快捷键 Alt+Shift 已关闭")

    def _handle_hotkey_status(self, ok: bool, msg: str) -> None:
        color = "#34d399" if ok else "#7c859c"
        dot = "●" if ok else "○"
        self.hotkey_status_label.setText(f"{dot} {msg}")
        self.hotkey_status_label.setStyleSheet(f"font-size:12px; color:{color};")

    def _handle_hotkey_changed(self, active: bool) -> None:
        if not self.cfg.hotkey_enabled:
            self.voice_orb.set_active(False)
            self._notify_bridge_ptt(False)
            return
        self.voice_orb.set_active(active)
        self._notify_bridge_ptt(active)
        self._request_hold_state(active, source="Alt+Shift")

    def _on_hold_toggled(self, checked: bool) -> None:
        self._request_hold_state(checked, source="按钮")

    def _request_hold_state(self, desired: bool, source: str = "按钮") -> None:
        # Always remember latest desired state so a fast tap/release of Alt+W
        # never gets dropped while an earlier ADB DOWN command is still running.
        self._desired_hold = desired
        if not self._hold_busy:
            self._reconcile_hold_state(source=source)

    def _reconcile_hold_state(self, source: str = "") -> None:
        if self._hold_busy or self._desired_hold is None:
            return
        desired = self._desired_hold
        self._desired_hold = None

        if desired == self.adb.is_holding:
            self._sync_hold_buttons(self.adb.is_holding)
            return

        dev = self._current_device()
        if desired:
            if not dev or dev.state != "device":
                self._sync_hold_buttons(False)
                self._set_status("请先连接并选择手机。", error=True)
                return
            x, y = self.x_spin.value(), self.y_spin.value()
            mode = str(self.mode_combo.currentData())
            self._hold_busy = True
            self._sync_hold_buttons(True)
            prefix = f"[{source}] " if source else ""
            self._set_status(f"{prefix}正在向手机 ({x}, {y}) 发送长按指令…")

            def start_job() -> None:
                try:
                    res = self.adb.start_hold(
                        dev.serial,
                        x,
                        y,
                        mode=mode,
                        swipe_duration_ms=self.cfg.swipe_duration_ms,
                    )
                    self._safe_emit(self.signals.hold_started, res)
                except Exception as exc:
                    self._safe_emit(self.signals.hold_started, {"ok": False, "error": str(exc)})

            self._run_bg(start_job)
        else:
            self._hold_busy = True
            self._sync_hold_buttons(False)
            prefix = f"[{source}] " if source else ""
            self._set_status(f"{prefix}正在松开手机长按…")

            def stop_job() -> None:
                res = self.adb.stop_hold()
                self._safe_emit(self.signals.hold_stopped, res)

            self._run_bg(stop_job)

    def _handle_hold_started(self, res: dict) -> None:
        self._hold_busy = False
        if self._desired_hold is not None:
            self._reconcile_hold_state()
            return
        if res.get("ok"):
            self._sync_hold_buttons(True)
            self._set_status(
                f"● 正在长按 ({res['x']}, {res['y']}) [{res['mode']}] — 松开 Alt+Shift 或再点按钮即停止。"
            )
        else:
            self._sync_hold_buttons(False)
            self._set_status(f"开启长按失败：{res.get('error', '未知错误')}", error=True)

    def _handle_hold_stopped(self, res: dict) -> None:
        self._hold_busy = False
        if self._desired_hold is not None:
            self._reconcile_hold_state()
            return
        self._sync_hold_buttons(False)
        if res.get("ok"):
            el = res.get("elapsed", 0.0)
            self._set_status(f"已松开长按（持续 {el:.1f} 秒）。")
        else:
            self._set_status(f"松开时出现提示：{res.get('error', '')}", error=True)

    def _sync_hold_buttons(self, holding: bool) -> None:
        elapsed = self.adb.hold_elapsed_sec
        self.hold_btn.blockSignals(True)
        self.hold_btn.setChecked(holding)
        self.hold_btn.setIcon(self._main_mic_on if holding else self._main_mic_off)
        if holding:
            self.hold_btn.setText(f"  长按说话中 {elapsed:04.1f}s（点击松开）")
        else:
            self.hold_btn.setText("  开启长按说话")
        self.hold_btn.blockSignals(False)
        self.mini_bar.sync_hold_state(holding, elapsed)
        self.mini_bar.update()
        if self.tray is not None:
            self.tray.setIcon(self._tray_icon_on if holding else self._tray_icon_off)
            self.tray_hold_action.setText("松开长按说话" if holding else "开启长按说话")
            self.tray.setToolTip(
                f"隔空输字 · 正在长按说话 {elapsed:04.1f}s"
                if holding
                else "隔空输字 · 待机（Alt+Shift 按住说话）"
            )

    def _update_elapsed_label(self) -> None:
        if self.adb.is_holding:
            self._sync_hold_buttons(True)

    # ---- Mini Always-on-Top Mode ----
    def _on_mini_pos_changed(self, x: int, y: int) -> None:
        self.cfg.set_mini_pos(x, y)

    def _restore_mini_pos(self) -> None:
        saved = self.cfg.get_mini_pos()
        if saved is None:
            return
        sx, sy = saved
        # Ensure saved coordinates are visible on at least one active monitor
        for screen in QApplication.screens():
            geo = screen.availableGeometry()
            if geo.contains(sx + 20, sy + 20):
                self.mini_bar.move(sx, sy)
                return

    def _enter_mini_mode(self) -> None:
        self.hide()
        self.mini_bar.adjustSize()
        self._restore_mini_pos()
        self.mini_bar.show()
        self.mini_bar.raise_()
        # Ensure XWayland override-redirect window stays above newly mapped windows
        QTimer.singleShot(80, self.mini_bar.raise_)

    def _keep_mini_on_top(self) -> None:
        if self._closing:
            return
        if self.mini_bar.isVisible():
            self.mini_bar.raise_()
        if self.voice_orb.isVisible():
            self.voice_orb.raise_()

    def _exit_mini_mode(self) -> None:
        self.mini_bar.hide()
        self.show()
        self.raise_()
        self.activateWindow()

    # ---- Bridge Status Polling ----
    def _poll_bridge_status(self) -> None:
        port = self.cfg.bridge_port

        def job() -> None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/info", timeout=1.5) as r:
                    info = json.loads(r.read().decode("utf-8"))
                term_on = bool((info.get("settings") or {}).get("terminal_mode", True))
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/history", timeout=1.5) as r:
                    data = json.loads(r.read().decode("utf-8"))
                hist = data.get("history") or []
                latest = hist[0]["text"] if hist else "服务已运行，等待手机输入…"
                self._safe_emit(self.signals.bridge_status, True, json.dumps({"latest": str(latest), "terminal_mode": term_on}, ensure_ascii=False))
            except Exception:
                self._safe_emit(self.signals.bridge_status, False, f"未检测到 {port} 同步服务")

        self._run_bg(job)

    def _handle_bridge_status(self, online: bool, latest: str) -> None:
        if online:
            text_msg = latest
            try:
                parsed = json.loads(latest)
                text_msg = str(parsed.get("latest", ""))
                term_on = bool(parsed.get("terminal_mode", True))
                self.terminal_mode_check.blockSignals(True)
                self.terminal_mode_check.setChecked(term_on)
                self.terminal_mode_check.blockSignals(False)
                if hasattr(self, "tray_term_action"):
                    self.tray_term_action.blockSignals(True)
                    self.tray_term_action.setChecked(term_on)
                    self.tray_term_action.blockSignals(False)
            except Exception:
                pass
            self.bridge_badge.setText(f"● 同步服务 {self.cfg.bridge_port} 在线")
            self.bridge_badge.setStyleSheet(
                "background:rgba(52,211,153,0.13); border:1px solid rgba(52,211,153,0.3); color:#34d399; padding:5px 12px; border-radius:13px; font-size:12px; font-weight:600;"
            )
            self.latest_text_label.setText(text_msg)
        else:
            self.bridge_badge.setText("○ 同步服务离线")
            self.bridge_badge.setStyleSheet(
                "background:rgba(255,92,119,0.14); border:1px solid rgba(255,92,119,0.32); color:#ff6b81; padding:5px 12px; border-radius:13px; font-size:12px; font-weight:600;"
            )
            self.latest_text_label.setText(latest)

    # ---- System Tray ----
    def _init_tray(self) -> None:
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        tray = QSystemTrayIcon(self._tray_icon_off, self)
        tray.setToolTip("隔空输字 · 待机（Alt+Shift 按住说话）")

        menu = QMenu()
        menu.setStyleSheet(
            """
            QMenu {
                background-color: #131722;
                border: 1px solid #2c3448;
                border-radius: 10px;
                padding: 5px;
                color: #f4f6fb;
            }
            QMenu::item {
                padding: 7px 18px;
                border-radius: 6px;
            }
            QMenu::item:selected {
                background-color: #24375a;
                color: #ffffff;
            }
            QMenu::separator {
                height: 1px;
                background: #252c3e;
                margin: 4px 8px;
            }
            """
        )

        show_action = QAction("显示主界面", self)
        show_action.triggered.connect(self._restore_main_window)
        menu.addAction(show_action)

        self.tray_mini_action = QAction("切换悬浮按钮模式", self)
        self.tray_mini_action.triggered.connect(self._toggle_mini_from_tray)
        menu.addAction(self.tray_mini_action)

        self.tray_hold_action = QAction("开启长按说话", self)
        self.tray_hold_action.triggered.connect(
            lambda: self._on_hold_toggled(not self.adb.is_holding)
        )
        menu.addAction(self.tray_hold_action)

        self.tray_term_action = QAction("终端粘贴 (Ctrl+Shift+V)", self)
        self.tray_term_action.setCheckable(True)
        self.tray_term_action.setChecked(True)
        self.tray_term_action.toggled.connect(
            lambda checked: self.terminal_mode_check.setChecked(checked)
        )
        menu.addAction(self.tray_term_action)

        menu.addSeparator()

        quit_action = QAction("退出程序", self)
        quit_action.triggered.connect(self.quit_app)
        menu.addAction(quit_action)

        tray.setContextMenu(menu)
        tray.activated.connect(self._on_tray_activated)
        tray.show()
        self.tray = tray

    def _restore_main_window(self) -> None:
        self.mini_bar.hide()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _toggle_mini_from_tray(self) -> None:
        if self.mini_bar.isVisible():
            self._restore_main_window()
        else:
            self._enter_mini_mode()

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            if self.isVisible() and not self.isMinimized():
                self.hide()
            else:
                self._restore_main_window()

    def quit_app(self) -> None:
        self._quitting = True
        self._closing = True
        self._safe_release_sync()
        if self.tray is not None:
            self.tray.hide()
        self.voice_orb.set_active(False)
        self.voice_orb.close()
        self.mini_bar.close()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def _safe_release_sync(self) -> None:
        self.hotkey.close()
        try:
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.cfg.bridge_port}/api/ptt",
                data=json.dumps({"active": False}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=0.6):
                pass
        except Exception:
            pass
        if self.adb.is_holding:
            self.adb.stop_hold()

    def closeEvent(self, event) -> None:  # noqa: N802
        # Clicking window close (×) hides to system tray instead of exiting.
        if not self._quitting and self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide()
            if not self._tray_hint_shown:
                self._tray_hint_shown = True
                self.tray.showMessage(
                    "隔空输字仍在后台运行",
                    "已最小化到系统托盘，Alt+Shift 按住说话继续生效；右键托盘图标可退出。",
                    QSystemTrayIcon.MessageIcon.Information,
                    2600,
                )
            return

        if not self._closing:
            self._closing = True
            self._safe_release_sync()
            if self.tray is not None:
                self.tray.hide()
            self.voice_orb.set_active(False)
            self.voice_orb.close()
            self.mini_bar.close()
        super().closeEvent(event)


def main() -> None:
    # Prefer XWayland (xcb) on Linux Wayland sessions so always-on-top, non-focus-stealing,
    # and programmatic dragging of the floating mini pill all work reliably.
    if (
        "QT_QPA_PLATFORM" not in os.environ
        and os.environ.get("WAYLAND_DISPLAY")
        and os.environ.get("DISPLAY")
    ):
        os.environ["QT_QPA_PLATFORM"] = "xcb"

    app = QApplication(sys.argv)
    app.setApplicationName("隔空输字 ADB 控制器")
    app.setQuitOnLastWindowClosed(not QSystemTrayIcon.isSystemTrayAvailable())
    win = MainWindow()

    def _handle_term(_signum, _frame) -> None:
        QTimer.singleShot(0, win.quit_app)

    signal.signal(signal.SIGINT, _handle_term)
    signal.signal(signal.SIGTERM, _handle_term)
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
