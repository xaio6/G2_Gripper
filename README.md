# Mark-Pro 夹爪限流位置控制 SDK

这个 Python 源码包可以独立控制一个 Mark-Pro 夹爪。解压后即可查看、修改和集成源码，无需安装整套机械臂上位机。支持分别设置张开和闭合的电流上限、位置端点、方向、转速及闭合保护时间。

## 1. 先检查连接

首次使用请先看《使用说明.md》中的「一键校准」。在全开、空置状态下点击「校准夹爪」，两次行程一致后自动保存。SDK 的 `calibrate(confirmed_open=True)` 只返回测量结果，调用程序负责保存。校准会实际驱动电机，不能在未确认夹爪、起点和周边环境时调用。

**CAN 速率**　控制台在设备连接区切换。SDK 示例为 `discover_ids("COM160", can_kbps=1000)`，也可在 SDK 连接后、运动前调用 `gripper.configure_can(1000)`。支持 125、250、500、1000 kbit/s。桥接板 v2.4.0 固定 500，切换需要 v2.4.1。请勿在机械臂或同总线其他设备运动时切换。

可用 `from pro_gripper import discover_ids, change_id` 导入地址工具。`discover_ids("COM160")` 只读搜索在线电机。确认只接目标夹爪、停止运动并关闭占用串口的程序后，`change_id("COM160", 12, 15)` 将 ID 12 写为 15 并复查两个地址。地址写入与 SDK 选择通信对象是独立操作。

准备好 Python 和桥接板串口驱动。本包在 Windows、Python 3.12、pyserial 3.5 环境中做过离线测试。硬件需要支持 UCP 0x14 的 Mark-Pro 串口桥接板，以及支持 0xCB 限流位置控制的 ZDT 夹爪驱动，电机 ID 可选 1–255。先关闭正在使用同一串口的其他程序。

在包含 `demo.py` 的目录打开终端，运行以下命令。

```powershell
python -m pip install -r requirements.txt
python demo.py ports
```

假设列出的桥接板串口为 `COM5`，用下面的命令查询。后文的 `COM5` 都要换成实际端口。

```powershell
python demo.py status --port COM5
```

这一步查询桥接板能力、编码器位置、驱动状态、相电流、母线电流和电压，不使能夹爪，也不发送开闭指令。请分别确认桥接板支持限流位置控制、夹爪能返回实时位置。个别电气读数缺失时显示“未读到”。

## 2. 给自己的夹爪配参数

复制 `gripper.example.json`，将副本命名为 `gripper.json`。用文本编辑器修改副本，保留原文件方便恢复和做离线测试。每个夹爪可用独立的文件名。配置在调用时读取，串口单独指定。

**示例端点来自一只已标定的 Mark-Pro S1 夹爪。** 更换夹爪、改变编码器零点或安装方向后，请使用对应设备的标定记录。可在已知全开或全闭时用 `status` 核对实际读数。只有一个端点时不能据此推出另一端。没有标定记录时，先向设备提供方确认端点和方向。

| 字段 | 示例值 | 如何填写 |
| --- | ---: | --- |
| `baudrate` | 115200 | 对应桥接板的串口波特率 |
| `motor_id` | 7 | 示例地址，按设备实际 ID 修改（1–255） |
| `close_timeout_s` | 360 | 收到闭合应答后开始计时，单位秒，填正数。到期自动下发张开指令 |
| `open_deg` | -11.5 | 全开时的编码器角度，单位 °，保留正负号 |
| `closed_deg` | 1920.4 | 全闭时的编码器角度，单位 °，可以小于全开角度 |
| `speed_rpm` | 180 | 电机转速，0.1 至 3000 rpm，最多一位小数 |
| `direction` | 1 | 位置指令与编码器同向填 1，反向填 -1。端点始终填写编码器原始读数 |
| `open_ma` | 500 | 张开电流上限，1 至 2000 mA 的整数 |
| `close_ma` | 500 | 闭合电流上限，1 至 2000 mA 的整数 |
| `control_mode` | "position" | 保持限流位置模式。桥接板不支持时会报告错误，不切换到普通电流控制 |

角度最多一位小数，表示电机累计旋转角度，不能换成夹口宽度或截为一圈内的角度。表中速度与电流范围是指令可接受的范围，具体设备请依据其额定参数设置。例如，仅把 `open_ma` 改为 450 并保留 `close_ma` 为 500，张开时的电流上限为 450 mA，闭合仍为 500 mA。实际相电流取决于负载，可能低于设定上限。

## 3. 执行一次开闭

首次空载试用时请让手和物品离开夹口，确认端点、方向和行程无误。第一条只读状态并按配置判断端点。第二条**会让夹爪闭合再张开**。

```powershell
python demo.py status --port COM5 --config gripper.json
python demo.py cycle --port COM5 --config gripper.json --hold 1
```

`cycle` 会观察闭合位置，观察结束后等待指定秒数再张开。省略 `--hold` 时立即转入张开步骤。如果保护时间先到，会提前张开。即使闭合因受阻而未到端点，`cycle` 仍会尝试张开，并报告闭合未确认。

| 操作 | 命令 |
| --- | --- |
| 张开并核对端点 | `python demo.py open --port COM5 --config gripper.json` |
| 闭合，等保护时间到后自动张开 | `python demo.py close --port COM5 --config gripper.json` |
| 停止运动，保持使能状态 | `python demo.py stop --port COM5` |
| 原位重新使能并检查反馈 | `python demo.py enable --port COM5` |
| 解除使能，夹爪失去保持力 | `python demo.py disable --port COM5` |

运行中的示例占用串口。按 **Ctrl+C** 会尝试停止并退出，收到停止应答后取消本次闭合计时。停止不会主动张开或解除使能。若需要松开，请确认停止结果并在串口释放后执行 `open`。若未确认停止，立即核对设备状态。

**闭合保护由运行中的 Python 进程执行。** 保持程序和串口连接，避免直接关窗口、拔线或强制结束进程。断开连接会取消本机计时，无法保证夹爪自动张开。

## 4. 在自己的 Python 项目中使用

把整个 `pro_gripper` 文件夹复制到程序入口文件旁，安装 `pyserial`，并准备已核对的 `gripper.json`。下面的例子从脚本所在目录读取配置。

```python
from pathlib import Path
from pro_gripper import ZDTGripperSDK

config = Path(__file__).with_name("gripper.json")
with ZDTGripperSDK.from_config("COM5", config) as gripper:
    gripper.check_support()
    print("当前角度", gripper.read_position())
    print("电气读数", gripper.read_electrical_parameters())
    print("端点状态", gripper.read_physical_state()["state"])
```

需要主动开闭时，在同一 `with` 块内调用下列代码。它会复用该次配置中的行程和电流。

```python
    settings = gripper.get_position_settings()
    gripper.clamp()
    try:
        reached = gripper.observe_endpoint(settings, closed=True)
        print("已到全闭端点" if reached else "未确认到达全闭端点")
    finally:
        gripper.release_if_clamped()
```

- `clamp()` 和 `close()` 都是闭合。函数返回表示驱动已应答。判断实际位置请用 `observe_endpoint` 或 `read_physical_state`。全闭到位只描述编码器位置，尚未确认是否夹到物体。
- `open()` 默认等待编码器确认。使用 `open(wait_for_endpoint=False)` 时只等待指令应答。用 `open(current_ma=450)` 可临时改变这一次的限流值，不会改写配置文件。
- `release_if_clamped()` 在本次闭合保护计时仍有效时提前张开并核对端点，返回 `True`。计时已经到期或动作已停止时返回 `False`，不会重复发送。此时可用 `observe_endpoint(settings, closed=False)` 核对张开结果。
- `read_position()` 读取编码器角度，`read_target_deg()` 读取驱动报告的目标角度。状态中的 `open`、`closed` 和 `unknown` 分别表示全开、全闭和未确认端点。缺少位置反馈时不要用上一条命令推断实际位置。
- `read_electrical_parameters()` 返回读到的 `phase_ma`、`bus_ma` 和 `bus_mv`。没有读到的项不在字典中。
- `set_close_timeout(30)` 可把当前会话的保护时间调为 30 秒，正在闭合计时时会从修改时刻重新计时。`set_close_timeout_callback(callback)` 可接收 `callback(ok, error)` 通知，其中 `ok` 只表示自动张开指令得到应答。
- `stop()`、`enable_idle()` 和 `disable()` 分别用于停止、原位使能和解除使能。退出 `with` 会调用 `disconnect()` 释放串口。请在退出前完成张开或停止。
- 通过 `from_config` 加载后直接调用 `clamp()` 或 `open()` 走自动控制流程，起点明显超出行程时会拒绝执行。命令行示例按上位机手动测试方式显式传入 `position_settings`，起点超出行程会记录 `position_warning` 并允许向配置的端点运动。因此手动测试前应先用 `status` 核对读数。

## 5. 常见问题和离线自检

| 现象 | 处理办法 |
| --- | --- |
| 无法打开串口 | 用 `ports` 核对端口，退出占用串口的上位机或其他示例进程 |
| 桥接板能力未确认 | 核对串口、波特率和板型，向设备提供方确认是否支持 UCP 0x14。此时不会继续下发开闭位置 |
| 桥接板支持，但读不到夹爪位置 | 核对夹爪供电、CAN 接线和实际电机地址，再运行 `status` |
| 收到指令应答，却没有到位 | 先停止并核对编码器读数、方向、端点和堵转标志。未确认到位时请勿仅凭应答认定动作完成 |
| 恢复示例值 | 保留本机配置备份，重新复制 `gripper.example.json`。重新核对本机端点和方向后再测试 |

无需连接设备，在解压目录执行 `python -B -m unittest -v test_gripper` 即可用内存模拟串口检查指令、反馈和保护逻辑。离线通过仅说明软件按模拟应答工作，实际夹爪的方向、行程、负载与到位情况仍需现场确认。
