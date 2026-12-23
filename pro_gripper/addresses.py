"""独占串口的地址发现和设置。发现阶段只读，绝不向广播地址发命令。"""
from ._ucp import GripperMotor, READ_MOTOR_STATUS, READ_REALTIME_POSITION
from .gripper_sdk import FEEDBACK_INTERVAL_S


def _present(link, address, timeout=300, errors=None):
    link.motor_id = address
    reply = link.request(READ_MOTOR_STATUS, timeout_ms=timeout)
    if reply.status == 3 and reply.err_code == 0x3002:
        diag = reply.diag
        if errors is not None and len(diag) >= 8 and diag[0] == 1:
            errors.append((diag[2], int.from_bytes(diag[4:8], "little")))
        return False
    if reply.status or not reply.data:
        raise RuntimeError(f"ID {address} 状态应答异常，无法判定地址是否可用。")
    link.get_position()
    return True


def discover_ids(port, baudrate=115200, *, preferred=None, can_kbps=None, cancelled=lambda: False, progress=lambda i: None):
    """搜索 1–20。上次已确认的地址在线时直接返回，否则列出全部响应地址。"""
    link = GripperMotor(port, baudrate, 1)
    link.connect()
    try:
        if can_kbps is not None:
            link.configure_can(can_kbps)
        found, errors = [], []
        addresses = list(range(1, 21))
        if type(preferred) is int and preferred in addresses:
            addresses.remove(preferred)
            addresses.insert(0, preferred)
        for address in addresses:
            if cancelled():
                raise InterruptedError("已取消搜索。")
            progress(address)
            # 每个候选地址使用一个正常反馈周期，串口等待由 UCP 独立管理。
            if _present(link, address, round(FEEDBACK_INTERVAL_S * 1000), errors):
                if address == preferred:
                    return [address]
                found.append(address)
        if not found and errors and (errors[-1][0] >= 128 or errors[-1][1] > errors[0][1]):
            raise RuntimeError("桥接板在线，CAN 发送异常。检查夹爪供电、CAN-H/L 和所选 CAN 速率是否与电机一致。")
        return found
    finally:
        link.disconnect()


def change_id(port, old_id, new_id, baudrate=115200, *, can_kbps=None):
    """仅在单独连接目标电机时调用。写入一次，确认新地址可读且旧地址离线。"""
    link = GripperMotor(port, baudrate, old_id)
    if type(new_id) is not int or not 1 <= new_id <= 255 or new_id == old_id:
        raise ValueError("请填写不同的新 ID（1–255）。")
    link.connect()
    try:
        if can_kbps is not None:
            link.configure_can(can_kbps)
        if _present(link, new_id):
            raise ValueError(f"ID {new_id} 已被占用，未写入。")
        if not _present(link, old_id):
            raise RuntimeError(f"ID {old_id} 未响应，未写入。")
        try:
            ack = link.request(0x52, bytes((1, new_id)))
            # 部分驱动会从新地址返回应答，桥接板在旧地址等待时可能超时。
            if ack.status not in (0, 3) or (not ack.status and ack.data != b"\x02"):
                raise RuntimeError("电机未确认修改。")
            if not _present(link, new_id) or _present(link, old_id):
                raise RuntimeError("地址复查未通过。")
        except (OSError, RuntimeError) as exc:
            raise RuntimeError("未能确认修改结果，请重新自动搜索，勿重复写入。") from exc
        return new_id
    finally:
        link.disconnect()
