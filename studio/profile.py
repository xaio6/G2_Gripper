"""用户配置独立于分发包。通过 SDK 构造函数复用单位、行程和限流校验。"""
from dataclasses import asdict, dataclass
from pathlib import Path
import json
import re

from PyQt5.QtCore import QIODevice, QSaveFile, QStandardPaths

from pro_gripper import GripperPositionSettings, ZDTGripperSDK

ROOT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class Profile:
    position_settings: GripperPositionSettings
    close_timeout_s: float
    baudrate: int = 115200
    motor_id: int = 7

    def __post_init__(self):
        # 构造对象只校验，connect() 才打开串口。
        if type(self.motor_id) is int and self.motor_id == 0:
            # 自动模式仅存放参数草稿，不能向广播地址建立设备会话。
            sdk = ZDTGripperSDK(port="CHECK", baudrate=self.baudrate,
                                 position_settings=self.position_settings,
                                 close_timeout_s=self.close_timeout_s)
        else:
            sdk = self.device("CHECK")
        object.__setattr__(self, "close_timeout_s", sdk.close_timeout_s)

    def device(self, port):
        return ZDTGripperSDK(port=port, position_settings=self.position_settings,
                             close_timeout_s=self.close_timeout_s, baudrate=self.baudrate,
                             motor_id=self.motor_id)

    @classmethod
    def load(cls, file):
        data = json.loads(Path(file).read_text(encoding="utf-8-sig"))
        if isinstance(data, dict) and data.get("motor_id") == 0:
            data["position_settings"] = GripperPositionSettings(**data.get("position_settings", {}))
            return cls(**data)
        sdk = ZDTGripperSDK.from_config("CHECK", file)
        return cls(sdk.get_position_settings(), sdk.close_timeout_s,
                   data.get("baudrate", 115200), sdk.motor_id)

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(exist_ok=True, parents=True)
        data = (json.dumps(asdict(self), ensure_ascii=False, indent=2) + "\n").encode("utf-8")
        output = QSaveFile(str(path))
        if not output.open(QIODevice.WriteOnly):
            raise OSError("不能打开配置文件")
        if output.write(data) != len(data) or not output.commit():
            raise OSError("未能保存配置文件")


def example():
    return Profile.load(ROOT / "gripper.example.json")


def config_path(port):
    base = Path(QStandardPaths.writableLocation(QStandardPaths.AppConfigLocation))
    key = re.sub(r"[^a-zA-Z0-9_.-]", "_", port)
    return base / "profiles" / ("gripper_" + key + ".json")
