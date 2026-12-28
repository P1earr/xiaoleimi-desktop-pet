import os
from ctypes import wintypes
from dataclasses import replace
from math import cos, pi, sin
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time, monotonic
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from System import Action, Array, Byte, TimeSpan
from System.Windows import Int32Rect, Point, Size, Visibility
from System.Windows.Input import MouseButtonState
from System.Windows.Markup import XamlReader
from System.Windows.Media import PixelFormats, VisualTreeHelper
from System.Windows.Media.Imaging import RenderTargetBitmap
from System.Windows.Threading import Dispatcher, DispatcherPriority, DispatcherTimer

from .animation import Animation, ReadingTurn, turn_path
from .codex import Session, read_json, write_json
from .wpf_controller import DEFAULT_PET_SIZE, PET_SIZES, DesktopPet, get_binding, pet_size_value


def descendants(visual):
    yield visual
    for index in range(VisualTreeHelper.GetChildrenCount(visual)):
        yield from descendants(VisualTreeHelper.GetChild(visual, index))


def verify_perch(pet):
    from .perch import find_window
    from System.Windows import RoutedEventArgs
    from System.Windows.Controls import MenuItem
    g = pet.layout.geometry()
    w = g.work
    top = round((w.top + w.bottom) / 2)
    cx = round((w.left + w.right) / 2)
    r = wintypes.RECT(w.left + 5, top, w.right - 10, w.bottom - 5)
    pointer = wintypes.POINT(cx, top)
    with patch('python_pet.perch.window_order', return_value=[0]), \
         patch('python_pet.perch.visible_frame', return_value=(1, r)) as frame, \
         patch('python_pet.wpf_controller.cursor_position', return_value=pointer):
        pet.perch_enabled = True
        pet.layout.move(g, cx, top - 84.5 * pet.pet_size * g.sy, w)
        g = pet.layout.geometry()
        distant = replace(g, y=g.y-68*g.sy)
        assert not find_window(distant, pet.pet_size)
        drop = wintypes.POINT(cx, round(top-35*g.sy))
        assert find_window(distant, pet.pet_size, drop)
        assert not find_window(distant, pet.pet_size, drop, radius=30)
        assert not find_window(replace(g, y=g.y-100*g.sy), pet.pet_size,
                               wintypes.POINT(cx, round(top-100*g.sy)))
        pet.mouse_down()
        pet.animation.dragging = True
        pet.mouse_up()
        assert pet.perch and not pet.drag
        p = pet.perch
        if p.duration:
            poses = set()
            t0 = monotonic()
            for i in range(120):
                with patch('python_pet.wpf_controller.monotonic', return_value=t0+i/60):
                    pet.render_perch()
                if p.landed:
                    break
                poses.add(pet.frame)
            assert poses == {(-51, j) for j in range(21)}, poses
            assert p.landed and not pet.perch_rendering
        else:
            pet.tick_animation()
        assert len({p.pose(p.start+p.duration+(i+.5)/25, True) for i in range(48)}) == 48
        assert all((-50, i) in pet.frames for i in range(48))
        r.top -= 24
        r.right -= 33
        pet.queue_follow()
        r.right -= 5
        pet.queue_follow()
        assert pet.follow_queued
        pet.window.Dispatcher.Invoke(DispatcherPriority.Background, Action(lambda: None))
        assert not pet.follow_queued and p.layout_dirty
        assert abs(pet.layout.geometry().y + 84.5 * pet.pet_size * g.sy - r.top) <= 1
        pet.tick_animation()
        assert not p.layout_dirty
        g = pet.layout.geometry()
        assert abs(g.y + 84.5 * pet.pet_size * g.sy - r.top) <= 1
        assert g.x + 57 * pet.pet_size * g.sx < r.right - 150 * g.sx
        assert pet.frame[0] == -50
        with patch.object(pet, "music_enabled", True), patch.object(pet, "rows", []):
            pet.playback.playing = True
            pointer.x, pointer.y = round(g.x), round(g.y + 45*g.sy)
            pet.tick_animation()
            assert pet.perch is p and pet.frame == (-2, 0)
            started = pet.listening.started
            r.top += 12
            pet.tick_animation()
            assert pet.listening.started == started and pet.perch is p
            pet.playback.playing = False
            pet.tick_animation()
            assert pet.perch is p and pet.frame[0] == -50
            assert pet.Sprite.RenderTransform == pet.release_offset
            g = pet.layout.geometry()
        # Pull her along the title bar, then move that same window a little
        # without ever leaving the magnetic range. Music must yield to landing.
        pointer.x, pointer.y = round(g.x), round(g.y + 45*g.sy)
        pet.mouse_down()
        pointer.x -= round(90*g.sx)
        pet.mouse_move(None, SimpleNamespace(LeftButton=MouseButtonState.Pressed))
        pet.mouse_up()
        now = monotonic()
        pet.check_perch(now)
        pet.check_perch(now+.2)
        assert pet.perch is None and pet.perch_ignored
        pet.Sprite.RenderTransform = pet.listening.scale
        pet.render_frame(pet.listening.pose(now))
        r.top += round(9*g.sy)
        pet.check_perch(now+.4)
        pet.check_perch(now+.6)
        assert pet.perch and pet.listening.started is None
        assert pet.Sprite.RenderTransform == pet.release_offset
        pet.update_menu()
        item = next(i for i in pet.menu.Items if getattr(i, "Header", "") == "自动吸附")
        item.RaiseEvent(RoutedEventArgs(MenuItem.ClickEvent))
        panel = pet.size_window
        panel.UpdateLayout()
        assert panel.IsVisible and panel.FindName("PerchPanel").IsVisible
        assert not panel.FindName("SizePanel").IsVisible
        panel.Opacity = 0
        from System.Windows.Controls import CheckBox
        for enabled in (False, True):
            pet.perch_switch.IsChecked = enabled
            pet.perch_switch.RaiseEvent(RoutedEventArgs(CheckBox.ClickEvent))
            assert pet.perch is None and pet.perch_enabled == enabled
            assert pet.perch_slider.IsEnabled == enabled
            assert read_json(pet.codex.state / "settings.json")["windowPerch"] == enabled
        pet.perch_slider.Value = 108
        pet.follow_switch.IsChecked = True
        pet.follow_switch.RaiseEvent(RoutedEventArgs(CheckBox.ClickEvent))
        saved = read_json(pet.codex.state / "settings.json")
        assert saved["perchRadius"] == 108 and saved["followClickedWindow"]
        panel.Hide()
        # Move the window to the stationary pet, with no click or drag.
        now = monotonic() + 1
        r.top += round(85*g.sy)
        assert find_window(pet.layout.geometry(), pet.pet_size, radius=108)
        pet.perch_slider.Value = 42
        pet.check_perch(now)
        assert pet.perch is None and pet.perch_candidate is None
        with patch("python_pet.wpf_controller.user32.GetAsyncKeyState", side_effect=[-32768, 0]), \
             patch("python_pet.wpf_controller.clicked_window", return_value=(0, 1)):
            pet.observe_click(pointer, now)
            pet.check_perch(now+.1)
            assert pet.perch is None
            pet.observe_click(pointer, now+.12)
            pet.check_perch(now+.18)
            assert pet.perch and pet.perch.hwnd == 0
            pet.detach_perch()
        pet.follow_switch.IsChecked = False
        pet.follow_switch.RaiseEvent(RoutedEventArgs(CheckBox.ClickEvent))
        r.top -= round(85*g.sy)
        pet.check_perch(now+.2)
        assert pet.perch is None
        pet.check_perch(now+.4)
        assert pet.perch and pet.perch.hwnd == 0
        frame.return_value = None
        pet.render_perch()
        pet.tick_animation()
        assert pet.perch is None
    print("Window perch: release, 48 poses, title bar tracking, menu preference and detach passed.")


def verify_edges(pet):
    assert len(pet.edge_images) == 32
    for n in range(29, 34):
        assert pet.edge_images[n].PixelWidth == 494
    # Render through the actual WPF Image control. Sample the navy contour
    # below the original cutoff, then check for transparency underneath.
    from System.Windows.Controls import Image
    from System.Windows import Rect
    from .wpf_edge import BOARD_ENDS
    for number, (_, _, baseline) in BOARD_ENDS.items():
        sprite = Image()
        sprite.Source = pet.edge_images[number]
        sprite.Measure(Size(366, 300))
        sprite.Arrange(Rect(0, 0, 366, 300))
        bitmap = RenderTargetBitmap(366, 300, 96, 96, PixelFormats.Pbgra32)
        bitmap.Render(sprite)
        sample = Array.CreateInstance(Byte, 20)
        bitmap.CopyPixels(Int32Rect(3, baseline, 1, 5), sample, 4, 0)
        assert sample[3] > 200 and sample[2] < 80 and sample[19] == 0, number
    pressed = SimpleNamespace(LeftButton=MouseButtonState.Pressed)
    for side, double_click in ((1, False), (-1, False), (1, True), (-1, True)):
        g = pet.layout.geometry()
        if side == 1:
            pet.layout.move(g, g.x, g.work.top, g.work)
            g = pet.layout.geometry()
        anchor = g.work.left if side == 1 else g.work.right
        def pointer(distance):
            return wintypes.POINT(round(anchor + side * distance * g.sx), round(g.y + 65 * g.sy))

        with patch("python_pet.wpf_controller.cursor_position") as cursor:
            cursor.return_value = wintypes.POINT(round(g.x), round(g.y + 65 * g.sy))
            pet.mouse_down()
            cursor.return_value = pointer(5)
            pet.mouse_move(None, pressed)
            pet.mouse_up()
            edge = pet.edge
            assert edge and edge.motion.direction == side and pet.drag is None
            now = monotonic()
            def advance(distance, steps):
                nonlocal now
                cursor.return_value = pointer(distance)
                for _ in range(steps):
                    now += .025
                    with patch("python_pet.wpf_controller.monotonic", return_value=now):
                        pet.tick_animation()
            advance(5, 50)
            assert edge.motion.phase == "hidden" and pet.EdgeSprite.Source == pet.edge_images[14]
            pet.window.UpdateLayout()
            location = pet.window.PointFromScreen(Point(pointer(5).x, pointer(5).y))
            assert pet.window.InputHitTest(location) == pet.EdgeHandle
            advance(120, 3)
            advance(5, 50)
            assert edge.motion.phase == "watch" and pet.EdgeSprite.Source == pet.edge_images[20]
            assert pet.completion.bubble_scale.ScaleX == side
            advance(120, 12)
            advance(5, 50)
            assert edge.motion.phase == "watch" and pet.EdgeSprite.Source == pet.edge_images[19]
            assert abs(edge.grip_x(pointer(35), g) - edge.grip_x(pointer(5), g) - side * 30) < 1
            if double_click:
                pet.mouse_down()
                start = pet.layout.geometry()
                delta = round(64 * g.sy) * side
                cursor.return_value = wintypes.POINT(pointer(6).x, pointer(6).y + delta)
                pet.mouse_move(None, pressed)
                cursor.return_value = wintypes.POINT(pointer(10).x, pointer(6).y + delta)
                pet.mouse_move(None, pressed)
                assert not edge.rendering
                cursor.return_value = wintypes.POINT(pointer(40).x, pointer(6).y + delta)
                pet.mouse_move(None, pressed)
                assert edge.rendering and pet.Pet.IsMouseCaptured
                g = pet.layout.geometry()
                cursor.return_value = pointer(5)
                with patch("python_pet.wpf_controller.monotonic", return_value=now):
                    pet.mouse_move(None, pressed)
                assert not edge.rendering
                advance(5, 1)
                assert pet.edge is not edge and not edge.rendering
                edge = pet.edge
                assert edge.motion.phase == "enter" and pet.Pet.IsMouseCaptured
                with patch("python_pet.wpf_controller.monotonic", return_value=now):
                    cursor.return_value = pointer(160)
                    pet.mouse_move(None, pressed)
                advance(160, 26)
                assert pet.edge is None and pet.Pet.IsMouseCaptured
                cursor.return_value = pointer(5)
                with patch("python_pet.wpf_controller.monotonic", return_value=now):
                    pet.mouse_move(None, pressed)
                edge = pet.edge
                assert edge and edge.motion.direction == side and pet.Pet.IsMouseCaptured
                pet.mouse_up()
                advance(5, 40)
                g = pet.layout.geometry()
                assert abs(g.y - start.y - delta) < 2 and g.x == start.x
                assert pet.edge is edge and not edge.rendering
                cursor.return_value = pointer(5)
                pet.mouse_down()
                pet.mouse_up()
                assert not edge.rendering
                click = SimpleNamespace(ClickCount=2, Handled=False)
                with patch("python_pet.wpf_controller.monotonic", return_value=now):
                    pet.mouse_down(None, click)
                    pet.mouse_up()
                assert click.Handled and edge.rendering and pet.drag is None
                advance(5, 26)
                assert pet.edge is None and not edge.rendering and not pet.animation.dragging
                assert abs(pet.layout.geometry().y - g.y) < 2
                continue
            advance(90, 12)
            assert edge.motion.phase == "hidden"
            advance(5, 6)
            pet.mouse_down()
            cursor.return_value = pointer(11)
            pet.mouse_move(None, pressed)
            assert not pet.animation.dragging
            cursor.return_value = pointer(45)
            with patch("python_pet.wpf_controller.monotonic", return_value=now):
                pet.mouse_move(None, pressed)
            assert edge.motion.phase == "jump" and pet.animation.dragging
            grip = pet.drag[2:]
            assert abs(grip[0]) > 1
            if side == 1:
                pet.mouse_up()
                pet.animation.task("idle", None, now)
                while edge.motion.phase == "jump" and edge.motion.frame != 34:
                    advance(45, 1)
                from System.Windows.Controls import Canvas
                assert edge.motion.frame == 34
                assert g.y + Canvas.GetTop(pet.EdgeSprite) * g.sy * pet.pet_size >= g.work.top - 1
                while edge.motion.phase == "jump" and edge.motion.frame != 40:
                    advance(45, 1)
                landing = pet.layout.geometry()
                assert edge.motion.phase == "jump"
                advance(45, 3)
                assert pet.edge is None
                assert abs(pet.layout.geometry().x - landing.x) <= 1
                assert pet.animation.state == pet.animation.rest
                assert abs(landing.x - pointer(45).x) < max(
                    24 * landing.sx, pet.layout.side_margin(landing) - 45 * landing.sx + 2 * landing.sx)
            else:
                # The cursor stays on the same grip, including between poses.
                positions = []
                for _ in range(18):
                    now += .012
                    edge.tick(pointer(160 + 10 * _), now)
                    if edge.motion.frame <= 33:
                        assert pet.EdgeSprite.Source.PixelWidth == 494
                    positions.append(pet.layout.geometry().x)
                assert len(set(positions)) > 9 and positions == sorted(positions, reverse=True)
                assert abs(positions[-1] + grip[0] * g.sx - pointer(330).x) <= 1
                advance(330, 25)
            assert pet.edge is None and pet.EdgeLayer.Visibility == Visibility.Collapsed
            assert not edge.rendering
            if side == -1:
                assert pet.landing_until > now
                for distance, row in ((240, 1), (45, 1), (95, 2), (45, 1)):
                    cursor.return_value = pointer(distance)
                    pet.mouse_move(None, pressed)
                    moved = pet.layout.geometry()
                    pet.tick_animation()
                    assert pet.frame[0] == row and pet.landing_until == 0
                    assert pet.drag[2:] == grip
                    margin = pet.layout.side_margin(moved)
                    grip_center = cursor.return_value.x - grip[0] * moved.sx
                    expected_x = max(moved.work.left + margin, min(moved.work.right - margin, grip_center))
                    assert abs(moved.x - expected_x) <= 1
                    assert abs(moved.y + grip[1] * moved.sy - cursor.return_value.y) <= 1
                with patch("python_pet.wpf_controller.monotonic", return_value=pet.run_until + .01):
                    pet.tick_animation()
                assert pet.animation.state == pet.animation.rest
                pet.mouse_up()
                assert pet.edge is None
            else:
                landed = pet.Sprite.Source
                assert pet.frame is None and pet.landing_until > now
                now = pet.landing_until - .06
                advance(45, 1)
                assert pet.Sprite.Source == landed
                advance(45, 3)
                assert pet.frame is not None
            assert pet.animation.state != "jump" and not pet.animation.dragging
            assert pet.Sprite.Visibility == Visibility.Visible and pet.Dock.Visibility == Visibility.Visible
            g = pet.layout.geometry()
            assert abs(side * (g.x - anchor) - pet.layout.side_margin(g)) <= 1
            pet.animation.set_state("idle", now)
            advance(side * (g.x - anchor) / g.sx + 70, 46)
            assert pet.frame[0] in (9, 10, 11, 12)
            advance(450, 1)
            advance(side * (g.x - anchor) / g.sx, 10)
            assert pet.body_hover and pet.animation.state == "idle"
    print("Both edges: vertical drag, double click, hover, retract, quick release, held drag and pointer recovery passed.")


def verify_controller(project):
    window = XamlReader.Parse((project / "ui" / "PetWindow.xaml").read_text(encoding="utf-8-sig"))
    pet = DesktopPet(project, window)
    with TemporaryDirectory(prefix="leimi-wpf-check-") as temp:
        temp = Path(temp)
        pet.codex.state = temp
        pet.codex.read_path = temp / "read-reminders.json"
        pet.codex.sessions = temp
        # Existing reminder fixtures predate startup, so they don't launch a jump during edge tests.
        stamp = pet.completion.since - 1000

        def session(turn, status, updated, title, detail):
            session_id = str(uuid4())
            transcript = temp / f"fixture-{session_id}.jsonl"
            transcript.touch()
            return Session(session_id, turn, status, updated, transcript, title, detail)

        approval = session("turn-a", "approval", stamp, "等待审批示例", "要处理的审批")
        working = session("turn-b", "working", stamp - 1, "运行中示例", "正在检查")
        complete = session("turn-c", "completed", stamp - 2, "完成示例", "测试结果")
        pet.rows = [working, complete, approval]
        try:
            from .wpf_controller import visible_bounds
            from System.Windows.Media import DrawingVisual
            from System.Windows import Rect
            base = visible_bounds(pet.frames[0, 0])
            for i in range(32):
                visual = DrawingVisual()
                dc = visual.RenderOpen()
                dc.DrawImage(pet.frames[9 + i // 8, i % 8], Rect(0, 0, 192, 208))
                dc.Close()
                bitmap = RenderTargetBitmap(192, 208, 96, 96, PixelFormats.Pbgra32)
                bitmap.Render(visual)
                actual = visible_bounds(bitmap)
                assert max(abs(a - b) for a, b in zip(actual, base)) <= 1, (i, actual, base)
            assert window.AllowsTransparency and window.Topmost and not window.ShowActivated
            assert window.Resources.Contains("ReminderTile") and window.Resources.Contains("WorkingSheen")
            window.Opacity = 0
            window.Show()
            window.UpdateLayout()
            from .animation import PointerFilter
            from .edge import EdgeMotion
            from .wpf_controller import DragMomentum, QuietIdle
            dpi = SimpleNamespace(sx=1.5, sy=1.5)
            for sign in (-1, 1):
                drag = DragMomentum(wintypes.POINT(0, 0), 0)
                for i in range(1, 11):
                    drag.move(wintypes.POINT(sign * 15 * i, 0), i * .01, dpi)
                drag.move(wintypes.POINT(sign * 150, 0), .18, dpi)
                dx, dy = drag.offset(.20)
                assert 10 < sign * dx <= 16 and dy == 0
                assert drag.offset(.31) == (0, 0)
            slow = DragMomentum(wintypes.POINT(0, 0), 0)
            slow.move(wintypes.POINT(3, 0), .10, dpi)
            assert slow.offset(.11) == (0, 0)
            pointer = PointerFilter()
            assert not pointer.passing(-250, 0, 1)
            assert pointer.passing(-130, 0, 1.025)
            assert pointer.passing(145, 0, 1.050)
            assert not pointer.passing(146, 1, 1.125)
            assert not pointer.passing(148, 3, 1.150)
            idle = QuietIdle()
            for gesture in (0, 1, 0, 2):
                due = idle.due
                idle.pose(due, pet.frames)
                for i, frame in enumerate(idle.clips[gesture]):
                    key = idle.pose(due + (i + .1) * idle.period, pet.frames)
                    assert key == frame and key in pet.frames
                assert idle.pose(due + 4, pet.frames) == (0, 0)
            for side in (-1, 1):
                watch = EdgeMotion(side, automatic=True)
                watch.play("watch", 1)
                watch.step(1.1, 300, 70, False)
                assert watch.frame == 19
                watch.step(1.8, 300, 70, False)
                assert watch.frame == 21
                watch.step(2, 300, 70, False)
                assert watch.frame == 20
                watch.step(2.6, 300, 70, False)
                assert watch.phase == "hide"
            # Pet size: bottom-anchored scaling, slider/wheel controls, saved
            # choice and clamping to the work area.
            pet.set_pet_size(DEFAULT_PET_SIZE, persist=False)
            start = pet.layout.geometry()
            pet.adjust_pet_size(1)
            assert pet.pet_size == 1.01 and abs(pet.pet_size_scale.ScaleX - 1.01) < 1e-9
            enlarged = pet.layout.geometry()
            assert abs(enlarged.x - start.x) <= 1
            assert abs(enlarged.y - (start.y - pet.Pet.ActualHeight * .01 * enlarged.sy)) <= 1
            assert read_json(temp / "settings.json")["petSize"] == 1.01
            assert pet_size_value("bad") == DEFAULT_PET_SIZE and pet_size_value(7) == DEFAULT_PET_SIZE
            assert pet_size_value(1.316) == 1.32 and pet_size_value(0.879) == .88

            gain = SimpleNamespace(Delta=120, Handled=False)
            pet.mouse_wheel_size(None, gain)
            assert pet.pet_size == 1.02 and gain.Handled
            for _ in range(100):
                pet.adjust_pet_size(1)
            assert pet.pet_size == PET_SIZES[-1] == 1.6
            pet.set_pet_size(DEFAULT_PET_SIZE)
            for _ in range(100):
                pet.adjust_pet_size(-1)
            assert pet.pet_size == PET_SIZES[0] == .8
            pet.set_pet_size(DEFAULT_PET_SIZE)
            assert read_json(temp / "settings.json")["petSize"] == DEFAULT_PET_SIZE

            pet.update_menu()
            items = {getattr(item, "Header", None): item for item in pet.menu.Items}
            assert "调整大小" in items
            headers = [getattr(item, "Header", None) for item in pet.menu.Items]
            assert not any(isinstance(header, str) and header.startswith("角色大小：") for header in headers)
            from System.Windows import RoutedEventArgs
            from System.Windows.Controls import Button, MenuItem
            with patch.object(pet, "refresh_quota") as refresh:
                items["Codex 连接"].RaiseEvent(RoutedEventArgs(MenuItem.ClickEvent))
                refresh.assert_called_once_with(automatic=True)
                assert pet.size_window.FindName("ConnectionPanel").IsVisible
                for status, db, label in (("login", "missing", "请登录 ChatGPT"),
                                          ("live", "ready", "已登录 ChatGPT")):
                    pet.connection = (status, None)
                    pet.codex.db_status = db
                    pet.sync_connection()
                    assert pet.size_window.FindName("LoginState").Text == label
                pet.size_window.Hide()
            items["动画图鉴"].RaiseEvent(RoutedEventArgs(MenuItem.ClickEvent))
            gallery = pet.gallery
            assert gallery.list.Items.Count == 12
            for index in range(12):
                gallery.list.SelectedIndex = index
                assert gallery.picture.Source and len(gallery.frames) == len(gallery.ends)
                if index == gallery.run_index:
                    for row, run in enumerate(gallery.runs, 1):
                        assert len(run) == 8
                        for i, frame in enumerate(run):
                            assert frame is pet.frames[row, i]
                            assert frame.Source.PixelHeight == 416
                            assert frame.SourceRect.Y == (row - 1) * 208
                    assert gallery.frames is gallery.runs[0]
                    gallery.switch_run()
                    assert gallery.frames is gallery.runs[1]
            gallery.toggle()
            assert not gallery.timer.IsEnabled
            gallery.toggle()
            assert gallery.timer.IsEnabled
            pet.size_window.Hide()
            assert not gallery.timer.IsEnabled
            items["调整大小"].RaiseEvent(RoutedEventArgs(MenuItem.ClickEvent))
            assert pet.size_window is not None and pet.size_window.IsVisible
            pet.size_window.Opacity = 0
            slider = pet.size_window.FindName("SizeSlider")
            reset = pet.size_window.FindName("ResetSize")
            close = pet.size_window.FindName("CloseSize")
            assert (slider.Minimum, slider.Maximum, slider.TickFrequency) == (80, 160, 1)
            assert slider.IsSnapToTickEnabled and slider.SmallChange == 1 and reset.Content == "重置"
            slider.Value = 131
            assert pet.pet_size == 1.31 and abs(pet.pet_size_scale.ScaleX - 1.31) < 1e-9
            assert pet.size_value.Text == "131%" and read_json(temp / "settings.json")["petSize"] == 1.31
            reset.RaiseEvent(RoutedEventArgs(Button.ClickEvent))
            assert pet.pet_size == DEFAULT_PET_SIZE and slider.Value == 100 and pet.size_value.Text == "100%"
            slider.Value = 87
            assert pet.pet_size == .87 and slider.Value == 87 and pet.size_value.Text == "87%"
            close.RaiseEvent(RoutedEventArgs(Button.ClickEvent))
            assert not pet.size_window.IsVisible

            g = pet.layout.geometry()
            pet.layout.move(g, g.work.right, g.work.bottom, g.work)
            pet.set_pet_size(PET_SIZES[-1])
            g = pet.layout.geometry()
            assert g.x <= g.work.right - pet.layout.side_margin(g) + 1
            assert g.y >= g.work.top + 7 * g.sy - 1
            assert g.y + pet.Pet.ActualHeight * pet.pet_size * g.sy <= g.work.bottom + 1
            pet.set_pet_size(DEFAULT_PET_SIZE)
            g = pet.layout.geometry()
            pet.layout.move(g, start.x, start.y, g.work)

            # Remember a free position and restore it. Placement is stored as
            # a work-area offset so it still lands on screen after a monitor change.
            g = pet.layout.geometry()
            target_x, target_y = g.work.left + 240 * g.sx, g.work.top + 220 * g.sy
            pet.layout.move(g, target_x, target_y, g.work)
            placed = pet.layout.geometry()
            pet.save_placement()
            saved = read_json(temp / "settings.json")["placement"]
            assert saved["side"] == 0
            assert abs(saved["x"] - placed.x) < .01 and abs(saved["y"] - placed.y) < .01
            assert saved["work"] == [placed.work.left, placed.work.top, placed.work.right, placed.work.bottom]
            pet.layout.move(placed, placed.work.left + 420 * placed.sx, placed.work.top + 330 * placed.sy, placed.work)
            assert abs(pet.layout.geometry().x - placed.x) > 20
            pet.restore_placement()
            back = pet.layout.geometry()
            assert pet.edge is None and abs(back.x - placed.x) <= 1 and abs(back.y - placed.y) <= 1

            # A saved right-edge dock restores in the tucked "hidden" pose at
            # the same height, ready to peek on hover.
            from .wpf_edge import EdgePlayer
            g = pet.layout.geometry()
            work = g.work
            pet.layout.move(g, work.right, work.top + 260 * g.sy, work)
            g = pet.layout.geometry()
            pet.edge = EdgePlayer(pet, g, -1, monotonic(), restored=True)
            pet.update_dock()
            pet.save_placement()
            saved = read_json(temp / "settings.json")["placement"]
            assert saved["side"] == -1 and abs(saved["y"] - g.y) < .01
            pet.edge.unsubscribe()
            pet.edge = None
            pet.EdgeLayer.Visibility = Visibility.Collapsed
            pet.Sprite.Visibility = Visibility.Visible
            pet.Sprite.Opacity = 1
            pet.layout.move(g, work.left + 300 * g.sx, work.top + 180 * g.sy, work)
            pet.restore_placement()
            edge = pet.edge
            assert edge is not None and edge.motion.direction == -1 and edge.motion.phase == "hidden" and edge.motion.armed
            assert pet.EdgeLayer.Visibility == Visibility.Visible and pet.Sprite.Visibility == Visibility.Hidden
            docked = pet.layout.geometry()
            assert abs(docked.work.right - docked.x - pet.layout.side_margin(docked)) <= 1
            assert abs(docked.y - g.y) <= 1
            edge.unsubscribe()
            pet.edge = None
            pet.EdgeLayer.Visibility = Visibility.Collapsed
            pet.Sprite.Visibility = Visibility.Visible
            pet.Sprite.Opacity = 1
            pet.update_dock()
            pet.layout.move(docked, start.x, start.y, docked.work)
            pet.save_placement()
            saved_rows = pet.rows
            # Audibility must persist through two polls. A short gap is not a pause.
            from .cloud_music import Playback
            playback = pet.playback
            playback.observe(True, 1)
            assert not playback.playing
            playback.observe(True, 1.5)
            playback.observe(False, 3)
            assert playback.playing
            pet.rows = []
            pet.update_window()
            pet.render_frame((0, 0))
            away = wintypes.POINT(-5000, -5000)
            with patch("python_pet.wpf_controller.cursor_position", return_value=away), \
                    patch("python_pet.wpf_controller.monotonic", return_value=10000):
                pet.tick_animation()
                assert pet.frame == (-2, 0), pet.frame
                for i in range(49):
                    key = pet.listening.pose(10000 + i * .04 + .001)
                    assert key == (-2, i % 48) and pet.frames[key].PixelWidth == 288
                pet.rows = [working]
                pet.tick_animation()
                assert pet.listening.started is None and pet.writing.key == working.key
                assert pet.Sprite.RenderTransform == pet.release_offset
                pet.rows = []
                pet.tick_animation()
                assert pet.frame == (-2, 0)
                playback.observe(None, 3.1)
                assert not playback.playing
                pet.tick_animation()
                assert pet.frame == (0, 0)
            pet.playback = Playback()
            nap = pet.nap
            nap.next_check = 0
            with patch("python_pet.wpf_controller.idle_seconds", return_value=299):
                assert not nap.tick(1, 350, 0)
            with patch("python_pet.wpf_controller.idle_seconds", return_value=300):
                assert nap.tick(3, 350, 0)
                assert nap.tick(8, 350, 0) and nap.index == 125
                assert nap.tick(14.25, 350, 0) and nap.index == 125
                assert nap.tick(15, 100, 0) and nap.phase == "wake"
                assert nap.tick(15.8, 100, 0) and pet.frame == (0, 2)
                assert not nap.tick(16, 100, 0)
                assert nap.tick(18, 350, 0)
                assert nap.tick(24, 350, 0)
                pet.completion.pending.append(complete.key)
                assert nap.tick(25, 350, 0) and nap.phase == "startle"
                assert not nap.tick(25.3, 350, 0)
                assert pet.completion.tick(25.3) and pet.completion.active_key == complete.key
                assert not pet.completion.pending
                pet.completion.stop()
                assert not nap.tick(26, 350, 0)
            writing_task = replace(working, turn="writing-test")
            pet.rows = [approval, writing_task]
            pet.update_window()
            assert pet.current == approval
            for i in range(66):
                with patch("python_pet.wpf_controller.monotonic", return_value=10 + i * .03 + min(i, 1) * .001):
                    pet.tick_animation()
                assert pet.Sprite.Source == pet.writing.frames[i % 64]
            window.UpdateLayout()
            assert pet.Sprite.ActualHeight == 120
            finished = replace(writing_task, status="completed", updated=pet.completion.since + 2)
            pet.rows = [finished]
            pet.update_window()
            for i in range(32):
                with patch("python_pet.wpf_controller.monotonic", return_value=12 + i / 30 + min(i, 1) * .001):
                    pet.tick_animation()
                assert pet.Sprite.Source == pet.writing.frames[64 + i]
            with patch("python_pet.wpf_controller.monotonic", return_value=13.1):
                pet.tick_animation()
            assert pet.completion.active_key == finished.key
            assert pet.Sprite.Margin == pet.writing.margin
            pet.rows = [approval, complete]
            pet.update_window()
            window.UpdateLayout()
            physical = pet.layout.geometry()
            assert physical and physical.sx > 0 and physical.sy > 0
            center = wintypes.POINT(round(physical.x), round(physical.y + 45 * physical.sy))
            with patch("python_pet.wpf_controller.cursor_position", return_value=center), patch.object(pet, "open_uri", return_value=True) as launch:
                pet.mouse_down()
                pet.mouse_up()
                launch.assert_called_once()
                pat = pet.pat
                window.UpdateLayout()
                assert pat.started is not None and pet.Sprite.Opacity == 0
                for step in range(150):
                    assert pat.tick(pat.started + step * .02, -24 if step < 85 else 24, 30)
                    if step == 80:
                        assert pat.x < -30
                    if step == 110:
                        assert pat.x > 30
                assert pat.tick(pat.started + 60, 0, 45)
                assert pet.Pet.ToolTip is None
                for step in range(20):
                    pat.tick(pat.started + 60.1 + step * .025, 0, 45)
                resting = pat.body.Source
                pat.tick(pat.started + 62.15, 0, 45)
                assert pat.body.Source != resting
                for i in range(6):
                    pat.tick(pat.started + 63 + i * .025, 1, 45)
                assert pat.body.Source == resting
                assert pat.hit_area.Width == 210 and pat.hit_area.Height == 210
                pat.tick(pat.started + 63, 100, -60)
                pat.tick(pat.started + 63.5, -100, 140)
                assert pat.leaving is None
                pat.tick(pat.started + 64, 110, 45)
                pat.tick(pat.started + 64.1, 100, 45)
                assert pat.hearts.Source is None and pat.leaving is None
                assert pat.tick(pat.started + 65, 110, 45)
                assert pat.tick(pat.started + 69.9, 350, 245)
                assert pat.leaving is None and pat.hearts.Source is None
                assert pat.tick(pat.started + 70.1, 350, 245)
                assert pat.leaving is not None and pat.hearts.Source is not None
                assert not pat.tick(pat.leaving + 2, 350, 245)
                pat.start(monotonic(), 0)
                pat.tick(pat.started + 1, 0, 45)
                pat.tick(pat.started + 6.1, 1, 45)
                assert pat.leaving is not None
                assert not pat.tick(pat.leaving + 2, 0, 45)
                pat.start(monotonic(), 0)
                pet.mouse_down()
                pet.mouse_up()
                launch.assert_called_once()
                assert pat.tick(pat.leaving + .1, 100, 45)
                assert pat.hearts.Source is not None
                assert not pat.tick(pat.leaving + 2, 100, 45)
                assert pet.Sprite.Opacity == 1 and pat.layer.Visibility == Visibility.Collapsed
                pat.start(monotonic(), 0)
            with patch("python_pet.wpf_controller.cursor_position", return_value=center):
                pet.mouse_down()
                assert pet.pat.started is not None
            with patch("python_pet.wpf_controller.cursor_position", return_value=wintypes.POINT(center.x - 55, center.y - 18)):
                pet.mouse_move(None, SimpleNamespace(LeftButton=MouseButtonState.Pressed))
            assert pet.animation.dragging and pet.animation.state == "left"
            assert pet.pat.started is None
            assert pet.layout.geometry().frame.left < physical.frame.left
            pet.Pet.ReleaseMouseCapture()
            pet.mouse_released()
            assert not pet.animation.dragging
            verify_perch(pet)
            with patch("python_pet.wpf_controller.random.random", return_value=0) as roll:
                verify_edges(pet)
                pet.set_pet_size(1.3)
                verify_edges(pet)
                pet.set_pet_size(DEFAULT_PET_SIZE)
                roll.assert_not_called()
            # Finishing a pat with the pointer already far away keeps the 50%
            # happy jump; the dock must not flash open for it.
            pet.rows = [approval, complete]
            pet.update_window()
            pet.completion.stop()
            pet.completion.pending.clear()
            pet.dock_shape, pet.dock_until = "icons", 0
            pet.pat.started = pet.landing_until + 2

            def end_pat(*_):
                pet.pat.started = None
                return False

            far = wintypes.POINT(center.x + 700, center.y + 400)
            with patch("python_pet.wpf_controller.cursor_position", return_value=far), \
                    patch.object(pet.pat, "tick", side_effect=end_pat), \
                    patch("python_pet.wpf_controller.monotonic", return_value=pet.landing_until + 1), \
                    patch("python_pet.wpf_controller.random.random", return_value=.35):
                pet.tick_animation()
            assert pet.completion.started is not None and pet.dock_shape == "idle"
            pet.completion.stop()
            pet.rows = saved_rows
            jump = pet.completion
            pet.rows = saved_rows
            jump.observe([replace(complete, updated=jump.since - 1), working, approval])
            assert not jump.pending
            batch = [replace(row, status="completed", updated=jump.since + 1) for row in (working, complete)]
            pet.update_reminders([working, approval])
            assert jump.badge.Visibility == Visibility.Collapsed
            pet.update_reminders([batch[0], replace(batch[1], desktop_read=True)])
            assert jump.badge.Visibility == Visibility.Visible and jump.badge.Width == 23
            jump.observe(batch)
            jump.observe(batch[::-1])
            assert len(jump.pending) == 2
            for start in (10, 12):
                assert jump.tick(start)
                assert jump.tick(start + .48) and jump.image.Source == jump.frames[10]
                assert jump.badge.Width == 43 and jump.badge.IsHitTestVisible
                assert not jump.tick(start + 1.5) and pet.Sprite.Opacity == 1
                assert jump.badge.Width == 23
            from System.Windows import RoutedEventArgs
            from System.Windows.Controls import Button
            with patch.object(pet, "open_thread", return_value=True) as opened:
                jump.badge.RaiseEvent(RoutedEventArgs(Button.ClickEvent))
                opened.assert_called_once_with(batch[0])
                previous = pet.rows
                pet.rows = [approval, *batch]
                pet.update_reminders()
                window.UpdateLayout()
                assert jump.badge.Content == "2"
                jump.badge.RaiseEvent(RoutedEventArgs(Button.ClickEvent))
                assert pet.ReminderPopup.IsOpen and pet.ReminderList.Items.Count == 2
                assert opened.call_count == 1
                pet.ReminderPopup.IsOpen = False
                pet.rows = previous
            pet.update_reminders([replace(row, desktop_read=True) for row in batch])
            assert jump.badge.Visibility == Visibility.Collapsed
            pet.update_reminders()
            jump.observe(batch)
            assert not jump.tick(14)
            with patch("python_pet.wpf_controller.random.random", return_value=.5):
                assert not jump.tick(14, pat_finished=True)
            with patch("python_pet.wpf_controller.random.random", return_value=.35):
                assert jump.tick(14, pat_finished=True)
                assert jump.tick(14.48) and jump.badge.Visibility == Visibility.Collapsed
                assert not jump.tick(15.5)
                assert jump.tick(15.51, pat_finished=True)
                task = replace(batch[0], turn="priority")
                pet.update_reminders([task])
                assert jump.tick(15.7) and jump.active_key == task.key
                assert jump.tick(16.18) and jump.badge.Visibility == Visibility.Visible
                assert not jump.tick(17.2)
                assert jump.tick(17.21, pat_finished=True)
                assert not jump.tick(18.8)
            fresh = [replace(row, turn=row.turn + "-new") for row in batch]
            pet.update_reminders(fresh)
            assert jump.tick(16) and len(jump.pending) == 1
            pet.update_reminders([replace(row, desktop_read=True) for row in fresh])
            assert jump.started is None and not jump.pending and pet.Sprite.Opacity == 1
            assert jump.badge.Visibility == Visibility.Collapsed
            with patch("python_pet.wpf_controller.time", return_value=jump.since / 1000 + 420):
                for _ in range(3):
                    pet.update_reminders(fresh)
                    assert not jump.tick(18)
            pet.update_reminders()
            for x in (-1898, -22):
                for y, below in ((18, True), (930, False)):
                    geometry = replace(physical, x=x, y=y, below=below, sx=1.5, sy=1.5,
                                       work=wintypes.RECT(-1920, 0, 0, 1000))
                    pet.layout.last_geometry = geometry
                    width = 330 * geometry.sx
                    left = pet.layout.layer_left(geometry, width)
                    assert geometry.work.left <= left and left + width <= geometry.work.right
                    placement = pet.layout.popup_placement(Size(width, 160), Size(108, 106), None)[0].Point
                    assert geometry.work.top <= geometry.y + placement.Y <= geometry.work.bottom - 160
            pet.layout.update()
            pet.update_window()
            assert pet.BellCount.Text == "3" and pet.current == approval and pet.animation.rest == "approval"
            pet.show_popup("stack")
            assert pet.ReminderPopup.IsOpen and pet.ReminderChevron.Visibility == Visibility.Visible
            assert get_binding(pet.StackTop.Content, "Title") == approval.title
            pet.show_popup("list")
            pet.ReminderRoot.UpdateLayout()
            Dispatcher.CurrentDispatcher.Invoke(DispatcherPriority.Render, Action(lambda: None))
            assert pet.ReminderList.Items.Count == 3
            texts = {element.Text for element in descendants(pet.ReminderList) if hasattr(element, "Text")}
            assert approval.title in texts and working.detail in texts and complete.title in texts, texts
            pet.open_follow(working, popup=True)
            assert pet.follow == working and pet.StackComposerHost.Child == pet.Composer
            pet.Draft.Text = "draft content"
            pet.close_follow()
            assert pet.DockComposerHost.Child == pet.Composer and pet.follow_drafts[working.id] == "draft content"
            pet.open_follow(working, popup=True)
            assert pet.Draft.Text == "draft content" and pet.SendDraft.IsEnabled
            pet.Draft.Text = ""
            pet.close_follow()
            pet.finish_popup_close()
            pet.compose()
            assert pet.mode == "draft" and pet.Dock.IsHitTestVisible and pet.Composer.IsHitTestVisible
            pet.Draft.Text = "new draft"
            pet.window.Activate()
            pet.open_follow(approval)
            assert pet.FollowComposerHost.Child == pet.Composer and pet.new_draft == "new draft"
            pet.close_follow()
            pet.set_panel("")
            pet.Draft.Text = ""
            pet.new_draft = ""
            with patch.object(pet, "open_uri", return_value=True) as launch:
                assert pet.open_thread(complete)
                launch.assert_called_once_with(f"codex://threads/{complete.id}")
            assert pet.BellCount.Text == "2"
            pet.rows = [replace(working, status="failed")]
            pet.update_menu()
            assert pet.menu.Items.Count >= 4 and pet.animation.rest == "failed"

            with patch.object(pet, "refresh_quota"):
                pet.show_quota()
                pet.quota_window.Opacity = 0
            pet.display_quota({"status": "stale", "updatedAt": stamp // 1000, "windows": [
                {"bucket": None, "period": "primary", "remaining": 71, "minutes": 300, "resetAt": None},
            ]})
            assert "非实时" in pet.quota_status.Text and pet.quota_rows.Items.Count == 1
            assert get_binding(pet.quota_rows.Items[0], "Title") == "5 小时"
            def finished_query(result):
                return SimpleNamespace(process=SimpleNamespace(poll=lambda: 0),
                                       directory=SimpleNamespace(cleanup=lambda: None),
                                       read=lambda _: result)
            pet.quota_job = finished_query({})
            pet.update_quota()
            assert pet.quota_retry_at and pet.quota_rows.Items.Count == 1
            pet.quota_retry_at = monotonic() - 1
            recovered = dict(status="live", updatedAt=int(time()), windows=[
                dict(remaining=71, minutes=300), dict(remaining=60, minutes=10080)])
            with patch.object(pet.codex, "start_quota", return_value=finished_query(recovered)) as query:
                pet.update_quota()
                pet.update_quota()
                query.assert_called_once()
                assert not pet.quota_retry_at and pet.quota_rows.Items.Count == 2
                assert pet.quota_refresh.IsEnabled and "更新于" in pet.quota_status.Text
            from System.Windows.Interop import WindowInteropHelper
            from .windows import window_bounds
            for _ in range(2):
                pet.quota_window.UpdateLayout()
                bounds = window_bounds(WindowInteropHelper(pet.quota_window).Handle.ToInt64())
                assert pet.quota_window.ActualWidth == 316 and bounds.right - bounds.left >= 300
                pet.quota_window.Hide()
                with patch.object(pet, "refresh_quota"):
                    pet.show_quota()
            reaction = pet.drained
            reaction.pending = True
            t = max(monotonic(), pet.landing_until) + 1
            pet.completion.stop()
            pet.completion.pending.clear()
            with patch.object(pet, "drag", (0, 0, 0, 0)):
                assert not reaction.tick(t) and reaction.pending
            assert reaction.tick(t) and pet.Sprite.Opacity == 0
            assert reaction.tick(t + 5.06) and reaction.image.Source == reaction.tiles[-1]
            assert not reaction.tick(t + 5.1) and pet.Sprite.Opacity == 1
            assert not reaction.tick(t + 6)
            with patch("python_pet.wpf_controller.foreground_fullscreen", return_value=True):
                pet.update_visibility()
            assert not window.IsVisible and not pet.quota_window.IsVisible
            with patch("python_pet.wpf_controller.foreground_fullscreen", return_value=False):
                pet.update_visibility()
            assert window.IsVisible
            pet.set_hidden(True)
            assert not window.IsVisible
        finally:
            pet.dispose()
            window.Close()

    animation = Animation()
    assert turn_path(24) == [(0, 0)] + [(8, i) for i in range(6)] + [(12, i) for i in range(7, -1, -1)]
    assert len(turn_path(8)) == len(turn_path(24))
    for target in range(32):
        turn = ReadingTurn()
        path = turn_path(target)
        frame = path[0]
        for start, goal, route in ((0, path[-1], path), (2, None, path[::-1])):
            shown = [frame]
            for tick in range(25):
                frame = turn.update(frame, goal, start + tick * .025)
                if frame != shown[-1]:
                    shown.append(frame)
                if not turn.moving:
                    break
            assert shown == route and tick == 14, (target, goal, tick, shown)
    for sign in (1, -1):
        sweep = Animation()
        order = []
        for degree in range(361):
            angle = sign * degree * pi / 180
            pose = sweep.pointer(150 * sin(angle), -150 * cos(angle), degree)
            if not order or pose != order[-1]:
                order.append(pose)
        assert order == [(9 + i // 8, i % 8) for i in [(sign * j) % 32 for j in range(33)]]
    assert animation.pointer(175, 0, .9) == (10, 0)
    assert animation.pointer(0, 0, 1) is None and animation.state == "jump"
    for i in range(1, 6):
        animation.advance(1 + i * .15)
    assert animation.advance(10) == (4, 4)
    assert animation.pointer(40, 32, 11, on_pet=True) is None
    assert animation.advance(11) == (4, 4)
    assert animation.pointer(70, 0, 12, on_pet=False) == (10, 0)
    assert animation.state == "idle"
    for index in range(32):
        angle = index * pi / 16
        assert animation.pointer(175 * sin(angle), -175 * cos(angle), 2) == (9 + index // 8, index % 8)
    assert animation.pointer(205, 0, 3) is None
    assert animation.pointer(175, 0, 4) == (10, 0)
    animation.pointer(0, 0, 4)
    assert animation.state == "jump"
    assert animation.pointer(90, 0, 4.05) == (10, 0)
    animation.task("completed", ("test", "turn"), 4)
    assert animation.state == "completed"
    print("WPF layout, reminders, composer, quota, fullscreen, and all 32 directions passed.")

    # A saved placement is restored on the real Loaded event: a free position
    # lands where it was, and a docked side returns in the tucked hidden pose.
    from .windows import work_area
    primary = work_area(50, 50)
    for label, side, x, y in (
        ("free", 0, primary.left + 500, primary.top + 300),
        ("left", 1, primary.left + 120, primary.top + 260),
        ("right", -1, primary.right - 120, primary.top + 260),
    ):
        window = XamlReader.Parse((project / "ui" / "PetWindow.xaml").read_text(encoding="utf-8-sig"))
        pet = DesktopPet(project, window)
        window.Opacity = 0
        with TemporaryDirectory(prefix="leimi-wpf-placement-") as temp:
            pet.codex.state = Path(temp)
            pet.codex.read_path = pet.codex.state / "read-reminders.json"
            write_json(pet.codex.state / "settings.json", {"petSize": 1.0, "placement": {
                "side": side, "x": x, "y": y,
                "work": [primary.left, primary.top, primary.right, primary.bottom],
            }})
            try:
                window.Show()
                window.UpdateLayout()
                g = pet.layout.geometry()
                if side:
                    assert pet.edge is not None and pet.edge.motion.direction == side and pet.edge.motion.phase == "hidden", label
                    anchor = g.work.left if side == 1 else g.work.right
                    assert abs(abs(g.x - anchor) - pet.layout.side_margin(g)) <= 1, label
                    assert abs(g.y - y) <= 1, (label, g.y, y)
                else:
                    assert pet.edge is None and abs(g.x - x) <= 1 and abs(g.y - y) <= 1, label
            finally:
                pet.dispose()
                window.Close()
    print("Saved placement and dock side restored on window load passed.")

    window = XamlReader.Parse((project / "ui" / "PetWindow.xaml").read_text(encoding="utf-8-sig"))
    pet = DesktopPet(project, window)
    window.Opacity = 0
    with TemporaryDirectory(prefix="leimi-wpf-restart-") as temp:
        pet.codex.state = Path(temp)
        pet.codex.read_path = pet.codex.state / "read-reminders.json"
        ticks = []
        watchdog = DispatcherTimer()
        watchdog.Interval = TimeSpan.FromSeconds(8)

        def request_restart(*_):
            ticks.append((window.IsLoaded, window.IsVisible, pet.tray is not None, bool(pet.snapshot)))
            write_json(pet.codex.state / "python-restart.json", {"pid": os.getpid(), "at": time()})

        def after_status(*_):
            if not ticks and pet.snapshot:
                request_restart()

        watchdog.Tick += lambda *_: window.Close()
        pet.status_timer.Tick += after_status
        watchdog.Start()
        with patch("python_pet.wpf_controller.foreground_fullscreen", return_value=False), patch.object(pet.codex, "snapshots", return_value=[]):
            pet.run()
        watchdog.Stop()
        assert ticks == [(True, True, True, True)] and pet.restart_requested, ticks
        assert not (pet.codex.state / "python-restart.json").exists()
    print("Native WPF dispatcher, system tray, startup and graceful restart request passed.")
