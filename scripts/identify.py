"""歌曲识别：ffprobe 取时长+ID3 标签；fpcalc 指纹 → AcoustID 反查。

纯标准库（subprocess + urllib）。fpcalc/Chromaprint 为可选依赖，缺失则跳过指纹分支。

ffmpeg/ffprobe/fpcalc 可用环境变量覆盖路径：FFMPEG / FFPROBE / FPCALC。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from typing import Optional, Tuple
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# AcoustID 查询用 client id。LRCLIB 无需 key，AcoustID 官方建议申请专属 client，
# 但 fpcalc 默认自带一个公共 client（"fpcalc"），仅做只读查询可用。
# 可用环境变量覆盖：ACOUSTID_CLIENT
ACOUSTID_CLIENT = os.environ.get("ACOUSTID_CLIENT", "fpcalc")
ACOUSTID_URL = "https://api.acoustid.org/v2/lookup"

# AcoustID 默认 client 限速较严，超时设短些避免长时间挂起
_HTTP_TIMEOUT = 12


def ffmpeg_bin() -> str:
    return os.environ.get("FFMPEG", "ffmpeg")


def ffprobe_bin() -> str:
    return os.environ.get("FFPROBE", "ffprobe")


def fpcalc_bin() -> str:
    return os.environ.get("FPCALC", "fpcalc")


def _run(cmd, timeout=60) -> str:
    """运行命令，返回 stdout。失败抛 RuntimeError。"""
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError as e:
        raise RuntimeError(f"命令不存在: {cmd[0]}") from e
    if proc.returncode != 0:
        err = proc.stderr.decode("utf-8", "replace").strip()
        raise RuntimeError(f"{cmd[0]} 失败 (rc={proc.returncode}): {err[:300]}")
    return proc.stdout.decode("utf-8", "replace")


@dataclass
class TrackInfo:
    title: Optional[str]
    artist: Optional[str]
    album: Optional[str]
    duration: float          # 秒
    source: str              # "id3" | "fingerprint" | "none"
    fp_found: bool           # 指纹查询是否执行且有结果（用于 dry-run 报告）


def probe_media(path: str) -> Tuple[float, dict]:
    """ffprobe 取时长（秒）+ format_tags 字典。"""
    out = _run(
        [
            ffprobe_bin(), "-v", "error",
            "-show_entries", "format=duration:format_tags=title,artist,album,album_artist",
            "-of", "json", path,
        ],
        timeout=60,
    )
    data = json.loads(out)
    fmt = data.get("format", {}) if isinstance(data, dict) else {}
    dur_raw = fmt.get("duration")
    try:
        duration = float(dur_raw) if dur_raw is not None else 0.0
    except (TypeError, ValueError):
        duration = 0.0
    tags = fmt.get("tags", {}) or {}
    # 规范化 key 小写
    tags = {k.lower(): (v.strip() if isinstance(v, str) else v) for k, v in tags.items()}
    return duration, tags


def _tags_field(tags: dict, *keys: str) -> Optional[str]:
    """从 tags 取首个非空字段（支持多别名）。"""
    lower = {k.lower(): v for k, v in tags.items()}
    for k in keys:
        v = lower.get(k.lower())
        if v and isinstance(v, str) and v.strip():
            return v.strip()
    return None


def fpcalc(path: str) -> Optional[Tuple[int, str]]:
    """fpcalc 取 (duration, fingerprint)。失败返回 None（视为指纹不可用）。"""
    try:
        out = _run([fpcalc_bin(), "-length", "120", "-plain", path], timeout=90)
    except RuntimeError:
        return None
    parts = out.strip().split()
    if len(parts) < 2:
        return None
    try:
        duration = int(parts[0])
        fingerprint = parts[1]
    except ValueError:
        return None
    if not fingerprint:
        return None
    return duration, fingerprint


def _acoustid_lookup(duration: int, fingerprint: str) -> Optional[dict]:
    """查 AcoustID，返回首个最佳 recording（含 title/artist）。无结果返回 None。"""
    params = urlencode({
        "client": ACOUSTID_CLIENT,
        "duration": duration,
        "fingerprint": fingerprint,
        "meta": "recordings+releasegroups+compress",
    })
    url = f"{ACOUSTID_URL}?{params}"
    req = Request(url, headers={"User-Agent": "mayi-mp3-srt/1.0"})
    try:
        with urlopen(req, timeout=_HTTP_TIMEOUT) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if data.get("status") != "ok":
        return None
    results = data.get("results") or []
    if not results:
        return None
    # 取第一个有 recordings 的 result
    best = results[0]
    recordings = best.get("recordings") or []
    if not recordings:
        return None
    # 按 score 取最高
    recordings.sort(key=lambda r: r.get("score", 0), reverse=True)
    top = recordings[0]
    title = top.get("title")
    artists = [a.get("name") for a in (top.get("artists") or []) if a.get("name")]
    artist = artists[0] if artists else None
    releases = top.get("releasegroups") or []
    album = None
    if releases:
        album = releases[0].get("title")
    if not title:
        return None
    return {"title": title, "artist": artist, "album": album}


def parse_filename(path: str) -> Tuple[Optional[str], Optional[str]]:
    """从文件名解析 (title, artist)。

    支持 `曲名-艺人` / `艺人-曲名` / `曲名` 等常见命名。
    用 LRCLIB 时 title 是必需、artist 可选，故只要能拆出一段就当 title。
    艺人 vs 曲名的判定：无可靠启发式时，默认前段为艺人、后段为曲名
    （文件名最常见为 `艺人-曲名`）；但若前段明显像曲名（含"feat"等略）则互换。
    实际查询时 LRCLIB /search 会容错，title/artist 互换也能命中。
    """
    base = os.path.splitext(os.path.basename(path))[0]
    # 去掉常见前缀编号 [01]、01.、(01) 等
    base = re.sub(r"^\s*(\[\d+\]|\(\d+\)|\d+[.、\-])\s*", "", base)
    base = base.strip()
    if not base:
        return None, None
    # 按常见分隔符拆分（仅取第一次分割，避免把"曲名-feat-艺人"拆碎）
    parts = re.split(r"\s*[-–—_]\s*", base, maxsplit=1)
    if len(parts) == 1:
        return parts[0].strip() or None, None
    a, b = parts[0].strip(), parts[1].strip()
    if not a or not b:
        return (a or b or None), None
    # 默认 文件名 = 艺人-曲名；但本技能优先用 title 查询，故返回 (title=b, artist=a)。
    # 若文件名是 曲名-艺人（如"安和桥-宋冬野"），此猜测可能颠倒——LRCLIB /search
    # 对 title/artist 不敏感（按 q 全文匹配），故颠倒不影响命中；/get 会失败但自动退 /search。
    return b, a


def identify(path: str, use_fingerprint: bool = True,
             use_filename: bool = True) -> TrackInfo:
    """识别歌曲：先 ID3，缺失则指纹兜底，再缺则文件名解析兜底。

    总能返回 duration（ffprobe 直接读）。title/artist 可能为 None（触发上层转写兜底）。
    """
    duration, tags = probe_media(path)
    title = _tags_field(tags, "title")
    artist = _tags_field(tags, "artist", "album_artist")
    album = _tags_field(tags, "album")

    if title:
        return TrackInfo(title=title, artist=artist, album=album,
                         duration=duration, source="id3", fp_found=False)

    if not use_fingerprint:
        # 指纹跳过，直接试文件名
        if use_filename:
            fn_title, fn_artist = parse_filename(path)
            if fn_title:
                return TrackInfo(title=fn_title, artist=fn_artist, album=album,
                                 duration=duration, source="filename", fp_found=False)
        return TrackInfo(title=None, artist=None, album=album,
                         duration=duration, source="none", fp_found=False)

    # 指纹兜底
    fp = fpcalc(path)
    if not fp:
        # 指纹不可用，退文件名
        if use_filename:
            fn_title, fn_artist = parse_filename(path)
            if fn_title:
                return TrackInfo(title=fn_title, artist=fn_artist, album=album,
                                 duration=duration, source="filename", fp_found=False)
        return TrackInfo(title=None, artist=None, album=album,
                         duration=duration, source="none", fp_found=False)
    fp_dur, fingerprint = fp
    rec = _acoustid_lookup(fp_dur, fingerprint)
    if not rec:
        # 指纹无果，退文件名
        if use_filename:
            fn_title, fn_artist = parse_filename(path)
            if fn_title:
                return TrackInfo(title=fn_title, artist=fn_artist, album=album,
                                 duration=duration, source="filename", fp_found=True)
        return TrackInfo(title=None, artist=None, album=album,
                         duration=duration, source="none", fp_found=True)
    # 指纹反查到的时长更可信时用之，否则保留 ffprobe 时长
    return TrackInfo(
        title=rec.get("title"),
        artist=rec.get("artist"),
        album=rec.get("album") or album,
        duration=duration or float(fp_dur),
        source="fingerprint",
        fp_found=True,
    )
