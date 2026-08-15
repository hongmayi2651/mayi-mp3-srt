"""SRT 读写与 Segment 数据模型。

纯标准库实现。时间戳格式 HH:MM:SS,mmm（逗号分隔，SRT 规范）。
空文本 cue（间奏占位）以 text="" 表示，写出时保留空行。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

# 时间戳正则：HH:MM:SS,mmm 或 HH:MM:SS.mmm（容忍点分隔）
_TS_RE = re.compile(r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")
_TIME_LINE_RE = re.compile(
    r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})"
)


@dataclass
class Segment:
    """一段字幕。text 为空串表示间奏/无人声占位 cue。"""

    start: float  # 秒
    end: float    # 秒
    text: str = ""

    @property
    def dur(self) -> float:
        return self.end - self.start

    def validate(self) -> None:
        if self.end < self.start:
            raise ValueError(f"段结束早于开始: start={self.start} end={self.end}")


def parse_ts(ts: str) -> float:
    """HH:MM:SS,mmm → 秒（float）。"""
    m = _TS_RE.fullmatch(ts.strip())
    if not m:
        raise ValueError(f"无法解析时间戳: {ts!r}")
    h, mi, s, ms = m.groups()
    return int(h) * 3600 + int(mi) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def fmt_ts(seconds: float) -> str:
    """秒 → HH:MM:SS,mmm（逗号分隔，SRT 规范）。"""
    if seconds < 0:
        seconds = 0.0
    total_ms = int(round(seconds * 1000))
    h, rem = divmod(total_ms, 3_600_000)
    mi, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{mi:02d}:{s:02d},{ms:03d}"


def write_srt(segments: List[Segment]) -> str:
    """segments → SRT 文本（UTF-8 字符串，逗号分隔，1-based 连续编号）。"""
    out_lines = []
    for idx, seg in enumerate(segments, start=1):
        seg.validate()
        out_lines.append(str(idx))
        out_lines.append(f"{fmt_ts(seg.start)} --> {fmt_ts(seg.end)}")
        out_lines.append(seg.text)
        out_lines.append("")  # 块间空行
    # 末尾保留单个换行
    return "\n".join(out_lines).rstrip("\n") + "\n"


def parse_srt(content: str) -> List[Segment]:
    """SRT 文本 → segments。

    容忍：可选编号行、点/逗号分隔、BOM、CRLF、default:/translate: 注解行。
    空文本块（间奏）保留为 text=""。end < start 的块丢弃。
    """
    if content.startswith("﻿"):
        content = content.lstrip("﻿")
    content = content.replace("\r\n", "\n").replace("\r", "\n")

    segments: List[Segment] = []
    for block in re.split(r"\n\s*\n", content.strip()):
        block = block.strip()
        if not block:
            continue
        lines = block.split("\n")
        i = 0
        # 跳过编号行
        if lines and lines[0].strip().isdigit():
            i = 1
        if i >= len(lines):
            continue
        tm = _TIME_LINE_RE.search(lines[i])
        if not tm:
            continue
        try:
            start = parse_ts(tm.group(1))
            end = parse_ts(tm.group(2))
        except ValueError:
            continue
        if end < start:
            continue
        text_lines = []
        for ln in lines[i + 1:]:
            ln = ln.strip()
            if not ln or ln.lower().startswith(("default:", "translate:")):
                continue
            text_lines.append(ln)
        segments.append(Segment(start=start, end=end, text=" ".join(text_lines)))

    segments.sort(key=lambda s: s.start)
    return segments


def merge_adjacent_empty(segments: List[Segment]) -> List[Segment]:
    """合并相邻的空文本 cue（间奏合并为单段）。"""
    if not segments:
        return segments
    out: List[Segment] = []
    for seg in segments:
        if out and not seg.text and not out[-1].text and seg.start <= out[-1].end + 0.01:
            out[-1].end = seg.end
        else:
            out.append(Segment(start=seg.start, end=seg.end, text=seg.text))
    return out
