"""Windows 弹窗提醒（无第三方依赖）。

用法（会被 run_action.py 以独立进程 spawn，不阻塞主流程）：
  python tools/notify.py "标题" "正文"

实现说明：用 ctypes 调 user32.MessageBoxW，不依赖 Add-Type / WinRT，
因此不会被本机的 PowerShell 安全策略拦掉；同时用 winsound 播一声提示音。
"""
import ctypes
import sys


MB_ICONINFORMATION = 0x00000040
MB_ICONWARNING = 0x00000030
MB_SYSTEMMODAL = 0x00001000
MB_SETFOREGROUND = 0x00010000
MB_TOPMOST = 0x00040000


def main():
    title = sys.argv[1] if len(sys.argv) > 1 else "PBFM00"
    text = sys.argv[2] if len(sys.argv) > 2 else ""
    icon = MB_ICONWARNING if sys.argv[3:4] == ["warn"] else MB_ICONINFORMATION
    try:
        import winsound

        winsound.MessageBeep(0x00000040)
    except Exception:  # noqa: BLE001
        pass
    try:
        ctypes.windll.user32.MessageBoxW(
            None, text, title, icon | MB_SYSTEMMODAL | MB_SETFOREGROUND | MB_TOPMOST
        )
    except Exception:  # noqa: BLE001
        pass


if __name__ == "__main__":
    main()
