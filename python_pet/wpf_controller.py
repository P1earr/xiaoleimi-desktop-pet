import os
import random
from bisect import bisect_right
from itertools import accumulate
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from math import exp, hypot, isfinite
from time import monotonic, time

from System import Array, Boolean, Byte, Object, String, TimeSpan, Uri
from System.Collections.Generic import IDictionary
from System.Diagnostics import Process, ProcessStartInfo
from System.Dynamic import ExpandoObject
from System.Drawing import SystemIcons
from System.Windows import (
    Application, FontStyles, FrameworkElement, Int32Rect, Point, PresentationSource, Rect,
    RoutedEventHandler, ShutdownMode, SystemParameters, Thickness, UIElement, Visibility,
)
from System.Windows.Automation import AutomationProperties
from System.Windows.Controls import Canvas, ContextMenu, Image, MenuItem, Separator
from System.Windows.Controls.Primitives import ButtonBase, CustomPopupPlacementCallback, PlacementMode
from System.Windows.Forms import ContextMenuStrip, NotifyIcon, ToolStripSeparator
from System.Windows.Input import Cursor, Cursors, Key, MouseButtonState
from System.Windows.Markup import XamlReader
from System.Windows.Media import Brushes, CompositionTarget, DrawingGroup, DrawingImage, PixelFormats, ScaleTransform
from System.Windows.Media import RectangleGeometry, SkewTransform, TranslateTransform
from System.Windows.Media.Animation import DoubleAnimationUsingKeyFrames, KeyTime, LinearDoubleKeyFrame
from System.Windows.Media.Imaging import FormatConvertedBitmap, TransformedBitmap
from System.Windows.Media.Imaging import BitmapCacheOption, BitmapCreateOptions, BitmapDecoder, CroppedBitmap
from System.Windows.Shapes import Rectangle
from System import Action
from System.Windows.Threading import DispatcherTimer, DispatcherPriority

from .animation import Animation, CELL_HEIGHT, CELL_WIDTH, ROWS, ReadingTurn, NEARBY_RADIUS, PointerFilter
from .codex import Codex, STATUS_LABELS, read_json, thread_id, write_json
from .windows import cursor_position, foreground_fullscreen, work_area, idle_seconds
from .wpf_layout import Layout, TOOLBAR_HEIGHT, tween
from .wpf_pat import HeadPat
from . import startup as login
from .perch import DEFAULT_RADIUS, WindowMotion, Perch, title_bar, unchanged_bar, clicked_window, user32
from .cloud_music import Playback, cloud_music_active, initialize_audio
from .wpf_music import Listening
from .quota import crossings, level
from .wpf_edge import EdgePlayer, load_edge_frames, pointer_side, snap_side


def pulse(transform, prop, points):
    animation = DoubleAnimationUsingKeyFrames()
    for ms, value in points:
        key = KeyTime.FromTimeSpan(TimeSpan.FromMilliseconds(ms))
        animation.KeyFrames.Add(LinearDoubleKeyFrame(float(value), key))
    transform.BeginAnimation(prop, animation)


class DragMomentum:
    def __init__(self, point, now):
        self.sample = point.x, point.y, now
        self.vx = self.vy = 0

    def move(self, point, now, g):
        x, y, stamp = self.sample
        dt = now - stamp
        if (x, y) == (point.x, point.y) or dt <= 0:
            return
        # Window movement can generate duplicate mouse events. Smooth only
        # physical movement, keeping the most recent direction dominant.
        keep = exp(-dt / .045)
        self.vx = keep*self.vx + (1-keep)*(point.x-x)/(g.sx*dt)
        self.vy = keep*self.vy + (1-keep)*(point.y-y)/(g.sy*dt)
        self.sample = point.x, point.y, now

    def offset(self, now):
        pause = now - self.sample[2]
        fade = max(0, min(1, (.20 - pause) / .14))
        speed = hypot(self.vx, self.vy)
        if speed < 65 or not fade:
            return 0, 0
        distance = min(16, (speed - 65) * .024) * fade
        return self.vx * distance / speed, self.vy * distance / speed


class QuietIdle:
    """Short gestures that never take ownership of the interaction state."""
    clips = (
        tuple((-52, i) for i in range(120)),
        tuple((-1, i) for i in (0, 1, 2, 3, 4, 3, 2, 1, 0, 1, 2, 1, 0)),
        ((8, 0), (8, 1), (8, 2), (8, 2), (8, 1), (8, 0), (0, 0)),
    )

    def __init__(self):
        self.due = monotonic() + random.uniform(5, 9)
        self.clip = None
        self.sequence = 0

    def pose(self, now, frames):
        if now < self.due:
            return (0, 0)
        if self.clip is None:
            choice = (0, 1, 0, 2)[self.sequence % 4]
            self.sequence += 1
            self.clip = self.clips[choice]
            self.started = now
            self.period = (.030, .046, .105)[choice]
        i = int((now - self.started) / self.period)
        if i >= len(self.clip):
            self.clip = None
            self.due = now + random.uniform(5, 10)
            return (0, 0)
        key = self.clip[i]
        if key[0] == -1 and key not in frames:
            frames[key] = self.wings(frames[0, 0], key[1])
        return key

    @staticmethod
    def wings(source, step):
        # Shear only the outer feathers. Both inner seams stay fixed.
        group = DrawingGroup()
        dc = group.Open()
        cell = Rect(0, 0, CELL_WIDTH, CELL_HEIGHT)
        dc.DrawRectangle(Brushes.Transparent, None, cell)
        for box, pivot, angle in ((Rect(0, 0, 42, 133), 0, 0),
                                  (Rect(42, 0, 125, 208), 0, 0),
                                  (Rect(167, 0, 25, 121), 0, 0),
                                  (Rect(0, 133, 42, 75), 42, step * 2),
                                  (Rect(167, 121, 25, 87), 167, -step * 2)):
            dc.PushTransform(SkewTransform(0, angle, pivot, 0))
            dc.PushClip(RectangleGeometry(box))
            dc.DrawImage(source, cell)
            dc.Pop()
            dc.Pop()
        dc.Close()
        image = DrawingImage(group)
        image.Freeze()
        return image


class QuotaDrained:
    """One 25 fps reaction per exhausted quota update."""
    def __init__(self, ui):
        self.ui = ui
        self.pending = False
        self.started = None
        self.tiles = []
        self.layer = Canvas()
        self.layer.IsHitTestVisible = False
        self.layer.Visibility = Visibility.Collapsed
        self.image = Image()
        self.image.Width = self.image.Height = 128
        Canvas.SetLeft(self.image, (113 - 128) / 2)
        Canvas.SetTop(self.image, 1 - 41 / 2)
        self.layer.Children.Add(self.image)
        ui.Pet.Children.Add(self.layer)

    def load_tiles(self):
        if not self.tiles:
            path = self.ui.project / "assets" / "quota-drained.png"
            sheet = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"),
                                         BitmapCacheOption.OnLoad).Frames[0]
            for i in range(127):
                tile = CroppedBitmap(sheet, Int32Rect(i % 12 * 256, i // 12 * 256, 256, 256))
                tile.Freeze()
                self.tiles.append(tile)

    def stop(self):
        if self.started is not None:
            self.started = None
            self.layer.Visibility = Visibility.Collapsed
            self.ui.Sprite.Opacity = self.ui.EdgeLayer.Opacity = 1

    def tick(self, now):
        u = self.ui
        if not self.pending and self.started is None:
            return False
        if u.drag or u.pat.started is not None or u.completion.pending or u.completion.started is not None or (
                now < u.landing_until or (u.edge and u.edge.motion.phase in ("enter", "jump"))):
            self.stop()
            return False
        if self.started is None:
            self.load_tiles()
            u.stop_listening()
            u.nap.stop()
            u.writing.stop()
            u.reading_turn.moving = False
            u.quiet.clip = None
            # Leave room for the battery even when the pet touches the top.
            g = u.layout.geometry()
            room = (g.y - g.work.top) / g.sy if g else 24
            size = min(128, (103 + max(0, room) / u.pet_size) * 256 / 245)
            self.image.Width = self.image.Height = size
            Canvas.SetLeft(self.image, (u.Pet.ActualWidth - size) / 2)
            Canvas.SetTop(self.image, 103 - 245 * size / 256)
            self.pending = False
            self.started = now
            u.Sprite.Opacity = u.EdgeLayer.Opacity = 0
            self.layer.Visibility = Visibility.Visible
        index = int((now - self.started) * 25)
        if index >= len(self.tiles):
            self.stop()
            return False
        self.image.Source = self.tiles[index]
        return True


class Nap:
    IDLE_SECONDS = 300
    INTRO = 122
    LOOP = 156

    def __init__(self, ui):
        self.ui = ui
        self.phase = None
        self.next_check = 0
        self.index = None
        self.frames = []
        path = ui.project / "assets" / "nap.png"
        sheet = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"),
                                     BitmapCacheOption.OnLoad).Frames[0]
        for i in range(self.INTRO + self.LOOP):
            tile = CroppedBitmap(sheet, Int32Rect(i % 16 * 208, i // 16 * 224, 208, 224))
            tile.Freeze()
            self.frames.append(tile)

    def stop(self):
        if self.phase:
            self.phase = self.index = None
            self.ui.frame = None
            self.ui.render_frame((0, 0))

    def tick(self, now, dx, dy):
        u = self.ui
        if u.drag or u.edge or now < u.landing_until or u.completion.started is not None:
            self.stop()
            return False
        near = dx * dx + dy * dy <= NEARBY_RADIUS ** 2
        if not self.phase:
            if near or u.playback.playing or u.completion.pending or u.mode or u.ReminderPopup.IsOpen or now < self.next_check:
                return False
            self.next_check = now + 1
            if idle_seconds() < self.IDLE_SECONDS or u.writing.finishing:
                return False
            u.writing.stop()
            u.reading_turn.moving = False
            u.frame = None
            self.phase, self.started = "sleep", now

        if u.completion.pending and self.phase != "startle":
            self.phase, self.started = "startle", now
        elif self.phase == "sleep" and (near or u.playback.playing):
            self.phase, self.started = "wake", now
            # Retrace only the current nod, skipping the earlier yawn.
            self.origin = min(self.INTRO - 1, self.index)

        elapsed = now - self.started
        if self.phase == "startle":
            if elapsed < .28:
                u.render_frame((6, 0 if elapsed < .09 else 1))
                return True
            self.next_check = now + self.IDLE_SECONDS
            self.stop()
            return False
        if self.phase == "wake":
            if elapsed >= .94:
                self.stop()
                return False
            if elapsed >= .70:
                u.render_frame((0, 2 if elapsed < .81 else 1))
                return True
            t = elapsed / .70
            progress = t * t * (3 - 2 * t)
            # Frames 67 and 101 share the same upright pose.
            if self.origin >= 101:
                index = self.origin - round((self.origin - 86) * progress)
                if index < 101:
                    index -= 34
            elif self.origin >= 85:
                index = self.origin + round((116 - self.origin) * progress)
                if index >= 101:
                    index = 67 - (index - 101)
            else:
                end = 52 if self.origin >= 52 else 0
                index = self.origin - round((self.origin - end) * progress)
        else:
            index = int(elapsed * 25)
            if index >= self.INTRO:
                index = self.INTRO + (index - self.INTRO) % self.LOOP
        if index != self.index:
            self.index = index
            u.Sprite.Source = self.frames[index]
        return True


class Writing:
    """Spine d at the reference GIF cadence, then d_win at its authored rate."""

    def __init__(self, ui):
        self.ui = ui
        self.key = None
        self.finishing = False
        self.started = 0
        self.margin = ui.Sprite.Margin
        self.frames = []
        path = ui.project / "assets" / "writing.png"
        sheet = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad).Frames[0]
        for i in range(96):
            tile = CroppedBitmap(sheet, Int32Rect(i % 10 * 240, i // 10 * 240, 240, 240))
            tile.Freeze()
            self.frames.append(tile)

    def stop(self):
        if self.key is not None:
            self.ui.Sprite.Margin = self.margin
            self.ui.frame = None
            self.key = None
            self.finishing = False

    def tick(self, now):
        u = self.ui
        if u.drag or u.edge or u.completion.started is not None or now < u.landing_until:
            self.stop()
            return False
        if self.key is not None and not self.finishing and any(
            row.key == self.key and row.status == "completed" for row in u.rows
        ):
            self.finishing = True
            self.started = now
        if self.finishing:
            index = 64 + int((now - self.started) * 30)
            if index >= len(self.frames):
                self.stop()
                return False
        else:
            working = [row.key for row in u.rows if row.status == "working"]
            if not working or u.completion.pending:
                self.stop()
                return False
            if self.key not in working:
                self.key = working[0]
                self.started = now
                # Extra room above and to the left for the quill's full stroke.
                u.Sprite.Margin = Thickness(-8, -9, 0, -5)
                u.frame = None
            index = int((now - self.started) / .030) % 64
        u.Sprite.Source = self.frames[index]
        return True


class CompletionJump:
    # The looping preview's initial pause is replaced by the live idle pose.
    ends = tuple(accumulate([80, 80, 100] + [30] * 7 + [40] * 3 + [30] * 5 + [70, 60, 40, 40, 180]))

    def __init__(self, ui):
        self.ui = ui
        self.since = int(time() * 1000)
        self.seen = set()
        self.pending = []
        self.active_key = None
        self.started = None
        path = ui.project / "assets" / "completion.png"
        sheet = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad).Frames[0]
        self.frames = []
        for i in range(len(self.ends)):
            tile = CroppedBitmap(sheet, Int32Rect(i % 6 * 240, i // 6 * 320, 240, 320))
            tile.Freeze()
            self.frames.append(tile)
        self.layer = Canvas()
        self.layer.Visibility = Visibility.Collapsed
        self.image = Image()
        self.layer.Children.Add(self.image)
        ui.Pet.Children.Add(self.layer)
        self.badge = XamlReader.Parse("""
        <Button xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
                Cursor="Hand" Visibility="Collapsed" Focusable="False">
          <Button.Template>
            <ControlTemplate TargetType="Button">
              <Viewbox>
                <Grid Width="32" Height="34" Background="#01000000">
                  <Path Name="Bubble" RenderTransformOrigin=".5,.5" Stroke="White" StrokeThickness="2.2" StrokeLineJoin="Round"
                        Data="M 6,24 C -2,15 3,2 16,2 C 34,2 36,29 15,29 L 6,32 Z">
                    <Path.RenderTransform><ScaleTransform/></Path.RenderTransform>
                    <Path.Fill>
                      <LinearGradientBrush StartPoint="0,0" EndPoint=".3,1">
                        <GradientStop Color="#FF7792" Offset="0"/>
                        <GradientStop Color="#D6215B" Offset="1"/>
                      </LinearGradientBrush>
                    </Path.Fill>
                    <Path.Effect><DropShadowEffect Color="#582336" BlurRadius="3" ShadowDepth="1" Opacity=".38"/></Path.Effect>
                  </Path>
                  <Grid Width="16" Height="12" Margin="0,0,0,3" Name="Mail">
                    <Rectangle RadiusX="2.5" RadiusY="2.5" Fill="White"/>
                    <Path Stroke="#E83E69" StrokeThickness="1.6" Data="M 0,2 L 8,7.5 16,2"/>
                  </Grid>
                  <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center" Margin="0,0,0,4"
                       TextElement.Foreground="White" TextElement.FontSize="15" TextElement.FontWeight="Bold"/>
                </Grid>
              </Viewbox>
              <ControlTemplate.Triggers>
                <Trigger Property="HasContent" Value="True">
                  <Setter TargetName="Mail" Property="Visibility" Value="Collapsed"/>
                </Trigger>
                <Trigger Property="IsMouseOver" Value="True"><Setter Property="Opacity" Value=".88"/></Trigger>
                <Trigger Property="IsPressed" Value="True"><Setter Property="Opacity" Value=".68"/></Trigger>
              </ControlTemplate.Triggers>
            </ControlTemplate>
          </Button.Template>
        </Button>""")
        self.badge.Click += self.open_unread
        self.badge.RenderTransformOrigin = Point(.5, 1)
        self.pop = ScaleTransform(1, 1)
        self.badge.RenderTransform = self.pop
        self.has_mail = False
        self.badge.ApplyTemplate()
        self.bubble_scale = ScaleTransform(1, 1)
        self.badge.Template.FindName("Bubble", self.badge).RenderTransform = self.bubble_scale
        self.overlay = Canvas()
        self.overlay.Children.Add(self.badge)
        ui.Pet.Children.Add(self.overlay)

    def open_unread(self, sender, event):
        event.Handled = True
        u = self.ui
        unread = [row for row in u.reminders if row.status == "completed"]
        if len(unread) == 1:
            if u.open_thread(unread[0]):
                u.hide_popup()
        elif unread:
            u.show_popup("unread")

    def update_badge(self, index=None):
        edge = self.ui.edge
        self.bubble_scale.ScaleX = -1 if edge and edge.motion.direction < 0 and index is None else 1
        count = sum(row.status == "completed" for row in self.ui.reminders)
        if not count:
            self.has_mail = False
        self.badge.Content = ("9+" if count > 9 else str(count)) if count > 1 else None
        self.badge.IsHitTestVisible = bool(count)
        AutomationProperties.SetName(self.badge, "打开未读会话" if count == 1 else f"查看 {count} 条未读会话")
        if index is None or index == len(self.frames) - 1:
            if index is None and self.started is not None:
                return
            if not count:
                self.badge.Visibility = Visibility.Collapsed
                return
            size, left, top = 23, 88, -4
            if self.ui.edge:
                side = self.ui.edge.motion.direction
                handle = self.ui.EdgeHandle
                left = Canvas.GetLeft(handle) + (0 if side == 1 else handle.Width - size)
                # Allow for the 34:32 bubble aspect ratio and its shadow.
                top = Canvas.GetTop(handle) - size * 34 / 32 - 8
        elif 8 <= index <= 21:
            size = {8: 22, 9: 36, 10: 43, 11: 40, 20: 32, 21: 26}.get(index, 37)
            left = 94 - size / 2
            top = Canvas.GetTop(self.image) + 32 - size
        else:
            self.badge.Visibility = Visibility.Collapsed
            return
        g = self.ui.layout.last_geometry
        if g:
            top = max(top, (g.work.top - g.y) / (g.sy * self.ui.pet_size) + 1)
        self.badge.Width = size
        Canvas.SetLeft(self.badge, left)
        Canvas.SetTop(self.badge, top)
        if count and not self.has_mail:
            self.has_mail = True
            # The jump already includes a drawn bounce.
            if index is None and SystemParameters.ClientAreaAnimation:
                for prop in (SCALE_X, SCALE_Y):
                    pulse(self.pop, prop, [(0, .84), (110, 1.07), (180, .99), (240, 1)])
        self.badge.Visibility = Visibility.Visible

    def observe(self, rows):
        # Unread turns may outlive the normal five-minute snapshot window.
        unread = {row.key for row in rows if row.status == "completed"}
        self.pending = [key for key in self.pending if key in unread]
        if self.active_key is not None and self.active_key not in unread:
            self.stop()
        for row in rows:
            if row.status == "completed" and row.updated >= self.since and row.key not in self.seen:
                self.seen.add(row.key)
                self.pending.append(row.key)

    def stop(self):
        if self.started is not None:
            self.started = None
            self.active_key = None
            self.layer.Visibility = Visibility.Collapsed
            self.ui.Sprite.Opacity = self.ui.EdgeLayer.Opacity = 1
            self.update_badge()

    def tick(self, now, *, pat_finished=False):
        u = self.ui
        if self.started is not None and self.active_key is None and self.pending:
            self.stop()
        if self.started is None:
            if u.drag or (u.edge and u.edge.motion.phase in ("enter", "jump")):
                return False
            if not self.pending and (not pat_finished or u.edge or random.random() >= .5):
                return False
            g = u.layout.geometry()
            if not g:
                return False
            # Fit the full arc when there is little room above the pet.
            scale = min(.53, (103 + (g.y - g.work.top) / g.sy) / 304)
            self.image.Width, self.image.Height = 240 * scale, 320 * scale
            Canvas.SetLeft(self.image, u.Pet.ActualWidth / 2 - 120 * scale)
            Canvas.SetTop(self.image, 103 - 304 * scale)
            if self.pending:
                self.active_key = self.pending.pop(0)
            else:
                self.badge.Visibility = Visibility.Collapsed
            self.started = now
            u.Sprite.Opacity = u.EdgeLayer.Opacity = 0
            self.layer.Visibility = Visibility.Visible
        index = bisect_right(self.ends, (now - self.started) * 1000)
        if index == len(self.frames):
            self.stop()
            return False
        self.image.Source = self.frames[index]
        if self.active_key is not None:
            self.update_badge(index)
        return True


VIS, HIDDEN, OFF = Visibility.Visible, Visibility.Hidden, Visibility.Collapsed
WIDTH, HEIGHT, OPACITY = FrameworkElement.WidthProperty, FrameworkElement.HeightProperty, UIElement.OpacityProperty
SCALE_X, SCALE_Y = ScaleTransform.ScaleXProperty, ScaleTransform.ScaleYProperty
ACTIVE = {"working", "approval"}
DETAIL = {"working": "正在思考…", "approval": "打开会话查看审批请求", "completed": "已完成",
          "stopped": "已停止", "failed": "任务失败，打开会话查看详情"}
ELEMENTS = """EdgeLayer EdgeSprite EdgeHandle Notice CompletionMark CloseNotice StatusText NoticeText NoticeCopy TurnActions FollowTurn StopTurn
Dock DockPlacement DockSurface Compose More BellBadge BellCount ReminderBell ReminderChevron ReminderPopup
ReminderRoot ReminderSelector ReminderSelectorScale StackView StackFront StackTop StackStop StackClose
StackComposerHost StackFollow StackRearOne StackRearOneScale StackRearTwo StackRearTwoScale ReminderList
ReminderListView Composer DockComposerHost FollowComposerHost Draft DraftHint SendDraft Pet Sprite PetScale
DockIcons Panel PanelPlacement PanelFrame PanelSheen PanelScale PanelContent EmptyNotice Fallback""".split()
PET_SIZE_MIN, PET_SIZE_MAX = 80, 160
PET_SIZES = tuple(percent / 100 for percent in range(PET_SIZE_MIN, PET_SIZE_MAX + 1))
DEFAULT_PET_SIZE = 1.


def pet_size_value(value):
    try:
        value = float(value)
    except (TypeError, ValueError):
        return DEFAULT_PET_SIZE
    if value != value:
        return DEFAULT_PET_SIZE
    percent = round(value * 100)
    if not PET_SIZE_MIN <= percent <= PET_SIZE_MAX:
        return DEFAULT_PET_SIZE
    return PET_SIZES[percent - PET_SIZE_MIN]


def binding(**values):
    model = ExpandoObject()
    data = IDictionary[String, Object](model)
    for key, value in values.items():
        data[key] = Boolean(value) if isinstance(value, bool) else value
    return model


def get_binding(model, key):
    if model is not None:
        data = IDictionary[String, Object](model)
        return data[key] if data.ContainsKey(key) else None
    return None


def alpha_box(image):
    bitmap = FormatConvertedBitmap(image, PixelFormats.Bgra32, None, 0)
    width = image.PixelWidth
    stride = width * 4
    pixels = Array.CreateInstance(Byte, stride * image.PixelHeight)
    bitmap.CopyPixels(pixels, stride, 0)
    alpha = bytes(pixels)[3::4]
    indices = [i for i, a in enumerate(alpha) if a > 120]
    if not indices:
        return None
    columns = [i % width for i in indices]
    return min(columns), indices[0] // width, max(columns) + 1, indices[-1] // width + 1


def visible_bounds(image):
    left, top, right, bottom = alpha_box(image)
    return (left + right) / 2, top, bottom


def add_look_frames(frames):
    from System.Windows.Media import Geometry, RectangleGeometry

    def load(name):
        file = Path(__file__).resolve().parents[1] / "assets" / name
        return BitmapDecoder.Create(Uri(str(file)), getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad).Frames[0]

    # The same body and foreground quill are registered to the idle foot line.
    turns = load("reading-turn.png")
    for i in range(6):
        pose = CroppedBitmap(turns, Int32Rect(i * 384, 0, 384, 416))
        pose.Freeze()
        frames[8, i] = pose

    body = CroppedBitmap(load("look-up.png"), Int32Rect(0, 0, 543, 724))
    body_rect = Rect(-7.17, -28.8, 206.34, 275.12)
    foreground = Geometry.Parse("M 0,132 L 43,132 L 43,121 Q 44,106 51,115 L 65,132 L 192,132 L 192,208 L 0,208 Z")
    for half, name in enumerate(("heads-right.png", "heads-left.png")):
        sheet = load(name)
        for index in range(16):
            # The side view with lowered eyes precedes the raised gaze.
            source = {7: 8, 8: 7}.get(index, index) if half else index
            head = CroppedBitmap(sheet, Int32Rect(source % 4 * 313, source // 4 * 313, 313, 313))
            left, top, right, bottom = alpha_box(head)
            center = (left + right) / 2
            width = right - left
            sx, sy = 148 / width, 137 / (bottom - top)
            group = DrawingGroup()
            dc = group.Open()
            cell = Rect(0, 0, CELL_WIDTH, CELL_HEIGHT)
            dc.DrawRectangle(Brushes.Transparent, None, cell)
            dc.DrawImage(head, Rect(96 - center * sx, 5 - top * sy, 313 * sx, 313 * sy))
            dc.PushClip(foreground)
            dc.DrawImage(body, body_rect)
            dc.Pop()
            dc.Close()
            group.ClipGeometry = RectangleGeometry(cell)
            result = DrawingImage(group)
            result.Freeze()
            frames[9 + half * 2 + index // 8, index % 8] = result


def hover_mask(frames):
    from System.Windows.Media import DrawingVisual
    from System.Windows.Media.Imaging import RenderTargetBitmap

    # A stable silhouette prevents an animated wing from retriggering entry.
    visual = DrawingVisual()
    context = visual.RenderOpen()
    for (row, _), image in frames.items():
        if row in (0, 4, 9, 10, 11, 12):
            context.DrawImage(image, Rect(0, 0, CELL_WIDTH, CELL_HEIGHT))
    context.Close()
    bitmap = RenderTargetBitmap(CELL_WIDTH, CELL_HEIGHT, 96, 96, PixelFormats.Pbgra32)
    bitmap.Render(visual)
    pixels = Array.CreateInstance(Byte, CELL_WIDTH * CELL_HEIGHT * 4)
    bitmap.CopyPixels(pixels, CELL_WIDTH * 4, 0)
    return bytes(pixels)[3::4]


def read_frames(path):
    try:
        atlas = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad).Frames[0]
    except Exception:
        return {}
    if atlas.PixelWidth != 1536 or atlas.PixelHeight not in (1872, 2288):
        return {}
    # Shared by desktop dragging and the gallery. Rows are right, then left.
    run_path = Path(__file__).resolve().parents[1] / "assets" / "running.png"
    running = BitmapDecoder.Create(Uri(str(run_path)), getattr(BitmapCreateOptions, "None"),
                                   BitmapCacheOption.OnLoad).Frames[0]
    frames = {}
    for row, count in {(row, count) for row, count, _ in ROWS.values()}:
        sheet, strip = (running, row - 1) if row in (1, 2) else (atlas, row)
        for column in range(count):
            crop = CroppedBitmap(sheet, Int32Rect(column * CELL_WIDTH, strip * CELL_HEIGHT, CELL_WIDTH, CELL_HEIGHT))
            crop.Freeze()
            frames[row, column] = crop
    add_look_frames(frames)
    return frames


def interval(ms, callback):
    timer = DispatcherTimer()
    timer.Interval = TimeSpan.FromMilliseconds(ms)
    timer.Tick += callback
    return timer


class DesktopPet:
    def __init__(self, project, window):
        self.project, self.window = project, window
        self.codex = Codex(project)
        self.layout = Layout(self)
        self.quota_window = self.quota_job = None
        self.quota_due = monotonic() + 12
        self.quota_last = 0
        self.quota_retry_at = 0
        self.quota_retried = False
        self.quota_hide = self.quota_alert_until = 0
        self.quota_state = None
        self.connection = ("checking", None)
        self.size_window = self.size_slider = self.size_value = None
        self.size_updating = False
        self.restart_requested = False
        self.placement_restored = False
        for name in ELEMENTS:
            element = window.FindName(name)
            if element is None:
                raise RuntimeError(f"The existing layout is missing {name}")
            setattr(self, name, element)
        self.pet_size = pet_size_value(read_json(self.codex.state / "settings.json").get("petSize"))
        self.pet_size_scale = ScaleTransform(self.pet_size, self.pet_size)
        self.Pet.RenderTransformOrigin = Point(.5, 1)
        self.Pet.RenderTransform = self.pet_size_scale
        bundled = project / "assets" / "spritesheet.png"
        self.frames = read_frames(bundled if bundled.is_file() else
                                  self.codex.home / "pets" / "xiaolemi" / "spritesheet.webp")
        if self.frames:
            idle = BitmapDecoder.Create(Uri(str(project / "assets" / "idle.gif")),
                                        getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad)
            for i, frame in enumerate(idle.Frames):
                frame.Freeze()
                self.frames[-52, i] = frame
        self.animation = Animation(next_frame=monotonic() + 14)
        self.reading_turn = ReadingTurn()
        self.pointer_filter = PointerFilter()
        self.quiet = QuietIdle()
        settings = read_json(self.codex.state / "settings.json")
        self.music_enabled = settings.get("cloudMusic", True)
        self.perch_enabled = settings.get("windowPerch", True)
        radius = settings.get("perchRadius", DEFAULT_RADIUS)
        self.perch_radius = max(10, min(120, radius)) if isinstance(radius, int) else DEFAULT_RADIUS
        self.motion = WindowMotion(self.queue_follow)
        self.follow_queued = False
        self.follow_clicked = settings.get("followClickedWindow", False)
        self.click_down = False
        self.pending_window = None
        self.perch = None
        self.perch_rendering = False
        self.perch_check_at = 0
        self.perch_candidate = self.perch_ignored = None
        self.playback = Playback()
        self.listening = Listening()
        if self.frames:
            self.listening.load(project / "assets" / "listening.png", self.frames)
        self.audio_check = None
        self.audio_pool = ThreadPoolExecutor(max_workers=1, initializer=initialize_audio,
                                             thread_name_prefix="pet-audio")
        self.release_offset = TranslateTransform()
        self.Sprite.RenderTransform = self.release_offset
        self.momentum = None
        self.body_hover = False
        self.hover_pixels = hover_mask(self.frames) if self.frames else None
        self.edge_images = load_edge_frames(project / "assets" / "edge") if self.frames else {}
        self.edge = None
        self.landing_until = 0
        self.frame = None
        if self.frames:
            self.Fallback.Visibility = OFF
            self.Sprite.Visibility = VIS
            self.render_frame()
        self.grab_cursor = Cursor(str(project / "assets" / "grab.cur"))
        self.rows = self.reminders = []
        self.jobs = []
        self.dismissed = {}
        self.follow_drafts = {}
        self.new_draft = ""
        self.current = self.pinned = self.follow = self.follow_job = None
        self.follow_popup = False
        self.follow_error = self.launch_error = self.busy_thread = self.branch = None
        self.pinned_located = self.sending = self.closing = False
        self.hidden = self.fullscreen = False
        self.drag = None
        self.pulled_from_edge = False
        self.pat = HeadPat(self)
        self.completion = CompletionJump(self)
        self.writing = Writing(self)
        self.nap = Nap(self)
        self.drained = QuotaDrained(self)
        self.dock_until = 0
        self.dock_shape = "idle"
        self.mode = self.reminder_mode = ""
        self.list_signature = None
        self.selected_card = None
        self.stack_count = -1
        self.tray = self.tray_menu = self.tray_toggle = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pet-state")
        self.snapshot = None
        self.menu = ContextMenu()
        self.menu.Style = window.FindResource("PetMenu")
        self.menu_row = window.FindResource("PetMenuRow")
        self.Pet.ContextMenu = self.menu
        self.popup_close_timer = interval(190, self.finish_popup_close)
        self.popup_select_timer = interval(165, self.finish_selection)
        self.status_timer = interval(500, self.tick_status)
        self.dock_timer = interval(50, self.tick_dock)
        self.animation_timer = interval(25, self.tick_animation)
        area = SystemParameters.WorkArea
        window.Left = area.Right - window.Width / 2 - 82
        window.Top = area.Bottom - 290
        self.connect()

    def connect(self):
        self.window.Loaded += self.window_loaded
        self.window.Closing += self.close_requested
        self.window.PreviewKeyDown += self.escape_window
        self.window.Deactivated += lambda *_: self.set_panel("") if not self.ReminderPopup.IsOpen and not self.pinned else None
        self.Dock.SizeChanged += lambda *_: self.layout.update()
        self.Panel.SizeChanged += lambda _, event: self.layout.update(True) if event.HeightChanged else None
        self.Notice.Click += lambda *_: self.open_thread(self.current)
        self.CloseNotice.Click += lambda *_: self.close_notice()
        self.Compose.Click += lambda *_: self.compose()
        self.SendDraft.Click += lambda *_: self.submit()
        self.FollowTurn.Click += lambda *_: self.open_follow(self.current)
        self.StopTurn.Click += lambda *_: self.control(self.active_job(self.current), "stop")
        self.Draft.TextChanged += lambda *_: self.draft_changed()
        self.Draft.KeyDown += self.draft_key
        self.Pet.MouseEnter += self.mouse_enter
        self.Pet.MouseLeave += self.mouse_leave
        self.Dock.MouseLeave += lambda *_: self.hold_dock()
        self.Pet.MouseLeftButtonDown += self.mouse_down
        self.Pet.MouseMove += self.mouse_move
        self.Pet.MouseLeftButtonUp += self.mouse_up
        self.Pet.MouseWheel += self.mouse_wheel_size
        self.Pet.LostMouseCapture += self.mouse_released
        self.Pet.ContextMenuOpening += lambda *_: self.update_menu()
        self.More.Click += lambda *_: self.hide_popup() if self.ReminderPopup.IsOpen else self.show_popup("stack")
        self.StackTop.Click += lambda *_: self.open_stack()
        self.StackFollow.Click += lambda *_: self.open_follow(self.model_row(self.StackTop.Content), True)
        self.StackStop.Click += lambda *_: self.control(self.active_job(self.model_row(self.StackTop.Content)), "stop")
        self.StackClose.Click += lambda *_: self.close_follow()
        self.ReminderRoot.PreviewKeyDown += self.escape_popup
        self.ReminderPopup.Closed += self.popup_closed
        self.ReminderPopup.CustomPopupPlacementCallback = CustomPopupPlacementCallback(self.layout.popup_placement)
        self.ReminderList.AddHandler(ButtonBase.ClickEvent, RoutedEventHandler(self.list_clicked))

    def window_loaded(self, *_):
        self.layout.update()
        if not self.placement_restored:
            self.placement_restored = True
            self.restore_placement()

    def run(self):
        app = Application()
        app.ShutdownMode = ShutdownMode.OnMainWindowClose
        app.MainWindow = self.window
        app.Startup += self.startup
        try:
            return app.Run()
        finally:
            self.dispose()

    def startup(self, *_):
        self.init_tray()
        self.update_visibility()
        self.update_window()
        for timer in (self.status_timer, self.dock_timer, self.animation_timer):
            timer.Start()

    def dispose(self):
        self.closing = True
        self.motion.close()
        self.stop_perch_render()
        if self.edge:
            self.edge.unsubscribe()
        for timer in (self.status_timer, self.dock_timer, self.animation_timer, self.popup_close_timer, self.popup_select_timer):
            timer.Stop()
        if self.quota_window:
            self.quota_window.Close()
        if self.size_window:
            self.size_window.Close()
        if self.tray:
            self.tray.Dispose()
        if self.tray_menu:
            self.tray_menu.Dispose()
        self.executor.shutdown(wait=False, cancel_futures=True)
        self.audio_pool.shutdown(wait=False, cancel_futures=True)

    def close_requested(self, _, event):
        from System.Windows import MessageBox, MessageBoxButton, MessageBoxResult
        if any(job.process.poll() is None for job in self.jobs) or (self.quota_job and self.quota_job.process.poll() is None):
            MessageBox.Show("桌宠还有任务在运行，请等这一轮结束后再退出。", "小蕾米")
            event.Cancel = True
        elif any(text.strip() for text in (self.Draft.Text, self.new_draft, *self.follow_drafts.values())):
            event.Cancel = MessageBox.Show("还有未发送的草稿。关闭桌宠？", "小蕾米", MessageBoxButton.YesNo) != MessageBoxResult.Yes
        self.closing = not event.Cancel
        if event.Cancel:
            self.restart_requested = False
        else:
            self.save_placement()

    @property
    def busy(self):
        return bool(self.sending or (self.follow_job and self.follow_job.control))

    def init_tray(self):
        self.tray_menu = ContextMenuStrip()
        self.tray_toggle = self.tray_menu.Items.Add("隐藏桌宠")
        self.tray_toggle.Click += lambda *_: self.set_hidden(not self.hidden)
        quota = self.tray_menu.Items.Add("查看 Codex 额度")
        quota.Click += lambda *_: self.show_quota()
        self.tray_start = self.tray_menu.Items.Add("开机自启")
        self.tray_start.Click += self.toggle_login
        self.tray_menu.Opening += lambda *_: setattr(self.tray_start, "Checked", login.enabled(self.project))
        self.tray_menu.Items.Add(ToolStripSeparator())
        close = self.tray_menu.Items.Add("退出桌宠")
        close.Click += lambda *_: self.window.Close()
        self.tray = NotifyIcon()
        from System.Drawing import Icon
        icon = self.project / "assets" / "leimi.ico"
        self.tray.Icon = Icon(str(icon)) if icon.exists() else SystemIcons.Application
        self.tray.Text = "小蕾米 · Codex 桌宠"
        self.tray.ContextMenuStrip = self.tray_menu
        self.tray.DoubleClick += lambda *_: self.set_hidden(False)
        self.tray.Visible = True

    def set_hidden(self, state):
        self.hidden = state
        if self.tray_toggle:
            self.tray_toggle.Text = "显示桌宠" if state else "隐藏桌宠"
        self.update_visibility()

    def update_visibility(self):
        self.fullscreen = foreground_fullscreen()
        if self.fullscreen:
            if self.quota_window and self.quota_window.IsVisible:
                self.quota_window.Hide()
            if self.size_window and self.size_window.IsVisible:
                self.size_window.Hide()
        if not self.fullscreen and not self.hidden:
            if not self.window.IsVisible:
                self.window.Show()
            return
        if self.size_window and self.size_window.IsVisible:
            self.size_window.Hide()
        if self.window.IsVisible:
            self.popup_close_timer.Stop()
            self.popup_select_timer.Stop()
            self.selected_card = self.list_signature = None
            self.ReminderPopup.IsOpen = self.menu.IsOpen = False
            if self.Pet.IsMouseCaptured:
                self.Pet.ReleaseMouseCapture()
            self.window.Hide()

    def tick_status(self, *_):
        if self.read_restart():
            return
        if self.music_enabled:
            if self.audio_check is not None and self.audio_check.done():
                check, self.audio_check = self.audio_check, None
                was_playing = self.playback.playing
                self.playback.observe(None if check.exception() else check.result(), monotonic())
                if was_playing and not self.playback.playing:
                    self.nap.next_check = monotonic() + 15
                    self.stop_listening()
            if self.audio_check is None and not self.closing:
                self.audio_check = self.audio_pool.submit(cloud_music_active)
        self.update_visibility()
        if not self.animation.dragging and (g := self.layout.geometry()):
            self.layout.move(g, g.x, g.y, g.work)
        if self.snapshot and self.snapshot.done():
            try:
                self.rows = self.snapshot.result()
            except (OSError, ValueError):
                pass
            self.snapshot = None
        if self.snapshot is None:
            self.snapshot = self.executor.submit(self.codex.snapshots, False)
        self.update_jobs()
        self.update_quota()
        self.sync_connection()
        self.update_window()

    def read_restart(self):
        request_path = self.codex.state / "python-restart.json"
        request = read_json(request_path)
        if not request:
            return False
        try:
            request_path.unlink(missing_ok=True)
        except OSError:
            return False
        if request.get("pid") != os.getpid() or not isinstance(request.get("at"), (int, float)) or abs(time() - request["at"]) > 60:
            return False
        self.restart_requested = True
        self.window.Close()
        return True

    def stop_listening(self):
        if self.listening.started is not None:
            self.listening.started = None
            self.Sprite.RenderTransform = self.release_offset
            self.render_frame(self.perch.pose(monotonic(), SystemParameters.ClientAreaAnimation)
                              if self.perch and self.perch.landed else (0, 0))

    def render_frame(self, frame=None):
        frame = frame or self.animation.advance(monotonic())
        image = self.frames.get(frame)
        if image is not None and self.frame != frame:
            self.frame = frame
            self.Sprite.Source = image

    def tick_animation(self, *_):
        if not self.window.IsVisible or not self.frames or not PresentationSource.FromVisual(self.Pet):
            return
        point = cursor_position()
        now = monotonic()
        if self.perch_enabled and self.follow_clicked:
            self.observe_click(point, now)
        local = self.Pet.PointFromScreen(Point(point.x, point.y))
        dx = local.X - self.Pet.ActualWidth / 2
        dy = local.Y - self.Pet.ActualHeight * .43
        if self.perch and not self.drag:
            if self.perch_rendering and not self.perch.landed:
                return
            self.stop_perch_render()
            if not self.perch.follow(self, now):
                self.detach_perch()
            elif not self.perch.landed:
                self.render_frame(self.perch.pose(now, True))
                return
        work_allowed = not self.perch or now >= self.perch.start + self.perch.duration + 3.84
        if self.listening.started is not None and (
            not self.playback.playing or self.drag or self.edge or self.pat.started is not None
            or self.completion.pending or self.drained.pending or not SystemParameters.ClientAreaAnimation
            or (work_allowed and any(row.status == "working" for row in self.rows))
            or (not self.perch and (self.animation.state != "idle" or dx*dx + dy*dy <= NEARBY_RADIUS**2))
        ):
            self.stop_listening()
        petting = self.pat.started is not None
        if petting and self.pat.tick(now, dx, local.Y):
            return
        if petting:
            self.dock_until = 0
            self.render_frame((0, 2))
            self.pointer_filter.leave = now + .09
            self.body_hover = self.reading_turn.moving = False
            self.update_dock()
        # A finished pat keeps its 50% happy jump even when the pointer has
        # already left. The dock expands only while the pointer is near, which
        # update_dock() checks separately.
        pat_finished = petting and SystemParameters.ClientAreaAnimation
        if self.drained.tick(now):
            return
        if not petting and self.nap.tick(now, dx, dy):
            return
        # Give a new landing two full rocking cycles before normal work resumes.
        if work_allowed and self.writing.tick(now):
            return
        if now >= self.landing_until and self.completion.tick(now, pat_finished=pat_finished):
            return
        if self.edge:
            self.edge.tick(point, monotonic())
            return
        if monotonic() < self.landing_until:
            return
        if self.perch:
            if self.music_enabled and self.playback.playing and not self.drag and SystemParameters.ClientAreaAnimation:
                if self.listening.started is None:
                    self.Sprite.RenderTransform = self.listening.scale
                self.render_frame(self.listening.pose(now))
            else:
                self.render_frame(self.perch.pose(now, SystemParameters.ClientAreaAnimation))
            return
        if self.pulled_from_edge and self.drag and self.animation.state in ("left", "right"):
            now = monotonic()
            if now >= self.run_until:
                self.animation.set_state(self.animation.rest, now)
        sprite = self.Sprite.PointFromScreen(Point(point.x, point.y))
        width, height = self.Sprite.ActualWidth, self.Sprite.ActualHeight
        on_pet = False
        if 0 <= sprite.X < width and 0 <= sprite.Y < height:
            x = int(sprite.X * CELL_WIDTH / width)
            y = int(sprite.Y * CELL_HEIGHT / height)
            on_pet = self.hover_pixels[y * CELL_WIDTH + x] >= 64
        allow_motion = self.drag is None and SystemParameters.ClientAreaAnimation
        tracking = allow_motion and self.animation.state == "idle"
        hover = on_pet and tracking
        if tracking:
            if self.pointer_filter.passing(dx, dy, now) and self.frame is not None:
                return
            if hover:
                self.pointer_filter.leave = now + .075
            elif now < self.pointer_filter.leave:
                return
        if not tracking or dx*dx + dy*dy <= NEARBY_RADIUS**2:
            self.quiet.clip = None
            self.quiet.due = max(self.quiet.due, now + 3)
        if hover != self.body_hover:
            self.body_hover = hover
            if not self.drag:
                self.scale(1.055 if hover else 1, 130)
        if hover and self.frame is not None:
            self.reading_turn.moving = False
            if self.frame[0] not in (8, 9, 10, 11, 12):
                self.render_frame((0, 0))
            return
        pose = self.animation.pointer(dx, dy, now, allow_motion, on_pet=False)
        if tracking:
            base = (0, 0) if self.frame and self.frame[0] < 0 else self.frame
            if pose is None and (self.quiet.clip or base is None or base[0] == 0):
                if self.playback.playing:
                    self.quiet.clip = None
                    self.quiet.due = now + 4
                    if self.listening.started is None:
                        self.Sprite.RenderTransform = self.listening.scale
                    self.render_frame(self.listening.pose(now))
                    return
                self.listening.started = None
                self.render_frame(self.quiet.pose(now, self.frames))
                return
            pose = self.reading_turn.update(base, pose, now)
            if pose == (0, 0):
                self.animation.frame = 0
                self.animation.next_frame = now + 14
        else:
            self.reading_turn.moving = False
        self.render_frame(pose if pose in self.frames else None)

    def tick_dock(self, *_):
        if self.window.IsVisible:
            self.check_perch(monotonic())
            self.update_dock()

    def mouse_enter(self, *_):
        if self.edge:
            return
        self.update_dock()

    def mouse_leave(self, *_):
        if self.edge:
            return
        if self.drag is None:
            self.scale(1, 145)
        self.hold_dock()

    def hold_dock(self):
        if self.pat.started is not None:
            return
        self.dock_until = monotonic() + 0.43

    def mouse_down(self, sender=None, event=None):
        self.drained.stop()
        if self.size_window and self.size_window.IsVisible:
            self.size_window.Hide()
        self.body_hover = False
        self.stop_listening()
        self.nap.stop()
        self.completion.stop()
        self.writing.stop()
        self.pat_click = self.pat.started is not None
        self.landing_until = 0
        if self.edge and self.edge.motion.phase in ("enter", "jump"):
            return
        if g := self.layout.geometry():
            p = cursor_position()
            if self.edge and event is not None and event.ClickCount == 2:
                event.Handled = True
                self.edge.jump(p, g, monotonic())
                return
            offset_x = self.edge.grip_x(p, g) if self.edge else (p.x - g.x) / g.sx
            self.drag = p.x, p.y, offset_x, (p.y - g.y) / g.sy
            self.momentum = DragMomentum(p, monotonic())
            self.release_offset.BeginAnimation(TranslateTransform.XProperty, None)
            self.release_offset.BeginAnimation(TranslateTransform.YProperty, None)
            self.last_drag_x = p.x
            if not self.pat_click:
                self.Pet.Cursor = self.grab_cursor
            self.Pet.CaptureMouse()
            if not self.edge:
                self.scale(.98, 80)

    def attach_edge(self, point, g, work, side, now):
        if self.size_window and self.size_window.IsVisible:
            self.size_window.Hide()
        self.landing_until = 0
        # Keep capture across transitions. Rebase the next pull at the wall.
        offset_y = self.drag[3]
        x = work.left if side == 1 else work.right
        self.layout.move(g, x, point.y - offset_y * g.sy, work)
        g = self.layout.geometry() or g
        self.drag = point.x, point.y, self.drag[2], offset_y
        self.animation.set_state(self.animation.rest, now)
        self.edge = EdgePlayer(self, g, side, now)
        self.update_dock()

    def mouse_move(self, _, event):
        if self.drag is None or event.LeftButton != MouseButtonState.Pressed:
            return
        # Process wall crossings even when the pointer reverses between renders.
        if not (g := self.layout.geometry()):
            return
        x, y, offset_x, offset_y = self.drag
        p = cursor_position()
        if self.edge:
            self.edge.pull(p, g, monotonic())
            return
        if not self.animation.dragging and abs(p.x - x) / g.sx < SystemParameters.MinimumHorizontalDragDistance and abs(p.y - y) / g.sy < SystemParameters.MinimumVerticalDragDistance:
            return
        if self.pat.started is not None:
            self.pat.stop()
            self.Pet.Cursor = self.grab_cursor
        if not self.animation.dragging:
            self.perch_ignored = title_bar(self.perch.hwnd) if self.perch else None
            if self.perch:
                self.detach_perch()
        self.animation.dragging = True
        threshold = 3 * g.sx if self.pulled_from_edge else 1
        reversing = ((self.animation.state == "left" and p.x > self.last_drag_x) or
                     (self.animation.state == "right" and p.x < self.last_drag_x))
        if reversing and not self.pulled_from_edge:
            threshold = 6 * g.sx
        if abs(p.x - self.last_drag_x) > threshold:
            now = monotonic()
            self.landing_until = 0
            self.run_until = now + .16
            self.animation.set_state("left" if p.x < self.last_drag_x else "right", now)
            self.last_drag_x = p.x
        work = work_area(p.x, p.y)
        if self.momentum:
            self.momentum.move(p, monotonic(), g)
        if self.edge_images and (side := pointer_side(p, work, g.sx)):
            self.attach_edge(p, g, work, side, monotonic())
            return
        self.layout.move(g, p.x - offset_x * g.sx, p.y - offset_y * g.sy, work)

    def mouse_up(self, *_):
        clicked = self.drag is not None and not self.animation.dragging and not self.edge
        if self.drag is not None and self.edge and (g := self.layout.geometry()):
            self.edge.pull(cursor_position(), g, monotonic())
        elif self.animation.dragging and self.edge_images and (g := self.layout.geometry()):
            side = snap_side(self.layout, g)
            if self.pulled_from_edge:
                side = pointer_side(cursor_position(), g.work, g.sx)
            if side:
                self.animation.set_state(self.animation.rest, monotonic())
                self.edge = EdgePlayer(self, g, side, monotonic())
                self.update_dock()
        if (self.animation.dragging and not self.edge and self.perch_enabled
                and (g := self.layout.geometry())
                and min(g.x - g.work.left, g.work.right - g.x) > self.layout.side_margin(g) + g.sx):
            self.try_perch(g, monotonic(), cursor_position())
        self.Pet.ReleaseMouseCapture()
        if clicked:
            if self.pat_click:
                self.pat.finish(monotonic())
                return
            if not self.current or not self.open_thread(self.current):
                self.open_desktop()
            p = cursor_position()
            local = self.Pet.PointFromScreen(Point(p.x, p.y))
            self.pat.start(monotonic(), local.X - self.Pet.ActualWidth / 2)

    def mouse_released(self, *_):
        if self.edge and self.edge.rendering:
            self.edge.released_at = monotonic()
        self.drag = None
        if self.animation.dragging and not self.edge and (g := self.layout.geometry()):
            self.layout.move(g, g.x, g.y, g.work)
            if self.momentum and not self.pulled_from_edge and SystemParameters.ClientAreaAnimation:
                now = monotonic()
                self.momentum.move(cursor_position(), now, g)
                dx, dy = self.momentum.offset(now)
                side = self.layout.side_margin(g) - 4 * g.sx
                dx = max(min(0, (g.work.left + side - g.x) / g.sx),
                         min(dx, max(0, (g.work.right - side - g.x) / g.sx)))
                dy = max(dy, min(0, (g.work.top - g.y) / g.sy + 2))
                for prop, distance in ((TranslateTransform.XProperty, dx), (TranslateTransform.YProperty, dy)):
                    a = distance / self.pet_size
                    if abs(a) >= .6:
                        pulse(self.release_offset, prop, [(0, 0), (35, .62*a), (70, .92*a),
                              (95, a), (130, .88*a), (205, 0), (250, -.19*a), (295, -.09*a), (350, 0)])
        self.momentum = None
        self.pulled_from_edge = False
        self.animation.dragging = False
        self.Pet.Cursor = Cursors.Arrow
        self.scale(1, 140)
        self.update_window()
        if not (self.edge and self.edge.rendering):
            self.save_placement()

    def scale(self, value, ms):
        tween(self.PetScale, SCALE_X, value, ms)
        tween(self.PetScale, SCALE_Y, value, ms)

    def set_pet_size(self, value, *, persist=True):
        size = pet_size_value(value)
        changed = size != self.pet_size
        self.pet_size = size
        self.pet_size_scale.ScaleX = self.pet_size_scale.ScaleY = size
        if not changed:
            return
        if g := self.layout.geometry():
            self.layout.move(g, g.x, g.y, g.work)
        self.update_dock()
        self.sync_size_window()
        if persist:
            self.update_settings(petSize=size)
            self.save_placement()

    def update_settings(self, **values):
        try:
            self.codex.state.mkdir(parents=True, exist_ok=True)
            settings = read_json(self.codex.state / "settings.json")
            settings.update(values)
            write_json(self.codex.state / "settings.json", settings)
        except OSError:
            pass

    def placement_state(self):
        g = self.layout.geometry()
        if not g:
            return None
        work = g.work
        return {"side": self.edge.motion.direction if self.edge is not None else 0,
                "x": round(g.x, 2), "y": round(g.y, 2),
                "work": [int(work.left), int(work.top), int(work.right), int(work.bottom)]}

    def save_placement(self):
        placement = self.placement_state()
        if placement is not None:
            self.update_settings(placement=placement)

    def restore_placement(self):
        saved = read_json(self.codex.state / "settings.json").get("placement")
        if not isinstance(saved, dict):
            return
        try:
            side = int(saved.get("side", 0))
            x, y = float(saved["x"]), float(saved["y"])
            left, top, right, bottom = (float(value) for value in saved["work"])
        except (KeyError, TypeError, ValueError):
            return
        if side not in (-1, 0, 1) or not all(isfinite(value) for value in (x, y, left, top, right, bottom)):
            return
        if right <= left or bottom <= top or not (g := self.layout.geometry()):
            return
        work = work_area(x, y)
        if not work:
            return
        dx, dy = x - left, y - top
        if side:
            target_x = work.left if side == 1 else work.right
            self.layout.move(g, target_x, work.top + dy, work)
            g = self.layout.geometry()
            if g:
                self.edge = EdgePlayer(self, g, side, monotonic(), restored=True)
                self.update_dock()
        else:
            self.layout.move(g, work.left + dx, work.top + dy, work)

    def adjust_pet_size(self, direction):
        if self.edge is not None:
            return
        index = PET_SIZES.index(self.pet_size) + direction
        if 0 <= index < len(PET_SIZES):
            self.set_pet_size(PET_SIZES[index])

    def mouse_wheel_size(self, _, event):
        if self.edge is not None or not event.Delta:
            return
        self.adjust_pet_size(1 if event.Delta > 0 else -1)
        event.Handled = True

    def show_size_window(self, *, perch=False, gallery=False, connection=False):
        if self.edge is not None and not (perch or gallery or connection):
            return
        if not self.size_window:
            self.size_window = XamlReader.Parse((self.project / "ui" / "PetSizeWindow.xaml").read_text(encoding="utf-8-sig"))
            self.size_slider = self.size_window.FindName("SizeSlider")
            self.size_value = self.size_window.FindName("SizeValue")
            self.size_slider.ValueChanged += self.size_slider_changed
            self.size_window.FindName("ResetSize").Click += lambda *_: self.set_pet_size(DEFAULT_PET_SIZE)
            self.size_window.FindName("CloseSize").Click += lambda *_: self.size_window.Hide()
            self.size_window.PreviewKeyDown += lambda _, event: self.size_window.Hide() if event.Key == Key.Escape else None
            self.size_window.Closing += self.size_closing
            self.size_window.FindName("CloseConnection").Click += lambda *_: self.size_window.Hide()
            self.size_window.FindName("RefreshConnection").Click += self.check_connection
            self.size_window.FindName("LaunchCodex").Click += lambda *_: self.open_desktop()
            self.size_window.FindName("OpenWorkspace").Click += self.open_workspace
            self.size_window.FindName("ClosePerch").Click += lambda *_: self.size_window.Hide()
            self.perch_switch = self.size_window.FindName("PerchEnabled")
            self.follow_switch = self.size_window.FindName("FollowClicked")
            self.perch_slider = self.size_window.FindName("PerchRange")
            self.perch_switch.IsChecked = self.perch_enabled
            self.follow_switch.IsChecked = self.follow_clicked
            self.perch_slider.Value = self.perch_radius
            self.perch_switch.Click += self.change_perch
            self.follow_switch.Click += self.change_perch
            self.perch_slider.ValueChanged += self.change_perch
            self.size_window.SizeChanged += lambda *_: self.layout.move_size()
        self.size_window.FindName("GalleryPanel").Visibility = VIS if gallery else OFF
        if gallery:
            if not hasattr(self, "gallery"):
                from .wpf_gallery import Gallery
                self.gallery = Gallery(self, interval)
            self.gallery.start()
        self.size_window.Title = "Codex 连接" if connection else "动画图鉴" if gallery else "自动吸附" if perch else "角色大小"
        self.size_window.FindName("ConnectionPanel").Visibility = VIS if connection else OFF
        self.size_window.Width = 292 if perch else 356
        self.size_window.FindName("SizePanel").Visibility = OFF if perch or gallery or connection else VIS
        self.size_window.FindName("PerchPanel").Visibility = VIS if perch else OFF
        self.sync_perch_options()
        self.sync_size_window()
        if not self.size_window.IsVisible:
            self.size_window.Show()
        self.layout.update()
        self.layout.move_size()
        self.size_window.Activate()
        if connection:
            self.check_connection()
        else:
            (self.gallery.list if gallery else self.perch_slider if perch else self.size_slider).Focus()

    def open_workspace(self, *_):
        try:
            self.codex.workspace.mkdir(parents=True, exist_ok=True)
            os.startfile(str(self.codex.workspace))
        except OSError:
            self.size_window.FindName("ConnectionTip").Text = "无法打开新会话目录，请检查文件夹权限。"

    def check_connection(self, *_):
        self.connection = ("checking", None)
        self.refresh_quota(automatic=True)
        self.sync_connection()

    def sync_connection(self):
        w = self.size_window
        if not w or not w.IsVisible or w.Title != "Codex 连接":
            return
        status, stage = self.connection
        db = self.codex.db_status
        ok = status in ("live", "empty", "stale") or stage == "limits"
        pending = status == "checking"
        login_text = "已登录 ChatGPT" if ok else "检测中…" if pending else "请登录 ChatGPT" if status == "login" else "未连接"
        limit_text = {"live": "可用", "checking": "检测中…", "stale": "仅缓存", "empty": "未返回额度"}.get(status, "不可用")
        w.FindName("LoginState").Text = login_text
        w.FindName("SessionState").Text = {"checking": "检测中…", "ready": "可读取本机会话",
            "missing": "未找到桌面会话库", "incompatible": "会话库版本不兼容"}.get(db, "暂时无法读取")
        w.FindName("LimitState").Text = limit_text
        w.FindName("RefreshConnection").IsEnabled = not pending
        if pending:
            tip = "正在检测本机 Codex，无需输入密码或密钥。"
        elif not ok:
            tip = "请安装并打开 Windows 版 Codex，用自己的 ChatGPT 账号登录，再点重新检测。"
        elif db != "ready":
            tip = "请在 Codex 桌面版创建一次会话。若仍不可用，请检查 CODEX_HOME 和客户端版本。"
        elif status != "live":
            tip = "账号已连接，额度暂不可用。请检查网络和账号套餐。"
        else:
            tip = "使用当前 Windows 用户的 Codex。需审批的操作请在 Codex 中处理。"
        w.FindName("ConnectionTip").Text = tip

    def size_slider_changed(self, sender, _):
        if not self.size_updating:
            self.set_pet_size(sender.Value / 100)

    def sync_size_window(self):
        if not self.size_window:
            return
        self.size_updating = True
        try:
            percent = round(self.pet_size * 100)
            self.size_slider.Value = percent
            self.size_value.Text = f"{percent}%"
        finally:
            self.size_updating = False

    def size_closing(self, sender, event):
        if not self.closing:
            event.Cancel = True
            sender.Hide()

    def near_dock(self):
        if not self.window.IsVisible or not PresentationSource.FromVisual(self.Pet):
            return False
        p = cursor_position()
        point = Point(p.x, p.y)
        for element in (self.Pet, self.Dock):
            box = Rect(0, 0, element.ActualWidth, element.ActualHeight)
            box.Inflate(6, 5)
            if box.Contains(element.PointFromScreen(point)):
                return True
        return False

    def update_dock(self):
        resting = self.perch and (not self.perch.landed or not self.near_dock())
        interacting = self.edge is not None or self.pat.started is not None or resting
        self.Dock.Visibility = HIDDEN if interacting and not self.mode and not self.ReminderPopup.IsOpen else VIS
        show = self.Dock.Visibility != HIDDEN and (self.mode or self.menu.IsOpen or self.ReminderPopup.IsOpen
                                                   or monotonic() < self.dock_until or self.near_dock())
        shape = "draft" if self.mode == "draft" else "icons" if show else "idle"
        if shape == self.dock_shape:
            return
        self.dock_shape = shape
        self.Dock.IsHitTestVisible = shape != "idle"
        self.DockIcons.IsHitTestVisible = shape == "icons"
        self.Composer.IsHitTestVisible = shape == "draft" or self.follow is not None
        duration = 260 if shape == "draft" else 215
        radius = 3 if shape == "idle" else 20
        tween(self.Dock, WIDTH, {"idle": 24, "icons": 92, "draft": 352}[shape], duration)
        tween(self.Dock, HEIGHT, 6 if shape == "idle" else TOOLBAR_HEIGHT, duration)
        for prop in (Rectangle.RadiusXProperty, Rectangle.RadiusYProperty):
            tween(self.DockSurface, prop, radius, duration)
        tween(self.DockIcons, OPACITY, 1 if shape == "icons" else 0, 105 if shape == "icons" else 85, 100 if shape == "icons" else 0)
        if self.follow:
            self.Composer.BeginAnimation(OPACITY, None)
            self.Composer.Opacity = 1
        else:
            tween(self.Composer, OPACITY, 1 if shape == "draft" else 0, 115 if shape == "draft" else 85, 135 if shape == "draft" else 0)
        self.layout.update()

    def active_job(self, row):
        if row and row.status == "working":
            return next((job for job in self.jobs if job.key == row.key and job.process.poll() is None), None)
        return None

    def model_row(self, model):
        key = get_binding(model, "ThreadId")
        if self.follow and self.follow.id == key:
            return self.follow
        return next((row for row in self.rows if row.id == key), None)

    def detail(self, row):
        if row.id == self.busy_thread and any(job.key and job.key[0] == row.id and job.process.poll() is None for job in self.jobs):
            return "正在后台处理，结束后可打开会话"
        if row.status in {"failed", "stopped"} and row.detail:
            return f"{DETAIL[row.status]} · {row.detail}"
        return row.detail or DETAIL[row.status]

    def preview(self, row, follow=False):
        job = self.active_job(row)
        if follow and self.follow_error:
            return self.follow_error
        if job and job.error:
            return job.error
        if job and job.control and job.control[1] == "stop":
            return "正在停止…"
        return ("续聊分支 · " if self.branch == row.id else "") + self.detail(row)

    def update_window(self):
        rows = [row for row in self.rows if self.dismissed.get(row.id) != row.updated]
        rows.sort(key=lambda row: (row.status != "approval", -row.updated))
        if self.pinned:
            self.current = next((row for row in rows if row.id == self.pinned), None)
            if not self.current and self.follow and self.follow.id == self.pinned:
                self.current = self.follow
            if self.current:
                self.pinned_located = True
                if self.follow and self.follow.id == self.current.id:
                    self.follow = self.current
            elif self.pinned_located:
                self.set_panel("")
        else:
            self.current = rows[0] if rows else None
        self.update_reminders(rows)
        self.update_dock()
        row = self.current
        job = self.active_job(row)
        show = bool(self.mode == "reminders" and row)
        if self.mode:
            self.EmptyNotice.Visibility = VIS if self.mode == "reminders" and not row else HIDDEN
            self.Notice.Visibility = VIS if show else HIDDEN
        self.PanelSheen.Tag = self.activity_style(row) if show else None
        self.TurnActions.Visibility = VIS if show else OFF
        self.StopTurn.Visibility = VIS if job else OFF
        follow_arrow = show and not self.follow
        self.FollowTurn.Visibility = VIS if follow_arrow else OFF
        self.NoticeCopy.Margin = Thickness(0, 0, (29 if follow_arrow else 0) + (33 if job else 0), 0)
        self.FollowTurn.IsEnabled = show and not self.sending and not (job and job.control)
        self.StopTurn.IsEnabled = bool(show and job and not job.control)
        if not row:
            self.EmptyNotice.Text = "正在打开新会话…" if self.pinned else "暂无任务提醒"
            self.animation.task("idle", None, monotonic())
            return
        self.CompletionMark.Visibility = VIS if row.status == "completed" else OFF
        self.StatusText.Text = row.title
        self.NoticeText.Text = "打开失败，点击重试" if self.launch_error == row.id else self.preview(row, self.follow and self.follow.id == row.id)
        self.animation.task("idle" if row.status == "completed" else row.status, row.key, monotonic())
        AutomationProperties.SetName(self.Notice, f"{row.title}，打开 Codex 会话")

    @staticmethod
    def activity_style(row):
        return ("animated" if SystemParameters.ClientAreaAnimation else "working") if row and row.status == "working" else ""

    def reminder_visible(self, row, read=None):
        if row.desktop_read:
            return False
        if read is None:
            read = read_json(self.codex.read_path).get("entries", {})
        return self.dismissed.get(row.id) != row.updated and (row.status in ACTIVE or read.get(row.id, {}).get("key") != f"{row.turn}:{row.status}")

    def mark_read(self, row):
        try:
            self.codex.mark_read(row)
        except OSError:
            pass

    def reminder_model(self, row, follow=False):
        preview = "正在提交续聊…" if follow and self.sending else self.preview(row, follow)
        return binding(ThreadId=row.id, Title=row.title, Preview=preview, Completed=row.status == "completed", ActivityStyle=self.activity_style(row))

    def update_toggle(self):
        opened, count = self.ReminderPopup.IsOpen, len(self.reminders)
        self.ReminderBell.Visibility = OFF if opened else VIS
        self.ReminderChevron.Visibility = VIS if opened else OFF
        self.BellCount.Text = str(count)
        self.BellBadge.Visibility = VIS if count and not opened else OFF
        self.More.ToolTip = "收起提醒" if opened else "任务提醒"
        AutomationProperties.SetName(self.More, "收起提醒" if opened else f"任务提醒，{count} 条")

    def update_reminders(self, rows=None):
        read = read_json(self.codex.read_path).get("entries", {})
        rank = {"approval": 0, "working": 1, "completed": 2}
        self.reminders = sorted((row for row in (self.rows if rows is None else rows) if self.reminder_visible(row, read)),
                                key=lambda row: (rank.get(row.status, 3), -row.updated))
        count = len(self.reminders)
        seen = len(self.completion.seen)
        self.completion.observe(self.reminders)
        if len(self.completion.seen) > seen:
            self.quota_due = min(self.quota_due, max(monotonic() + 3, self.quota_last + 30))
        self.completion.update_badge()
        self.update_toggle()
        if not self.ReminderPopup.IsOpen:
            return
        layers = 1 if self.follow_popup else count
        if layers != self.stack_count:
            self.stack_count = layers
            self.StackView.MinHeight = 68 if layers > 1 else 56
            for panel, scale, visible in ((self.StackRearOne, self.StackRearOneScale, layers > 1),
                                          (self.StackRearTwo, self.StackRearTwoScale, layers > 2)):
                tween(panel, OPACITY, int(visible), 170)
                for prop in (SCALE_X, SCALE_Y):
                    tween(scale, prop, 1 if visible else .82, 195)
        if self.follow_popup and self.follow:
            self.follow = next((row for row in self.rows if row.id == self.follow.id), self.follow)
            job = self.active_job(self.follow)
            self.StackStop.Visibility = VIS if job else OFF
            self.StackStop.IsEnabled = bool(job and not job.control)
            self.StackTop.IsEnabled = True
            self.StackTop.Content = self.reminder_model(self.follow, True)
        else:
            self.StackTop.IsEnabled = bool(count)
            self.StackTop.Content = self.reminder_model(self.reminders[0]) if count else binding(Title="暂无进行中的任务或新提醒", Preview="", Completed=False)
        self.StackFollow.Visibility = VIS if count and not self.follow_popup else OFF
        self.StackTop.ToolTip = "打开 Codex 会话" if self.follow_popup else "展开所有提醒"
        AutomationProperties.SetName(self.StackTop, self.StackTop.ToolTip)
        listed = self.reminders
        if self.reminder_mode == "unread":
            listed = [row for row in listed if row.status == "completed"]
            if not listed:
                self.ReminderPopup.IsOpen = False
                return
        if self.reminder_mode == "list" and not count:
            self.show_popup("stack")
        elif self.reminder_mode in ("list", "unread") and not self.selected_card:
            signature = tuple((row, self.activity_style(row)) for row in listed)
            if signature != self.list_signature:
                self.list_signature = signature
                self.ReminderList.ItemsSource = Array[Object]([self.reminder_model(row) for row in listed])

    def show_popup(self, mode):
        self.popup_close_timer.Stop()
        self.layout.update()
        self.reminder_mode = mode
        self.StackView.Visibility = VIS if mode == "stack" else OFF
        self.ReminderListView.Visibility = VIS if mode in ("list", "unread") else OFF
        self.ReminderSelector.BeginAnimation(OPACITY, None)
        self.ReminderSelector.Opacity = .25
        self.ReminderPopup.IsOpen = True
        self.update_reminders()
        tween(self.ReminderSelector, OPACITY, 1, 175)
        for prop in (SCALE_X, SCALE_Y):
            tween(self.ReminderSelectorScale, prop, 1, 215)

    def hide_popup(self):
        if not self.ReminderPopup.IsOpen or self.busy:
            return
        if self.follow_popup:
            self.set_follow(None)
        tween(self.ReminderSelector, OPACITY, 0, 150)
        tween(self.ReminderSelectorScale, SCALE_X, .87, 185)
        tween(self.ReminderSelectorScale, SCALE_Y, .88, 185)
        self.popup_close_timer.Start()

    def finish_popup_close(self, *_):
        self.popup_close_timer.Stop()
        self.ReminderPopup.IsOpen = False

    def popup_closed(self, *_):
        if self.follow_popup and not self.busy:
            self.set_follow(None)
        self.reminder_mode = ""
        self.update_toggle()
        self.dock_until = monotonic() + .25
        self.update_dock()

    def open_stack(self):
        if self.follow_popup:
            if not self.busy and self.open_thread(self.model_row(self.StackTop.Content)):
                self.hide_popup()
        else:
            self.show_popup("list")

    def list_clicked(self, _, event):
        if self.selected_card:
            return
        button = event.OriginalSource
        if button.Tag == "FollowReminder":
            event.Handled = True
            self.open_follow(self.model_row(button.DataContext), True)
            return
        row = self.model_row(button.Content)
        if not row:
            return
        event.Handled = True
        card = button.Parent
        self.selected_card = row, card
        card.IsEnabled = False
        card.RenderTransform = ScaleTransform(1, 1)
        tween(card, OPACITY, 0, 145)
        tween(card.RenderTransform, SCALE_X, .83, 165)
        tween(card.RenderTransform, SCALE_Y, .77, 165)
        self.popup_select_timer.Start()

    def finish_selection(self, *_):
        self.popup_select_timer.Stop()
        selection, self.selected_card = self.selected_card, None
        if not selection:
            return
        row, card = selection
        if not foreground_fullscreen():
            self.open_thread(row)
        if self.reminder_visible(row):
            card.IsEnabled = True
            tween(card, OPACITY, 1, 155)
            tween(card.RenderTransform, SCALE_X, 1, 165)
            tween(card.RenderTransform, SCALE_Y, 1, 165)

    def set_panel(self, mode):
        if mode == self.mode or self.busy:
            return
        was_open = self.mode == "reminders"
        self.mode = mode
        if mode != "reminders":
            self.set_follow(None)
            self.pinned, self.pinned_located = None, False
        self.Panel.IsHitTestVisible = mode == "reminders"
        if mode == "reminders":
            self.update_window()
            if not was_open:
                tween(self.PanelFrame, OPACITY, 1, 125)
                for prop in (SCALE_X, SCALE_Y):
                    tween(self.PanelScale, prop, 1, 240, elastic=True)
                tween(self.PanelContent, OPACITY, 1, 115, 120)
        elif was_open:
            tween(self.PanelContent, OPACITY, 0, 85)
            tween(self.PanelFrame, OPACITY, 0, 165, 40)
            tween(self.PanelScale, SCALE_X, .28, 170, 45)
            tween(self.PanelScale, SCALE_Y, .32, 170, 45)
        self.update_dock()
        if mode == "draft":
            self.window.Activate()
            self.Draft.Focus()

    def set_follow(self, row, popup=False):
        if (row.id if row else None) == (self.follow.id if self.follow else None):
            return
        if self.follow:
            if self.Draft.Text:
                self.follow_drafts[self.follow.id] = self.Draft.Text
            else:
                self.follow_drafts.pop(self.follow.id, None)
        elif row:
            self.new_draft = self.Draft.Text
        self.follow, self.follow_job, self.follow_error = row, None, None
        self.Draft.Text = self.follow_drafts.get(row.id, "") if row else self.new_draft
        self.DraftHint.Text = "继续跟进" if row else "开始新聊天"
        self.SendDraft.ToolTip = "发送跟进，必要时在新分支继续" if row else "发送到 Codex"
        was_popup = self.follow_popup
        self.follow_popup = bool(row and popup)
        for host in (self.DockComposerHost, self.FollowComposerHost, self.StackComposerHost):
            host.Child = None
        self.FollowComposerHost.Visibility = self.StackComposerHost.Visibility = self.StackClose.Visibility = self.StackStop.Visibility = OFF
        self.Composer.BeginAnimation(OPACITY, None)
        self.Composer.Opacity = 0
        self.Composer.IsHitTestVisible = bool(row)
        if self.follow_popup:
            self.StackComposerHost.Child = self.Composer
            self.StackComposerHost.Visibility = self.StackClose.Visibility = VIS
            tween(self.StackFront, HEIGHT, 102, 225)
        elif row:
            self.FollowComposerHost.Child = self.Composer
            self.FollowComposerHost.Visibility = VIS
            tween(self.Panel, HEIGHT, 108, 225)
        else:
            self.DockComposerHost.Child = self.Composer
        if was_popup and not self.follow_popup:
            tween(self.StackFront, HEIGHT, 56, 210)
        if not row and not was_popup:
            tween(self.Panel, HEIGHT, 68, 210)
        self.update_dock()
        self.layout.update()
        if row:
            tween(self.Composer, OPACITY, 1, 115, 80)

    def open_follow(self, row, popup=False):
        if not row or self.busy or not row.path or not row.path.is_file():
            return
        self.popup_close_timer.Stop()
        if popup:
            self.set_panel("")
            self.reminder_mode = "stack"
            self.StackView.Visibility, self.ReminderListView.Visibility = VIS, OFF
        else:
            self.pinned, self.pinned_located = row.id, False
            self.set_panel("reminders")
        self.set_follow(row, popup)
        self.update_window()
        self.window.Activate()
        self.Draft.Focus()

    def close_follow(self):
        if not self.busy:
            self.set_follow(None)
            self.update_reminders()

    def compose(self):
        if self.busy:
            return
        if self.mode == "draft":
            self.set_panel("")
        else:
            self.hide_popup()
            self.set_panel("draft")

    def close_notice(self):
        row = self.current
        if row and row.status in {"completed", "stopped", "failed"}:
            self.dismissed[row.id] = row.updated
            self.mark_read(row)
        self.set_panel("")

    def escape_window(self, _, event):
        if event.Key != Key.Escape:
            return
        if self.ReminderPopup.IsOpen:
            event.Handled = True
            self.hide_popup()
        elif self.mode and not self.busy:
            event.Handled = True
            self.set_follow(None) if self.follow else self.set_panel("")

    def escape_popup(self, _, event):
        if event.Key == Key.Escape and not self.busy:
            event.Handled = True
            self.close_follow() if self.follow_popup else self.hide_popup()

    def draft_key(self, _, event):
        if event.Key == Key.Return:
            event.Handled = True
            self.submit()

    def draft_changed(self):
        self.DraftHint.Visibility = HIDDEN if self.Draft.Text else VIS
        self.SendDraft.IsEnabled = not self.busy and bool(self.Draft.Text.strip())

    def control(self, job, action, text=""):
        if not job or job.control or job.process.poll() is not None:
            return
        try:
            job.send_control(action, text)
            job.error = None
            if action == "follow":
                self.follow_job = job
                self.Draft.IsReadOnly = True
                self.SendDraft.IsEnabled = False
        except OSError:
            job.error = "操作提交失败，请重试"
        self.update_window()

    def submit(self):
        text = self.Draft.Text.strip()
        if not text or self.busy:
            return
        target = self.follow
        if target:
            target = next((row for row in self.rows if row.id == target.id), target)
            if job := self.active_job(target):
                self.control(job, "follow", text)
                return
            if not target.path or not target.path.is_file():
                self.follow_error = "找不到本机会话，草稿已保留。"
                self.update_window()
                return
        try:
            self.jobs.append(self.codex.start_turn(text, target))
        except OSError:
            self.SendDraft.ToolTip = "无法启动 Codex，点击重试"
            return
        self.sending = True
        self.Draft.IsReadOnly = True
        self.SendDraft.IsEnabled = False
        self.SendDraft.ToolTip = "正在提交给 Codex"

    def update_jobs(self):
        for job in self.jobs[:]:
            exited = job.process.poll() is not None
            if not job.received:
                receipt = job.read("receipt.json")
                if receipt or exited:
                    job.received = True
                    self.sending = False
                    self.Draft.IsReadOnly = False
                    session = thread_id(receipt.get("threadId"))
                    if receipt.get("status") == "started" and session:
                        job.key = session, receipt["turnId"]
                        self.Draft.Clear()
                        self.SendDraft.ToolTip = "发送到 Codex"
                        if job.target:
                            self.mark_read(job.target)
                            self.follow_drafts.pop(job.target.id, None)
                            self.follow = replace(job.target, id=session, turn=receipt["turnId"], status="working")
                            if not self.follow_popup:
                                self.pinned, self.pinned_located = session, False
                            if receipt.get("forked"):
                                self.branch = session
                        else:
                            self.set_panel("")
                    else:
                        self.SendDraft.ToolTip = "发送失败，草稿已保留。" + str(receipt.get("detail") or "")
                        if job.target:
                            self.follow_error = "续聊未发送，草稿已保留。"
                    self.draft_changed()
            if job.control:
                request, action = job.control
                reply = job.read("control-result.json")
                matched = reply.get("id") == request
                if matched or exited:
                    ok = matched and reply.get("status") == "ok"
                    job.control = None
                    if not ok:
                        job.error = "这一轮已结束，或操作未生效"
                    if self.follow_job is job:
                        self.follow_job = None
                        self.Draft.IsReadOnly = False
                        if ok and action == "follow":
                            self.Draft.Clear()
                            self.follow_error = None
                        elif action == "follow":
                            self.follow_error = "跟进未发送，草稿已保留。"
                        self.draft_changed()
            if exited:
                job.directory.cleanup()
                self.jobs.remove(job)

    @staticmethod
    def open_uri(uri):
        try:
            start = ProcessStartInfo(uri)
            start.UseShellExecute = True
            process = Process.Start(start)
            if process:
                process.Dispose()
            return True
        except Exception:
            return False

    def open_desktop(self):
        if not self.open_uri(r"shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App") and not self.open_uri("codex://threads/new"):
            self.Pet.ToolTip = "无法打开 Codex"

    def open_thread(self, row):
        if not row or not thread_id(row.id):
            return False
        if any(job.key and job.key[0] == row.id and job.process.poll() is None for job in self.jobs):
            self.busy_thread = row.id
            self.update_window()
            return False
        self.busy_thread = None
        if not self.codex.transcript(row.id, str(row.path)):
            return False
        if not self.open_uri(f"codex://threads/{row.id}"):
            self.launch_error = row.id
            self.update_window()
            return False
        self.launch_error = None
        self.mark_read(row)
        if row.status == "completed":
            self.dismissed[row.id] = row.updated
        self.set_panel("")
        self.update_window()
        return True

    def update_menu(self):
        if self.size_window and self.size_window.IsVisible:
            self.size_window.Hide()
        self.update_window()
        self.menu.Items.Clear()
        for row in self.rows:
            if self.dismissed.get(row.id) == row.updated:
                continue
            stamp = datetime.fromtimestamp(row.updated / 1000).strftime("%H:%M:%S")
            self.menu_item(f"{row.title}  ·  {STATUS_LABELS[row.status]}  {stamp}", lambda *_, selected=row: self.open_thread(selected))
        if not self.menu.Items.Count:
            self.menu_item("暂无任务提醒", None)
        self.menu.Items.Add(Separator())
        self.menu_item("查看 Codex 额度", lambda *_: self.show_quota())
        self.menu_item("Codex 连接", lambda *_: self.show_size_window(connection=True))
        self.menu_item("动画图鉴", (lambda *_: self.show_size_window(gallery=True)) if self.frames else None)
        self.menu_item("自动吸附", lambda *_: self.show_size_window(perch=True))
        self.menu_item("关闭网易云听歌联动" if self.music_enabled else "开启网易云听歌联动",
                       self.toggle_music)
        if self.edge is None:
            self.menu_item("调整大小", lambda *_: self.show_size_window())
        self.menu_item("关闭开机自启" if login.enabled(self.project) else "开启开机自启", self.toggle_login)
        self.menu_item("隐藏到托盘", lambda *_: self.set_hidden(True))
        self.menu_item("关闭桌宠", lambda *_: self.window.Close())
        self.menu.PlacementTarget = self.Pet
        self.menu.Placement = PlacementMode.MousePoint

    def toggle_login(self, *_):
        try:
            login.set_enabled(self.project, not login.enabled(self.project))
        except (OSError, ValueError) as error:
            from System.Windows import MessageBox
            MessageBox.Show(f"无法更改开机自启设置。\n{error}", "小蕾米")

    def observe_click(self, point, now):
        down = bool(user32.GetAsyncKeyState(1) & 0x8000)
        if down and not self.click_down:
            self.pending_window = None if self.drag or self.edge else clicked_window(point)
        if down:
            self.click_ready = now + .16
        self.click_down = down

    def check_perch(self, now):
        if (not self.perch_enabled or self.edge or self.drag or not self.frames
                or self.mode or self.menu.IsOpen or self.ReminderPopup.IsOpen
                or self.pat.started is not None or self.nap.phase or now < self.landing_until
                or self.completion.pending or self.completion.started is not None
                or self.drained.pending or self.drained.started is not None
                or (self.size_window and self.size_window.IsVisible)
                or (self.quota_window and self.quota_window.IsVisible)):
            self.perch_candidate = None
            self.pending_window = None
            return
        if self.follow_clicked and self.pending_window:
            if self.click_down or now < self.click_ready or self.perch_rendering:
                return
            clicked, self.pending_window = self.pending_window, None
            if self.perch and (self.perch.hwnd, self.perch.pid) == clicked:
                return
            if g := self.layout.geometry():
                self.try_perch(g, now, clicked=clicked)
            return
        if self.perch:
            return
        if now < self.perch_check_at:
            return
        self.perch_check_at = now + .045
        if g := self.layout.geometry():
            self.try_perch(g, now)

    def try_perch(self, g, now, pointer=None, clicked=None):
        perch = Perch.attach(g, self.pet_size, pointer, now, SystemParameters.ClientAreaAnimation,
                             self.perch_radius, clicked)
        if perch is None:
            self.perch_candidate = self.perch_ignored = None
            return
        key = (perch.hwnd, perch.pid)
        # Suppress only a snap back onto the same stationary title bar.
        if self.perch_ignored and not clicked:
            if key == self.perch_ignored[:2] and unchanged_bar(self.perch_ignored, g):
                self.perch_candidate = None
                return
            self.perch_ignored = None
        if pointer is None and not clicked and key != self.perch_candidate:
            self.perch_candidate = key
            return  # Ignore windows that just sweep past the pet.
        self.load_perch()
        self.stop_listening()
        self.writing.stop()
        self.body_hover = self.reading_turn.moving = False
        self.quiet.clip = self.momentum = None
        self.landing_until = 0
        self.scale(1, 140)
        self.perch = perch
        self.motion.watch(perch.hwnd, perch.pid)
        self.perch_candidate = self.perch_ignored = None
        if perch.duration:
            self.perch_rendering = True
            CompositionTarget.Rendering += self.render_perch

    def queue_follow(self):
        # Collapse bursts into one read of the latest bounds before painting.
        if self.follow_queued or self.closing or not self.perch or not self.perch.landed:
            return
        self.follow_queued = True
        self.window.Dispatcher.BeginInvoke(DispatcherPriority.Render, Action(self.follow_motion))

    def follow_motion(self):
        try:
            p = self.perch
            if p and p.landed and not self.closing and not self.drag and self.window.IsVisible:
                # The regular animation tick handles layout and detach decisions.
                p.follow(self, monotonic(), motion=True)
        finally:
            self.follow_queued = False

    def stop_perch_render(self):
        if self.perch_rendering:
            CompositionTarget.Rendering -= self.render_perch
            self.perch_rendering = False

    def render_perch(self, *_):
        perch = self.perch
        if not perch or perch.landed:
            self.stop_perch_render()
            return
        if self.drag or not self.window.IsVisible:
            return
        now = monotonic()
        # Moving a layered HWND can itself request another render.
        if perch.last_render is not None and now - perch.last_render < .006:
            return
        perch.render_time(now)
        if not perch.follow(self, now):
            self.detach_perch()
            return
        self.render_frame(perch.pose(now, True))
        if perch.landed:
            self.stop_perch_render()

    def load_perch(self):
        if (-50, 0) in self.frames:
            return
        # Remove the baked-in vertical travel from the celebration tiles.
        # The window supplies the arc. Keep the original takeoff crouch.
        feet = (304, 304, 304, 303, 304, 290, 274, 262, 252, 246, 243,
                242, 244, 249, 257, 268, 284, 300, 304, 302, 304)
        for i, bottom in enumerate(feet):
            tile = CroppedBitmap(self.completion.frames[i], Int32Rect(20, bottom-201, 200, 208))
            pose = TransformedBitmap(tile, ScaleTransform(-1, 1))
            pose.Freeze()
            self.frames[-51, i] = pose
        sheet = BitmapDecoder.Create(Uri(str(self.project / "assets" / "perch.png")),
                                     getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad).Frames[0]
        for i in range(48):
            tile = CroppedBitmap(sheet, Int32Rect(i % 8 * CELL_WIDTH, i // 8 * CELL_HEIGHT,
                                                 CELL_WIDTH, CELL_HEIGHT))
            tile.Freeze()
            self.frames[-50, i] = tile

    def detach_perch(self):
        self.motion.close()
        self.stop_perch_render()
        self.perch = None
        if self.frame and self.frame[0] in (-50, -51):
            self.render_frame((0, 0))
        self.update_dock()

    def sync_perch_options(self):
        options = self.size_window.FindName("PerchOptions")
        options.IsEnabled = self.perch_enabled
        options.Opacity = 1 if self.perch_enabled else .45
        self.size_window.FindName("PerchValue").Text = f"{self.perch_radius} px"

    def change_perch(self, *_):
        self.perch_enabled = bool(self.perch_switch.IsChecked)
        self.follow_clicked = bool(self.follow_switch.IsChecked)
        self.perch_radius = round(self.perch_slider.Value)
        self.sync_perch_options()
        self.pending_window = None
        self.perch_candidate = self.perch_ignored = None
        self.update_settings(windowPerch=self.perch_enabled, perchRadius=self.perch_radius,
                             followClickedWindow=self.follow_clicked)
        if not self.perch_enabled and self.perch:
            self.detach_perch()

    def toggle_music(self, *_):
        self.stop_listening()
        self.music_enabled = not self.music_enabled
        self.update_settings(cloudMusic=self.music_enabled)
        self.playback = Playback()
        self.audio_check = None

    def menu_item(self, label, action):
        item = MenuItem()
        item.Style = self.menu_row
        item.Header = label
        item.IsEnabled = action is not None
        if action is not None:
            item.Click += action
        self.menu.Items.Add(item)
        return item

    def prepare_quota(self):
        if not self.quota_window:
            self.quota_window = XamlReader.Parse((self.project / "ui" / "PetQuotaWindow.xaml").read_text(encoding="utf-8-sig"))
            for name in ("ReminderGlass", "ReminderRim", "ReminderHighlight", "DockAction"):
                self.quota_window.Resources[name] = self.window.FindResource(name)
            self.quota_title = self.quota_window.FindName("QuotaTitle")
            self.quota_rows = self.quota_window.FindName("QuotaRows")
            self.quota_status = self.quota_window.FindName("QuotaStatus")
            self.quota_refresh = self.quota_window.FindName("RefreshQuota")
            self.quota_refresh.Click += lambda *_: self.refresh_quota()
            self.quota_window.FindName("CloseQuota").Click += lambda *_: self.quota_window.Hide()
            self.quota_window.KeyDown += lambda _, event: self.quota_window.Hide() if event.Key == Key.Escape else None
            self.quota_window.Closing += self.quota_closing
            self.quota_window.IsVisibleChanged += self.layout.quota_visibility
            self.quota_window.ContentRendered += lambda *_: self.layout.move_quota()
            self.quota_window.SizeChanged += lambda *_: self.layout.move_quota()

    def show_quota(self):
        self.prepare_quota()
        self.quota_hide = 0
        if not self.quota_window.IsVisible:
            self.quota_window.Show()
        self.layout.move_quota()
        self.quota_window.Activate()
        self.refresh_quota()

    def quota_closing(self, sender, event):
        if not self.closing:
            event.Cancel = True
            sender.Hide()

    def refresh_quota(self, automatic=False, retry=False):
        if not automatic:
            self.quota_hide = 0
            self.quota_status.Text = "正在查询…"
            self.quota_refresh.IsEnabled = False
        if self.quota_job:
            return
        self.quota_retry_at = 0
        self.quota_retried = retry
        self.quota_last = monotonic()
        self.quota_due = self.quota_last + 120
        try:
            self.quota_job = self.codex.start_quota()
        except OSError:
            self.quota_failure({"status": "unavailable", "stage": "worker"})

    def quota_failure(self, result):
        if not self.quota_retried:
            self.quota_retry_at = monotonic() + 1
            if self.quota_window and self.quota_window.IsVisible:
                self.quota_status.Text = "查询中断，正在重试…"
            return
        self.quota_due = monotonic() + 30
        self.connection = ("unavailable", result.get("stage"))
        if self.quota_window:
            self.display_quota(result)

    def update_quota(self):
        now = monotonic()
        if self.quota_alert_until and now >= self.quota_alert_until:
            self.quota_title.Text = "Codex 额度"
            self.quota_alert_until = 0
        if self.quota_hide and now >= self.quota_hide:
            self.quota_window.Hide()
            self.quota_hide = 0
        job = self.quota_job
        if job and job.process.poll() is not None:
            result = job.read("result.json")
            self.quota_job = None
            try:
                job.directory.cleanup()
            except OSError:
                pass
            if not result or result.get("status") == "unavailable":
                self.quota_failure(result or {"status": "unavailable", "stage": "worker"})
                return
            self.connection = (result.get("status"), None)
            if self.quota_window:
                self.display_quota(result)
            if result.get("status") == "live":
                path = self.codex.state / "quota-warnings.json"
                if self.quota_state is None:
                    self.quota_state = read_json(path)
                alerts = crossings(result, self.quota_state)
                try:
                    write_json(path, self.quota_state)
                except OSError:
                    pass
                if alerts and not self.hidden and not self.fullscreen:
                    if any(a["remaining"] == 0 for a in alerts):
                        self.drained.pending = True
                    self.prepare_quota()
                    self.display_quota(result)
                    self.quota_title.Text = " · ".join(
                        ("每周" if a["minutes"] == 10080 else "5 小时") +
                        ("已用尽" if not a["remaining"] else f"剩 {a['remaining']:g}%") for a in alerts)
                    self.quota_alert_until = now + 5
                    if not self.quota_window.IsVisible or self.quota_hide:
                        self.quota_hide = self.quota_alert_until
                        self.quota_window.Show()
                        self.layout.move_quota()
        elif not job and self.quota_retry_at and now >= self.quota_retry_at:
            self.refresh_quota(automatic=True, retry=True)
        elif not job and now >= self.quota_due and not self.hidden and not self.fullscreen:
            self.refresh_quota(automatic=True)

    def display_quota(self, result):
        rows = []
        for row in result.get("windows", []):
            minutes = row.get("minutes") or 0
            if minutes and minutes % 1440 == 0:
                duration = f"{minutes // 1440} 天"
            elif minutes and minutes % 60 == 0:
                duration = f"{minutes // 60} 小时"
            elif minutes:
                duration = f"{minutes} 分钟"
            else:
                duration = "主窗口" if row.get("period") == "primary" else "次窗口"
            if minutes == 10080:
                duration = "每周"
            title = f"{row['bucket']} · {duration}" if row.get("bucket") and row.get("bucketId") != "codex" else duration
            reset = datetime.fromtimestamp(row["resetAt"]).strftime("%m/%d %H:%M 重置") if row.get("resetAt") else "暂无重置时间"
            tone = {0:"#343434", .5:"#AC760B", 1:"#BC650C", 2:"#D04429", 3:"#BE2441"}[level(row)]
            rows.append(binding(Title=title, Remaining=f"{row['remaining']:g}%", Reset=reset,
                                Tone=tone, Fraction=float(row["remaining"] / 100)))
        self.quota_refresh.IsEnabled = True
        self.quota_rows.ItemsSource = Array[Object](rows)
        status = result.get("status")
        self.quota_status.FontStyle = FontStyles.Italic if status == "stale" else FontStyles.Normal
        if status in {"live", "stale"}:
            stamp = datetime.fromtimestamp(result["updatedAt"]).strftime("%m-%d %H:%M")
            self.quota_status.Text = f"非实时 · 上次更新 {stamp}" if status == "stale" else f"更新于 {stamp}"
            for row in result.get("windows", []):
                if status == "live" and row.get("minutes") == 10080 and row.get("resetAt") and row.get("bucketId","codex") == "codex":
                    ratio = row["remaining"] / max(1, (row["resetAt"] - time()) / 6048)
                    pace = "已用尽" if not row["remaining"] else "消耗较快" if ratio < .8 else "充裕" if ratio > 1.2 else "正常"
                    self.quota_status.Text += "   ·   周额度" + pace
                    break
        else:
            messages = {"login": "请在 Codex 登录 ChatGPT 账号后刷新。", "empty": "当前账号暂无额度窗口。",
                        "connect": "未能连接 Codex，稍后自动重试。",
                        "account": "无法确认当前账号，稍后自动重试。",
                        "limits": "额度服务暂未响应，稍后自动重试。",
                        "worker": "查询进程未返回结果，稍后自动重试。"}
            self.quota_status.Text = messages.get(result.get("stage", status), "暂时无法查询额度。")
