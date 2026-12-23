"""开度示意及按实测时间绘制的滚动曲线。"""
from collections import deque
import math

from PyQt5.QtCore import Qt, QPointF, QRectF
from PyQt5.QtGui import QColor, QPainter, QPainterPath, QRadialGradient
from PyQt5.QtWidgets import QWidget, QSizePolicy

from .art import BLUE, MUTED, TEAL, block, gradient, hardware, label, line, pen


def number(value, suffix="", decimals=1):
    if value is None:
        return "—"
    return f"{value:.{decimals}f}{suffix}"


class Monitor(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(202)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.data = self.cfg = None
        self.calibrated = False
        self.note = "等待连接"
        self.aperture = None

    def display(self, data, cfg, calibrated, connected):
        self.data, self.cfg = data, cfg
        self.calibrated = calibrated
        state = data["state"] if data and data["valid"] else {}
        pos = state.get("position_deg")
        self.aperture = None
        if pos is None:
            self.note = "等待反馈" if connected else "等待连接"
        elif not calibrated:
            self.note = "待核对行程"
        else:
            fraction = (pos - cfg.closed_deg) / (cfg.open_deg - cfg.closed_deg)
            if state["state"] in ("open", "closed"):
                self.aperture = float(state["state"] == "open")
                self.note = "已张开" if self.aperture else "已全闭"
            elif 0 < fraction < 1:
                self.aperture = fraction
                self.note = "行程内" if state["in_position"] else "未到端点"
            else:
                self.note = "超出标定行程"
        if state.get("stalled") or state.get("stall_protection"):
            self.note = "堵转保护" if state["stall_protection"] else "检测到堵转"
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        w, h = self.width(), self.height()
        block(p, 0, 0, w, h, gradient(0, 0, w, h, "#122944", "#102039", "#142846"), 16)
        cx, cy = w*.222, h*.51
        glow = QRadialGradient(QPointF(cx, cy), min(w*.28, h*.8))
        glow.setColorAt(0, QColor(22, 143, 182, 125))
        glow.setColorAt(1, QColor(10, 91, 184, 0))
        block(p, 0, 0, w, h, glow, 16)
        p.setPen(pen("#314a64", 1.5))
        for x in range(18, int(w*.44), 18):
            for y in range(14, h-6, 18):
                p.drawPoint(x, y)
        p.setPen(pen("#38516a"))
        p.setBrush(Qt.NoBrush)
        for r in (h*.32, h*.428):
            p.drawEllipse(QPointF(cx, cy), r, r)
        p.save()
        p.translate(cx, cy)
        scale = min(h/253, w*.37/200)
        p.scale(scale, scale)
        hardware(p, self.aperture)
        p.restore()
        x, end = round(w*.46), w-30
        span = end-x
        k = min(h/262, span/348, 1.24)
        top = (h-212*k)/2
        label(p, x, top, 140, 25, "夹口开度", 15, "#c7d7ef", True)
        status = self.note
        warn = status in ("超出标定行程", "检测到堵转", "堵转保护", "待核对行程")
        tint = "#ffc677" if warn else "#56e8d1" if self.aperture is not None else "#bed2e8"
        sw = 40 + 13*len(status)
        block(p, end-sw, top, sw, 26, "#443632" if warn else "#1e3a56", 13)
        block(p, end-sw+12, top+10, 6, 6, tint, 3)
        label(p, end-sw+25, top, sw-25, 26, status, 13, tint)
        value = "—" if self.aperture is None else f"{self.aperture*100:.1f}"
        label(p, x-2, top+27*k, span-33, 73*k, value, 58*k, "#ffffff", True, True)
        pct_x = x + p.fontMetrics().horizontalAdvance(value) + 8
        label(p, pct_x, top+48*k, 55, 40*k, "%", 23*k, "#96b4d6", True, True)
        by = top + 104*k
        block(p, x, by, span, 8, "#344b65", 4)
        if self.aperture:
            block(p, x, by, span*self.aperture, 8, gradient(x, 0, end, 0, "#178fe8", "#27e4c0"), 4)
        for j in range(1, 10):
            if min(j, 10-j)*span/10 < 30:
                continue
            pos = x+span*j/10
            p.setPen(pen("#93afc2" if j == 5 else "#54718d", 1))
            line(p, pos, by+12, pos, by+(20 if j == 5 else 16))
        label(p, x, by+12, 85, 20, "全闭", 12, "#afc3db")
        label(p, end-85, by+12, 85, 20, "全开", 12, "#afc3db", align=Qt.AlignRight)
        ok = self.data and self.data["valid"]
        vals = (self.data["state"]["position_deg"], self.data["target"]) if ok else (None, None)
        for i, title in enumerate(("编码器位置", "驱动目标")):
            ix = x + span*.54*i
            label(p, ix, top+157*k, span*.48, 18, title+"  (°)", 12, "#afc3db")
            label(p, ix, top+178*k, span*.48, 32*k, number(vals[i]), 24*k, "#f9fcff", True, True)
        p.setPen(pen("#3b506d"))
        line(p, x+span*.475, top+162*k, x+span*.475, top+203*k)
        p.end()


class Chart(QWidget):
    """显示最近 10 秒的监视窗口，悬停可查看对应采样值。"""

    span = 10.0

    def __init__(self):
        super().__init__()
        self.setMinimumHeight(116)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.points = deque()
        self.mode = 0
        self.cursor = None
        self.setMouseTracking(True)

    def clear(self):
        self.points.clear()
        self.update()

    def add(self, data, limit):
        state = data["state"]
        t = data["time"]
        self.points.append((t, data["readings"].get("phase_ma"), state.get("position_deg"),
                            limit if data["valid"] else None, data["target"]))
        while self.points and self.points[0][0] < t-self.span:
            self.points.popleft()
        self.update()

    def mouseMoveEvent(self, e):
        self.cursor = e.pos().x()
        self.update()

    def leaveEvent(self, e):
        self.cursor = None
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        idx = self.mode+1
        suffix = " mA" if self.mode == 0 else "°"
        color = BLUE if self.mode == 0 else TEAL
        data = self.points
        now = data[-1][0] if data else 0
        vals = [pt[i] for pt in data for i in (idx, idx+2) if pt[i] is not None]
        low = min([0]+vals)
        high = max([1]+vals)
        digits = 0 if not self.mode else 1
        if vals:
            # 用等间距的易读刻度，避免微小的电流变化使整条曲线反复缩放。
            rough = (high-low) / 4
            decade = 10 ** math.floor(math.log10(rough))
            step = next(k*decade for k in (1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 12)
                        if k*decade >= rough)
            low = math.floor(low/step)*step
            while low + 4*step < high:
                step += decade
            high = low + 4*step
        x, y, right, bottom = 62, 11, self.width()-14, self.height()-25
        def px(t):
            return right-(now-t)/self.span*(right-x)
        def py(v):
            return y+(high-v)/(high-low)*(bottom-y)
        for j in range(5):
            v = low + (high-low)*j/4
            p.setPen(pen("#e4ebf3", 1, Qt.DashLine))
            line(p, x, py(v), right, py(v))
            label(p, 0, py(v)-10, x-11, 20, f"{v:.4g}" if vals else "—", 12, MUTED, digits=True, align=Qt.AlignRight)
        for j in range(6):
            xpos = x+(right-x)*j/5
            title = "0 s" if j == 5 else f"−{int(self.span*(5-j)/5)} s"
            label(p, xpos-23, bottom+4, 46, 21, title, 12, MUTED, digits=True, align=Qt.AlignCenter)
        if not vals:
            block(p, self.width()/2-96, (y+bottom)/2-16, 192, 32, "#f3f6fa", 16)
            label(p, 0, (y+bottom)/2-16, self.width(), 32, "等待夹爪实时数据", 13, MUTED, align=Qt.AlignCenter)
            p.end()
            return
        for i in (idx+2, idx):
            path = QPainterPath()
            prev = None
            for pt in data:
                if pt[i] is None:
                    prev = None
                    continue
                dot = QPointF(px(pt[0]), py(pt[i]))
                if prev is None:
                    path.moveTo(dot)
                else:
                    if i != idx:
                        path.lineTo(dot.x(), prev.y())
                    path.lineTo(dot)
                prev = dot
            if i == idx:
                fill = QPainterPath()
                for group in path.toSubpathPolygons():
                    if len(group) < 2:
                        continue
                    fill.addPolygon(group)
                    fill.lineTo(group[-1].x(), bottom)
                    fill.lineTo(group[0].x(), bottom)
                    fill.closeSubpath()
                p.fillPath(fill, gradient(0, y, 0, bottom, "#352671ec" if not self.mode else "#3902a494", "#021888ff"))
            p.setBrush(Qt.NoBrush)
            p.setPen(pen(color, 2.2) if i == idx else pen("#dd8a24", 1.6, Qt.DashLine))
            p.drawPath(path)
            if i == idx and prev:
                p.setBrush(QColor(color))
                p.setPen(pen("white", 2))
                p.drawEllipse(prev, 4.5, 4.5)
        if self.cursor and x <= self.cursor <= right:
            pt = min(data, key=lambda t: abs(px(t[0])-self.cursor))
            mark = px(pt[0])
            p.setPen(pen("#738ba9", 1, Qt.DotLine))
            line(p, mark, y, mark, bottom)
            box = min(max(x, mark-93), right-185)
            block(p, box, y, 185, 28, "#243752", 6)
            text = f"{pt[0]-now:.2f} s     {number(pt[idx], suffix, digits)}"
            label(p, box, y, 185, 28, text, 13, "#ffffff", True, True, Qt.AlignCenter)
        p.end()
