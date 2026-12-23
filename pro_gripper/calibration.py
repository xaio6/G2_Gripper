"""从用户确认的空载全开起点，使用 ZDT 电流模式测量往返行程。"""
import struct
import time
from dataclasses import replace
from .gripper_sdk import FEEDBACK_INTERVAL_S, DEFAULT_CURRENT_MA
from ._ucp import READ_REALTIME_POSITION, READ_PHASE_CURRENT

# 与 MarkPro 原版电流模式相同的斜率、单次张开通电时长上界。
SLOPE = 1000
DRIVE_S = 1.0


def measure(dev, cfg, cancelled, progress):
    motor = dev._motor
    eps = dev._POSITION_STATE_EPSILON_DEG

    def check():
        if cancelled():
            raise RuntimeError("已取消校准，原参数未修改。")

    def read(op):
        check()
        result = motor.request(op, timeout_ms=round(FEEDBACK_INTERVAL_S*1000))
        if result.status:
            raise RuntimeError("校准反馈中断。请检查夹爪供电和通信。")
        return result.data

    def position():
        return motor.parse_position(read(READ_REALTIME_POSITION))

    def drive(sign, limit, label, opening):
        check()
        progress(label)
        motor.stop()
        time.sleep(0.02 if opening else 0.03)
        check()
        dev._enable_with_retry()
        if not motor.get_motor_status()["enabled"]:
            raise RuntimeError("未确认电机已使能，已取消校准。")
        time.sleep(0.02 if opening else 0.05)
        check()
        # 校准不超过各自的用户限流及原版默认电流。
        current = min(limit, DEFAULT_CURRENT_MA)
        payload = struct.pack("<hHB", sign*current, SLOPE, 0)
        def send():
            check()
            reply = motor.request(0x11, payload, timeout_ms=round(FEEDBACK_INTERVAL_S*1000))
            # UCP 0x11 returns status only after the bridge checks F5.
            # 0x14 motion replies separately require a DATA byte of 02.
            if reply.status == 3:
                raise RuntimeError("电流指令超时，请检查供电和 CAN 连接。")
            if reply.status or reply.data not in (b"", b"\x02"):
                raise RuntimeError("电机未接受电流指令，请检查使能和保护状态。")
        samples = []
        start = time.monotonic()
        try:
            send()
            if opening:
                time.sleep(FEEDBACK_INTERVAL_S)
                send()
            while time.monotonic()-start < DRIVE_S:
                check()
                time.sleep(FEEDBACK_INTERVAL_S)
                angle = position()
                raw = read(READ_PHASE_CURRENT)
                if len(raw)!=2:
                    raise RuntimeError("相电流反馈异常。")
                phase = int.from_bytes(raw, "big")
                samples.append((angle, phase))
                # 等电流爬升，连续三个位置点（两段位移）稳定且有负载才停。
                if len(samples)>=3 and time.monotonic()-start>=current/SLOPE:
                    window = samples[-3:]
                    angles = [x for x,_ in window]
                    if max(angles)-min(angles)<=eps and all(i>0 for _,i in window):
                        return angle
            raise RuntimeError("原版单次通电时间内未检测到稳定端点，未采用中途位置。")
        finally:
            motor.stop()

    dev.check_support()
    check()
    flags = motor.get_motor_status()
    if flags["stalled"] or flags["stall_protection"]:
        raise RuntimeError("夹爪已有堵转或保护状态，请先排除卡阻。")
    initial = position()
    time.sleep(FEEDBACK_INTERVAL_S)
    if abs(position()-initial)>eps:
        raise RuntimeError("夹爪仍在运动，请静止后校准。")
    try:
        sign = 1
        closed = drive(sign,cfg.close_ma,"1/4   探测闭合方向",False)
        # 用一个反馈周期内的正常运动距离排除限位处的弹性微动。
        slack = max(eps, min(cfg.speed_rpm,180)*6*FEEDBACK_INTERVAL_S)
        if abs(closed-initial)<=slack:
            sign = -1
            closed = drive(sign,cfg.close_ma,"1/4   反向探测",False)
        travel = closed-initial
        if abs(travel)<=slack:
            raise RuntimeError("两个方向都没有明显位移，请检查夹口和电机。")
        opened = drive(-sign,cfg.open_ma,"2/4   测量全开位置",True)
        if abs(opened-initial)>slack:
            raise RuntimeError("未回到全开起点，请确认夹口已全开且空置。")
        closed2 = drive(sign,cfg.close_ma,"3/4   复测闭合端点",False)
        opened2 = drive(-sign,cfg.open_ma,"4/4   复测张开端点",True)
        check()
        # 两次行程的端点偏差必须小于起点机械回差或编码器容差。
        tolerance = max(eps, abs(opened-initial))
        if (abs(closed2-closed)>tolerance or abs(opened2-opened)>tolerance
                or abs(opened2-initial)>slack or abs(closed2-opened2)<=slack
                or travel*(closed2-opened2)<=0):
            raise RuntimeError("两次实测行程不一致，请检查是否卡滞。")
        # 取两次都能到达的内侧边界。指令符号与编码器符号分别推导。
        near, far = (max,min) if travel>0 else (min,max)
        result = replace(cfg,open_deg=near(opened,opened2),closed_deg=far(closed,closed2),
                         direction=sign if travel>0 else -sign)
        if not flags["enabled"]:
            motor.disable()
        return result
    except Exception:
        try:
            motor.stop()
            if not flags["enabled"]:
                motor.disable()
        except (RuntimeError,OSError):
            dev._safe_motor_disable()
            raise RuntimeError("未确认停止，请立即切断夹爪动力并检查通信。")
        raise
