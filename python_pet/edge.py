"""Edge animation timings from the approved transparent preview (milliseconds)."""

from dataclasses import dataclass
from random import uniform

ENTER = tuple(zip(range(1, 14), (70, 70, 65, 55, 55, 50, 50, 45, 45, 45, 50, 60, 70)))
PEEK = ((13, 70), (16, 75), (17, 70), (18, 105), (19, 80), (20, 400), (21, 90))
HIDE = ((21, 75), (16, 60), (13, 60))
JUMP = ((13, 28), (16, 28)) + tuple(zip(range(29, 41), (40, 40, 36, 36, 38, 44, 40, 36, 36, 48, 48, 48)))
PULL_JUMP = ((29, 65), (32, 70), (34, 85), (35, 80), (38, 70), (40, 65))
CLIPS = {"enter": ENTER, "peek": PEEK, "hide": HIDE, "jump": JUMP,
         "hidden": ((14, 0),), "watch": ((20, 0),)}
NEXT = {"enter": "hidden", "peek": "watch", "hide": "hidden", "jump": "free"}
FRAME_IDS = {frame for clip in CLIPS.values() for frame, _ in clip}
SNAP = 12
PULL = 14


@dataclass
class EdgeMotion:
    # Positive direction always points into the work area.
    direction: int
    phase: str = "enter"
    index: int = 0
    deadline: float = 0
    armed: bool = False
    jump_start: float = 0
    pulled: bool = False
    last_peek_exit: float | None = None
    curious: bool = False
    peek_due: float = 0
    automatic: bool = False
    blink_at: float = 0
    blinking: bool = False
    looking: bool = False

    @property
    def clip(self):
        return PULL_JUMP if self.phase == "jump" and self.pulled else CLIPS[self.phase]

    @property
    def frame(self):
        if self.phase == "watch":
            if self.blinking:
                return 21
            return 19 if self.curious or self.looking else 20
        return self.clip[self.index][0]

    def play(self, phase, now, index=0):
        self.phase, self.index = phase, index
        if phase == "watch":
            self.blink_at = now + (.76 if self.automatic else uniform(2.4, 4.8))
            self.blinking = self.looking = False
        if phase == "hidden":
            self.peek_due = now + uniform(10, 25)
            self.automatic = False
        if phase != "free":
            self.deadline = now + self.clip[index][1] / 1000

    def jump(self, now, dragging=False):
        self.pulled = dragging
        index = 2 if not dragging and self.phase in ("peek", "watch") else 0
        self.jump_start = now
        self.play("jump", now, index)

    def travel(self, now):
        # Move independently of pose changes, then track the pointer 1:1.
        t = max(0, min(1, (now - self.jump_start) / .32))
        return t * (2 - t)

    def step(self, now, distance, height, held):
        if self.phase == "jump":
            while self.phase == "jump" and now >= self.deadline:
                if self.index + 1 == len(self.clip):
                    self.play("free", now)
                else:
                    self.play("jump", self.deadline, self.index + 1)
            return
        if self.phase in NEXT and now >= self.deadline:
            # Carry fractional timer ticks forward, but never skip a drawn pose.
            start = max(now - .015, self.deadline)
            if self.index + 1 == len(CLIPS[self.phase]):
                self.play(NEXT[self.phase], start)
            else:
                self.play(self.phase, start, self.index + 1)
        if self.phase in ("free", "jump") or held:
            return
        if self.phase == "watch":
            self.blinking = self.blink_at <= now < self.blink_at + .12
            if now >= self.blink_at + .12:
                self.blink_at = now + uniform(2.8, 5.2)
            # The two open-eye drawings look up and down respectively.
            if height < 36 or height > 49:
                self.looking = height < 36
                if not self.automatic and height > 82:
                    self.curious = False
            if self.automatic:
                self.curious = now < self.deadline + .72
        on_sliver = 0 <= distance <= 16 and 27 <= height <= 107
        if not on_sliver:
            self.armed = True
        if self.phase == "hidden" and not self.peek_due:
            self.peek_due = now + uniform(10, 25)
        if self.phase == "hidden" and on_sliver and self.armed:
            self.curious = self.last_peek_exit is not None and now - self.last_peek_exit <= 3
            self.armed = False
            self.play("peek", now)
        elif self.phase == "hidden" and not on_sliver and now >= self.peek_due:
            self.curious = self.automatic = True
            self.play("peek", now)
        elif self.phase in ("peek", "watch") and 0 <= distance <= 52 and 12 <= height <= 110:
            self.automatic = False
        elif self.automatic and self.phase in ("peek", "watch"):
            if self.phase == "watch" and now >= self.deadline + 1.5:
                self.play("hide", now)
        elif self.phase in ("peek", "watch"):
            self.last_peek_exit = now
            # Reverse an interrupted peek without flashing the fully extended pose.
            index = 2 if self.frame == 13 else 1 if self.frame in (16, 17) else 0
            self.play("hide", now, index)

