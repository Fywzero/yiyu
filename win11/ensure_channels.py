# -*- coding: utf-8 -*-
"""Windows 微信 4.2+ 动态 UIA 自动激活脚本 (无硬编码 PID 或固定屏幕坐标)。

用于在唯一常驻的 Windows 微信实例中按需开启视频号 WebSocket 桥接，与群聊监控脚本安全共生。
"""
import json
import subprocess
import sys
import time
import traceback
import urllib.request

API = "http://127.0.0.1:2022/api/channels/status"


def api_available() -> tuple[bool, dict]:
    try:
        with urllib.request.urlopen(API, timeout=5) as r:
            d = json.loads(r.read().decode("utf-8"))
            return bool((d.get("data") or {}).get("available")), d
    except Exception as e:
        return False, {"error": repr(e)}


def real_click(x: int, y: int) -> None:
    import win32api
    import win32con

    win32api.SetCursorPos((int(x), int(y)))
    time.sleep(0.35)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.12)
    win32api.mouse_event(win32con.MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def find_weixin_main_window() -> int | None:
    import win32gui
    import win32process

    out = subprocess.check_output(
        ["tasklist", "/FI", "IMAGENAME eq Weixin.exe", "/FO", "CSV", "/NH"],
        text=True,
        errors="ignore",
    )
    wx_pids = {
        int(parts[1])
        for line in out.splitlines()
        if len(parts := [p.strip('"') for p in line.split('","')]) >= 2 and parts[1].isdigit()
    }

    best = {"hwnd": None, "area": 0}

    def _enum(hwnd: int, _: object) -> None:
        try:
            cls = win32gui.GetClassName(hwnd)
            _, wpid = win32process.GetWindowThreadProcessId(hwnd)
            if cls == "mmui::MainWindow" or (wpid in wx_pids and cls in ("Qt51514QWindowIcon", "WeChatMainWndForPC")):
                l, t, r, b = win32gui.GetWindowRect(hwnd)
                area = max(0, r - l) * max(0, b - t)
                if area > best["area"]:
                    best["area"] = area
                    best["hwnd"] = hwnd
        except Exception:
            pass

    win32gui.EnumWindows(_enum, None)
    return best["hwnd"]


def main() -> int:
    ok, _ = api_available()
    if ok:
        return 0

    import win32con
    import win32gui
    from pywinauto import Desktop

    hwnd = find_weixin_main_window()
    if not hwnd:
        subprocess.Popen([r"C:\Program Files\Tencent\Weixin\Weixin.exe"])
        for _ in range(6):
            time.sleep(2)
            hwnd = find_weixin_main_window()
            if hwnd:
                break
    if not hwnd:
        return 1

    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    time.sleep(0.8)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(1.0)

    l, t, _, _ = win32gui.GetWindowRect(hwnd)
    discover_center = None
    desktop = Desktop(backend="uia")
    try:
        win = desktop.window(handle=hwnd)
        for elem in win.descendants():
            if elem.element_info.control_type == "Button" and elem.window_text() in ("Discover", "发现"):
                rr = elem.rectangle()
                if rr.right > rr.left and rr.bottom > rr.top:
                    discover_center = ((rr.left + rr.right) // 2, (rr.top + rr.bottom) // 2)
                    break
    except Exception:
        pass

    if not discover_center:
        discover_center = (l + 30, t + 240)

    real_click(*discover_center)
    time.sleep(1.8)

    channels_center = None
    try:
        for w in desktop.windows():
            for elem in w.descendants():
                if (elem.window_text() or "").strip() in ("Channels", "视频号"):
                    rr = elem.rectangle()
                    if rr.right > rr.left and rr.bottom > rr.top:
                        channels_center = ((rr.left + rr.right) // 2, (rr.top + rr.bottom) // 2)
                        break
            if channels_center:
                break
    except Exception:
        pass

    if not channels_center:
        channels_center = (discover_center[0] + 105, max(25, discover_center[1] - 90))

    real_click(*channels_center)
    for _ in range(12):
        time.sleep(3)
        ok, _ = api_available()
        if ok:
            return 0
    return 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
