"""mayi-mp3-srt 主编排器。

混合路线：
1. ffprobe 读时长 + ID3 标签
2. 有标签 → LRCLIB 查逐行对齐歌词（LRC → SRT）
3. 无标签 → fpcalc 指纹 → AcoustID 反查 → 回到 LRCLIB
4. 全查不到 → 本地 faster-whisper 转写兜底（segments → SRT）

用法：
    python scripts/mp3_to_srt.py <mp3> [-o out.srt] [--no-fallback] [--language zh]
                                      [--interlude 8] [--dry-run] [-v]
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

# sibling 导入
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from srtio import Segment, write_srt, merge_adjacent_empty
from lrc import parse_lrc_to_segments
from identify import identify, TrackInfo
from lrclib import fetch_lyrics, LrcMatch
from asr_whisper import transcribe, AsrError


def _log(msg: str, verbose: bool = True) -> None:
    if verbose:
        print(msg, file=sys.stderr)


def _default_output(mp3_path: str) -> str:
    base, _ = os.path.splitext(mp3_path)
    return base + ".srt"


def _interlude_cues(segments: List[Segment], total_duration: float,
                    threshold: float) -> List[Segment]:
    """对 Whisper 路线补充间奏空 cue：在段间空档与首尾插入空 cue。"""
    if not segments:
        if total_duration > threshold:
            return [Segment(start=0.0, end=total_duration, text="")]
        return []
    out: List[Segment] = []
    prev_end = 0.0
    for seg in segments:
        gap = seg.start - prev_end
        if gap > threshold:
            out.append(Segment(start=prev_end, end=seg.start, text=""))
        out.append(seg)
        prev_end = seg.end
    if total_duration and total_duration - prev_end > threshold:
        out.append(Segment(start=prev_end, end=total_duration, text=""))
    return out


def run(mp3_path: str, out_path: Optional[str], no_fallback: bool,
        language: Optional[str], interlude: float, dry_run: bool,
        verbose: bool, no_vad: bool = False) -> int:
    """主流程。返回退出码。"""
    if not os.path.isfile(mp3_path):
        print(f"错误：文件不存在: {mp3_path}", file=sys.stderr)
        return 2

    out_path = out_path or _default_output(mp3_path)

    # --- 1. 识别 ---
    _log(f"[1/3] 识别歌曲: {os.path.basename(mp3_path)}", verbose)
    try:
        info: TrackInfo = identify(mp3_path, use_fingerprint=True)
    except RuntimeError as e:
        print(f"错误：ffprobe 读取失败: {e}", file=sys.stderr)
        return 3

    _log(f"      时长={info.duration:.1f}s 来源={info.source} "
         f"title={info.title!r} artist={info.artist!r}", verbose)

    if dry_run:
        # dry-run：不查词、不转写，仅报告识别结果与将走的分支
        _log("", verbose)
        _log("[dry-run] 识别结果如上。不查词、不转写。", verbose)
        if info.title:
            _log("[dry-run] 将走分支: LRCLIB 查词 → (查不到则) faster-whisper 兜底", verbose)
        elif no_fallback:
            _log("[dry-run] 无标签且 --no-fallback，将无法生成（仅查词，指纹已尝试）", verbose)
        else:
            _log("[dry-run] 无标签/查不到 → 将走 faster-whisper 兜底转写", verbose)
        return 0

    segments: Optional[List[Segment]] = None
    route = ""

    # --- 2. LRCLIB 查词 ---
    if info.title:
        _log(f"[2/3] LRCLIB 查词: {info.title}", verbose)
        try:
            match: Optional[LrcMatch] = fetch_lyrics(
                track_name=info.title,
                artist_name=info.artist,
                album_name=info.album,
                duration=info.duration,
            )
        except Exception as e:
            _log(f"      LRCLIB 查询异常: {e}", verbose)
            match = None

        if match and match.synced_lyrics:
            _log(f"      命中（{match.source}, dur={match.duration:.1f}s）→ LRC→SRT", verbose)
            segments, doc = parse_lrc_to_segments(
                match.synced_lyrics, info.duration, interlude
            )
            route = f"lrclib/{match.source}"
        else:
            _log("      未找到逐行对齐歌词", verbose)
            if match and match.plain_lyrics and not no_fallback:
                _log("      （仅有纯文本歌词无时间戳，转写兜底以获取时间戳）", verbose)
    else:
        _log("[2/3] 无标题，跳过 LRCLIB", verbose)

    # --- 3. faster-whisper 转写兜底 ---
    if segments is None and not no_fallback:
        _log("[3/3] faster-whisper 转写兜底", verbose)
        try:
            raw_segs = transcribe(mp3_path, language=language, no_vad=no_vad)
        except AsrError as e:
            print(f"错误：转写失败: {e}", file=sys.stderr)
            return 4
        _log(f"      转写出 {len(raw_segs)} 段", verbose)
        segments = _interlude_cues(raw_segs, info.duration, interlude)
        route = "whisper/local"
    elif segments is None and no_fallback:
        print("错误：未找到歌词且 --no-fallback 已禁用转写兜底", file=sys.stderr)
        return 5

    if not segments:
        print("错误：未能生成任何字幕段", file=sys.stderr)
        return 6

    # 合并相邻空 cue，写出
    segments = merge_adjacent_empty(segments)
    srt_text = write_srt(segments)

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(srt_text)

    _log(f"\n完成（路线={route}，{len(segments)} 段）→ {out_path}", verbose)
    print(out_path)  # stdout 输出最终路径，便于脚本化
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="mp3_to_srt",
        description="MP3 → SRT 歌词文件。先查 LRCLIB，查不到用本地 faster-whisper 转写兜底。",
    )
    p.add_argument("mp3", help="输入 MP3（或任意 ffmpeg 可解码音频）路径")
    p.add_argument("-o", "--out", help="输出 SRT 路径（默认与 MP3 同名 .srt）")
    p.add_argument("--no-fallback", action="store_true",
                   help="禁用 faster-whisper 转写兜底，仅查词（查不到则失败）")
    p.add_argument("--no-vad", action="store_true",
                   help="转写时强制关闭 VAD 过滤（诊断用：VAD 过度合并段时可对比，"
                        "关 VAD 更易在间奏处产生幻觉）")
    p.add_argument("--language", default=None,
                   help="转写语言代码（如 zh/en/ja），仅兜底时生效，默认自动检测")
    p.add_argument("--interlude", type=float, default=8.0,
                   help="间奏判定阈值（秒），超过此空档插入空 cue，默认 8")
    p.add_argument("--dry-run", action="store_true",
                   help="仅识别歌曲并报告将走的分支，不查词/不转写/不写文件")
    p.add_argument("-v", "--verbose", action="store_true", default=True,
                   help="输出进度（默认开启）")
    p.add_argument("-q", "--quiet", dest="verbose", action="store_false",
                   help="仅输出最终 SRT 路径")
    args = p.parse_args(argv)

    return run(
        mp3_path=args.mp3,
        out_path=args.out,
        no_fallback=args.no_fallback,
        language=args.language,
        interlude=args.interlude,
        dry_run=args.dry_run,
        verbose=args.verbose,
        no_vad=args.no_vad,
    )


if __name__ == "__main__":
    sys.exit(main())
