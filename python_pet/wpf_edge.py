"""WPF presentation of a single edge interaction, independent of the idle atlas."""

from System import Uri
from System.Windows import Int32Rect
from System.Windows.Media.Imaging import CroppedBitmap, TransformedBitmap
from System.Windows import Rect, SystemParameters, Visibility
from System.Windows.Controls import Canvas
from System.Windows.Media import (Color, CompositionTarget, DrawingGroup, DrawingImage,
                                  Geometry, Pen, RectangleGeometry, ScaleTransform, SolidColorBrush, TranslateTransform)
from System.Windows.Media.Imaging import BitmapCacheOption, BitmapCreateOptions, BitmapDecoder

from .edge import EdgeMotion, FRAME_IDS, JUMP, PULL, SNAP
from .windows import work_area

# The approved 366x300 frames align the seated pet's feet at y=260.
SCALE = 106 / 208
LAND = 246 * SCALE
# Visual centers in the jump artwork, measured from the original edge.
JUMP_CENTERS = (1, 9, 18, 51, 97, 132, 169, 198, 236, 249, 246, 246)
PEEK_WIDTH = {14: 26, 13: 37, 16: 57, 17: 64, 18: 75, 19: 94, 20: 93, 21: 93}

# Registration points in the approved jump drawings (x and crown height).
# Interpolate the movement already present in the art between pose changes.
POSE = ((37, 104), (57, 90), (89, 89), (107, 94), (111, 59), (141, 25),
        (195, 16), (232, 7), (278, 16), (307, 27), (330, 69),
        (336, 84), (339, 66), (341, 67), (342, 67))

# The peek sheet ends partway down the sketchpad. Continue its outline in
# sprite coordinates, before applying the shared left/right transform.
# Frame -> (center of sloping ink line, first missing row, bottom baseline).
BOARD_ENDS = {
    13: (16.4, 267, 273), 14: (14.2, 267, 273),
    16: (24.7, 258, 270), 17: (25.1, 258, 270),
    18: (27.0, 261, 271), 19: (27.4, 261, 271),
    20: (32.0, 261, 271), 21: (31.3, 261, 271),
}


def complete_board(image, frame):
    x, y, bottom = BOARD_ENDS[frame]
    corner = x - (bottom - y - 4) * .45
    # An open contour lets the fill meet the bitmap without a stroke across
    # the join or along the vertical screen edge.
    path = (
        f"M {x + .9},{y - 2} L {corner},{bottom - 4} "
        f"Q {corner - 1.8},{bottom} {corner - 7},{bottom} L 0,{bottom}"
    )
    drawing = DrawingGroup()
    dc = drawing.Open()
    paper = SolidColorBrush(Color.FromRgb(235, 235, 240))
    ink = Pen(SolidColorBrush(Color.FromRgb(16, 22, 55)), 2.8)
    dc.DrawGeometry(paper, None, Geometry.Parse(path + f" L 0,{y-2} Z"))
    dc.DrawGeometry(None, ink, Geometry.Parse(path))
    dc.DrawImage(image, Rect(0, 0, image.PixelWidth, image.PixelHeight))
    dc.Close()
    return DrawingImage(drawing)


def load_edge_frames(folder):
    images = {}
    for number in FRAME_IDS:
        path = folder / f"{number:02}.png"
        if not path.is_file():
            return {}
        decoder = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad)
        image = decoder.Frames[0]
        if number in BOARD_ENDS:
            image = complete_board(image, number)
        image.Freeze()
        images[number] = image
    return images


def pointer_side(point, work, sx):
    if work and work.left <= point.x < work.right:
        if point.x - work.left <= SNAP * sx:
            return 1
        if work.right - point.x <= SNAP * sx:
            return -1
    return 0


def snap_side(layout, g):
    margin = layout.side_margin(g) + SNAP * g.sx
    if g.x - g.work.left <= margin:
        return 1
    if g.work.right - g.x <= margin:
        return -1
    return 0


class EdgePlayer:
    def __init__(self, ui, g, direction, now, *, restored=False):
        self.ui = ui
        if restored:
            self.motion = EdgeMotion(direction, phase="hidden", armed=True)
        else:
            self.motion = EdgeMotion(direction)
            self.motion.play("enter", now)
        self.target = None
        self.previous = None
        self.offset = TranslateTransform()
        self.rendering = False
        self.last_render = 0
        ui.EdgeLayer.RenderTransform = self.offset
        ui.EdgeLayer.Clip = None
        self.origin_y = g.y
        ui.Sprite.Visibility = Visibility.Hidden
        ui.EdgeSprite.Width, ui.EdgeSprite.Height = 366 * SCALE, 300 * SCALE
        ui.EdgeSprite.RenderTransform = ScaleTransform(direction, 1)
        ui.EdgeLayer.Visibility = Visibility.Visible
        self.draw(g)

    def anchor(self, g):
        return g.work.left if self.motion.direction == 1 else g.work.right

    def draw(self, g):
        u, m = self.ui, self.motion
        key = (m.frame, m.phase, g.sx, g.sy, u.Pet.ActualWidth, u.pet_size, min(30, (g.y - g.work.top) / g.sy))
        if self.previous == key:
            return
        self.previous = key
        # Offset from the clamped pet center to the work-area edge. During a
        # long pull the whole window follows the extra distance of the jump.
        side = m.direction
        start = u.Pet.ActualWidth / 2 - side * u.layout.side_margin(g) / (g.sx * u.pet_size)
        image = u.edge_images[m.frame]
        u.EdgeSprite.Source = image
        # Full jump poses retain the pixels previously outside the preview.
        # Keep the original origin when mirroring the extra left margin.
        width_px = image.PixelWidth if 29 <= m.frame <= 33 else 366
        u.EdgeSprite.Width = width_px * SCALE
        Canvas.SetLeft(u.EdgeSprite, start - side * (width_px - 366) * SCALE)
        top = 105 - 260 * SCALE
        if m.phase == "jump":
            top += max(0, -top - (g.y - g.work.top) / (g.sy * u.pet_size)) * max(0, 1 - abs(m.frame - 34) / 4)
        Canvas.SetTop(u.EdgeSprite, top)
        width = 16 if m.phase == "hidden" else 50
        u.EdgeHandle.Width, u.EdgeHandle.Height = width, 80
        Canvas.SetLeft(u.EdgeHandle, start if side > 0 else start - width)
        Canvas.SetTop(u.EdgeHandle, 27)
        u.EdgeHandle.IsHitTestVisible = m.phase not in ("enter", "jump")
        u.completion.update_badge()

    def grip_x(self, point, g):
        # The handle belongs to the exposed sprite, not the inset window.
        width = PEEK_WIDTH[self.motion.frame] * SCALE * self.ui.pet_size
        return (point.x - self.anchor(g)) / g.sx - self.motion.direction * (width - 45 * self.ui.pet_size)

    def jump(self, point, g, now):
        self.follow_pointer = self.ui.drag is not None
        self.released_at = now
        self.release_x = self.ui.drag[2] if self.follow_pointer else 0
        self.motion.jump(now, self.follow_pointer)
        self.origin_y = g.y
        self.release_y = self.ui.drag[3] if self.ui.drag else (point.y - g.y) / g.sy
        self.rendering = True
        self.target = point
        CompositionTarget.Rendering += self.on_render

    def pull(self, point, g, now):
        u = self.ui
        if self.rendering:
            self.target = point
            work = work_area(point.x, point.y)
            if side := pointer_side(point, work, g.sx):
                self.unsubscribe()
                u.attach_edge(point, g, work, side, now)
            return
        x, y, _, offset_y = u.drag
        dx = (point.x - x) * self.motion.direction / g.sx
        dy = abs(point.y - y) / g.sy
        if dx < 0:
            u.drag = point.x, y, u.drag[2], offset_y
        if dx >= PULL:
            u.animation.dragging = True
            self.jump(point, g, now)
        elif u.animation.dragging or dy >= SystemParameters.MinimumVerticalDragDistance:
            u.animation.dragging = True
            top = point.y - offset_y * g.sy
            if abs(top - g.y) > .6:
                u.layout.move(g, g.x, top, g.work)

    def on_render(self, *_):
        if self.ui.window.IsVisible:
            self.ui.tick_animation()

    def unsubscribe(self):
        if self.rendering:
            CompositionTarget.Rendering -= self.on_render
            self.rendering = False

    def interpolate(self, now, g, center_shift):
        m = self.motion
        i = m.frame - 27 if m.pulled else m.index
        fraction = max(0, min(1, 1 - (m.deadline - now) * 1000 / m.clip[m.index][1]))
        x, y = POSE[i]
        nx, ny = POSE[i + 1]
        if m.pulled and m.index + 1 < len(m.clip):
            nx, ny = POSE[m.clip[m.index + 1][0] - 27]
        self.offset.X = m.direction * (nx - x) * SCALE * fraction if m.frame >= 29 else 0
        # The art already includes the short hop. Shift the window underneath
        # it during flight so handing off to Sprite needs no final window jump.
        self.offset.X -= m.direction * center_shift
        if self.follow_pointer:
            # Remove the horizontal motion baked into the sprite. The window
            # supplies horizontal travel, while the artwork supplies the hop.
            center = JUMP_CENTERS[m.frame - 29] * SCALE
            margin = self.ui.layout.side_margin(g) / (g.sx * self.ui.pet_size)
            self.offset.X = m.direction * (margin - center)
        # Clip at the monitor seam, never at the moving window's origin.
        local_width = g.sx * self.ui.pet_size
        left = (g.work.left - g.x) / local_width + self.ui.Pet.ActualWidth / 2 - self.offset.X
        self.ui.EdgeLayer.Clip = RectangleGeometry(Rect(left, -100, (g.work.right - g.work.left) / local_width, 400))
        # Keep the crown on-screen even when pulled from a top corner.
        space = (g.y - g.work.top) / (g.sy * self.ui.pet_size) + Canvas.GetTop(self.ui.EdgeSprite) + y * SCALE
        self.offset.Y = max(-space, (ny - y) * SCALE * fraction)
        if self.follow_pointer:
            # Register the crown to the standing sprite while the button is held.
            registered = 3 / self.ui.pet_size - Canvas.GetTop(self.ui.EdgeSprite) - y * SCALE
            if self.ui.drag is not None:
                self.offset.Y = registered
            else:
                blend = min(1, max(0, (now - self.released_at) / .12))
                self.offset.Y = registered + (self.offset.Y - registered) * blend

    def tick(self, point, now):
        u, m = self.ui, self.motion
        if self.rendering:
            if now - self.last_render < .004:
                return
            self.last_render = now
        g = u.layout.geometry()
        if not g:
            return
        if u.drag is not None:
            self.pull(point, g, now)
            if u.edge is not self:
                return
        side = m.direction
        anchor = self.anchor(g)
        m.step(now, side * (point.x - anchor) / (g.sx * u.pet_size), (point.y - g.y) / (g.sy * u.pet_size), u.drag is not None)
        if m.phase in ("jump", "free"):
            target = self.target
            offset_y = self.release_y
            margin = u.layout.side_margin(g)
            grip_center = target.x - self.release_x * g.sx
            distance = side * (grip_center - anchor) if self.follow_pointer else LAND * g.sx
            progress = 1 if m.phase == "free" else m.travel(now)
            if self.follow_pointer:
                progress = 1
            y = self.origin_y + (target.y - offset_y * g.sy - self.origin_y) * progress
            if m.phase == "free":
                x = anchor + side * distance
                work = work_area(target.x, target.y)
                if work and (work.left, work.top) != (g.work.left, g.work.top):
                    x = grip_center
                u.layout.move(g, x, y, work or g.work)
                self.finish(now)
                return
            center_shift = (LAND - margin / (g.sx * u.pet_size)) * progress
            x = anchor + side * (margin + (distance - margin) * progress)
            if abs(g.x - x) > .6 or abs(g.y - y) > .6:
                # Only visible panels need to reflow while the pet is airborne.
                refresh = bool(u.mode or u.ReminderPopup.IsOpen or
                               (u.quota_window is not None and u.quota_window.IsVisible))
                u.layout.move(g, x, y, g.work, refresh=refresh)
                if refresh:
                    g = u.layout.last_geometry or g
                else:
                    g = u.layout.geometry() or g
        else:
            x = anchor + side * u.layout.side_margin(g)
            if abs(g.x - x) > .6:
                u.layout.move(g, x, g.y, g.work)
        self.draw(g)
        if m.phase == "jump":
            self.interpolate(now, g, center_shift)

    def finish(self, now):
        u = self.ui
        self.unsubscribe()
        u.edge = None
        u.animation.hovering = True
        u.animation.set_state(u.animation.rest, now)
        if u.drag is not None:
            p = self.target
            u.pulled_from_edge = True
            u.last_drag_x = p.x
        # Hand the final pose to the draggable sprite, even if a slow tick
        # skipped the last frame. Keep the same orientation on either edge.
        pose = CroppedBitmap(u.edge_images[40], Int32Rect(150, 56, 192, 208))
        if self.motion.direction < 0:
            pose = TransformedBitmap(pose, ScaleTransform(-1, 1))
        pose.Freeze()
        u.Sprite.Source = pose
        u.frame = None
        u.landing_until = now + 1.5
        u.Sprite.Visibility = Visibility.Visible
        u.EdgeLayer.Visibility = Visibility.Collapsed
        u.update_dock()
        u.save_placement()
