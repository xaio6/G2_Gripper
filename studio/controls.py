"""可复用的 Qt 控件和参数编辑窗口。"""
from pathlib import Path

from PyQt5.QtCore import QSize, Qt, pyqtSignal
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import (QComboBox, QDialog, QFileDialog, QFrame, QGraphicsDropShadowEffect,
                             QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                             QScrollArea, QSizePolicy, QVBoxLayout, QWidget)

from pro_gripper import GripperPositionSettings
from .art import BLUE, MUTED, RED, icon, pix, symbol
from .profile import ROOT, Profile, example


STYLE = """
QWidget { font: 14px 'Microsoft YaHei UI'; color:#182a42; }
QWidget#desktop, QScrollArea, QWidget#view { background:#edf2f8; border:none; }
QDialog { background:#f9fbfe; }
QFrame#top {background:#101f35; border:none;}
QFrame#card {background:white; border:1px solid #dfe7f0; border-radius:15px;}
QFrame#footer {background:#ffffff; border:none; border-top:1px solid #dce5ee;}
QLabel {background:transparent; border:none;}
QLabel#headline {font-size:16px; font-weight:bold; color:#12263e;}
QLabel#quiet {font-size:13px; color:#637790;}
QLabel#datum {font:600 15px 'Segoe UI'; color:#203754;}
QLabel#section {font:bold 20px 'Microsoft YaHei UI';}
QLabel#display {font:600 24px 'Segoe UI'; color:#14263e;}
QLabel#brand {font: bold 23px 'Segoe UI'; color:white;}
QLabel#title {font-size:17px; color:#f4f8ff; font-weight:bold;}
QLabel#badge {font-size:12px; font-weight:bold; padding:4px 10px; border-radius:6px; color:#536985; background:#eff4fa;}
QComboBox,QLineEdit {border:1px solid #d2ddea; border-radius:8px; padding:5px 11px; background:white; selection-background-color:#316be7; color:#223953;}
QComboBox {padding-right:24px;}
QComboBox:disabled,QLineEdit:disabled {background:#f3f6f9; color:#687e94;}
QComboBox:focus,QLineEdit:focus {border:1px solid #2a70ee; background:white;}
QComboBox::drop-down {border:none; width:0px;}
QComboBox QAbstractItemView {background:white; outline:none; selection-background-color:#e6f0ff; selection-color:#1558c5; border:1px solid #d0dceb;}
QComboBox QAbstractItemView::item {padding:6px; min-height:26px;}
QPushButton {padding:3px 10px; background:white; border:1px solid #d5e0ec; border-radius:8px; font-weight:bold; color:#354c68;}
QPushButton:hover {background:#f1f6fd; color:#175cc8; border-color:#97b9ec;}
QPushButton:pressed {background:#ddeafa; border-color:#92b2df;}
QPushButton:focus {border-color:#599bfa;}
QPushButton[role="blue"] {background:#2162de; color:white; border-color:#215dce;}
QPushButton[role="blue"]:hover {background:#1757cf;}
QPushButton[role="blue"]:pressed {background:#1147ac;}
QPushButton[role="light"] {background:#e9f2ff; color:#195ed1; border-color:#b8d4ff;}
QPushButton[role="light"]:hover {background:#dcecff; border-color:#82aff6;}
QPushButton[role="red"] {color:#c93241; background:#fff1f2; border:1px solid #f8bec4;}
QPushButton[role="red"]:hover {background:#ffdade; border-color:#f3909c;}
QPushButton[role="red"]:pressed {background:#ffc9ce;}
QPushButton[role="header"] {color:#ecf6ff; background:#233851; border:1px solid #415772; font-size:13px; padding:5px 13px;}
QPushButton[role="header"]:hover {background:#314967;}
QPushButton[role="link"] {background:transparent; border:0; color:#1c63ca; font-size:13px; padding:0 3px;}
QPushButton[role="link"]:hover {background:#eff5ff;}
QPushButton[role="tab"] {background:transparent; border:none; font-size:13px; padding:3px 10px; color:#596f89;}
QPushButton[role="tab"]:checked {background:#e6f0ff; color:#165fcf;}
QPushButton[role="tab"]:hover {color:#1556bf;}
QPushButton:disabled, QPushButton[role]:disabled {background:#f3f6fa; border-color:#e3eaf3; color:#899ab0;}
QPushButton[role="red"]:disabled {background:#fff6f7; border-color:#f5d9de; color:#c08f98;}
QPushButton[role="link"]:disabled {background:transparent;}
QPlainTextEdit {background:white; color:#243853; padding:8px; border:1px solid #d9e4ef; border-radius:8px;}
QToolTip {background:#112744; border:1px solid #203654; color:white; padding:5px;}
"""


def row(parent=None, spacing=10):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(spacing)
    return layout


def text(value="", role="", parent=None):
    obj = QLabel(parent)
    obj.setTextFormat(Qt.PlainText)
    obj.setText(str(value))
    if role:
        obj.setObjectName(role)
    return obj


def picture(name, color=BLUE, size=20):
    obj = text()
    obj.setPixmap(pix(name, color, size))
    obj.setFixedSize(size, size)
    return obj


def button(title, name=None, role="", color=None, height=38, size=18):
    btn = QPushButton(title)
    btn.setMinimumHeight(height)
    btn.setAutoDefault(False)
    btn.setDefault(False)
    btn.setProperty("role", role)
    btn.setCursor(Qt.PointingHandCursor)
    if name:
        color = color or dict(blue="white", red=RED, link=BLUE, header="#eef6ff",
                              light=BLUE).get(role, "#506887")
        btn.setIcon(icon(name, color, size))
        btn.setIconSize(QSize(size, size))
    return btn


def divider(vertical=False, color="#e6edf4"):
    obj = QFrame()
    obj.setStyleSheet(f"border:0; background:{color};")
    (obj.setFixedWidth if vertical else obj.setFixedHeight)(1)
    return obj


def card(padding=18, spacing=10):
    frame = QFrame()
    frame.setObjectName("card")
    shadow = QGraphicsDropShadowEffect(frame)
    shadow.setBlurRadius(13)
    shadow.setOffset(0, 3)
    shadow.setColor(QColor(31, 62, 103, 17))
    frame.setGraphicsEffect(shadow)
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(padding, padding, padding, padding)
    layout.setSpacing(spacing)
    return frame, layout


def heading(title, name):
    bar = row(spacing=8)
    bar.addWidget(picture(name))
    bar.addWidget(text(title, "headline"))
    bar.addStretch()
    return bar


class Combo(QComboBox):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(38)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.setCursor(Qt.PointingHandCursor)

    def wheelEvent(self, event):
        event.ignore()

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.translate(self.width()-28, (self.height()-18)/2)
        p.scale(.75, .75)
        symbol(p, "down", MUTED)
        p.end()


class Editor(QDialog):
    applied = pyqtSignal(object)

    def __init__(self, parent, port, profile, file, connected):
        super().__init__(parent)
        self.setWindowTitle("夹爪参数  ·  MarkPro")
        self.setWindowFlag(Qt.WindowContextHelpButtonHint, False)
        self.file = file
        self.saved = profile
        self.position = None
        self.linked = connected
        self.fields = {}
        outer = QVBoxLayout(self)
        outer.setContentsMargins(21, 17, 21, 17)
        outer.setSpacing(11)
        head = row()
        head.addWidget(text("夹爪参数", "section"))
        head.addStretch()
        address = f"ID {profile.motor_id}" if profile.motor_id else "自动 ID"
        head.addWidget(text(f"{port}   ·   {address}", "badge"))
        outer.addLayout(head)
        intro = text("按串口和 ID 保存。保存不会驱动夹爪。" if profile.motor_id else "自动模式保存为预设，连接后可按实际 ID 核对并保存。", "quiet")
        intro.setWordWrap(True)
        outer.addWidget(intro)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setStyleSheet("QWidget#form {background:#f9fbfe;}")
        body.setObjectName("form")
        grid = QGridLayout(body)
        grid.setContentsMargins(2, 4, 10, 5)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        for col in (0, 1):
            grid.setColumnStretch(col, 1)
        for key, title, r, c in (
            ("close_ma", "闭合限流  (mA)", 0, 0), ("open_ma", "张开限流  (mA)", 0, 1),
            ("closed_deg", "全闭端点  (°)", 3, 0), ("open_deg", "全开端点  (°)", 3, 1),
            ("speed_rpm", "运动转速  (rpm)", 7, 0), ("close_timeout_s", "闭合保护时间  (秒)", 7, 1),
            ("direction", "指令方向", 10, 0), ("baudrate", "波特率", 10, 1)):
            grid.addWidget(text(title, "quiet"), r, c)
            if key == "direction":
                field = Combo()
                field.addItem("与编码器同向  (+1)", 1)
                field.addItem("与编码器反向  (−1)", -1)
            else:
                field = QLineEdit()
                field.setMinimumHeight(37)
                field.setClearButtonEnabled(True)
            self.fields[key] = field
            grid.addWidget(field, r+1, c)
        grid.addWidget(text("两路独立限流，可填 1–2000 mA 的整数。", "quiet"), 2, 0, 1, 2)
        self.capture = []
        for col, (key, title) in enumerate([("closed_deg", "记为全闭"), ("open_deg", "记为全开")]):
            b = button(title, role="light", height=32)
            b.clicked.connect(lambda _, k=key: self.capture_position(k))
            b.setEnabled(False)
            grid.addWidget(b, 5, col)
            self.capture.append(b)
        self.encoder = text("", "quiet")
        grid.addWidget(self.encoder, 6, 0, 1, 2)
        self.set_position(None)
        hint = text("闭合保护到期后将自动张开，请保持软件运行和串口连接。", "quiet")
        hint.setWordWrap(True)
        grid.addWidget(hint, 9, 0, 1, 2)
        self.fields["baudrate"].setEnabled(not connected)
        grid.addWidget(text("连接时不可更改波特率。" if connected else "端点和转速最多保留一位小数。", "quiet"), 12, 0, 1, 2)
        grid.setRowStretch(13, 1)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)
        actions = row()
        self.restore = button("恢复示例值", "undo", "link", height=30)
        self.restore.clicked.connect(self.reset_fields)
        actions.addWidget(self.restore)
        actions.addStretch()
        load = button("导入 JSON", role="link", height=30)
        save = button("导出 JSON", role="link", height=30)
        load.clicked.connect(self.import_cfg)
        save.clicked.connect(self.export_cfg)
        actions.addWidget(load)
        actions.addWidget(save)
        outer.addLayout(actions)
        self.alert = text()
        self.alert.setWordWrap(True)
        self.alert.hide()
        outer.addWidget(self.alert)
        outer.addWidget(divider())
        controls = row()
        cancel = button("取消")
        cancel.clicked.connect(self.reject)
        self.accept_btn = button("保存并应用", role="blue")
        self.accept_btn.clicked.connect(self.commit)
        controls.addWidget(cancel, 1)
        controls.addWidget(self.accept_btn, 2)
        outer.addLayout(controls)
        self.fill(profile)
        self.resize(544, min(646, parent.screen().availableGeometry().height()-68))
        self.setMinimumWidth(492)
        cancel.setFocus()

    def message(self, msg, error=False):
        self.alert.setStyleSheet("font-size:13px;color:" + ("#b33142" if error else "#006d68"))
        self.alert.setText(msg)
        self.alert.show()

    def set_position(self, value):
        self.position = value
        msg = "连接后可从编码器读取端点。" if value is None else f"当前编码器位置 {value:.1f}°   ·   记录只填入输入框，不会运动。"
        self.encoder.setText(msg)
        for b in self.capture:
            b.setEnabled(value is not None)

    def capture_position(self, key):
        if self.position is not None:
            self.fields[key].setText(f"{self.position:.1f}")
            self.message("已填入当前编码器读数。确认行程后点击保存。")

    def fill(self, profile):
        for key, field in self.fields.items():
            value = getattr(profile, key) if hasattr(profile, key) else getattr(profile.position_settings, key)
            if key == "direction":
                field.setCurrentIndex(field.findData(value))
            else:
                field.setText(str(value))

    def read(self):
        try:
            values = {}
            for key, field in self.fields.items():
                if key == "direction":
                    values[key] = field.currentData()
                elif key in ("open_ma", "close_ma", "baudrate"):
                    values[key] = int(field.text())
                else:
                    values[key] = float(field.text())
        except (ValueError, OverflowError) as exc:
            raise ValueError("请完整填写数值，电流和波特率使用整数。") from exc
        timeout = values.pop("close_timeout_s")
        baud = values.pop("baudrate")
        return Profile(GripperPositionSettings(**values), timeout, baud, self.saved.motor_id)

    def reset_fields(self):
        cfg = example()
        self.fill(cfg)
        if self.linked:
            self.fields["baudrate"].setText(str(self.saved.baudrate))
        self.message("已填入示例参数。示例行程来自单台设备，保存前请核对。")

    def import_cfg(self):
        path, _ = QFileDialog.getOpenFileName(self, "导入夹爪配置", "", "JSON (*.json)")
        if not path:
            return
        try:
            cfg = Profile.load(path)
            if self.linked and cfg.baudrate != self.saved.baudrate:
                raise ValueError("配置波特率不同，请断开连接后导入。")
            self.fill(cfg)
            self.message("参数已载入，核对后点击保存。")
        except (OSError, ValueError, TypeError, OverflowError) as exc:
            self.message(str(exc) if isinstance(exc, ValueError) else "请检查配置文件。", True)

    def export_cfg(self):
        try:
            cfg = self.read()
            path, _ = QFileDialog.getSaveFileName(self, "导出当前输入的参数", "gripper.json", "JSON (*.json)")
            if path:
                if Path(path).resolve() == (ROOT / "gripper.example.json").resolve():
                    raise ValueError("请另存为其他文件名，以便保留恢复示例值所需的原始配置。")
                cfg.save(Path(path))
                self.message("已导出输入框内的参数。本机设置仍以保存结果为准。")
        except ValueError as exc:
            self.message(str(exc), True)
        except OSError:
            self.message("无法写入文件，请换一个有写入权限的目录。", True)

    def commit(self):
        try:
            cfg = self.read()
            cfg.save(self.file)
        except ValueError as exc:
            self.message(str(exc), True)
            return
        except OSError:
            self.message("未能保存参数，请检查用户配置目录的写入权限。", True)
            return
        self.applied.emit(cfg)
        self.accept()
