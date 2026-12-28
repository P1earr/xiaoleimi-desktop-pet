from dataclasses import dataclass
from math import atan2, degrees, floor


CELL_WIDTH = 192
CELL_HEIGHT = 208
ROWS = {
    "idle": (0, 6, 125),
    "right": (1, 8, 125),
    "left": (2, 8, 125),
    "wave": (3, 4, 175),
    "jump": (4, 5, 140),
    "completed": (4, 5, 168),
    "failed": (5, 8, 125),
    "approval": (6, 6, 125),
    "working": (7, 6, 125),
}
GESTURES = {"wave", "jump", "completed"}
NEARBY_RADIUS = 200
TURN_DURATION = .35


@dataclass
class PointerFilter:
    sample: tuple | None = None
    settle: float = 0
    leave: float = 0

    def passing(self, x, y, now):
        previous = self.sample
        self.sample = (x, y, now)
        if previous:
            px, py, stamp = previous
            dt = now - stamp
            if 0 < dt < .10 and (x-px)**2 + (y-py)**2 > max(24, 1250*dt)**2:
                self.settle = now + .055
            elif dt < 0 or dt >= .10:
                self.settle = self.leave = 0
        return now < self.settle


def turn_path(index):
    """Whole poses from reading to the target, including both endpoints."""
    # Keep the gaze lowered for downward targets. On either side, finish
    # straightening the board before taking the first adjacent head pose.
    if 10 <= index <= 22:
        count, start = 2, 14
    else:
        count = 6
        start = 31 if index >= 23 else min(index, 1)
    delta = (index - start + 16) % 32 - 16
    step = 1 if delta >= 0 else -1
    poses = [(0, 0)] + [(8, i) for i in range(count)]
    for offset in range(0, delta + step, step):
        angle = (start + offset) % 32
        poses.append((9 + angle // 8, angle % 8))
    return poses


@dataclass
class ReadingTurn:
    moving: bool = False
    next_step: float = 0
    interval: float = 0

    def update(self, frame, target, now):
        if frame is None:
            return target
        if not self.moving and (frame[0] == 0 and target is not None or
                                frame[0] >= 9 and target is None):
            endpoint = target or frame
            path = turn_path((endpoint[0] - 9) * 8 + endpoint[1])
            # The first in-between appears immediately. Spread the remaining
            # transitions over one fixed duration in either direction.
            self.interval = TURN_DURATION / (len(path) - 2)
            self.next_step = now
        if target is None:
            if frame[0] >= 9:
                path = turn_path((frame[0] - 9) * 8 + frame[1])
                following = path[-2]
            elif frame[0] == 8:
                following = (8, frame[1] - 1) if frame[1] else (0, 0)
            else:
                return None
        elif frame[0] == 0:
            following = (8, 0)
        elif frame[0] == 8:
            path = turn_path((target[0] - 9) * 8 + target[1])
            following = path[frame[1] + 2] if frame in path else (8, frame[1] - 1)
        elif self.moving and frame[0] >= 9 and frame != target:
            # Re-entering mid-turn continues from the pose actually on screen.
            current = (frame[0] - 9) * 8 + frame[1]
            goal = (target[0] - 9) * 8 + target[1]
            angle = (current + (1 if (goal - current) % 32 <= 16 else -1)) % 32
            following = (9 + angle // 8, angle % 8)
        else:
            self.moving = False
            return target
        if self.moving and now + 1e-6 < self.next_step:
            return frame
        self.moving = following != (target or (0, 0))
        self.next_step = max(self.next_step + self.interval, now)
        return following


def look_direction(x, y):
    angle = degrees(atan2(x, -y))
    return floor((angle + 5.625) / 11.25) % 32


@dataclass
class Animation:
    state: str = "idle"
    rest: str = "idle"
    frame: int = 0
    next_frame: float = 0
    hovering: bool = False
    facing: int | None = None
    dragging: bool = False
    last_celebration: tuple[str, str] | None = None

    def set_state(self, state, now):
        if self.state != state:
            self.state, self.frame = state, 0
            delay = 14 if state == "idle" else ROWS[state][2] / 1000
            self.next_frame = now + delay

    def task(self, status, key, now):
        self.rest = status if status in {"working", "approval", "failed"} else "idle"
        if self.dragging:
            return
        if status == "completed" and key != self.last_celebration:
            self.last_celebration = key
            self.set_state("completed", now)
        elif self.state not in GESTURES:
            self.set_state(self.rest, now)

    def pointer(self, x, y, now, allow_motion=True, *, on_pet=None):
        distance = x * x + y * y
        nearby = distance <= NEARBY_RADIUS ** 2
        hovering = (x / 42) ** 2 + ((y - 7) / 49) ** 2 <= 1 if on_pet is None else on_pet
        entered = hovering and not self.hovering
        self.hovering = hovering
        if not hovering and self.state == "jump":
            self.set_state(self.rest, now)
        if nearby and allow_motion and not self.dragging:
            if entered and self.state == "idle":
                self.set_state("jump", now)
            elif hovering and self.state == "idle":
                self.facing = None
                return 4, ROWS["jump"][1] - 1
            elif not hovering and self.state == "idle" and distance >= 8 ** 2:
                index = look_direction(x, y)
                if self.facing is not None:
                    delta = (degrees(atan2(x, -y)) - self.facing * 11.25 + 180) % 360 - 180
                    if abs(delta) < 6.8:
                        index = self.facing
                self.facing = index
                return 9 + index // 8, index % 8
        self.facing = None
        return None

    def advance(self, now):
        row, count, interval = ROWS[self.state]
        if now >= self.next_frame:
            if self.state in GESTURES and self.frame == count - 1:
                if self.state == "jump" and self.hovering and self.rest == "idle":
                    return row, self.frame
                self.set_state(self.rest, now)
                row = ROWS[self.state][0]
            else:
                self.frame = (self.frame + 1) % count
                delay = 14 if self.state == "idle" and not self.frame else interval / 1000
                self.next_frame = now + delay
        return row, self.frame
