from dataclasses import dataclass

from System import Array, Double, TimeSpan
from System.Windows import Duration, Point, SystemParameters, Thickness, VerticalAlignment
from System.Windows.Controls.Primitives import CustomPopupPlacement, Popup, PopupPrimaryAxis
from System.Windows.Interop import WindowInteropHelper
from System.Windows.Media import TranslateTransform
from System.Windows.Media.Animation import BackEase, CubicEase, DoubleAnimation, EasingMode

from .windows import move_window, window_bounds, work_area


TOOLBAR_HEIGHT = 40


def clamp(value, low, high):
    return max(low, min(value, high))


def tween(target, prop, value, ms, delay=0, elastic=False):
    animation = DoubleAnimation(Double(float(target.GetValue(prop))), Double(float(value)), Duration(TimeSpan.FromMilliseconds(ms)))
    animation.BeginTime = TimeSpan.FromMilliseconds(delay)
    curve = BackEase() if elastic else CubicEase()
    if elastic:
        curve.Amplitude = 0.18
    curve.EasingMode = EasingMode.EaseOut
    animation.EasingFunction = curve
    target.BeginAnimation(prop, animation)


@dataclass
class Geometry:
    handle: int
    frame: object
    work: object
    sx: float
    sy: float
    x: float
    y: float
    below: bool


class Layout:
    def __init__(self, ui):
        self.ui = ui
        self.last_geometry = None
        self.position_key = None
        self.targets = {}
        # Drive the separate quota HWND with the same WPF clock as the popup.
        self.quota_slide = TranslateTransform()
        self.quota_slide.Changed += self.quota_step

    def geometry(self):
        window, pet = self.ui.window, self.ui.Pet
        if not window.IsVisible or not pet.ActualHeight or not window.ActualWidth or not window.ActualHeight:
            return None
        handle = WindowInteropHelper(window).Handle.ToInt64()
        frame = window_bounds(handle)
        if not frame or frame.right <= frame.left or frame.bottom <= frame.top:
            return None
        sx = (frame.right - frame.left) / window.ActualWidth
        sy = (frame.bottom - frame.top) / window.ActualHeight
        position = pet.TranslatePoint(Point(pet.ActualWidth / 2, 0), window)
        x, y = frame.left + position.X * sx, frame.top + position.Y * sy
        center_y = y + pet.ActualHeight * self.ui.pet_size * sy / 2
        work = work_area(x, center_y)
        if not work or work.right <= work.left or work.bottom <= work.top:
            return None
        return Geometry(handle, frame, work, sx, sy, x, y, center_y < (work.top + work.bottom) / 2)

    def side_margin(self, geometry):
        return (self.ui.Pet.ActualWidth * self.ui.pet_size * 1.055 / 2 + 7) * geometry.sx

    def move(self, geometry, x, y, work, *, refresh=True):
        if not work:
            return
        pet = self.ui.Pet
        side = self.side_margin(geometry)
        top = 7 * geometry.sy
        bottom = (pet.ActualHeight * self.ui.pet_size + TOOLBAR_HEIGHT + 7) * geometry.sy
        x = clamp(x, work.left + side, work.right - side)
        y = clamp(y, work.top + top, work.bottom - bottom)
        left = round(geometry.frame.left + x - geometry.x)
        top = round(geometry.frame.top + y - geometry.y)
        if (left, top) != (geometry.frame.left, geometry.frame.top):
            move_window(geometry.handle, left, top)
        if refresh:
            self.update()

    @staticmethod
    def layer_left(g, width):
        gap = 6 * g.sx
        return clamp(g.x - width / 2, g.work.left + gap, g.work.right - gap - width)

    def vertical(self, name, target, prop, value, animate):
        previous = self.targets.get(name)
        if previous is not None and abs(previous - value) < 0.15:
            return
        self.targets[name] = value
        if animate and previous is not None:
            tween(target, prop, value, 270)
        else:
            target.BeginAnimation(prop, None)
            target.SetValue(prop, Double(float(value)))

    def update(self, resizing=False):
        g = self.geometry()
        if not g:
            return
        self.last_geometry = g
        u = self.ui
        u.ReminderSelector.Margin = Thickness(8, 12, 8, 15) if g.below else Thickness(8, 15, 8, 12)
        max_width = max(92, (g.work.right - g.work.left) / g.sx - 12)
        u.Dock.MaxWidth = u.Panel.MaxWidth = u.ReminderRoot.MaxWidth = max_width
        u.StackView.MaxWidth = max(64, max_width - 40)
        width = u.Dock.ActualWidth * g.sx
        u.DockPlacement.X = (self.layer_left(g, width) + width / 2 - g.x) / g.sx
        draft_above = u.dock_shape == "draft" and not g.below
        after_dock = u.Pet.ActualHeight * u.pet_size + TOOLBAR_HEIGHT + 7
        self.vertical("dock", u.DockPlacement, TranslateTransform.YProperty, -after_dock if draft_above else 0, True)

        width = min(u.Panel.Width, max_width) * g.sx
        u.PanelPlacement.X = (self.layer_left(g, width) + width / 2 - g.x) / g.sx
        offset = after_dock if g.below else -(TOOLBAR_HEIGHT + u.Panel.Height + 14 if draft_above else u.Panel.Height + 3)
        top = clamp(g.y + offset * g.sy, g.work.top, g.work.bottom - u.Panel.Height * g.sy)
        self.vertical("notice", u.PanelPlacement, TranslateTransform.YProperty, (top - g.frame.top) / g.sy,
                      u.Panel.IsHitTestVisible and not resizing)
        u.PanelFrame.RenderTransformOrigin = Point(.5, int(not g.below))
        space = (g.work.bottom - g.y) / g.sy - after_dock if g.below else (g.y - g.work.top) / g.sy - 7
        u.ReminderListView.MaxHeight = clamp(space - 30, 55, 292)
        if u.StackView.Tag != g.below:
            from System import Boolean
            u.StackView.Tag = Boolean(g.below)
            alignment = VerticalAlignment.Top if g.below else VerticalAlignment.Bottom
            u.StackFront.VerticalAlignment = u.StackRearOne.VerticalAlignment = u.StackRearTwo.VerticalAlignment = alignment
            u.StackRearOne.Margin = Thickness(7, 6, 7, 0) if g.below else Thickness(7, 0, 7, 6)
            u.StackRearTwo.Margin = Thickness(15, 11, 15, 0) if g.below else Thickness(15, 0, 15, 11)
        self.vertical("popup", u.ReminderPopup, Popup.VerticalOffsetProperty, int(g.below), u.ReminderPopup.IsOpen)
        key = g.x, g.y, g.below, g.work.left, g.work.top, g.work.right, g.work.bottom
        if key != self.position_key:
            self.position_key = key
            if u.ReminderPopup.IsOpen:
                u.ReminderPopup.HorizontalOffset = 0.01 if u.ReminderPopup.HorizontalOffset == 0 else 0
            self.move_quota()

    def popup_placement(self, size, target, _):
        g = self.last_geometry
        if not g:
            point = Point((target.Width - size.Width) / 2, target.Height + TOOLBAR_HEIGHT + 4)
        else:
            x = self.layer_left(g, size.Width) - (g.x - target.Width / 2)
            below = target.Height + (TOOLBAR_HEIGHT + 4) * g.sy
            y = -size.Height + (below + size.Height) * self.ui.ReminderPopup.VerticalOffset
            point = Point(x, clamp(y, g.work.top - g.y, g.work.bottom - g.y - size.Height))
        return Array[CustomPopupPlacement]([CustomPopupPlacement(point, PopupPrimaryAxis.Horizontal)])

    def move_quota(self):
        window = self.ui.quota_window
        g = self.last_geometry
        if window is None or not window.IsVisible or not window.IsLoaded or not g:
            return
        self.vertical("quota", self.quota_slide, TranslateTransform.YProperty,
                      int(g.below), SystemParameters.ClientAreaAnimation)
        self.quota_step()

    def quota_step(self, *_):
        self.place_near_pet(self.ui.quota_window, self.quota_slide.Y)

    def quota_visibility(self, sender, _):
        if not sender.IsVisible:
            self.targets.pop("quota", None)
            self.quota_slide.BeginAnimation(TranslateTransform.YProperty, None)

    def move_size(self):
        self.place_near_pet(self.ui.size_window)

    def place_near_pet(self, window, position=None):
        g = self.last_geometry
        if not g or window is None or not window.IsVisible or not self.ui.window.IsVisible:
            return
        handle = WindowInteropHelper(window).Handle.ToInt64()
        bounds = window_bounds(handle)
        if not bounds or bounds.right <= bounds.left or bounds.bottom <= bounds.top:
            return
        height = bounds.bottom - bounds.top
        left = self.layer_left(g, bounds.right - bounds.left)
        above = g.y - height - 7 * g.sy
        below = g.y + (self.ui.Pet.ActualHeight * self.ui.pet_size + TOOLBAR_HEIGHT + 7) * g.sy
        y = above + (below - above) * (int(g.below) if position is None else position)
        top = clamp(y, g.work.top, g.work.bottom - height)
        if (round(left), round(top)) != (bounds.left, bounds.top):
            move_window(handle, left, top)
