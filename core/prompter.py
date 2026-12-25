"""Teleprompter core: a script split into sections and a cursor that moves through them.

No dependencies. The server, the watch and the glasses app all speak in terms of this state.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

SECTION_KINDS = ("hook", "body", "cta")
COMMANDS = ("next", "back", "repeat", "first", "next_video", "prev_video")


@dataclass
class Section:
    kind: str   # hook | body | cta
    label: str  # "Hook 1", "Body", "CTA"
    text: str

    def __post_init__(self) -> None:
        if self.kind not in SECTION_KINDS:
            raise ValueError(f"unknown section kind: {self.kind!r}")
        if not self.text.strip():
            raise ValueError(f"empty section: {self.label!r}")


@dataclass
class Video:
    title: str
    sections: list[Section]

    def __post_init__(self) -> None:
        if not self.sections:
            raise ValueError(f"video without sections: {self.title!r}")


@dataclass
class Shoot:
    """Everything to film for one client on one day."""
    client: str
    date: str  # YYYY-MM-DD
    videos: list[Video]

    @classmethod
    def from_dict(cls, data: dict) -> "Shoot":
        videos = [
            Video(v["title"], [Section(s["kind"], s["label"], s["text"]) for s in v["sections"]])
            for v in data["videos"]
        ]
        if not videos:
            raise ValueError("shoot without videos")
        return cls(data["client"], data["date"], videos)

    @classmethod
    def load(cls, path: str | Path) -> "Shoot":
        return cls.from_dict(json.loads(Path(path).read_text(encoding="utf-8")))


@dataclass
class Prompter:
    shoot: Shoot
    video: int = 0
    section: int = 0
    repeats: int = field(default=0)  # how many times the current section was repeated

    def apply(self, command: str) -> dict:
        """Apply one command and return the new state. Moves never wrap around."""
        if command not in COMMANDS:
            raise ValueError(f"unknown command: {command!r}")
        sections = self.shoot.videos[self.video].sections
        if command == "next":
            if self.section < len(sections) - 1:
                self._go(self.video, self.section + 1)
            elif self.video < len(self.shoot.videos) - 1:
                self._go(self.video + 1, 0)
        elif command == "back":
            if self.section > 0:
                self._go(self.video, self.section - 1)
            elif self.video > 0:
                self._go(self.video - 1, len(self.shoot.videos[self.video - 1].sections) - 1)
        elif command == "repeat":
            self.repeats += 1
        elif command == "first":
            self._go(self.video, 0)
        elif command == "next_video":
            if self.video < len(self.shoot.videos) - 1:
                self._go(self.video + 1, 0)
        elif command == "prev_video":
            if self.video > 0:
                self._go(self.video - 1, 0)
        return self.state()

    def _go(self, video: int, section: int) -> None:
        self.video, self.section, self.repeats = video, section, 0

    def state(self) -> dict:
        video = self.shoot.videos[self.video]
        current = video.sections[self.section]
        last_video = self.video == len(self.shoot.videos) - 1
        last_section = self.section == len(video.sections) - 1
        return {
            "client": self.shoot.client,
            "date": self.shoot.date,
            "video": {"index": self.video + 1, "of": len(self.shoot.videos), "title": video.title},
            "section": {
                "index": self.section + 1,
                "of": len(video.sections),
                "kind": current.kind,
                "label": current.label,
                "text": current.text,
            },
            "repeats": self.repeats,
            "at_end": last_video and last_section,
        }
