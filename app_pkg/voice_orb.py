"""Animated translucent floating orb overlay displayed while holding Alt+Shift."""

from __future__ import annotations

import math

from PyQt6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer
from PyQt6.QtGui import (
    QColor,
    QConicalGradient,
    QCursor,
    QPainter,
    QPainterPath,
    QPen,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QWidget


def _clamp(val: float, lo: float, hi: float) -> float:
    return lo if val < lo else (hi if val > hi else val)


def _lerp_color(c1: QColor, c2: QColor, t: float, alpha: int | None = None) -> QColor:
    u = _clamp(t, 0.0, 1.0)
    a = alpha if alpha is not None else int(round(c1.alpha() + (c2.alpha() - c1.alpha()) * u))
    return QColor(
        int(round(c1.red() + (c2.red() - c1.red()) * u)),
        int(round(c1.green() + (c2.green() - c1.green()) * u)),
        int(round(c1.blue() + (c2.blue() - c1.blue()) * u)),
        int(_clamp(a, 0, 255)),
    )


def _build_organic_circle_path(
    cx: float,
    cy: float,
    radius: float,
    phase: float,
    morph_amount: float = 0.026,
    samples: int = 56,
) -> QPainterPath:
    """Build a C1-continuous closed organic sphere path via Catmull-Rom to cubic Bezier."""
    pts: list[QPointF] = []
    two_pi = math.tau
    for i in range(samples):
        theta = (two_pi * i) / samples
        wobble = (
            0.58 * math.sin(2.0 * theta + phase * 1.35)
            + 0.34 * math.sin(3.0 * theta - phase * 1.75 + 1.1)
            + 0.08 * math.sin(4.0 * theta + phase * 2.1 + 2.3)
        )
        r = radius * (1.0 + morph_amount * wobble)
        pts.append(QPointF(cx + r * math.cos(theta), cy + r * math.sin(theta)))

    path = QPainterPath()
    path.moveTo(pts[0])
    n = len(pts)
    for i in range(n):
        p0 = pts[(i - 1) % n]
        p1 = pts[i]
        p2 = pts[(i + 1) % n]
        p3 = pts[(i + 2) % n]
        cp1 = QPointF(p1.x() + (p2.x() - p0.x()) / 6.0, p1.y() + (p2.y() - p0.y()) / 6.0)
        cp2 = QPointF(p2.x() - (p3.x() - p1.x()) / 6.0, p2.y() - (p3.y() - p1.y()) / 6.0)
        path.cubicTo(cp1, cp2, p2)
    path.closeSubpath()
    return path


class VoiceOrbOverlay(QWidget):
    """
    Always-on-top, click-through, non-focus-stealing bottom-center aurora orb.

    - Appears with a damped spring pop-in + burst ripple when Alt+Shift is held.
    - Continuously animates liquid internal aurora blobs, iridescent Fresnel rim,
      ambient halo glow, expanding pulse rings, and a 5-bar voice waveform.
    - Smoothly shrinks, sinks, and fades out on release, stopping its timer so
      idle CPU usage is zero.
    """

    CANVAS_W = 240
    CANVAS_H = 220
    REST_CENTER_Y = 122.0
    BASE_RADIUS = 30.0
    SCREEN_BOTTOM_MARGIN = 4

    _TICK_MS = 16  # ~60 FPS while visible

    # Spring physics parameters (critically-underdamped for a crisp lively pop)
    _SPRING_K_SCALE = 250.0
    _SPRING_D_SCALE = 19.0
    _SPRING_K_Y = 220.0
    _SPRING_D_Y = 21.0

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
            | Qt.WindowType.X11BypassWindowManagerHint,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_X11DoNotAcceptFocus, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setFixedSize(self.CANVAS_W, self.CANVAS_H)

        # Animated state
        self._target_active = False
        self._phase = 0.0
        self._active_elapsed = 0.0
        self._opacity = 0.0
        self._scale = 0.24
        self._scale_vel = 0.0
        self._offset_y = 48.0
        self._offset_y_vel = 0.0
        self._burst_progress = 1.0  # 0 -> 1 single energetic entry ripple

        self._clock = QElapsedTimer()
        self._last_ms = 0

        self._timer = QTimer(self)
        self._timer.setInterval(self._TICK_MS)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)

    @property
    def active(self) -> bool:
        return self._target_active

    def set_active(self, active: bool) -> None:
        """Activate (show with spring entrance) or deactivate (graceful exit)."""
        active = bool(active)
        if active == self._target_active and (active == self.isVisible()):
            return
        self._target_active = active

        if active:
            was_hidden = not self.isVisible() or self._opacity < 0.04
            if was_hidden:
                self._opacity = 0.0
                self._scale = 0.26
                self._scale_vel = 2.6
                self._offset_y = 46.0
                self._offset_y_vel = -120.0
                self._active_elapsed = 0.0
                self._burst_progress = 0.0
                self._reposition_bottom_center()
                self.show()
            else:
                # Re-engaged mid-exit: kick spring gently without resetting position
                self._scale_vel = max(self._scale_vel, 1.8)
                self._burst_progress = 0.0
            self.raise_()
            if not self._timer.isActive():
                self._clock.start()
                self._last_ms = 0
                self._timer.start()
            self.update()
        else:
            if not self.isVisible():
                return
            self._scale_vel = min(self._scale_vel, -0.8)
            if not self._timer.isActive():
                self._clock.start()
                self._last_ms = 0
                self._timer.start()

    def _reposition_bottom_center(self) -> None:
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        if screen is None:
            return
        avail = screen.availableGeometry()
        x = avail.x() + (avail.width() - self.CANVAS_W) // 2
        y = avail.y() + avail.height() - self.CANVAS_H - self.SCREEN_BOTTOM_MARGIN
        self.move(x, y)

    def _on_tick(self) -> None:
        now_ms = self._clock.elapsed()
        dt = (now_ms - self._last_ms) / 1000.0 if self._last_ms > 0 else (self._TICK_MS / 1000.0)
        self._last_ms = now_ms
        # Guard against frame stalls
        dt = _clamp(dt, 0.001, 0.05)

        self._step(dt)

        if not self._target_active and self._opacity <= 0.006:
            self._opacity = 0.0
            self._timer.stop()
            self.hide()
            return

        self.update()

    def _step(self, dt: float) -> None:
        """Advance spring physics, opacity envelope, and continuous shader phase."""
        if self._target_active:
            self._active_elapsed += dt
            # Subtle speed boost during entry burst, settling to hypnotic flow
            swirl_boost = 1.0 + 0.9 * math.exp(-self._active_elapsed * 4.5)
            self._phase += dt * 1.95 * swirl_boost

            # Smooth breathing target around 1.0
            breath = 1.0 + 0.028 * math.sin(self._phase * 1.55)
            float_y = -3.8 * math.sin(self._phase * 1.15)

            # Damped harmonic spring for scale and vertical lift
            acc_s = (breath - self._scale) * self._SPRING_K_SCALE - self._scale_vel * self._SPRING_D_SCALE
            self._scale_vel += acc_s * dt
            self._scale = max(0.05, self._scale + self._scale_vel * dt)

            acc_y = (float_y - self._offset_y) * self._SPRING_K_Y - self._offset_y_vel * self._SPRING_D_Y
            self._offset_y_vel += acc_y * dt
            self._offset_y += self._offset_y_vel * dt

            # Fast silky fade-in (~150ms)
            self._opacity = min(1.0, self._opacity + dt * 7.2)

            if self._burst_progress < 1.0:
                self._burst_progress = min(1.0, self._burst_progress + dt * 1.55)
        else:
            self._phase += dt * 1.4
            # Graceful shrink, sink, and fade-out (~220ms)
            self._scale_vel += (0.28 - self._scale) * 140.0 * dt - self._scale_vel * 20.0 * dt
            self._scale = max(0.05, self._scale + self._scale_vel * dt)

            self._offset_y_vel += (42.0 - self._offset_y) * 130.0 * dt - self._offset_y_vel * 19.0 * dt
            self._offset_y += self._offset_y_vel * dt

            self._opacity = max(0.0, self._opacity - dt * 4.8)

            if self._burst_progress < 1.0:
                self._burst_progress = min(1.0, self._burst_progress + dt * 2.0)

    def paintEvent(self, event) -> None:  # noqa: N802
        if self._opacity <= 0.004:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self.render_orb(
            painter,
            cx=self.width() / 2.0,
            cy=self.REST_CENTER_Y + self._offset_y,
            radius=self.BASE_RADIUS * self._scale,
            phase=self._phase,
            opacity=self._opacity,
            burst_progress=self._burst_progress,
        )
        painter.end()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._target_active = False
        self._opacity = 0.0
        self._timer.stop()
        super().closeEvent(event)

    @classmethod
    def render_orb(
        cls,
        p: QPainter,
        *,
        cx: float,
        cy: float,
        radius: float,
        phase: float,
        opacity: float = 1.0,
        burst_progress: float = 1.0,
    ) -> None:
        """Render one frame of the aurora glass voice orb centered at (cx, cy)."""
        if opacity <= 0.004 or radius <= 1.0:
            return

        p.save()
        p.setOpacity(_clamp(opacity, 0.0, 1.0))

        # Palette inspired by aurora / Siri glass glow (cohesive with app accent hues)
        cyan = QColor(56, 189, 248)     # #38bdf8
        indigo = QColor(99, 102, 241)   # #6366f1
        violet = QColor(168, 85, 247)   # #a855f7
        rose = QColor(244, 114, 182)    # #f472b6

        # Slow breathing hue accent mix for halo & rim
        mix_a = 0.5 + 0.5 * math.sin(phase * 0.55)
        mix_b = 0.5 + 0.5 * math.sin(phase * 0.42 + 2.1)
        accent_main = _lerp_color(cyan, violet, mix_a)
        accent_warm = _lerp_color(indigo, rose, mix_b)

        # ---- 1. Wide Ambient Halo Glow (no hard box edges) ----
        halo_r = radius * (2.65 + 0.16 * math.sin(phase * 1.4))
        halo = QRadialGradient(QPointF(cx, cy), halo_r)
        halo.setColorAt(0.0, QColor(accent_main.red(), accent_main.green(), accent_main.blue(), 118))
        halo.setColorAt(0.38, QColor(accent_warm.red(), accent_warm.green(), accent_warm.blue(), 58))
        halo.setColorAt(0.70, QColor(indigo.red(), indigo.green(), indigo.blue(), 18))
        halo.setColorAt(1.0, QColor(indigo.red(), indigo.green(), indigo.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(halo)
        p.drawEllipse(QPointF(cx, cy), halo_r, halo_r)

        # ---- 2. Ground Contact Reflection (subtle floating shadow/glow beneath ball) ----
        shadow_y = cy + radius * 1.40
        shadow_rx = radius * 1.16
        shadow_ry = radius * 0.22
        p.save()
        p.translate(cx, shadow_y)
        p.scale(1.0, shadow_ry / max(1.0, shadow_rx))
        sh_grad = QRadialGradient(QPointF(0.0, 0.0), shadow_rx)
        sh_grad.setColorAt(0.0, QColor(24, 20, 58, 74))
        sh_grad.setColorAt(0.45, QColor(accent_main.red(), accent_main.green(), accent_main.blue(), 46))
        sh_grad.setColorAt(0.75, QColor(accent_warm.red(), accent_warm.green(), accent_warm.blue(), 18))
        sh_grad.setColorAt(1.0, QColor(0, 0, 0, 0))
        p.setBrush(sh_grad)
        p.drawEllipse(QPointF(0.0, 0.0), shadow_rx, shadow_rx)
        p.restore()

        # ---- 3. Entry Burst Ripple + Continuous Staggered Voice Ripples ----
        if 0.0 < burst_progress < 1.0:
            eased = 1.0 - (1.0 - burst_progress) ** 3
            br = radius * (1.02 + eased * 1.65)
            ba = int(round(190 * ((1.0 - burst_progress) ** 1.6)))
            pen = QPen(QColor(186, 230, 253, ba), max(0.9, 2.8 * (1.0 - eased)))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(pen)
            p.drawEllipse(QPointF(cx, cy), br, br)

        for idx in range(2):
            prog = (phase * 0.34 + idx * 0.5) % 1.0
            eased_p = 1.0 - (1.0 - prog) ** 2.2
            rr = radius * (1.05 + eased_p * 1.18)
            ra = int(round(115 * ((1.0 - prog) ** 1.75)))
            rc = _lerp_color(cyan, rose, (prog + idx * 0.35) % 1.0, alpha=ra)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(rc, max(0.8, 2.0 * (1.0 - prog * 0.65))))
            p.drawEllipse(QPointF(cx, cy), rr, rr)

        # ---- 4. Liquid Organic Aurora Sphere Body ----
        morph = 0.024 + 0.008 * math.sin(phase * 1.3)
        orb_path = _build_organic_circle_path(cx, cy, radius, phase, morph_amount=morph, samples=56)

        # Soft outer bloom stroke matching the organic contour
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor(accent_main.red(), accent_main.green(), accent_main.blue(), 66), 4.0))
        p.drawPath(orb_path)

        p.save()
        p.setClipPath(orb_path)

        # Deep translucent sapphire-indigo core base
        base_grad = QRadialGradient(
            QPointF(cx - radius * 0.20, cy - radius * 0.24),
            radius * 1.36,
        )
        base_grad.setColorAt(0.0, QColor(42, 60, 158, 248))
        base_grad.setColorAt(0.52, QColor(24, 24, 84, 250))
        base_grad.setColorAt(0.88, QColor(14, 13, 46, 252))
        base_grad.setColorAt(1.0, QColor(34, 20, 78, 252))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(base_grad)
        p.drawRect(QRectF(cx - radius * 1.3, cy - radius * 1.3, radius * 2.6, radius * 2.6))

        # Swirling additive aurora plasma blobs inside the glass sphere
        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Screen)
        blobs = (
            # (dx_freq, dx_phase, dy_freq, dy_phase, orbit, size_mul, color, peak_alpha)
            (1.10, 0.0, 0.85, 1.3, 0.50, 0.96, cyan, 220),
            (0.82, 2.2, 1.18, 0.4, 0.48, 0.92, rose, 205),
            (1.25, 4.1, 0.95, 3.0, 0.44, 0.88, violet, 195),
            (0.65, 1.1, 1.42, 4.8, 0.36, 0.66, QColor(125, 211, 252), 140),
        )
        for fx, px, fy, py, orbit, size_mul, col, alpha in blobs:
            bx = cx + radius * orbit * math.cos(phase * fx + px)
            by = cy + radius * orbit * math.sin(phase * fy + py)
            br = radius * size_mul
            bg = QRadialGradient(QPointF(bx, by), br)
            bg.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), alpha))
            bg.setColorAt(0.55, QColor(col.red(), col.green(), col.blue(), int(alpha * 0.42)))
            bg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.setBrush(bg)
            p.drawEllipse(QPointF(bx, by), br, br)

        p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)

        # Subtle cool inner depth pool behind the waveform so white bars always pop crisply
        depth_r = radius * 0.58
        depth_g = QRadialGradient(QPointF(cx, cy), depth_r)
        depth_g.setColorAt(0.0, QColor(15, 23, 62, 118))
        depth_g.setColorAt(0.65, QColor(24, 24, 72, 46))
        depth_g.setColorAt(1.0, QColor(24, 24, 72, 0))
        p.setBrush(depth_g)
        p.drawEllipse(QPointF(cx, cy), depth_r, depth_r)

        # Top-left liquid glass specular highlight
        hl_cx = cx - radius * 0.28
        hl_cy = cy - radius * 0.36
        p.save()
        p.translate(hl_cx, hl_cy)
        p.rotate(-34.0)
        hl_rx = radius * 0.40
        hl_ry = radius * 0.17
        hl_grad = QRadialGradient(QPointF(0.0, 0.0), hl_rx)
        hl_grad.setColorAt(0.0, QColor(255, 255, 255, 168))
        hl_grad.setColorAt(0.55, QColor(224, 242, 254, 62))
        hl_grad.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.scale(1.0, hl_ry / max(1.0, hl_rx))
        p.setBrush(hl_grad)
        p.drawEllipse(QPointF(0.0, 0.0), hl_rx, hl_rx)
        p.restore()

        # Subtle bottom-right bounce reflection
        br_cx = cx + radius * 0.36
        br_cy = cy + radius * 0.40
        br_r = radius * 0.30
        br_grad = QRadialGradient(QPointF(br_cx, br_cy), br_r)
        br_grad.setColorAt(0.0, QColor(255, 228, 240, 88))
        br_grad.setColorAt(1.0, QColor(255, 228, 240, 0))
        p.setBrush(br_grad)
        p.drawEllipse(QPointF(br_cx, br_cy), br_r, br_r)

        p.restore()  # end clip

        # ---- 5. Rotating Iridescent Fresnel Rim Shimmer ----
        conical = QConicalGradient(QPointF(cx, cy), (phase * 72.0) % 360.0)
        conical.setColorAt(0.00, QColor(224, 242, 254, 238))
        conical.setColorAt(0.22, QColor(56, 189, 248, 212))
        conical.setColorAt(0.48, QColor(129, 140, 248, 178))
        conical.setColorAt(0.72, QColor(244, 114, 182, 222))
        conical.setColorAt(0.90, QColor(255, 255, 255, 208))
        conical.setColorAt(1.00, QColor(224, 242, 254, 238))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(conical, max(1.0, radius * 0.056)))
        p.drawPath(orb_path)

        # ---- 6. Crisp Inner 5-Bar Voice Waveform ----
        bar_count = 5
        bar_w = max(2.2, radius * 0.098)
        bar_gap = radius * 0.178
        total_w = (bar_count - 1) * bar_gap
        start_x = cx - total_w / 2.0
        profile = (0.50, 0.84, 1.0, 0.84, 0.50)

        for i in range(bar_count):
            bx = start_x + i * bar_gap
            wave = (
                0.54
                + 0.46 * abs(math.sin(phase * 2.55 + i * 0.72))
                * (0.78 + 0.22 * math.sin(phase * 1.1 - i * 0.5))
            )
            bh = max(bar_w * 1.35, radius * 0.66 * profile[i] * wave)
            rect = QRectF(bx - bar_w / 2.0, cy - bh / 2.0, bar_w, bh)

            # Subtle dark shadow for crisp separation against aurora blobs
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(15, 23, 42, 72))
            p.drawRoundedRect(rect.translated(0.0, 1.0), bar_w / 2.0, bar_w / 2.0)

            # Soft white halo behind each bar
            p.setBrush(QColor(186, 230, 253, 56))
            glow_rect = rect.adjusted(-1.3, -1.3, 1.3, 1.3)
            p.drawRoundedRect(glow_rect, glow_rect.width() / 2.0, glow_rect.width() / 2.0)

            # Crisp white pill bar
            p.setBrush(QColor(255, 255, 255, 248))
            p.drawRoundedRect(rect, bar_w / 2.0, bar_w / 2.0)

        p.restore()
