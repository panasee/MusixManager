"""Original scalable artwork for the Musix desktop window."""

import hashlib
import math
import random
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QIcon,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QWidget

PATHS = {
    "logo": "M3 10v4M7.5 6v12M12 2.5v19M16.5 8v8M21 6v12",
    "music": "M9 17V5l12-3v13M9 9l12-3M9 17a3.5 3 0 1 0 0 .1M21 15a3.5 3 0 1 0 0 .1",
    "album": "M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0M15 12a3 3 0 1 1-6 0 3 3 0 1 1 6 0M5.5 11q1-4 5-5.5",
    "copy": "M9 8h10q2 0 2 2v9q0 2-2 2H9q-2 0-2-2v-9q0-2 2-2M4 16H3V3h13v2",
    "missing": "M12 7v6m0 4v.1M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0",
    "list": "M3 5h17M3 10h10M3 15h6m8 2V9l4 1m-4 7a3 3 0 1 0 0 .1",
    "folder": "M2 7V5q0-1 2-1h5l3 3h8q2 0 2 2v9q0 2-2 2H4q-2 0-2-2V7ZM12 10v7m-3.5-3.5h7",
    "backup": "M4 13v6q0 2 2 2h12q2 0 2-2v-6M12 3v12m-5-5 5 5 5-5",
    "db": "M3 6c0-5 18-5 18 0s-18 5-18 0v12c0 5 18 5 18 0V6M3 12c0 5 18 5 18 0",
    "plus": "M5 12h14M12 5v14",
    "search": "M18 10.5a7.5 7.5 0 1 1-15 0 7.5 7.5 0 1 1 15 0M16 16l5 5",
    "undo": "M4 4v7h7M4 11a9 9 0 1 1 2 8",
    "sort": "M4 6h12M4 11h8M4 16h5M18 10v10m-3-3 3 3 3-3",
    "in": "M12 3v11m-4-4 4 4 4-4M4 9v11h16V9",
    "out": "M12 14V3m-4 4 4-4 4 4M4 10v10h16V10",
    "more": "M5 12h.1M12 12h.1M19 12h.1",
    "clock": "M12 6v6l4 2M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0",
    "down": "M6 9l6 6 6-6",
    "up": "M6 15l6-6 6 6",
    "remove": "M5 12h14",
    "check": "M4 12l5 5L20 6",
    "refresh": "M21 4v7h-7m7 0a9 9 0 1 0-2 7",
}


@lru_cache(maxsize=80)
def icon(name, color="#30594e"):
    path = PATHS[name]
    width = 3.8 if name == "more" else 2.9 if name == "logo" else 1.8
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{path}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    pix = QPixmap(96, 96)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        QSvgRenderer(svg.encode()).render(p)
    return QIcon(pix)


def app_icon():
    pix = QPixmap(256, 256)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor("#15483c"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(4, 4, 248, 248, 62, 62)
        icon("logo", "#c1f09e").paint(p, 37, 37, 182, 182)
    return QIcon(pix)


@lru_cache(maxsize=256)
def sleeve(album):
    """Decorative album tiles derived locally, without opening audio on scroll."""
    h = hashlib.blake2b(album.encode(), digest_size=8).digest()
    bg, ink, accent = [
        ("#20374a", "#517998", "#ffc584"),
        ("#d3dcb5", "#21635b", "#eb8455"),
        ("#f7be8d", "#d6694d", "#77394a"),
        ("#374f46", "#88af91", "#ffd68d"),
        ("#dbc9e8", "#785d91", "#fff1c9"),
        ("#8abac4", "#22617b", "#e4e6cb"),
        ("#f1d994", "#a26841", "#f7f1ca"),
        ("#5c363c", "#c77671", "#fbd7b3"),
    ][h[0] % 8]
    pix = QPixmap(100, 100)
    pix.fill(Qt.transparent)
    with QPainter(pix) as p:
        p.setRenderHint(QPainter.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0, 0, 100, 100), 15, 15)
        p.setClipPath(clip)
        p.fillRect(0, 0, 100, 100, QColor(bg))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(accent))
        p.drawEllipse(QPointF(30 + h[1] % 42, 31 + h[2] % 25), 19, 19)
        for i in range(4):
            path = QPainterPath()
            y = 46 + i * 13
            path.moveTo(-5, y)
            path.cubicTo(
                31, y - 45 + h[i] % 65, 71, y + 33 - h[i + 2] % 59, 105, y - 18
            )
            path.lineTo(105, 101)
            path.lineTo(-5, 101)
            p.setBrush(QColor(ink if i % 2 == 0 else bg))
            p.drawPath(path)
    return QIcon(pix)


class Panorama(QWidget):
    """Layered cut-paper landscape and vinyl, drawn behind the library heading."""

    def paintEvent(self, event):
        w, h = self.width(), self.height()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            mask = QPainterPath()
            mask.addRoundedRect(QRectF(self.rect()), 18, 18)
            p.setClipPath(mask)
            sky = QLinearGradient(0, 0, w, 0)
            sky.setColorAt(0, QColor("#e3eddf"))
            sky.setColorAt(0.58, QColor("#d7e7d8"))
            sky.setColorAt(1, QColor("#96c7bb"))
            p.fillRect(self.rect(), sky)
            p.translate(w, 0)
            p.scale(min(1.12, w / 910), h / 160)
            p.setPen(Qt.NoPen)
            # A warm sun and fine contour lines in the sky.
            p.setBrush(QColor("#ffc480"))
            p.save()
            p.translate(-323, 66)
            p.scale(h / 160 / min(1.12, w / 910), 1)
            p.drawEllipse(-38, -38, 76, 76)
            p.restore()
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 255, 241, 105), 0.85))
            for i in range(14):
                path = QPainterPath(QPointF(-475, 110 + i * 5))
                path.cubicTo(-300, -38 + i * 10, -220, 130 + i * 6, 24, -64 + i * 6)
                p.drawPath(path)
            for idx, colour in enumerate(["#89b5a2", "#498d7f", "#216c63", "#144e49"]):
                p.setPen(Qt.NoPen)
                if idx == 2:
                    self.record(p, h / 160 / min(1.12, w / 910))
                rng = random.Random(idx + 12)
                ridge = QPainterPath(QPointF(-560, 175))
                for x in range(-550, 6, 4):
                    y = (
                        91
                        + idx * 26
                        + 20 * math.sin(x / 49 + idx * 3)
                        + 8 * math.sin(x / 21 + idx * 4)
                        + rng.uniform(-2, 2)
                    )
                    ridge.lineTo(x, y)
                ridge.lineTo(5, 170)
                p.fillPath(ridge, QColor(colour))
            p.setPen(QPen(QColor("#376e63"), 1.5))
            for x, y in [(-420, 55), (-405, 47), (-394, 59)]:
                bird = QPainterPath(QPointF(x, y))
                bird.quadTo(x + 4, y, x + 6, y + 3)
                bird.quadTo(x + 7, y, x + 12, y - 1)
                p.drawPath(bird)
            fog = QLinearGradient(-558, 0, -324, 0)
            fog.setColorAt(0, QColor("#deeadd"))
            fog.setColorAt(1, QColor(222, 234, 221, 0))
            p.fillRect(-562, 0, 238, 162, fog)

    @staticmethod
    def record(p, aspect):
        p.save()
        p.translate(-159, 109)
        p.scale(aspect, 1)
        p.setBrush(QColor("#102f2e"))
        p.drawEllipse(-99, -99, 198, 198)
        for a in (35, 215):
            for i in range(20):
                p.setBrush(QColor(192, 231, 210, 3 + i * 2))
                p.drawPie(-98, -98, 196, 196, (a + i * 2) * 16, 32)
        p.setBrush(Qt.NoBrush)
        for r in range(39, 99, 3):
            p.setPen(QPen(QColor(187, 226, 204, 80 if r % 5 == 0 else 45), 0.9))
            p.drawEllipse(-r, -r, r * 2, r * 2)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#f3a367"))
        p.drawEllipse(-34, -34, 68, 68)
        p.setBrush(QColor("#ffcf8e"))
        p.drawPie(-33, -33, 66, 66, 0, 180 * 16)
        p.setBrush(QColor("#133735"))
        p.drawEllipse(-5, -5, 10, 10)
        p.restore()
