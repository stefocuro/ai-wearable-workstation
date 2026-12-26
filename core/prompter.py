"""Teleprompter core: a script split into sections, each section split into display pages,
and a cursor that moves through them.

No dependencies. The server, the watch and the glasses app all speak in terms of this state.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

SECTION_KINDS = ("hook", "body", "cta")
COMMANDS = ("next", "back", "repeat", "first", "next_video", "prev_video")

# One display page. 28 columns x 8 rows is the grid glasses/rokid-aiui/lib/paginate.js derives from
# the documented 480 x 352 monochrome area with a 26 px monospace font. NOT calibrated on a device:
# the server takes other values from PROMPTER_PAGE_COLS / PROMPTER_PAGE_ROWS.
PAGE_COLS = 28
PAGE_ROWS = 8

# Column width of a character. Same tables as charCols() in glasses/rokid-aiui/lib/paginate.js;
# glasses/rokid-aiui/tests/live-server.test.mjs checks that both sides cut the same pages.
_WIDE = ((0x1100, 0x115F), (0x2E80, 0xA4CF), (0xAC00, 0xD7A3), (0xF900, 0xFAFF), (0xFE30, 0xFE4F),
         (0xFF00, 0xFF60), (0xFFE0, 0xFFE6), (0x1F300, 0x1FAFF))
# Combining marks, variation selectors and the zero-width joiner stay glued to the character before them.
_ZERO = ((0x0300, 0x036F), (0x1AB0, 0x1AFF), (0x1DC0, 0x1DFF), (0x200D, 0x200D), (0x20D0, 0x20FF),
         (0xFE00, 0xFE0F), (0xFE20, 0xFE2F))


def _char_cols(ch: str) -> int:
    c = ord(ch)
    if any(lo <= c <= hi for lo, hi in _ZERO):
        return 0
    return 2 if any(lo <= c <= hi for lo, hi in _WIDE) else 1


def text_cols(text: str) -> int:
    return sum(_char_cols(ch) for ch in text)


def _split_long_word(word: str, cols: int) -> list[str]:
    parts, part, width = [], "", 0
    for ch in word:
        w = _char_cols(ch)
        if width + w > cols and part:
            parts.append(part)
            part, width = "", 0
        part += ch
        width += w
    if part:
        parts.append(part)
    return parts


def wrap_text(text: str, cols: int) -> list[str]:
    """Word-wrap to `cols` columns. Explicit newlines are kept; runs of spaces collapse; no word is dropped."""
    lines: list[str] = []
    for paragraph in re.split(r"\r\n?|\n", text):
        words = [w for w in re.split(r"[ \t]+", paragraph) if w]
        if not words:
            lines.append("")
            continue
        line, width = "", 0
        for word in words:
            for piece in (_split_long_word(word, cols) if text_cols(word) > cols else [word]):
                w = text_cols(piece)
                if line and width + 1 + w <= cols:
                    line += " " + piece
                    width += 1 + w
                else:
                    if line:
                        lines.append(line)
                    line, width = piece, w
        lines.append(line)
    while len(lines) > 1 and lines[0] == "":
        lines.pop(0)
    while len(lines) > 1 and lines[-1] == "":
        lines.pop()
    return lines


def paginate(text: str, cols: int = PAGE_COLS, rows: int = PAGE_ROWS) -> list[list[str]]:
    """Pages of at most `rows` lines of at most `cols` columns. Never starts a page with a blank line."""
    pages: list[list[str]] = []
    page: list[str] = []
    for line in wrap_text(text, cols):
        if line == "" and not page:
            continue
        page.append(line)
        if len(page) == rows:
            pages.append(page)
            page = []
    if page:
        while len(page) > 1 and page[-1] == "":
            page.pop()
        pages.append(page)
    return pages or [[""]]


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
    page: int = 0                    # page of the current section, see paginate()
    cols: int = PAGE_COLS
    rows: int = PAGE_ROWS
    _cache: dict = field(default_factory=dict, repr=False, compare=False)

    def __post_init__(self) -> None:
        if self.cols < 8 or self.rows < 1:
            raise ValueError("a page needs at least 8 columns and 1 row")

    def _pages(self, video: int, section: int) -> list[list[str]]:
        key = (video, section)
        if key not in self._cache:
            self._cache[key] = paginate(self.shoot.videos[video].sections[section].text, self.cols, self.rows)
        return self._cache[key]

    def apply(self, command: str) -> dict:
        """Apply one command and return the new state. Moves never wrap around."""
        if command not in COMMANDS:
            raise ValueError(f"unknown command: {command!r}")
        sections = self.shoot.videos[self.video].sections
        if command == "next":
            if self.page < len(self._pages(self.video, self.section)) - 1:
                self.page += 1  # same section: the repeat count stays
            elif self.section < len(sections) - 1:
                self._go(self.video, self.section + 1)
            elif self.video < len(self.shoot.videos) - 1:
                self._go(self.video + 1, 0)
        elif command == "back":
            if self.page > 0:
                self.page -= 1
            elif self.section > 0:
                self._go(self.video, self.section - 1, last_page=True)
            elif self.video > 0:
                self._go(self.video - 1, len(self.shoot.videos[self.video - 1].sections) - 1, last_page=True)
        elif command == "repeat":
            self.repeats += 1
            self.page = 0
        elif command == "first":
            self._go(self.video, 0)
        elif command == "next_video":
            if self.video < len(self.shoot.videos) - 1:
                self._go(self.video + 1, 0)
        elif command == "prev_video":
            if self.video > 0:
                self._go(self.video - 1, 0)
        return self.state()

    def _go(self, video: int, section: int, last_page: bool = False) -> None:
        self.video, self.section, self.repeats = video, section, 0
        self.page = len(self._pages(video, section)) - 1 if last_page else 0

    def state(self) -> dict:
        video = self.shoot.videos[self.video]
        current = video.sections[self.section]
        pages = self._pages(self.video, self.section)
        last_video = self.video == len(self.shoot.videos) - 1
        last_section = self.section == len(video.sections) - 1
        last_page = self.page == len(pages) - 1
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
            "page": {"index": self.page + 1, "of": len(pages), "lines": list(pages[self.page])},
            "repeats": self.repeats,
            "at_end": last_video and last_section and last_page,
        }
