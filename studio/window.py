"""MarkPro 夹爪控制台主窗口。"""
from dataclasses import replace
from PyQt5.QtWidgets import QInputDialog, QStyledItemDelegate
from .addresses import AddressJob
from datetime import datetime
from math import ceil
from time import monotonic

from PyQt5.QtCore import Qt, QTimer, QSettings
from PyQt5.QtGui import QKeySequence, QTextCursor
from PyQt5.QtWidgets import (QButtonGroup, QDialog, QFrame, QHBoxLayout, QMainWindow,
                             QMessageBox, QPlainTextEdit, QScrollArea, QShortcut,
                             QSizePolicy, QVBoxLayout, QWidget)

from .art import AMBER, BLUE, INK, MUTED, RED, TEAL, icon
from .controls import Combo, Editor, button, card, divider, heading, picture, row, text
from .display import Chart, Monitor, number
from .profile import Profile, config_path, example
from .session import PortScan, Session


class CalibrationDialog(QDialog):
    def __init__(self, parent, port, address):
        super().__init__(parent)
        self.setWindowFlags(Qt.Dialog | Qt.FramelessWindowHint)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setWindowTitle("夹爪校准")
        self.setMinimumWidth(416)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0,0,0,0)
        panel = QFrame()
        panel.setObjectName("card")
        outer.addWidget(panel)
        body = QVBoxLayout(panel)
        body.setContentsMargins(24,22,24,22)
        body.setSpacing(16)
        head = row()
        head.addWidget(picture("tune"))
        head.addWidget(text("自动校准夹爪","section"))
        head.addStretch()
        head.addWidget(text(f"{port}  ·  ID {address}","badge"))
        body.addLayout(head)
        body.addWidget(text("夹爪将闭合、张开两次，自动测量并保存行程。","quiet"))
        note = text("请确认夹爪已全开、夹口空置，手已离开。","quiet")
        note.setStyleSheet("background:#fff5e4;color:#89500b;padding:12px;border-radius:9px;font-weight:bold;")
        body.addWidget(note)
        actions = row()
        cancel = button("取消")
        begin = button("开始校准",role="blue")
        cancel.clicked.connect(self.reject)
        begin.clicked.connect(self.accept)
        actions.addWidget(cancel,1)
        actions.addWidget(begin,2)
        body.addLayout(actions)
        cancel.setFocus()


class Console(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("MarkPro 夹爪控制台")
        self.setWindowIcon(icon("brand", size=48))
        self.session = self.scan = self.editor = None
        self.profile = example()
        self.calibrated = False
        self.connected = self.leaving = self.exiting = False
        self.pending = self.latest = self.deadline = self.limit = None
        self.command = None
        self.port = ""
        self.record = QDialog(self)
        self.record.setWindowTitle("本次运行记录")
        self.record.resize(660, 410)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        QVBoxLayout(self.record).addWidget(self.log)
        root = QWidget()
        root.setObjectName("desktop")
        self.setCentralWidget(root)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.addWidget(self._top())
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        self.view = QWidget()
        self.view.setObjectName("view")
        self.body = QHBoxLayout(self.view)
        self.left = QVBoxLayout()
        self.right = QVBoxLayout()
        self.cards = []
        self.left.addWidget(self._connection(), 25)
        self.left.addWidget(self._summary(), 32)
        self.left.addWidget(self._manual(), 36)
        self.monitor = Monitor()
        self.monitor.setMinimumWidth(575)
        self.right.addWidget(self.monitor, 42)
        self.right.addWidget(self._meters(), 14)
        self.right.addWidget(self._plot(), 40)
        self.body.addLayout(self.left, 31)
        self.body.addLayout(self.right, 69)
        scroll.setWidget(self.view)
        outer.addWidget(scroll, 1)
        outer.addWidget(self._footer())
        self.setMinimumSize(820, 520)
        area = self.screen().availableGeometry()
        self.resize(min(1230, area.width()-32), min(844, area.height()-64))
        self._density(self.height())
        self.shortcut = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self.shortcut.setAutoRepeat(False)
        self.shortcut.activated.connect(self.stop_now)
        self.timer = QTimer(self)
        self.timer.setInterval(250)  # 刷新秒数显示，不参与 SDK 的闭合保护计时。
        self.timer.timeout.connect(self.countdown)
        self._port_changed()
        self.tell("info", "选择桥接板串口并连接，连接时不会驱动夹爪。")
        self.scan_ports()

    def _top(self):
        self.top = QFrame()
        self.top.setObjectName("top")
        bar = row(self.top, 14)
        bar.setContentsMargins(24, 0, 24, 0)
        bar.addWidget(picture("brand", size=38))
        bar.addWidget(text("MarkPro", "brand"))
        sep = divider(True, "#42536a")
        sep.setFixedHeight(24)
        bar.addWidget(sep)
        bar.addWidget(text("夹爪控制台", "title"))
        tag = text("限流位置模式")
        tag.setStyleSheet("color:#98b6d5; font-size:13px;")
        bar.addWidget(tag)
        bar.addStretch()
        self.online = text()
        bar.addWidget(self.online)
        self.settings = button(" 参数设置", "tune", "header", height=36)
        self.settings.clicked.connect(self.edit)
        bar.addWidget(self.settings)
        return self.top

    def _panel(self):
        panel, layout = card()
        panel.setMinimumWidth(290)
        self.cards.append(layout)
        return panel, layout

    def _connection(self):
        panel, layout = self._panel()
        head = heading("设备连接", "plug")
        self.address = 0
        self.id_tag = Combo()
        self.id_tag.setAccessibleName("电机地址")
        self.id_tag.setFixedWidth(104)
        # Qt's menu-style popup ignores maxVisibleItems.
        self.id_tag.setStyleSheet("QComboBox { combobox-popup: 0; } QAbstractItemView { padding: 0px; }"
                                  "QAbstractItemView::item { padding: 2px 6px; }")
        self.id_tag.setMaxVisibleItems(6)
        self.id_tag.setItemDelegate(QStyledItemDelegate(self.id_tag))
        self.id_tag.view().setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.id_tag.view().setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.id_tag.setToolTip("自动搜索或选择通信地址，不修改电机")
        self.id_tag.addItem("自动 ID", 0)
        for i in range(1, 256):
            self.id_tag.addItem(f"ID {i}", i)
        self.id_tag.currentIndexChanged.connect(self.select_id)
        self.change_btn = button("改 ID", height=32)
        self.change_btn.setToolTip("断开连接后修改电机内保存的 ID")
        self.change_btn.clicked.connect(self.change_id)
        head.addWidget(self.id_tag)
        head.addWidget(self.change_btn)
        layout.addLayout(head)
        self.ports = Combo()
        self.ports.currentIndexChanged.connect(self._port_changed)
        self.ports.setAccessibleName("桥接板串口")
        self.rescan = button("", "refresh")
        self.rescan.setFixedWidth(42)
        self.rescan.setToolTip("重新扫描可用串口")
        self.rescan.setAccessibleName("重新扫描串口")
        self.rescan.clicked.connect(self.scan_ports)
        select = row()
        select.addWidget(self.ports, 1)
        select.addWidget(self.rescan)
        layout.addLayout(select)
        self.can_rate = Combo()
        self.can_rate.setAccessibleName("CAN 速率")
        self.can_rate.setToolTip("选择夹爪当前的 CAN 速率。搜索和连接时应用，不改写电机。")
        for rate in (500, 1000, 250, 125):
            self.can_rate.addItem(f"{rate} kbit/s", rate)
        speed_row = row()
        speed_row.addWidget(text("CAN 速率", "quiet"))
        speed_row.addWidget(self.can_rate, 1)
        layout.addLayout(speed_row)
        self.rates = {}
        self.can_rate.currentIndexChanged.connect(self.rate_changed)
        self.connect_btn = button(" 连接夹爪", "link", "blue", height=40)
        self.connect_btn.clicked.connect(self.toggle)
        layout.addWidget(self.connect_btn)
        return panel

    def _manual(self):
        panel, layout = self._panel()
        head = heading("手动控制", "grip")
        self.enabled = text("未连接", "badge")
        head.addWidget(self.enabled)
        layout.addLayout(head)
        self.close_btn = button(" 闭合", "close", "blue", height=47, size=21)
        self.open_btn = button(" 张开", "open", "light", height=47, size=21)
        for b in (self.close_btn, self.open_btn):
            b.setStyleSheet("font-size:16px;")
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            b.setMaximumHeight(75)
        self.close_btn.clicked.connect(lambda: self.action("close"))
        self.open_btn.clicked.connect(lambda: self.action("open"))
        pair = row()
        pair.addWidget(self.close_btn, 1)
        pair.addWidget(self.open_btn, 1)
        layout.addLayout(pair, 2)
        self.stop_btn = button(" 停止夹爪    Esc", "stop", "red", height=40, size=19)
        self.stop_btn.clicked.connect(self.stop_now)
        self.stop_btn.setToolTip("发送停止指令并取消本次闭合保护，保持使能状态。")
        layout.addWidget(self.stop_btn)
        aux = row()
        self.power_btn = button("使能夹爪", "power", height=36)
        self.power_btn.clicked.connect(self.power)
        self.read_btn = button("刷新状态", "refresh", height=36)
        self.read_btn.clicked.connect(lambda: self.action("refresh"))
        aux.addWidget(self.power_btn, 1)
        aux.addWidget(self.read_btn, 1)
        layout.addLayout(aux)
        return panel

    def _summary(self):
        panel, layout = self._panel()
        head = heading("夹爪校准", "tune")
        self.source = text("待校准", "quiet")
        head.addWidget(self.source)
        layout.addLayout(head)
        self.calibrate_btn = button(" 校准夹爪", "tune", "blue", height=38)
        self.calibrate_btn.clicked.connect(self.start_calibration)
        self.calibrate_btn.setToolTip("连接后确认夹口已全开且空置。自动检测方向，复测开闭端点并保存。")
        layout.addWidget(self.calibrate_btn)
        self.cal_result = text("", "quiet")
        self.cal_result.setWordWrap(True)
        self.cal_result.hide()
        layout.addWidget(self.cal_result)
        self.values = []
        for name in ("张开 / 闭合电流", "运动转速", "闭合保护"):
            r = row()
            key = text(name, "quiet")
            val = text("—", "datum")
            r.addWidget(key)
            r.addStretch()
            r.addWidget(val)
            self.values.append(val)
            layout.addLayout(r)
        return panel

    def _meters(self):
        frame = QFrame()
        frame.setObjectName("card")
        layout = row(frame, 0)
        layout.setContentsMargins(2, 10, 2, 10)
        self.meters = []
        for i, (title, name, color) in enumerate([
            ("相电流", "wave", BLUE), ("母线电流", "amp", TEAL),
            ("母线电压", "volt", "#dd882a"), ("驱动到位", "status", "#7961d3")
        ]):
            if i:
                sep = divider(True)
                sep.setFixedHeight(42)
                layout.addWidget(sep)
            box = QVBoxLayout()
            box.setSpacing(3)
            first = row(spacing=5)
            first.addWidget(picture(name, color, 17))
            first.addWidget(text(title, "quiet"))
            first.setAlignment(Qt.AlignCenter)
            box.addLayout(first)
            value = text("—", "display")
            value.setAlignment(Qt.AlignCenter)
            self.meters.append(value)
            box.addWidget(value)
            layout.addLayout(box, 1)
        return frame

    def _plot(self):
        panel, layout = self._panel()
        head = heading("实时曲线", "chart")
        self.group = QButtonGroup(self)
        self.tabs = []
        for i, title in enumerate(("相电流", "位置")):
            btn = button(title, role="tab", height=30)
            btn.setCheckable(True)
            self.group.addButton(btn, i)
            head.addWidget(btn)
            self.tabs.append(btn)
            btn.clicked.connect(lambda _, m=i: self.set_chart(m))
        layout.addLayout(head)
        sub = row()
        self.measured = text()
        self.ref = text()
        self.ref.setStyleSheet("color:#aa650f; font-size:12px;")
        sub.addWidget(self.measured)
        sub.addWidget(self.ref)
        sub.addStretch()
        sub.addWidget(text("最近 10 秒", "quiet"))
        layout.addLayout(sub)
        self.chart = Chart()
        layout.addWidget(self.chart, 1)
        self.tabs[0].setChecked(True)
        self.set_chart(0)
        return panel

    def set_chart(self, mode):
        self.chart.mode = mode
        self.measured.setText("●  编码器位置 (°)" if mode else "●  实测相电流 (mA)")
        self.measured.setStyleSheet(f"color:{TEAL if mode else BLUE}; font-size:12px;")
        self.ref.setText("┄  驱动目标" if mode else "┄  指令限流")
        self.chart.update()

    def _footer(self):
        self.footer = QFrame()
        self.footer.setObjectName("footer")
        layout = row(self.footer)
        layout.setContentsMargins(23, 3, 22, 3)
        self.bottom = text()
        self.bottom.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bottom.setWordWrap(True)
        layout.addWidget(self.bottom, 1)
        self.count = text()
        self.count.setStyleSheet("font-size:13px;font-weight:bold;color:#a36008;")
        layout.addWidget(self.count)
        events = button(" 运行记录", "log", "link", height=30, size=17)
        events.clicked.connect(self.show_record)
        layout.addWidget(events)
        return self.footer

    def show_record(self):
        self.record.show()
        self.record.raise_()
        self.record.activateWindow()

    def _density(self, h):
        compact = h < 759
        tight = h < 685
        gap = 10 if compact else 16
        side = 14 if compact else 22
        self.top.setFixedHeight(54 if tight else 60 if compact else 69)
        self.footer.setMinimumHeight(38 if compact else 46)
        self.body.setContentsMargins(side, gap, side, gap)
        self.body.setSpacing(gap)
        self.left.setSpacing(gap)
        self.right.setSpacing(gap)
        for layout in self.cards:
            vertical = 9 if tight else 12 if compact else 17
            layout.setContentsMargins(14 if compact else 19, vertical, 14 if compact else 19, vertical)
            layout.setSpacing(5 if tight else 7 if compact else 10)

    def resizeEvent(self, e):
        if hasattr(self, "footer"):
            self._density(e.size().height())
        super().resizeEvent(e)

    def tell(self, kind, msg):
        color = dict(error=RED, warn=AMBER, good=TEAL).get(kind, MUTED)
        self.bottom.setStyleSheet(f"color:{color};font-size:13px;")
        if self.pending == "calibrate" and kind == "info":
            self.calibrate_btn.setText(msg + "   ·   Esc 停止")
        self.bottom.setText("●   " + msg)
        self.bottom.setToolTip(msg)
        self.log.appendPlainText(datetime.now().strftime("%H:%M:%S") + "    " + msg)
        self.log.moveCursor(QTextCursor.End)

    def scan_ports(self):
        if self.scan or self.session:
            return
        self.scan = PortScan(self)
        self.scan.found.connect(self.scanned)
        self.scan.finished.connect(self.scan_over)
        self.scan.start()
        self.sync()

    def scanned(self, items):
        if items is None:
            self.tell("warn", "未能扫描串口，请检查串口驱动后重试。")
            return
        self.ports.blockSignals(True)
        self.ports.clear()
        for port, desc in items:
            self.ports.addItem(port, port)
            self.ports.setItemData(self.ports.count()-1, desc, Qt.ToolTipRole)
        if not items:
            self.ports.addItem("未发现串口", "")
        idx = self.ports.findData(self.port)
        self.ports.setCurrentIndex(max(0, idx))
        self.ports.blockSignals(False)
        self._port_changed()

    def scan_over(self):
        self.scan.deleteLater()
        self.scan = None
        self.sync()
        if self.exiting:
            self.close()

    def rate_changed(self):
        if self.port:
            self.rates[self.port] = self.can_rate.currentData()

    def _port_changed(self):
        self.port = self.ports.currentData() or ""
        if self.port and self.port not in self.rates:
            saved = self.connection_settings().value("can_kbps", "500")
            self.rates[self.port] = next((r for r in (125,250,500,1000) if str(r)==str(saved)),500)
        self.can_rate.setCurrentIndex(self.can_rate.findData(self.rates.get(self.port, 500)))
        self.select_id(0)

    def profile_path(self):
        path = config_path(self.port)
        if self.address == 7:
            return path
        return path.with_name(f"{path.stem}_id{self.address}.json")

    def select_id(self, address):
        self.cal_result.hide()
        self.address = address
        self.id_tag.blockSignals(True)
        self.id_tag.setCurrentIndex(address)
        self.id_tag.blockSignals(False)
        self.calibrated = False
        self.profile = replace(example(), motor_id=address)
        if self.port:
            path = self.profile_path()
            if path.exists():
                try:
                    loaded = Profile.load(path)
                    if loaded.motor_id == self.profile.motor_id:
                        self.profile = loaded
                        self.calibrated = bool(address)
                except (OSError, ValueError, TypeError, OverflowError):
                    self.tell("warn", "此串口的配置无法读取，请进入参数设置重新核对并保存。")
            if address and not self.calibrated:
                draft = config_path(self.port)
                draft = draft.with_name(f"{draft.stem}_id0.json")
                if draft.exists():
                    try:
                        self.profile = replace(Profile.load(draft), motor_id=address)
                    except (OSError, ValueError, TypeError, OverflowError):
                        self.tell("warn", "自动模式参数无法读取，请重新核对。")
        self._summary_values()
        self.sync()

    def _summary_values(self):
        cfg = self.profile.position_settings
        for obj, val in zip(self.values, (f"{cfg.open_ma} / {cfg.close_ma} mA",
                                         f"{cfg.speed_rpm:g} rpm", f"{self.profile.close_timeout_s:g} s")):
            obj.setText(val)
        title = "已保存" if self.calibrated else "待校准"
        if not self.address:
            title = "自动模式"
        self.source.setText(title)
        self.source.setStyleSheet("color:" + (TEAL if self.calibrated else AMBER) + ";font-size:12px;")
        self.source.setToolTip(f"全开 {cfg.open_deg}°   全闭 {cfg.closed_deg}°   指令方向 {cfg.direction:+d}")
        self.monitor.display(self.latest, cfg, self.calibrated, self.connected)

    def edit(self):
        if self.editor:
            self.editor.raise_()
            self.editor.activateWindow()
            return
        if not self.port:
            self.tell("warn", "请先插入桥接板并选择对应串口。")
            return
        window = Editor(self, self.port, self.profile, self.profile_path(), self.connected)
        self.editor = window
        if self.latest and self.latest["valid"]:
            window.set_position(self.latest["state"]["position_deg"])
        window.applied.connect(self.applied)
        window.finished.connect(self.editor_done)
        window.show()
        self.sync()

    def applied(self, profile):
        self.profile, self.calibrated = profile, bool(self.address)
        if not self.address:
            self._summary_values()
            self.tell("good", "自动模式参数已保存。连接时优先使用对应电机已保存的参数。")
            return
        if self.session:
            self.session.submit("profile", profile)
        self._summary_values()
        self.tell("good", "参数已保存，下次动作使用新值。当前保护计时与自动张开参数保持不变。"
                  if self.deadline else "参数已保存，下次动作使用新值。")

    def editor_done(self):
        self.editor.deleteLater()
        self.editor = None
        self.sync()

    def sync(self):
        running = self.session is not None
        online = self.connected and not self.leaving
        busy = running and not online
        editable = bool(self.port and not busy and not self.scan and not self.pending)
        self.settings.setEnabled(editable)
        self.calibrate_btn.setEnabled(bool(online and self.latest and self.latest["valid"] and not self.pending and not self.command and not self.deadline and not self.editor))
        free = not running and not self.scan and not self.editor
        self.rescan.setEnabled(free)
        self.ports.setEnabled(free)
        self.can_rate.setEnabled(free)
        self.id_tag.setEnabled(free)
        self.change_btn.setEnabled(bool(free and self.port))
        self.connect_btn.setEnabled(bool(running or (self.port and free)) and not self.leaving)
        self.connect_btn.setText(" 正在断开…" if self.leaving else " 断开连接" if online else
                                 " 取消连接" if running else " 连接夹爪")
        self.connect_btn.setProperty("role", "light" if running else "blue")
        self.connect_btn.setIcon(icon("plug" if running else "link", BLUE if running else "white", 18))
        self.connect_btn.style().unpolish(self.connect_btn)
        self.connect_btn.style().polish(self.connect_btn)
        ok = online and self.latest and self.latest["valid"]
        status = ("正在断开" if self.leaving else self.port+"  已连接" if ok else
                  "反馈中断" if online else "连接中…" if running else "未连接")
        self.online.setText("●  " + status)
        self.online.setStyleSheet("font-size:13px;color:" + ("#64e2c2" if ok else "#ffca84" if online else "#bacbdf"))
        can = bool(ok and not self.pending and not self.editor)
        self.close_btn.setEnabled(can and self.command != "close")
        self.open_btn.setEnabled(can and self.command not in ("open", "auto"))
        self.stop_btn.setEnabled(online and self.pending != "stop")
        self.read_btn.setEnabled(online and not self.pending)
        self.power_btn.setEnabled(can)
        enabled = self.latest["state"]["enabled"] if ok else None
        self.power_btn.setText("解除使能" if enabled else "使能夹爪")
        self.enabled.setText("已使能" if enabled else "未使能" if enabled is False else "待反馈" if running else "未连接")
        self.enabled.setStyleSheet("background:#daf7ee;color:#00785f;" if enabled else "")
        self.close_btn.setToolTip("限流闭合，收到应答后开始保护计时。")
        self.open_btn.setToolTip("限流张开，收到应答后取消闭合计时。")
        self.power_btn.setToolTip("解除使能后将失去保持力。" if enabled else "原位使能夹爪。")

    def change_id(self):
        if not self.address:
            self.address_job(for_change=True)
            return
        target, ok = QInputDialog.getInt(self, "修改电机 ID", f"当前 ID {self.address}，新 ID", self.address, 1, 255)
        if not ok or target == self.address:
            return
        if QMessageBox.question(self, "写入电机地址",
                f"请确认总线上只接了目标夹爪且电机已停止。\n将 {self.port} 的 ID {self.address} 永久改为 {target}？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
            self.address_job(target)

    def address_job(self, target=0, for_change=False):
        self.scan = job = AddressJob(self.port, self.profile, target, self)
        job.for_change = for_change
        if not target and not for_change:
            saved = self.connection_settings().value(f"last_id_{job.rate}", "")
            job.preferred = next((i for i in range(1, 21) if str(i)==str(saved)), None)
        job.progress.connect(self.search_progress)
        job.finished.connect(self.address_done)
        self.sync()
        self.connect_btn.setEnabled(not target)
        self.connect_btn.setText("正在修改 ID…" if target else "取消搜索")
        self.tell("info", "正在检查新旧地址…" if target else "正在搜索在线电机，只读取状态和位置。")
        job.start()

    def search_progress(self, address):
        if self.sender() is self.scan:
            self.connect_btn.setText(f"取消搜索   ID {address}")

    def address_done(self):
        job = self.scan
        cancelled = job.isInterruptionRequested() or getattr(job, "cancelled", False)
        self.scan = None
        job.deleteLater()
        self.sync()
        if self.exiting:
            self.close()
            return
        if cancelled:
            self.tell("info", "已取消搜索。")
            return
        if job.error or not job.ids:
            self.tell("error", job.error or "ID 1–20 未发现电机。其他地址请手动选择。")
            return
        selected = job.ids[0]
        if len(job.ids)>1:
            item, ok = QInputDialog.getItem(self, "选择夹爪", "检测到多台电机，请选择夹爪 ID",
                                            [str(i) for i in job.ids], 0, False)
            if not ok:
                return
            selected = int(item)
        self.select_id(selected)
        if job.for_change:
            self.change_id()
            return
        if job.target:
            self.calibrated = False
            self.profile = replace(job.profile, motor_id=selected)
            self._summary_values()
            self.tell("good", f"已确认新 ID {selected}。请核对并保存该地址的参数。")
        else:
            self.toggle()

    def toggle(self):
        if isinstance(self.scan, AddressJob):
            if not self.scan.target:
                self.scan.cancelled = True
                self.scan.requestInterruption()
            return
        if not self.session and self.port and not self.address:
            self.address_job()
            return
        if self.session:
            self.request_leave()
        elif self.port:
            self.chart.clear()
            self.latest = self.limit = self.pending = self.command = None
            self.tell("info", f"正在连接 {self.port}，查询桥接板与夹爪状态…")
            session = self.session = Session(self.port, self.profile, self)
            session.connected.connect(self.ready)
            session.measured.connect(self.store_calibration)
            session.finished.connect(self.ended)
            session.feedback.connect(self.feedback)
            session.notice.connect(self.tell)
            session.reply.connect(self.replied)
            session.protection.connect(self.set_deadline)
            session.tracking.connect(self.tracking)
            session.disconnect_failed.connect(self.leave_failed)
            self.sync()
            session.start()

    def connection_settings(self):
        return QSettings(str(config_path(self.port).with_suffix(".ini")), QSettings.IniFormat)

    def ready(self):
        if self.leaving:
            return
        self.connected = True
        settings = self.connection_settings()
        settings.setValue("can_kbps", self.can_rate.currentData())
        settings.setValue(f"last_id_{self.can_rate.currentData()}", self.address)
        settings.sync()
        self.sync()
        self.tell("good", "已连接，已收到夹爪反馈。" if self.calibrated else
                  "已连接。确认夹爪已全开、空置后，点击「校准夹爪」。")

    def feedback(self, data):
        prior = self.latest
        self.latest = data
        state = data["state"]
        if self.editor:
            self.editor.set_position(state["position_deg"] if data["valid"] else None)
        self.monitor.display(data, data.get("settings", self.profile.position_settings),
                             self.calibrated, self.connected)
        self.chart.add(data, self.limit)
        values = data["readings"]
        mv = values.get("bus_mv")
        for label, value, unit, digits in zip(self.meters[:3], [values.get("phase_ma"), values.get("bus_ma"),
                                                               mv/1000 if mv is not None else None],
                                               ("mA", "mA", "V"), (0, 0, 2)):
            label.setTextFormat(Qt.RichText)
            label.setText(number(value, "", digits) + f' <span style="font-size:12px;color:#647994">{unit}</span>')
        fault = state["stalled"] or state["stall_protection"]
        name, color = (("堵转", RED) if fault else ("—", MUTED) if not data["valid"] else
                       ("已到位", TEAL) if state["in_position"] else ("未到位", AMBER))
        self.meters[3].setStyleSheet(f"color:{color};font:bold 17px 'Microsoft YaHei UI';")
        self.meters[3].setText(name)
        if fault and not (prior and (prior["state"]["stalled"] or prior["state"]["stall_protection"])):
            self.tell("error", "驱动报告堵转，请停止并检查夹爪和夹持物。")
        if (not prior or prior["valid"] != data["valid"] or
                prior["state"]["enabled"] != state["enabled"]):
            self.sync()

    def start_calibration(self):
        if not self.calibrate_btn.isEnabled():
            return
        dialog = CalibrationDialog(self, self.port, self.address)
        try:
            if dialog.exec_() != QDialog.Accepted:
                return
        finally:
            dialog.deleteLater()
        if self.calibrate_btn.isEnabled() and self.connected:
            self.pending = "calibrate"
            self.cal_result.hide()
            self.source.setText("校准中")
            self.calibrate_btn.setText("正在检查夹爪…")
            self.sync()
            self.session.submit("calibrate", self.profile)

    def store_calibration(self, profile):
        if self.pending != "calibrate" or self.leaving or self.sender() is not self.session:
            return
        if profile.motor_id != self.address:
            self.replied("calibrate", False, "设备已变化，未保存。")
            return
        try:
            profile.save(self.profile_path())
        except (OSError,ValueError):
            self.replied("calibrate", False, "校准结果未能保存，请检查配置目录权限。")
            return
        self.applied(profile)
        cfg = profile.position_settings
        self.replied("calibrate", True, f"校准完成并保存 · 全开 {cfg.open_deg:g}°  全闭 {cfg.closed_deg:g}°")

    def action(self, cmd):
        if not self.session or not self.connected or self.leaving:
            return
        if cmd in ("open", "close") and not self.calibrated:
            self.tell("warn", "请先在全开、空置状态下点击「校准夹爪」。")
            return
        self.pending = cmd
        self.session.submit(cmd, self.profile if cmd in ("open", "close") else None)
        self.sync()

    def power(self):
        if self.latest and self.latest["state"]["enabled"]:
            self.action("disable")
        else:
            self.action("enable")

    def stop_now(self):
        if self.connected and not self.leaving and self.pending != "stop":
            if self.pending == "calibrate":
                self.source.setText("正在停止")
            self.action("stop")
            self.tell("info", "正在发送停止指令…")

    def replied(self, cmd, ok, msg):
        if cmd == "stop" and self.source.text() == "正在停止":
            self.source.setText("已取消" if ok else "停止未确认")
        if cmd == "calibrate":
            self.source.setText("已校准" if ok else "未完成")
            self.cal_result.setText(msg)
            self.cal_result.setStyleSheet("color:" + (TEAL if ok else RED))
            self.cal_result.show()
        if cmd in ("calibrate", "stop"):
            self.calibrate_btn.setText(" 校准夹爪")
        if self.pending == cmd:
            self.pending = None
        if ok and cmd in ("open", "close"):
            cfg = self.profile.position_settings
            self.limit = cfg.open_ma if cmd == "open" else cfg.close_ma
            self.command = cmd
        elif ok and cmd in ("stop", "disable"):
            self.command = self.limit = None
        elif not ok and cmd in ("open", "close"):
            self.command = self.limit = None
        self.tell("info" if ok else "error", msg)
        self.sync()

    def tracking(self, cmd, limit):
        self.command = cmd if cmd in ("close", "open", "auto") else None
        if cmd:
            self.limit = limit
        self.sync()

    def set_deadline(self, value):
        self.deadline = value
        if value:
            self.timer.start()
        else:
            self.timer.stop()
        self.countdown()

    def countdown(self):
        if self.deadline is None:
            self.count.clear()
        else:
            left = max(0, ceil(self.deadline-monotonic()))
            self.count.setText(f"自动张开  {left//60:02d}:{left%60:02d}" if left else "正在核对保护动作")

    def request_leave(self):
        if self.leaving:
            return
        if self.editor:
            self.editor.reject()
        if self.deadline or self.command or self.pending in ("open", "close", "calibrate"):
            choice = QMessageBox.question(self, "断开夹爪",
                "断开前将发送停止指令，取消本次保护计时，保留使能状态。确认继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if choice != QMessageBox.Yes:
                self.exiting = False
                return
        self.leaving = True
        self.session.submit("quit")
        self.sync()

    def leave_failed(self, reason):
        self.tell("error", "无法确认停止，请检查夹爪。 " + reason)
        choice = QMessageBox.question(self, "停止未确认",
            "未收到停止应答。强制断开会取消保护计时，无法保证夹爪停止或自动张开。仍要断开吗？",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
        if choice == QMessageBox.Yes:
            self.session.submit("force")
        else:
            self.exiting = self.leaving = False
            self.pending = None
            self.sync()

    def ended(self):
        self._summary_values()
        self.calibrate_btn.setText(" 校准夹爪")
        if self.editor:
            self.editor.reject()
        if self.leaving:
            self.tell("info", "串口已释放。")
        self.session.deleteLater()
        self.session = self.latest = self.pending = self.command = self.limit = None
        self.leaving = self.connected = False
        self.set_deadline(None)
        self.chart.clear()
        self.monitor.display(None, self.profile.position_settings, self.calibrated, False)
        for meter in self.meters:
            meter.setText("—")
        self.sync()
        if self.exiting:
            self.close()

    def closeEvent(self, event):
        self.exiting = True
        if self.session or self.scan:
            event.ignore()
            if isinstance(self.scan, AddressJob):
                self.scan.requestInterruption()
            if self.session:
                self.request_leave()
        else:
            event.accept()
