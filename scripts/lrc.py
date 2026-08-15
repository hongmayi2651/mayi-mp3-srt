"""LRC 解析与 LRC→Segment 转换。

LRC 行形如 `[mm:ss.xx] 歌词文本`，可能多时间戳前缀同一行（如 `[00:01.00][00:30.00] 副歌`）。
元信息行形如 `[offset:±ms]`、`[ti:...]`、`[ar:...]`、`[al:...]`、`[by:...]`、`[length:...]`。

转换规则（见计划）：
- 每个时间戳对应一个 cue 起点；下一时间戳为本 cue 终点。
- 最后一行的终点用传入的 total_duration 补齐。
- [offset] 先应用到所有时间戳。
- 间奏空档（相邻时间戳间隔大于阈值）→ 插入空文本 cue。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

from srtio import Segment

# 行内所有 [mm:ss.xx] 时间戳（毫秒 1-3 位，容忍 [mm:ss.xxx] / [mm:ss]）
_TS_TAG_RE = re.compile(r"\[(\d{1,2}):(\d{2})(?:[.:](\d{1,3}))?\]")
# 元信息标签
_META_RE = re.compile(r"\[(\w+):(.*)\]")
# 间奏判定阈值（秒）：开头前奏/显式空行的跨度超过此值才输出空 cue
_INTERLUDE_THRESHOLD = 8.0


@dataclass
class LrcLine:
    time: float  # 秒
    text: str


@dataclass
class LrcDocument:
    lines: List[LrcLine]
    offset_ms: int  # 全局偏移，正=歌词提前（显示更早），已应用
    title: Optional[str] = None
    artist: Optional[str] = None
    album: Optional[str] = None


def _tag_to_seconds(mi: str, s: str, frac: Optional[str]) -> float:
    """[mm:ss.xx] 三段 → 秒。"""
    base = int(mi) * 60 + int(s)
    if frac:
        # 1-3 位小数，补齐到毫秒
        ms = int(frac.ljust(3, "0"))
        return base + ms / 1000.0
    return float(base)


def parse_lrc(text: str) -> LrcDocument:
    """解析 LRC 文本。offset 已应用到各 line.time。

    多时间戳行拆为多个 LrcLine（同文本）。无时间戳的非元信息行丢弃。
    """
    offset_ms = 0
    title = artist = album = None
    timed: List[LrcLine] = []

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue

        # 先检查是否纯元信息行（无时间戳，如 [offset:500]）
        # 一行可能同时含元信息与时间戳？规范上不会；按时间戳优先。
        ts_matches = list(_TS_TAG_RE.finditer(line))
        if ts_matches:
            # 取最后一个时间戳之后的文本作为歌词
            last_end = ts_matches[-1].end()
            lyric = line[last_end:].strip()
            for m in ts_matches:
                t = _tag_to_seconds(m.group(1), m.group(2), m.group(3))
                timed.append(LrcLine(time=t, text=lyric))
            continue

        meta = _META_RE.match(line)
        if meta:
            key = meta.group(1).strip().lower()
            val = meta.group(2).strip()
            if key == "offset":
                try:
                    offset_ms = int(val)
                except ValueError:
                    pass
            elif key == "ti":
                title = val or None
            elif key == "ar":
                artist = val or None
            elif key == "al":
                album = val or None
        # 其余无时间戳非元信息行（空行、注释）丢弃

    # 应用 offset：正 offset = 歌词提前（时间戳减去 offset/1000）
    offset_sec = offset_ms / 1000.0
    for ln in timed:
        ln.time = max(0.0, ln.time - offset_sec)

    timed.sort(key=lambda l: l.time)
    return LrcDocument(lines=timed, offset_ms=offset_ms, title=title, artist=artist, album=album)


def lrc_to_segments(
    doc: LrcDocument,
    total_duration: float,
    interlude_threshold: float = _INTERLUDE_THRESHOLD,
) -> List[Segment]:
    """LrcDocument → List[Segment]。

    - 末行终点用 total_duration 补齐（若 total_duration 未知/过小则末行 dur 取默认 3s）。
    - 显式空行（`[mm:ss.xx]` 后无歌词）→ 空文本 cue（作者明确标注的间奏）。
    - 开头前奏（首行时间戳 > 阈值）→ 前置空 cue 占位。

    注：LRC 中相邻行时间戳连续（本行 end = 下行 start），不存在"行间空档"，
    间奏只能来自显式空行或开头前奏。不对超长歌词行做启发式拆分——一行歌词
    跨 10-12s 在慢歌中是正常的，强行拆分易误判。
    """
    segments: List[Segment] = []
    if not doc.lines:
        return segments

    n = len(doc.lines)
    for i, ln in enumerate(doc.lines):
        start = ln.time
        if i + 1 < n:
            end = doc.lines[i + 1].time
        else:
            # 末行：用总时长补齐；若总时长不可用则给 3s
            end = total_duration if (total_duration and total_duration > start + 0.1) else start + 3.0
        if end < start:
            end = start + 1.0
        segments.append(Segment(start=start, end=end, text=ln.text.strip()))

    # 开头前奏（第一行歌词前有大段空档）→ 空 cue 占位
    if segments and segments[0].start > interlude_threshold and segments[0].text:
        segments.insert(0, Segment(start=0.0, end=segments[0].start, text=""))

    return segments


def parse_lrc_to_segments(
    lrc_text: str,
    total_duration: float,
    interlude_threshold: float = _INTERLUDE_THRESHOLD,
) -> Tuple[List[Segment], LrcDocument]:
    """一步到位：LRC 文本 → segments（含间奏空 cue）+ 原文档（供取 title/artist）。"""
    doc = parse_lrc(lrc_text)
    segs = lrc_to_segments(doc, total_duration, interlude_threshold)
    return segs, doc
