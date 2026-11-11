"""Foreground-window geometry only. None means unknown; no titles/content."""
import ctypes
import os
import sys


class WindowsFullscreenProvider:
    def read(self):
        if sys.platform != 'win32':
            return None
        try:
            from ctypes import wintypes
            class MonitorInfo(ctypes.Structure):
                _fields_ = [('size', wintypes.DWORD), ('monitor', wintypes.RECT),
                            ('work', wintypes.RECT), ('flags', wintypes.DWORD)]
            user = ctypes.WinDLL('user32', use_last_error=True)
            user.GetForegroundWindow.restype = wintypes.HWND
            user.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
            user.MonitorFromWindow.restype = wintypes.HANDLE
            user.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MonitorInfo)]
            user.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
            user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            hwnd = user.GetForegroundWindow()
            pid = wintypes.DWORD()
            if not hwnd or not user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)):
                return None
            if pid.value == os.getpid():
                return False
            user.GetShellWindow.restype = wintypes.HWND
            user.GetDesktopWindow.restype = wintypes.HWND
            if hwnd in (user.GetShellWindow(), user.GetDesktopWindow()):
                return False
            monitor = user.MonitorFromWindow(hwnd, 2)
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            rect = wintypes.RECT()
            if not monitor or not user.GetMonitorInfoW(monitor, ctypes.byref(info)) or not user.GetWindowRect(hwnd, ctypes.byref(rect)):
                return None
            area = info.monitor
            return (rect.left <= area.left+2 and rect.top <= area.top+2
                    and rect.right >= area.right-2 and rect.bottom >= area.bottom-2)
        except Exception:
            return None
