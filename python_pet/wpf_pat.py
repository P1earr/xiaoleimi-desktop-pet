"""Head pats use a shared atlas of 24 poses, one glove and 39 effects frames."""
from bisect import bisect_right
from itertools import accumulate
from math import exp, pi, sin

from System import TimeSpan, Uri
from System.Windows import Int32Rect, Rect, Visibility
from System.Windows.Controls import Border, Canvas, Image
from System.Windows.Media import Brushes, Color, DrawingGroup, DrawingImage, SolidColorBrush
from System.Windows.Input import Cursors
from System.Windows.Media import RotateTransform
from System.Windows.Media.Imaging import BitmapCacheOption, BitmapCreateOptions, BitmapDecoder, CroppedBitmap

POSES = (0,1,2,3,3,4,5,6,7,8,9,10,11,12,13,14,15,16,14,13,18,20,21,20,22,12,13,14,16,17,23,23,19,12,11,6,5,1,0)
HAND = (80,76,67,51,35,22,12,6,2,-3,-7,-6,-4,-9,-18,-29,-38,-38,-26,-11,5,21,34,32,20,6,-11,-26,-34,-19,-4,10,24,38,52,65,69,75,80)
CROWN = (82,81,81,81,81,83,86,91,97,102,91,86,79,78,77,83,80,78,83,80,78,82,80,77)
HOLDS = {0:80,3:100,10:135,16:120,17:110,22:160,28:120,30:130,31:100,33:140,38:220}
ENDS = tuple(accumulate(HOLDS.get(i, 70) for i in range(len(POSES))))
SCALE = 101 / 221
HALF_WIDTH = 105
TOP = -65
BOTTOM = 145
IDLE_TIMEOUT = 5.0


def lean_frames(path):
    atlas = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad).Frames[0]
    frames = []
    # Keep the original neck, quill and wings together. Anchor each seated
    # pose at the feet, excluding the deep bends on both ends of the sheet.
    for index, foot_x, floor in ((4,202,340), (5,194.5,339), (7,185,340),
                                  (6,188.5,340), (8,202,342), (9,196,341)):
        row, col = divmod(index, 4)
        tile = CroppedBitmap(atlas, Int32Rect(col * 362, row * 362, 362, 362))
        group = DrawingGroup()
        dc = group.Open()
        dc.DrawRectangle(Brushes.Transparent, None, Rect(0, 0, 320, 320))
        scale = 251 / 362
        dc.DrawImage(tile, Rect(168 - foot_x * scale, 302 - floor * scale, 251, 251))
        dc.Close()
        frame = DrawingImage(group)
        frame.Freeze()
        frames.append(frame)
    return frames


class HeadPat:
    def __init__(self, ui):
        self.ui = ui
        self.lean_frames = lean_frames(ui.project / "assets" / "pat-lean.png")
        path = ui.project / "assets" / "pat.png"
        atlas = BitmapDecoder.Create(Uri(str(path)), getattr(BitmapCreateOptions, "None"), BitmapCacheOption.OnLoad).Frames[0]
        self.tiles = []
        for i in range(64):
            tile = CroppedBitmap(atlas, Int32Rect(i % 8 * 320, i // 8 * 320, 320, 320))
            tile.Freeze()
            self.tiles.append(tile)
        self.layer = Canvas()
        self.layer.Visibility = Visibility.Collapsed
        ui.Pet.Children.Add(self.layer)
        # A layered Windows window passes zero-alpha pixels to the app below.
        # Hide the cursor only within the interaction area.
        self.hit_area = Border()
        self.hit_area.Width = HALF_WIDTH * 2
        self.hit_area.Height = BOTTOM - TOP
        self.hit_area.Background = SolidColorBrush(Color.FromArgb(1, 0, 0, 0))
        Canvas.SetTop(self.hit_area, TOP)
        self.layer.Children.Add(self.hit_area)
        self.body, self.hand, self.hearts = Image(), Image(), Image()
        for image in (self.body, self.hand, self.hearts):
            image.Width = image.Height = 320 * SCALE
            Canvas.SetLeft(image, 0)
            Canvas.SetTop(image, 0)
            self.layer.Children.Add(image)
        self.hand.IsHitTestVisible = self.hearts.IsHitTestVisible = False
        self.hand.Source = self.tiles[24]
        self.rotation = RotateTransform(0, 160 * SCALE, 160 * SCALE)
        self.hand.RenderTransform = self.rotation
        self.started = None

    def start(self, now, x):
        self.normal_interval = self.ui.animation_timer.Interval
        self.ui.animation_timer.Interval = TimeSpan.FromMilliseconds(16)
        self.started = now
        self.leaving = None
        self.last_point = None
        self.still_since = now
        self.last_tick = now
        self.lean = 3
        self.x = HAND[0]
        self.ui.Pet.Cursor = getattr(Cursors, "None")
        Canvas.SetLeft(self.hit_area, self.ui.Pet.ActualWidth / 2 - HALF_WIDTH)
        self.hit_area.Visibility = Visibility.Visible
        self.ui.Sprite.Opacity = 0
        self.layer.Visibility = Visibility.Visible
        self.tick(now, x, 0)

    def finish(self, now):
        if self.leaving is None:
            self.leaving = now
            self.hit_area.Visibility = Visibility.Collapsed
            self.ui.Pet.Cursor = Cursors.Arrow

    def stop(self):
        self.ui.animation_timer.Interval = self.normal_interval
        self.started = None
        self.ui.Pet.Cursor = Cursors.Arrow
        self.layer.Visibility = Visibility.Collapsed
        self.ui.Sprite.Opacity = 1

    def nuzzle(self, now, dx):
        # Keep the glove still while the head leans in and settles back.
        idle = now - self.still_since
        # Two short nuzzles, with a pause between them before the idle timeout.
        idle -= 3.0 if idle >= 3.0 else 1.6
        if self.last_point is None or not 0 <= idle < 1.1:
            return 0
        direction = -1 if dx > 6 else 1
        return direction * 13 * sin(pi * idle / 1.1) ** 2

    def tick(self, now, dx, dy):
        elapsed = (now - self.started) * 1000
        dt = max(0, now - self.last_tick)
        self.last_tick = now
        if self.leaving is None:
            inside = abs(dx) <= HALF_WIDTH and TOP <= dy <= BOTTOM
            if inside:
                if self.last_point is None or max(abs(dx - self.last_point[0]), abs(dy - self.last_point[1])) >= 3:
                    self.last_point = (dx, dy)
                    self.still_since = now
                dx = self.last_point[0]
            elif self.last_point is not None:
                self.last_point = None
                self.still_since = now
            if now - self.still_since >= IDLE_TIMEOUT:
                self.finish(now)
        if self.leaving is None:
            elapsed = min(elapsed, ENDS[11])
        else:
            elapsed = ENDS[29] + (now - self.leaving) * 1000
        n = bisect_right(ENDS, elapsed)
        if n >= len(POSES):
            self.stop()
            return False
        pose = POSES[n]
        left = self.ui.Pet.ActualWidth / 2 - 160 * SCALE
        top = 103 - 302 * SCALE
        for image in (self.body, self.hearts):
            Canvas.SetLeft(image, left)
            Canvas.SetTop(image, top)
        self.hearts.Source = self.tiles[25 + n] if self.leaving is not None else None
        start = ENDS[n-1] if n else 0
        t = (elapsed - start) / (ENDS[n] - start)
        target = HAND[n] + (HAND[min(n+1, len(HAND)-1)] - HAND[n]) * t
        if n == 12:
            if self.last_point is None:
                dx = 0
            target = max(-38, min(38, dx * 1.4))
            self.x += (target - self.x) * (1 - exp(-dt * 19))
            lean = max(-38, min(38, self.x + self.nuzzle(now, dx)))
            desired = 3 + lean * (3 if lean < 0 else 2) / 38
            if abs(desired - self.lean) > .65:
                self.lean += 1 if desired > self.lean else -1
            self.body.Source = self.lean_frames[self.lean]
        else:
            self.x += (target - self.x) * .55
            self.body.Source = self.tiles[pose]
        self.hand.Opacity = max(0, min(1, (n+t)/3, (36-n-t)/4))
        height = CROWN[pose] + 10 + abs(self.x)*.23 - max(0, 6-n-t)*10 - max(0, n+t-31)*14
        Canvas.SetLeft(self.hand, left + (4 + self.x) * SCALE)
        Canvas.SetTop(self.hand, top + (height - 160) * SCALE)
        self.rotation.Angle = -7.45 + self.x * .516
        return True
