"""Snap the pet to a visible application title bar (physical screen pixels)."""
import ctypes as ct
import os
from ctypes import wintypes as wt
from dataclasses import dataclass
from math import hypot

from .windows import user32, dwm, work_area, window_bounds

user32.IsWindowVisible.argtypes = (wt.HWND,)
user32.GetAsyncKeyState.argtypes = (ct.c_int,)
user32.GetAsyncKeyState.restype = ct.c_short
user32.WindowFromPhysicalPoint.argtypes = (wt.POINT,)
user32.WindowFromPhysicalPoint.restype = wt.HWND
user32.GetAncestor.argtypes = (wt.HWND, wt.UINT)
user32.GetAncestor.restype = wt.HWND
_enum = ct.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
user32.EnumWindows.argtypes = (_enum, wt.LPARAM)
DEFAULT_RADIUS = 42
_location = 0x800B  # EVENT_OBJECT_LOCATIONCHANGE
_event_proc = ct.WINFUNCTYPE(None, wt.HANDLE, wt.DWORD, wt.HWND, wt.LONG,
                            wt.LONG, wt.DWORD, wt.DWORD)
user32.SetWinEventHook.argtypes = (wt.DWORD, wt.DWORD, wt.HANDLE, _event_proc,
                                   wt.DWORD, wt.DWORD, wt.DWORD)
user32.SetWinEventHook.restype = wt.HANDLE
user32.UnhookWinEvent.argtypes = (wt.HANDLE,)


class WindowMotion:
    """Out-of-context notifications arrive on the registering UI thread."""
    def __init__(self, notify):
        self.notify = notify
        self.callback = _event_proc(self.changed)
        self.hook = self.hwnd = None

    def watch(self, hwnd, pid):
        self.close()
        if hwnd and pid:
            self.hwnd = hwnd
            self.hook = user32.SetWinEventHook(_location, _location, None, self.callback,
                                               pid, 0, 2)  # skip own process

    def changed(self, hook, event, hwnd, obj, child, thread, stamp):
        if hook == self.hook and hwnd == self.hwnd and obj == child == 0:
            self.notify()

    def close(self):
        hook, self.hook, self.hwnd = self.hook, None, None
        if hook:
            user32.UnhookWinEvent(hook)


def visible_frame(hwnd):
    if not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
        return None
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ct.byref(pid))
    if not pid.value or pid.value == os.getpid():
        return None
    # Shell overlays can span a whole monitor while remaining transparent.
    if user32.GetWindowLongW(hwnd, -20) & 0x080000A0:  # no-activate, tool or transparent
        return None
    cloaked = wt.DWORD()
    dwm.DwmGetWindowAttribute(hwnd, 14, ct.byref(cloaked), ct.sizeof(cloaked))
    if cloaked.value:
        return None
    rect = wt.RECT()
    if dwm.DwmGetWindowAttribute(hwnd, 9, ct.byref(rect), ct.sizeof(rect)):
        rect = window_bounds(hwnd)
    return (pid.value, rect) if rect else None


def seat(hwnd, rect, g, size):
    # 156 DIP reserves the three caption buttons and a gap. The seat is at
    # y=167 on the 208 px sprite, displayed at 104 DIP with a 1 DIP inset.
    half = (57 * size + 7) * g.sx
    # Keep the seat visible even if the window extends past this display.
    x = min(rect.right - 156 * g.sx, g.work.right) - half
    y = rect.top - 84.5 * size * g.sy
    if x - half < rect.left or rect.bottom - rect.top < 64 * g.sy:
        return None
    if user32.IsZoomed(hwnd):
        return None
    work = work_area(x, rect.top)
    if not work or not (work.left + half <= x <= work.right - half and
                        work.top + 7*g.sy <= y <= work.bottom - (106*size + 47)*g.sy):
        return None
    return x, y, work


def window_order():
    handles = []

    @_enum
    def collect(hwnd, _):
        handles.append(hwnd)
        return True

    user32.EnumWindows(collect, 0)
    return handles


def title_bar(hwnd):
    info = visible_frame(hwnd)
    if info:
        pid, rect = info
        return hwnd, pid, rect.left, rect.top, rect.right


def unchanged_bar(previous, g):
    current = title_bar(previous[0])
    if not current or previous[:2] != current[:2]:
        return False
    return (abs(previous[2]-current[2]) < 6*g.sx and
            abs(previous[3]-current[3]) < 6*g.sy and
            abs(previous[4]-current[4]) < 6*g.sx)


def clicked_window(point):
    child = user32.WindowFromPhysicalPoint(point)
    hwnd = user32.GetAncestor(child, 2) if child else None
    info = visible_frame(hwnd) if hwnd else None
    if info:
        return hwnd, info[0]


def find_window(g, size, pointer=None, radius=DEFAULT_RADIUS, clicked=None):
    baseline = g.y + 84.5 * size * g.sy
    above = []
    for hwnd in window_order():
        info = visible_frame(hwnd)
        if not info:
            continue
        pid, r = info
        # A pointer near a title bar is meaningful only on an explicit drop.
        near = r.left <= g.x <= r.right and (
            abs(baseline-r.top) <= radius*g.sy or
            (pointer is not None and abs(pointer.y-r.top) <= radius*g.sy))
        eligible = (hwnd, pid) == clicked if clicked else near
        if eligible:
            target = seat(hwnd, r, g, size)
            if target and not any(a.left <= target[0] < a.right and a.top <= r.top < a.bottom
                                  for a in above):
                return hwnd, pid, target
        if not clicked and r.left <= g.x < r.right and r.top <= baseline < r.bottom:
            break
        above.append(r)
    return None


@dataclass
class Perch:
    hwnd: int
    pid: int
    start: float
    x: float
    y: float
    duration: float
    landed: bool = False
    last_render: float | None = None
    layout_dirty: bool = False

    # The first four poses anticipate takeoff. Feet touch down at pose 18.
    PREP = .15
    SETTLE = .14

    @classmethod
    def attach(cls, g, size, pointer, now, animate, radius=DEFAULT_RADIUS, clicked=None):
        found = find_window(g, size, pointer, radius, clicked)
        if found:
            hwnd, pid, (x, y, _) = found
            distance = hypot((x-g.x)/g.sx, (y-g.y)/g.sy)
            duration = min(1.85, .84 + distance / 1450) if animate else 0
            return cls(hwnd, pid, now, g.x, g.y, duration)

    def render_time(self, now):
        # Loading textures and dispatcher stalls must not consume the jump.
        if self.last_render is None:
            self.start = now
        else:
            self.start += max(0, now - self.last_render - .034)
        self.last_render = now

    def flight(self, now):
        elapsed = now - self.start - self.PREP
        return max(0, min(1, elapsed / (self.duration - self.PREP - self.SETTLE)))

    def follow(self, ui, now, *, motion=False):
        info = visible_frame(self.hwnd)
        g = ui.layout.geometry()
        if not g or not info or info[0] != self.pid:
            return False
        target = seat(self.hwnd, info[1], g, ui.pet_size)
        if not target:
            return False
        x, y, work = target
        flying = not self.landed and now < self.start + self.duration
        if flying:
            t = self.flight(now)
            # Ramp up/down for the outer fifths, keeping midair speed bounded.
            blend = (t*t/.32 if t < .2 else
                     1-(1-t)**2/.32 if t > .8 else (t-.1)/.8)
            x = self.x + (x-self.x)*blend
            height = min((38 + 33*self.duration)*g.sy, max(0, min(y, self.y)-work.top-7*g.sy))
            y = self.y + (y-self.y)*blend - 4*t*(1-t)*height
        if abs(x-g.x) > .5 or abs(y-g.y) > .5:
            ui.layout.move(g, x, y, work, refresh=False)
            self.layout_dirty = self.landed
        if self.layout_dirty and not motion:
            self.layout_dirty = False
            ui.layout.update()
        if not self.landed and not flying:
            self.landed = True
            ui.layout.update()
            ui.save_placement()
        return True

    def pose(self, now, animate):
        if not self.landed and self.duration:
            elapsed = max(0, now-self.start)
            if elapsed < self.PREP:
                return -51, int(elapsed * 4 / self.PREP)
            if elapsed >= self.duration - self.SETTLE:
                return -51, min(20, 18 + int((elapsed-self.duration+self.SETTLE)*3/self.SETTLE))
            return -51, min(17, 4 + int(self.flight(now)*14))
        return -50, int((now-self.start-self.duration)*25) % 48 if animate else 0
