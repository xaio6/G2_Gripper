"""启动 MarkPro 独立夹爪控制台。启动和扫描串口不会发送动作指令。"""
import os
from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "runtime"


def startup_error(message):
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "MarkPro 夹爪控制台", 0x10)
            return 1
        except (ImportError, OSError):
            pass
    if sys.stderr is not None:
        print(message, file=sys.stderr)
    return 1


def configure_qt():
    """为随包 Python 指定插件目录，避免 Qt 自动推算路径时丢失中文。"""
    if Path(sys.executable).resolve().parent != RUNTIME:
        return
    qt = RUNTIME / "Lib" / "site-packages" / "PyQt5" / "Qt5"
    plugins = qt / "plugins"
    if not (plugins / "platforms" / "qwindows.dll").is_file():
        raise FileNotFoundError("缺少 Windows 界面组件。请完整解压新版压缩包，并保留 runtime 文件夹。")
    os.environ["QT_PLUGIN_PATH"] = str(plugins)
    os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins / "platforms")
    os.environ["PATH"] = str(qt / "bin") + os.pathsep + os.environ.get("PATH", "")


def main():
    bundled = Path(sys.executable).resolve().parent == RUNTIME
    if os.name == "nt" and not bundled and (RUNTIME / "pythonw.exe").is_file():
        # 双击 .py 时可能由一套没有 PyQt5 的 Python 打开。只重启一次。
        subprocess.Popen([str(RUNTIME / "pythonw.exe"), "-B", "-X", "utf8", str(Path(__file__).resolve())],
                         cwd=str(ROOT))
        return 0

    if bundled:
        try:
            configure_qt()
        except FileNotFoundError as exc:
            return startup_error(str(exc))
        os.environ["QT_QPA_PLATFORM"] = "windows"
    try:
        from PyQt5.QtCore import QCoreApplication, Qt, QLibraryInfo, QTranslator
        from PyQt5.QtWidgets import QApplication
        from studio.controls import STYLE
        from studio.window import Console
    except (ImportError, OSError):
        if bundled:
            return startup_error("界面或串口组件未能加载。请重新完整解压到新目录，保留 runtime、studio 和 pro_gripper 文件夹。")
        return startup_error("请完整解压 Windows 版压缩包后双击启动脚本。自行配置 Python 时，请先运行 python -m pip install -r requirements-gui.txt。")
    QCoreApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QCoreApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    QApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    app = QApplication(sys.argv)
    app.setOrganizationName("MarkPro")
    app.setApplicationName("GripperStudio")
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    translator = QTranslator()
    if translator.load("qtbase_zh_CN", QLibraryInfo.location(QLibraryInfo.TranslationsPath)):
        app.installTranslator(translator)
    try:
        window = Console()
    except (OSError, ValueError, TypeError, OverflowError):
        return startup_error("未能加载示例配置，请从原始压缩包恢复 gripper.example.json 文件。")
    window.show()
    return app.exec_()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        sys.exit(startup_error("控制台未能启动。请检查是否已完整解压到新目录，以及 Windows 是否为 64 位。"))
