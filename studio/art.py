"""矢量界面元素。所有图形在本机绘制，无需网络或字体图标。"""
import math

from PyQt5.QtCore import QPointF, QRectF, QSize, Qt
from PyQt5.QtGui import (QColor, QFont, QIcon, QLinearGradient, QPainter, QPainterPath,
                         QPen, QPixmap, QPolygonF, QRadialGradient)

INK = "#17283f"
MUTED = "#62758d"
BLUE = "#2165e7"
TEAL = "#008c81"
RED = "#cd3946"
AMBER = "#ab5d06"


def pen(color, width=1, style=Qt.SolidLine):
    return QPen(QColor(color), width, style, Qt.RoundCap, Qt.RoundJoin)


def font(size, strong=False, digits=False):
    f = QFont("Segoe UI" if digits else "Microsoft YaHei UI")
    f.setPixelSize(round(size))
    if strong:
        f.setWeight(QFont.DemiBold if digits else QFont.Bold)
    return f


def line(p, x, y, x2, y2):
    p.drawLine(QPointF(x, y), QPointF(x2, y2))


def poly(p, *xy):
    p.drawPolyline(QPolygonF([QPointF(*pt) for pt in zip(xy[::2], xy[1::2])]))


def block(p, x, y, w, h, fill, r=0, border=None):
    p.setBrush(fill if not isinstance(fill, str) else QColor(fill))
    p.setPen(pen(border, 1) if border else Qt.NoPen)
    p.drawRoundedRect(QRectF(x, y, w, h), r, r)


def gradient(x, y, x2, y2, *colors):
    g = QLinearGradient(x, y, x2, y2)
    for n, c in enumerate(colors):
        g.setColorAt(n / (len(colors) - 1), QColor(c))
    return g


def label(p, x, y, w, h, text, size, color, strong=False, digits=False, align=Qt.AlignLeft):
    p.setFont(font(size, strong, digits))
    p.setPen(QColor(color))
    p.drawText(QRectF(x, y, w, h), int(align | Qt.AlignVCenter), text)


def symbol(p, name, color):
    p.setPen(pen(color, 1.9))
    p.setBrush(Qt.NoBrush)
    circle = lambda x, y, r: p.drawEllipse(QPointF(x, y), r, r)
    if name == "brand":
        block(p, 0, 0, 24, 24, gradient(0, 0, 24, 24, "#2ba1ff", "#175ae6"), 6)
        p.setPen(pen("white", 2.1))
        poly(p, 6, 17, 4.7, 14, 8, 8, 16, 8, 19.3, 14, 18, 17)
        line(p, 10, 5, 14, 5)
        p.setPen(pen("#75f7df", 2.3))
        poly(p, 9, 16, 12, 18, 15, 16)
    elif name in ("open", "close"):
        for sign in (1, -1):
            p.save()
            p.translate(12, 12)
            p.scale(sign, 1)
            line(p, 10, -7, 10, 7)
            line(p, 2, 0, 7, 0)
            if name == "open":
                poly(p, 4, -3, 7, 0, 4, 3)
            else:
                poly(p, 5, -3, 2, 0, 5, 3)
            p.restore()
    elif name == "stop":
        block(p, 5, 5, 14, 14, color, 3)
    elif name == "plug":
        poly(p, 5, 8, 19, 8)
        path = QPainterPath(QPointF(6, 8))
        path.lineTo(6, 11)
        path.cubicTo(6, 19, 18, 19, 18, 11)
        path.lineTo(18, 8)
        p.drawPath(path)
        for x in (9, 15):
            line(p, x, 3, x, 8)
        line(p, 12, 17, 12, 21)
    elif name == "link":
        p.save()
        p.translate(12, 12)
        p.rotate(-45)
        for i in (1, -1):
            p.scale(i, 1)
            path = QPainterPath(QPointF(-2, -4))
            path.lineTo(-6, -4)
            path.cubicTo(-12, -4, -12, 4, -6, 4)
            path.lineTo(-2, 4)
            p.drawPath(path)
        p.restore()
        line(p, 9, 15, 15, 9)
    elif name == "refresh":
        p.drawArc(QRectF(4, 4, 16, 16), 88*16, 224*16)
        p.drawArc(QRectF(4, 4, 16, 16), 31*16, 60*16)
        poly(p, 19, 3, 19, 8, 14, 8)
    elif name == "power":
        p.drawArc(QRectF(4, 4, 16, 16), 124*16, 292*16)
        line(p, 12, 2, 12, 11)
    elif name == "tune":
        for y, x in ((6, 8), (12, 16), (18, 10)):
            line(p, 3, y, x-2, y)
            line(p, x+2, y, 21, y)
            circle(x, y, 2)
    elif name == "grip":
        poly(p, 5, 4, 19, 4, 19, 10, 5, 10, 5, 4)
        poly(p, 7, 10, 4, 15, 6, 20, 9, 20)
        poly(p, 17, 10, 20, 15, 18, 20, 15, 20)
    elif name == "wave":
        poly(p, 2, 13, 7, 13, 10, 4, 14, 20, 17, 10, 19, 13, 22, 13)
    elif name == "volt":
        poly(p, 14, 2, 4, 14, 11, 14, 10, 22, 20, 9, 13, 9, 14, 2)
    elif name == "amp":
        circle(12, 12, 9)
        poly(p, 8.5, 16, 12, 7.5, 15.5, 16)
        line(p, 10, 13.5, 14, 13.5)
    elif name == "status":
        p.drawRoundedRect(QRectF(5, 5, 14, 14), 3, 3)
        for i in (8, 12, 16):
            line(p, i, 2, i, 5)
            line(p, i, 19, i, 22)
            line(p, 2, i, 5, i)
            line(p, 19, i, 22, i)
        poly(p, 9, 12, 11, 14, 15, 10)
    elif name == "log":
        p.drawRoundedRect(QRectF(5, 3, 14, 18), 2, 2)
        for y in (8, 12, 16):
            line(p, 9, y, 13 if y == 16 else 15, y)
    elif name == "chart":
        poly(p, 3, 4, 3, 20, 21, 20)
        poly(p, 6, 15, 10, 10, 14, 13, 20, 6)
    elif name == "down":
        poly(p, 6, 9, 12, 15, 18, 9)
    elif name == "undo":
        p.drawArc(QRectF(4, 4, 16, 16), 160*16, -279*16)
        poly(p, 4, 4, 4, 10, 10, 10)
    elif name == "edit":
        poly(p, 4, 20, 5, 15, 17, 3, 21, 7, 9, 19, 4, 20)
        line(p, 14, 6, 18, 10)
    elif name == "x":
        line(p, 6, 6, 18, 18)
        line(p, 18, 6, 6, 18)


def pix(name, color=BLUE, size=20):
    pm = QPixmap(size*3, size*3)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(size*3/24, size*3/24)
    symbol(p, name, color)
    p.end()
    pm.setDevicePixelRatio(3)
    return pm


def icon(name, color=BLUE, size=20):
    ico = QIcon(pix(name, color, size))
    ico.addPixmap(pix(name, "#93a4b9", size), QIcon.Disabled)
    return ico


def _screw(p, x, y, r):
    for radius, c in ((r, "#0c1a2b"), (r*.77, "#8191a8"), (r*.56, "#33455d")):
        p.setBrush(QColor(c))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(x, y), radius, radius)
    p.setPen(pen("#14253b", r*.24))
    line(p, x-r*.3, y+r*.3, x+r*.3, y-r*.3)


def hardware(p, aperture):
    """MarkPro 平行夹爪示意。用编码器在两端点之间的比例驱动夹指。"""
    p.save()
    moving = aperture is not None
    gap = (aperture if moving else .76) * 55
    accent = "#45e6d1" if moving else "#6dbeff"
    metal = gradient(-89, 0, 89, 0, "#7591ac", "#d8e3f1", "#b7cbe1", "#e0ebfa", "#809cb9")
    alloy = gradient(0, -72, 0, -13, "#536982", "#243750", "#1d2e48", "#0e1c33")
    # 安装法兰和驱动器
    for y, w, h in ((-110, 54, 16), (-103, 86, 16), (-90, 74, 19)):
        block(p, -w/2, y, w, h, gradient(-w/2, 0, w/2, 0, "#13243c", "#617a94", "#273b54", "#102039"), 3, "#607990")
    block(p, -42, -96, 84, 3, accent, 1)
    block(p, -84, -68, 168, 68, "#08182e", 10)
    block(p, -90, -76, 180, 64, metal, 9)
    block(p, -87, -73, 174, 58, alloy, 7)
    block(p, -88, -27, 176, 8, "#0b182d", 2)
    block(p, -78, -24, 156, 2, "#7088a1", 1)
    for x in (-75, 75):
        _screw(p, x, -61, 4.5)
        _screw(p, x, -39, 4.5)
    block(p, -52, -73, 104, 42, "#172b44", 4, "#5b718a")
    block(p, -49, -70, 98, 36, gradient(0, -70, 0, -34, "#243f5a", "#0e203a"), 3)
    label(p, -42, -62, 84, 19, "MARKPRO", 12, "#e7f4ff", True, True, Qt.AlignCenter)
    block(p, -14, -40, 28, 2.3, accent, 1)
    block(p, -73, -11, 146, 7, "#95b3d0", 2)
    for sign in (-1, 1):
        p.save()
        p.scale(sign, 1)
        p.translate(gap, 0)
        block(p, 1, -12, 36, 19, "#101f33", 3, "#57708a")
        block(p, 4, -9, 30, 13, "#556d86", 2)
        # 银色夹指、加强筋和接触面
        outline = QPainterPath(QPointF(3, 5))
        for x, y in ((39, 5), (39, 26), (29, 37), (29, 86), (23, 100),
                     (8, 100), (8, 51), (14, 41), (14, 28), (3, 23)):
            outline.lineTo(x, y)
        outline.closeSubpath()
        p.setPen(pen("#d3e1ee", .8))
        p.setBrush(gradient(3, 0, 39, 0, "#8099b0", "#d4e1f1", "#869cb6", "#d5e3f2"))
        p.drawPath(outline)
        block(p, 16, 44, 7, 45, "#687f99", 3)
        block(p, 17, 45, 5, 43, "#3e5772", 2)
        _screw(p, 15, 16, 4.7)
        _screw(p, 29, 16, 4.7)
        block(p, .3, 54, 10, 47, "#0f2038", 1, "#687e94")
        block(p, 8, 57, 2, 40, accent, 1)
        p.setPen(pen("#546882", 1.2))
        for y in range(58, 99, 5):
            line(p, 1, y, 5, y)
        p.restore()
    if gap > 9:
        p.setPen(pen(accent, 1.25))
        line(p, -gap+3, 77, gap-3, 77)
        for k in (-1, 1):
            a = k * (gap-3)
            poly(p, a-k*4, 73, a, 77, a-k*4, 81)
    p.restore()
