"""LRCLIB 歌词查询（https://lrclib.net/api）。

免费、无需 key、含中文曲库。返回 syncedLyrics（LRC 文本）。

策略：
1. /api/get —— 精确查询（track_name + artist_name + duration）。duration 为秒，必须匹配。
2. /api/search —— 模糊查询，返回列表；按 duration 差值挑最接近且 syncedLyrics 非空者。

纯标准库 urllib。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import List, Optional
from urllib.parse import urlencode
from urllib.request import Request, urlopen

LRCLIB_BASE = "https://lrclib.net/api"
_HTTP_TIMEOUT = 15

# /api/get 的 duration 容差（秒）：LRCLIB 要求精确，但我们传 ffprobe 时长，
# 服务器内部会做容差。这里仅作为本地筛选阈值。
_DURATION_TOLERANCE = 5.0


@dataclass
class LrcMatch:
    synced_lyrics: Optional[str]   # LRC 文本（逐行对齐），可能为 None（仅有纯文本歌词）
    plain_lyrics: Optional[str]
    track_name: str
    artist_name: Optional[str]
    album_name: Optional[str]
    duration: float                # LRCLIB 记录的时长（秒）
    source: str                    # "get" | "search"


def _get(path_and_query: str) -> object:
    url = f"{LRCLIB_BASE}{path_and_query}"
    req = Request(url, headers={
        "User-Agent": "mayi-mp3-srt/1.0 (https://github.com/tranxuanthang/lrclib)",
        "Accept": "application/json",
    })
    try:
        with urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            raw = resp.read().decode("utf-8")
    except Exception:
        return None
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _pick_best_from_search(results: List[dict], target_duration: float) -> Optional[LrcMatch]:
    """从 /api/search 结果挑最佳：优先 syncedLyrics 非空，其次 duration 最接近。"""
    candidates = []
    for r in results:
        if not isinstance(r, dict):
            continue
        dur = r.get("duration") or 0
        try:
            dur = float(dur)
        except (TypeError, ValueError):
            dur = 0.0
        synced = r.get("syncedLyrics")
        plain = r.get("plainLyrics")
        # 必须至少有一种歌词
        if not synced and not plain:
            continue
        candidates.append((r, dur, synced, plain))

    if not candidates:
        return None

    # 排序：synced 优先，其次 duration 差值小，其次 track 命中
    def sort_key(item):
        r, dur, synced, plain = item
        has_synced = 0 if synced else 1
        dur_diff = abs(dur - target_duration) if target_duration else 0
        return (has_synced, dur_diff)

    candidates.sort(key=sort_key)
    r, dur, synced, plain = candidates[0]
    return LrcMatch(
        synced_lyrics=synced,
        plain_lyrics=plain,
        track_name=r.get("trackName") or "",
        artist_name=r.get("artistName"),
        album_name=r.get("albumName"),
        duration=dur,
        source="search",
    )


def fetch_by_get(
    track_name: str,
    artist_name: Optional[str],
    album_name: Optional[str],
    duration: float,
) -> Optional[LrcMatch]:
    """/api/get 精确查询。需 track_name + duration；artist/album 可选。"""
    if not track_name or not duration:
        return None
    params = {
        "track_name": track_name,
        "duration": int(round(duration)),
    }
    if artist_name:
        params["artist_name"] = artist_name
    if album_name:
        params["album_name"] = album_name
    data = _get("/get?" + urlencode(params))
    if not isinstance(data, dict):
        return None
    # /get 成功返回单对象；失败返回 404（已被 _get 吞掉返回 None 或错误体）
    synced = data.get("syncedLyrics")
    plain = data.get("plainLyrics")
    if not synced and not plain:
        return None
    dur = data.get("duration") or duration
    try:
        dur = float(dur)
    except (TypeError, ValueError):
        dur = duration
    return LrcMatch(
        synced_lyrics=synced,
        plain_lyrics=plain,
        track_name=data.get("trackName") or track_name,
        artist_name=data.get("artistName"),
        album_name=data.get("albumName"),
        duration=dur,
        source="get",
    )


def fetch_by_search(
    track_name: Optional[str],
    artist_name: Optional[str],
    duration: float,
) -> Optional[LrcMatch]:
    """/api/search 模糊查询。q=track_name artist_name。按时长挑最佳。"""
    q = " ".join(filter(None, [track_name, artist_name]))
    if not q:
        return None
    params = {"q": q}
    data = _get("/search?" + urlencode(params))
    if not isinstance(data, list):
        return None
    return _pick_best_from_search(data, duration)


def fetch_lyrics(
    track_name: Optional[str],
    artist_name: Optional[str],
    album_name: Optional[str],
    duration: float,
) -> Optional[LrcMatch]:
    """主入口：先 /get 精确，失败退 /search 模糊。返回首个有结果者。

    优先返回 syncedLyrics；若仅有 plainLyrics（无时间戳），synced_lyrics 字段为 None，
    由上层决定是否退到转写兜底。

    title/artist 可能因文件名解析而颠倒（"曲名-艺人" vs "艺人-曲名"），
    故 /get 失败时互换两者重试一次。
    """
    if track_name:
        match = fetch_by_get(track_name, artist_name, album_name, duration)
        if match and match.synced_lyrics:
            return match
        # 互换 title/artist 重试（应对文件名解析颠倒）
        if artist_name and artist_name != track_name:
            match = fetch_by_get(artist_name, track_name, album_name, duration)
            if match and match.synced_lyrics:
                return match
    # 退到 search（无论 get 是否拿到 plain，都再试 search 找 synced）
    match = fetch_by_search(track_name, artist_name, duration)
    if match and match.synced_lyrics:
        return match
    # 最后兜底：get 拿到的 plain（无时间戳）也返回，让上层决定
    if track_name:
        match_get = fetch_by_get(track_name, artist_name, album_name, duration)
        if match_get:
            return match_get
    return None
