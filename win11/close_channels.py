# -*- coding: utf-8 -*-
"""闲置休眠脚本：仅关闭独立视频号播放子窗口以防后台自动循环播放耗电发热，绝不触碰微信聊天主窗口。"""
import subprocess
import win32con
import win32gui
import win32process

out = subprocess.check_output(
    ["tasklist", "/FI", "IMAGENAME eq WeChatAppEx.exe", "/FO", "CSV", "/NH"],
    text=True,
    errors="ignore",
)
appex_pids = {
    int(parts[1])
    for line in out.splitlines()
    if len(parts := [p.strip('"') for p in line.split('","')]) >= 2 and parts[1].isdigit()
}


def _enum(hwnd: int, _: object) -> None:
    try:
        if not win32gui.IsWindowVisible(hwnd):
            return
        title = win32gui.GetWindowText(hwnd)
        _, wpid = win32process.GetWindowThreadProcessId(hwnd)
        if wpid in appex_pids or title in ("Channels", "视频号"):
            win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass


if __name__ == "__main__":
    win32gui.EnumWindows(_enum, None)
