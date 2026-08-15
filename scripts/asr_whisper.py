"""本地 faster-whisper 转写（兜底）。

仅作为 LRCLIB 查词失败时的兜底。本地运行、无凭据、不上传音频、直接给句级时间戳。
唱歌识别准确度本就受限，预期范围内（见 references/whisper-local.md）。

- faster-whisper（CTranslate2 加速的 OpenAI Whisper）
- 设备/计算类型自动检测（cuda+float16 / cpu+int8）
- 模型自动下载（中国大陆需 HF_ENDPOINT=https://hf-mirror.com）
- 段时间戳 seg.start/seg.end 单位秒，直接喂 Segment

环境变量（均可选）：WHISPER_MODEL / WHISPER_DEVICE / WHISPER_COMPUTE_TYPE /
HF_ENDPOINT / HF_HOME。间奏空 cue 不在此处理，由主流程 _interlude_cues 补齐。
"""

from __future__ import annotations

import os
from typing import List, Optional

from srtio import Segment

_MODEL = None


class AsrError(RuntimeError):
    pass


def _device() -> str:
    dev = os.environ.get("WHISPER_DEVICE")
    if dev:
        return dev
    try:
        import ctranslate2
        if ctranslate2.get_cuda_device_count() > 0:
            return "cuda"
    except Exception:
        pass
    return "cpu"


def _compute_type(device: str) -> str:
    ct = os.environ.get("WHISPER_COMPUTE_TYPE")
    if ct:
        return ct
    return "float16" if device == "cuda" else "int8"


def _model_name(device: str) -> str:
    m = os.environ.get("WHISPER_MODEL")
    if m:
        return m
    return "large-v3" if device == "cuda" else "medium"


def _vad_available() -> bool:
    try:
        import onnxruntime  # noqa: F401
        return True
    except ImportError:
        return False


def _load_model():
    global _MODEL
    if _MODEL is not None:
        return _MODEL
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise AsrError(
            "未安装 faster-whisper。pip install faster-whisper"
            "（仅查词失败兜底时需要）。"
        ) from e
    device = _device()
    compute = _compute_type(device)
    name = _model_name(device)
    try:
        _MODEL = WhisperModel(name, device=device, compute_type=compute)
    except Exception as e:
        raise AsrError(
            f"加载 Whisper 模型失败（{name}/{device}/{compute}）: {e}\n"
            "若为下载失败：中国大陆设 HF_ENDPOINT=https://hf-mirror.com 后重试；"
            "若 CPU 过慢：设 WHISPER_MODEL=medium 或 tiny。"
        ) from e
    return _MODEL


def _collect(segments_gen) -> List[Segment]:
    out: List[Segment] = []
    for seg in segments_gen:
        text = (seg.text or "").strip()
        out.append(Segment(start=float(seg.start), end=float(seg.end), text=text))
    return out


def transcribe(path: str, language: Optional[str] = None,
               no_vad: bool = False) -> List[Segment]:
    """转写音频 → List[Segment]（句级时间戳）。

    Args:
        path: 输入音频路径（任意 ffmpeg/av 可解码格式，直接传原始 mp3）。
        language: 可选语言代码（如 "zh"），None 则自动检测。
        no_vad: 只跑 VAD-off 单遍（省一半时间）。默认会两遍对比取细者，
            需要更快或已确信该歌 VAD-off 更优时可强制单遍。

    默认流程：VAD-on 与 VAD-off 各转写一遍，取**段数多（时间轴更细）**
    者——VAD 为语音设计，对唱歌（伴奏+人声）常过度合并稀疏人声段成
    长跨度单段；两遍对比能自动择优（见 references/whisper-local.md）。
    代价是转写时间约翻倍。间奏空 cue 不在此处理——结果只覆盖人声段，
    由主流程 mp3_to_srt._interlude_cues 按总时长补齐，与查词路径一致。
    """
    model = _load_model()
    common = dict(language=language, beam_size=5,
                  condition_on_previous_text=False)

    # --no-vad：只跑 VAD-off 单遍
    if no_vad:
        try:
            gen, _info = model.transcribe(path, vad_filter=False, **common)
            out = _collect(gen)
        except Exception as e:
            raise AsrError(f"faster-whisper 转写失败（--no-vad）: {e}") from e
        if not out:
            raise AsrError("转写未返回任何段落（音频无人声）")
        return out

    # 默认：VAD-on + VAD-off 各一遍，取段数多（更细）者
    on_out: List[Segment] = []
    if _vad_available():
        try:
            gen, _info = model.transcribe(path, vad_filter=True, **common)
            on_out = _collect(gen)
        except Exception:
            on_out = []  # VAD-on 失败→只用 VAD-off
    try:
        gen, _info = model.transcribe(path, vad_filter=False, **common)
        off_out = _collect(gen)
    except Exception as e:
        if on_out:
            off_out = []  # VAD-off 失败但 VAD-on 有结果→用 VAD-on
        else:
            raise AsrError(f"faster-whisper 转写失败: {e}") from e
    # 取段数多（更细）者；并列优先 VAD-off（唱歌场景常更准）
    out = off_out if len(off_out) >= len(on_out) else on_out
    if not out:
        raise AsrError("转写未返回任何段落（音频无人声）")
    return out
