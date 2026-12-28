import ctypes
import os
from contextlib import contextmanager
from ctypes import wintypes as wt


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)


class LastInputInfo(ctypes.Structure):
    _fields_ = [("cbSize", wt.UINT), ("dwTime", wt.DWORD)]


def idle_seconds():
    info = LastInputInfo(ctypes.sizeof(LastInputInfo), 0)
    if not user32.GetLastInputInfo(ctypes.byref(info)):
        return 0
    elapsed = (kernel32.GetTickCount() - info.dwTime) & 0xffffffff
    return elapsed / 1000 if elapsed < 0x80000000 else 0


user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = (wt.HWND, ctypes.POINTER(wt.DWORD))
user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
user32.GetWindowLongW.argtypes = (wt.HWND, ctypes.c_int)
user32.IsZoomed.argtypes = (wt.HWND,)
user32.IsIconic.argtypes = (wt.HWND,)
user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
user32.GetPhysicalCursorPos.argtypes = (ctypes.POINTER(wt.POINT),)
user32.MonitorFromPoint.argtypes = (wt.POINT, wt.DWORD)
user32.MonitorFromPoint.restype = wt.HMONITOR
user32.SetWindowPos.argtypes = (wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT)
user32.MonitorFromWindow.argtypes = (wt.HWND, wt.DWORD)
user32.MonitorFromWindow.restype = wt.HMONITOR
user32.SetThreadDpiAwarenessContext.argtypes = (wt.HANDLE,)
user32.SetThreadDpiAwarenessContext.restype = wt.HANDLE
user32.SystemParametersInfoW.argtypes = (wt.UINT, wt.UINT, wt.LPVOID, wt.UINT)
kernel32.CreateMutexW.argtypes = (wt.LPVOID, wt.BOOL, wt.LPCWSTR)
kernel32.CreateMutexW.restype = wt.HANDLE
kernel32.CloseHandle.argtypes = (wt.HANDLE,)
kernel32.WaitForSingleObject.argtypes = (wt.HANDLE, wt.DWORD)
kernel32.WaitForSingleObject.restype = wt.DWORD
kernel32.ReleaseMutex.argtypes = (wt.HANDLE,)


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", wt.DWORD), ("bounds", wt.RECT), ("work", wt.RECT), ("flags", wt.DWORD)]


user32.GetMonitorInfoW.argtypes = (wt.HMONITOR, ctypes.POINTER(MonitorInfo))
dwm = ctypes.WinDLL("dwmapi")
dwm.DwmGetWindowAttribute.argtypes = (wt.HWND, wt.DWORD, wt.LPVOID, wt.DWORD)


@contextmanager
def single_instance(project_key):
    name = f"Local\\CodexDesktopPet-Window-{project_key}"
    handle = kernel32.CreateMutexW(None, False, name)
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    try:
        yield error != 183  # ERROR_ALREADY_EXISTS
    finally:
        kernel32.CloseHandle(handle)


@contextmanager
def session_lock(thread_id, timeout=650):
    handle = kernel32.CreateMutexW(None, False, f"Local\\CodexDesktopPet-{thread_id}")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    locked = kernel32.WaitForSingleObject(handle, timeout) in (0, 0x80)
    try:
        yield locked
    finally:
        if locked:
            kernel32.ReleaseMutex(handle)
        kernel32.CloseHandle(handle)


def motion_enabled():
    enabled = wt.BOOL(True)
    user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
    return bool(enabled.value)


@contextmanager
def physical_dpi():
    prior = user32.SetThreadDpiAwarenessContext(wt.HANDLE(-4))
    try:
        yield
    finally:
        if prior:
            user32.SetThreadDpiAwarenessContext(prior)


def cursor_position():
    point = wt.POINT()
    user32.GetPhysicalCursorPos(ctypes.byref(point))
    return point


def work_area(x, y):
    with physical_dpi():
        monitor = user32.MonitorFromPoint(wt.POINT(round(x), round(y)), 2)
        info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
        return info.work if user32.GetMonitorInfoW(monitor, ctypes.byref(info)) else None


def window_bounds(handle):
    with physical_dpi():
        bounds = wt.RECT()
        return bounds if user32.GetWindowRect(handle, ctypes.byref(bounds)) else None


def move_window(handle, x, y):
    with physical_dpi():
        user32.SetWindowPos(handle, None, round(x), round(y), 0, 0, 0x0015)


def foreground_fullscreen():
    window = user32.GetForegroundWindow()
    if not window or user32.IsIconic(window):
        return False
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    name = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(window, name, len(name))
    if pid.value == os.getpid() or name.value in {
        "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"
    }:
        return False
    caption = 0x00C00000
    if user32.IsZoomed(window) and user32.GetWindowLongW(window, -16) & caption == caption:
        return False
    prior = user32.SetThreadDpiAwarenessContext(wt.HANDLE(-4))
    try:
        info = MonitorInfo(size=ctypes.sizeof(MonitorInfo))
        if not user32.GetMonitorInfoW(user32.MonitorFromWindow(window, 2), ctypes.byref(info)):
            return False
        frame = wt.RECT()
        if dwm.DwmGetWindowAttribute(window, 9, ctypes.byref(frame), ctypes.sizeof(frame)) != 0:
            if not user32.GetWindowRect(window, ctypes.byref(frame)):
                return False
        bounds = info.bounds
        return (
            frame.left <= bounds.left + 2 and frame.top <= bounds.top + 2
            and frame.right >= bounds.right - 2 and frame.bottom >= bounds.bottom - 2
        )
    finally:
        if prior:
            user32.SetThreadDpiAwarenessContext(prior)
