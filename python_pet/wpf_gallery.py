"""Read-only animation previews, independent of the desktop state machine."""
from bisect import bisect_right
from itertools import accumulate
from time import monotonic

from System.Windows import Rect
from System.Windows.Media import Brushes, DrawingGroup, DrawingImage, RotateTransform

from .edge import PEEK, HIDE
from .wpf_pat import POSES, HAND, CROWN, ENDS


def pat_pose(tiles, i):
    group = DrawingGroup()
    dc = group.Open()
    cell = Rect(0, 0, 320, 320)
    dc.DrawRectangle(Brushes.Transparent, None, cell)
    dc.DrawImage(tiles[POSES[i]], cell)
    x = HAND[i]
    y = CROWN[POSES[i]] + 10 + abs(x)*.23 - max(0, 6-i)*10 - max(0, i-31)*14
    dc.PushOpacity(max(0, min(1, i/3, (36-i)/4)))
    dc.PushTransform(RotateTransform(-7.45+x*.516, 164+x, y))
    dc.DrawImage(tiles[24], Rect(4+x, y-160, 320, 320))
    dc.Pop()
    dc.Pop()
    if i >= 30:
        dc.DrawImage(tiles[25+i], cell)
    dc.Close()
    from System.Windows.Media import RectangleGeometry
    group.ClipGeometry = RectangleGeometry(cell)
    image = DrawingImage(group)
    image.Freeze()
    return image


class Gallery:
    def __init__(self, pet, timer):
        window = pet.size_window
        self.picture = window.FindName("GalleryImage")
        self.hint = window.FindName("GalleryHint")
        self.play = window.FindName("PlayGallery")
        self.direction = window.FindName("RunDirection")
        self.direction.Click += self.switch_run
        self.list = window.FindName("GalleryList")
        self.timer = timer(25, self.tick)
        self.paused = None
        self.clips = []
        self.play.Click += self.toggle
        window.FindName("CloseGallery").Click += lambda *_: window.Hide()
        window.IsVisibleChanged += lambda *_: self.timer.Stop() if not window.IsVisible else None
        pet.load_perch()
        pet.drained.load_tiles()
        def row(n, count):
            return [pet.frames[n, j] for j in range(count)]
        self.add("开心跳跃", "Codex 完成任务时开心地跳一下", pet.completion.frames, pet.completion.ends)
        self.add("摸摸头", "点击小蕾米，左右移动鼠标轻抚", [pat_pose(pet.pat.tiles, i) for i in range(len(POSES))], ENDS)
        self.add("听音乐", "网易云音乐播放时跟着节奏摇摆", row(-2, 48), 40)
        self.add("打瞌睡", "长时间没有操作电脑时睡着", pet.nap.frames, 40)
        self.add("待机", "空闲时眨眨眼，看看画板", row(-52, 120), 30)
        self.add("转身", "鼠标靠近时从画板前抬起头", row(8, 6)+row(8, 6)[::-1], 100)
        self.add("32 向", "鼠标在身边移动时跟随指针", [pet.frames[9+i//8, i%8] for i in range(32)], 90)
        self.runs = (row(1, 8), row(2, 8))
        self.run_index = len(self.clips)
        self.add("跑步", "按住小蕾米向左右拖动", self.runs[0], 125)
        if pet.edge_images:
            clip = PEEK + HIDE + ((13, 650),)
            self.add("贴边偷看", "贴边后偶尔探头，悬停时也会探头",
                     [pet.edge_images[i] for i, _ in clip], tuple(accumulate(ms for _, ms in clip)))
        self.add("窗口栖息", "吸附到窗口上沿后轻轻晃腿", row(-50, 48), 40)
        self.add("写字", "Codex 工作时在画板上写字", pet.writing.frames, 30)
        self.add("额度耗尽", "Codex 可用额度耗尽时出现", pet.drained.tiles, 40)
        self.list.SelectedIndex = 0
        self.list.SelectionChanged += self.start

    def add(self, label, hint, frames, ends):
        if isinstance(ends, int):
            ends = tuple(ends*(i+1) for i in range(len(frames)))
        self.clips.append((hint, frames, ends))
        self.list.Items.Add(label)

    def start(self, *_):
        from System.Windows import Visibility
        self.direction.Visibility = Visibility.Visible if self.list.SelectedIndex == self.run_index else Visibility.Collapsed
        self.direction.Content = "切到左跑"
        self.hint.Text, self.frames, self.ends = self.clips[self.list.SelectedIndex]
        self.start_time = monotonic()
        self.paused = None
        self.play.Content = "暂停"
        self.tick()
        self.timer.Start()

    def switch_run(self, *_):
        left = self.frames is self.runs[0]
        self.frames = self.runs[int(left)]
        self.direction.Content = "切到右跑" if left else "切到左跑"
        self.tick()

    def toggle(self, *_):
        if self.paused is None:
            self.paused = monotonic()
            self.timer.Stop()
            self.play.Content = "继续"
        else:
            self.start_time += monotonic()-self.paused
            self.paused = None
            self.timer.Start()
            self.play.Content = "暂停"

    def tick(self, *_):
        elapsed = (monotonic()-self.start_time)*1000 % self.ends[-1]
        self.picture.Source = self.frames[bisect_right(self.ends, elapsed)]
