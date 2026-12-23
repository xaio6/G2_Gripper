"""Mark-Pro 夹爪命令行示例。执行 python demo.py --help 查看命令。"""

import argparse
import math
import sys
import threading
import time

try:
    from serial.tools import list_ports
    from pro_gripper import ZDTGripperSDK
    from pro_gripper.gripper_sdk import FEEDBACK_INTERVAL_S
except ImportError as exc:
    if exc.name and exc.name.split(".")[0] == "serial":
        raise SystemExit("未找到 pyserial，请先执行 python -m pip install -r requirements.txt") from None
    raise


def show_status(gripper):
    # 分开检查桥接板与电机，便于区分串口协议问题和 CAN 侧设备问题。
    supported = True
    try:
        gripper.check_support()
        print("桥接板支持限流位置控制。")
    except (RuntimeError, TimeoutError) as exc:
        supported = False
        print(exc)
    state = gripper.read_physical_state()
    position = state["position_deg"]
    if position is None:
        raise RuntimeError("未读到夹爪位置，请检查所选电机的 ID、供电和 CAN 连接。")
    print(f"编码器位置 {position:.1f}°")
    if gripper.get_position_settings() is not None:
        print({"open": "位于全开端点", "closed": "位于全闭端点",
               "unknown": "未确认到达端点"}[state["state"]])
    for key, label in (("enabled", "使能"), ("in_position", "驱动到位"),
                       ("stalled", "堵转"), ("stall_protection", "堵转保护")):
        print(label, {True: "是", False: "否", None: "未读到"}[state[key]])
    readings = gripper.read_electrical_parameters()
    for key, label, unit in (("phase_ma", "相电流", "mA"), ("bus_ma", "母线电流", "mA"),
                             ("bus_mv", "母线电压", "mV")):
        print(label, f"{readings[key]} {unit}" if key in readings else "未读到")
    return 0 if supported and state["raw_flags"] is not None else 1


def wait_for_release(expired, duration=None):
    """等待保护回调或指定的保持时间，按反馈周期让主线程处理 Ctrl+C。"""
    until = None if duration is None else time.monotonic() + duration
    while not expired.is_set():
        delay = FEEDBACK_INTERVAL_S
        if until is not None:
            delay = min(delay, until - time.monotonic())
            if delay <= 0:
                break
        expired.wait(delay)


def run_motion(gripper, action, hold):
    settings = gripper.get_position_settings()
    print(f"全开 {settings.open_deg}° / {settings.open_ma} mA，"
          f"全闭 {settings.closed_deg}° / {settings.close_ma} mA，"
          f"速度 {settings.speed_rpm} rpm，方向 {settings.direction:+d}")
    if action == "open":
        gripper.open(position_settings=settings)
        if gripper.position_warning:
            print(gripper.position_warning)
        print("编码器已确认张开到位。")
        return 0

    expired = threading.Event()
    result = []

    def on_timeout(ok, error):
        result.append((ok, error))
        expired.set()

    gripper.set_close_timeout_callback(on_timeout)
    gripper.clamp(position_settings=settings)
    if gripper.position_warning:
        print(gripper.position_warning)
    try:
        print(f"夹爪已应答闭合指令。保护计时 {gripper.close_timeout_s:g} 秒，按 Ctrl+C 可停止。")
        reached = gripper.observe_endpoint(settings, closed=True, interrupted=expired.is_set)
        if reached:
            print("编码器已确认全闭到位。")
        else:
            print("未确认到达全闭端点，尚未确认是否夹到。")
        if action == "close":
            print("等待保护计时到期自动张开。")
            wait_for_release(expired)
        elif hold:
            wait_for_release(expired, hold)

        if not gripper.release_if_clamped():
            # 自动张开已先于手动张开执行，不能把发送应答当成到位。
            wait_for_release(expired)
            ok, error = result[0]
            if not ok:
                raise RuntimeError(error)
            if not gripper.observe_endpoint(settings, closed=False):
                raise RuntimeError("未确认自动张开到位，请检查夹爪。")
        print("编码器已确认张开到位。")
        return 0 if reached else 1
    except Exception:
        # 闭合已被接受，反馈异常时不能直接丢弃串口和保护计时器。
        try:
            gripper.stop()
        except (OSError, RuntimeError):
            print("停止指令未得到确认，请立即检查夹爪和连接。", file=sys.stderr)
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(description="Mark-Pro 夹爪限流位置控制。先用 ports 和 status 检查连接。")
    parser.add_argument("action", choices=("ports", "status", "open", "close", "cycle", "stop", "enable", "disable"),
                        help="列出串口、读取状态、张开、闭合至保护时间、闭合再张开、停止、使能或解除使能")
    parser.add_argument("--port", help="桥接板串口，例如 COM5")
    parser.add_argument("--config", help="本机的 JSON 配置文件，执行开闭时需要")
    parser.add_argument("--hold", type=float, help="cycle 的闭合观察结束后等待几秒再张开，默认立即张开")
    args = parser.parse_args(argv)
    if args.hold is not None and (args.action != "cycle" or not math.isfinite(args.hold) or args.hold < 0):
        parser.error("--hold 仅适用于 cycle，请填写非负秒数。")
    if args.action == "ports":
        ports = list(list_ports.comports())
        for port in ports:
            print(port.device, port.description)
        if not ports:
            print("未发现串口，请检查 USB 连接和驱动。")
        return 0
    if not args.port:
        parser.error("请用 --port 指定桥接板串口，例如 --port COM5。")
    if args.action in ("open", "close", "cycle") and not args.config:
        parser.error("开闭前请先核对行程和方向，再用 --config 指定配置文件。")
    sdk = (ZDTGripperSDK.from_config(args.port, args.config)
           if args.config else ZDTGripperSDK(port=args.port))
    with sdk:
        if args.action == "status":
            return show_status(sdk)
        if args.action == "stop":
            sdk.stop()
            print("夹爪已应答停止指令，使能状态保持不变。")
        elif args.action == "disable":
            sdk.disable()
            print("夹爪已应答解除使能指令。")
        else:
            try:
                if args.action == "enable":
                    sdk.enable_idle()
                    print("夹爪已确认使能。")
                else:
                    return run_motion(sdk, args.action, args.hold)
            except KeyboardInterrupt:
                sdk.stop()
                print("已中断，夹爪已应答停止指令。")
                return 130
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, TimeoutError) as error:
        sys.exit(str(error))
    except OSError:
        sys.exit("串口通信中断，请检查连接和夹爪实际状态，再重新读取状态。")
    except KeyboardInterrupt:
        sys.exit("操作已中断。")
