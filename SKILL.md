---
name: mayi-mp3-srt
description: MP3 歌曲 → SRT 歌词文件。混合路线：先查 LRCLIB 在线逐行对齐歌词（免费、无需 key、含中文曲库，LRC 时间戳转 SRT），查不到时用本地 faster-whisper 转写兜底（无需凭据、不上传音频、句级时间戳）；歌曲识别以 ID3 标签为主、AcoustID 指纹（fpcalc）兜底；器乐间奏输出空文本 cue 占位；查词路径纯标准库，兜底需 pip install faster-whisper。Use when the user wants to generate an SRT lyrics file from an MP3 song, or references MP3转SRT / 生成歌词 / 提取歌词 / 歌词转写 / mayi-mp3-srt。
---

# mayi-mp3-srt：MP3 → SRT 歌词文件

输入一个 MP3（或任意 ffmpeg 可解码音频），输出 SRT 格式的歌词文件。SRT 同时需要**歌词文本**与**每行时间戳**，本技能用混合路线兼顾两者质量：

- **先查** LRCLIB 在线逐行对齐歌词（录音室级文本 + 专业对齐），转 LRC 时间戳为 SRT。
- **查不到再转写**：用本地 faster-whisper（CTranslate2 加速的 OpenAI Whisper）把唱词转成带时间戳的分段。唱歌识别准确度本就受限，仅作兜底。

## 前置条件

| 依赖 | 是否必需 | 说明 |
|---|---|---|
| ffmpeg + ffprobe | **必需** | 读时长、ID3 标签。需在 PATH，可用 `FFMPEG`/`FFPROBE` 环境变量覆盖路径 |
| Python 3.8+ | **必需** | 查词路径纯标准库；兜底需 `pip install faster-whisper` |
| fpcalc (Chromaprint) | 可选 | ID3 标签缺失时用音频指纹识别歌曲；缺失则跳过指纹直接转写，不报错 |
| `faster-whisper` (pip) | 仅兜底时需要 | 纯查词成功时不触发。`pip install faster-whisper`；模型首次自动下载（中国大陆设 `HF_ENDPOINT=https://hf-mirror.com`） |

安装兜底引擎 + 中国大陆镜像：

```bat
:: 仅当需要兜底转写（查词失败）时安装
pip install faster-whisper

:: cmd
set HF_ENDPOINT=https://hf-mirror.com
set HF_HUB_DISABLE_XET=1
:: PowerShell
$env:HF_ENDPOINT='https://hf-mirror.com'
$env:HF_HUB_DISABLE_XET='1'
```

> faster-whisper 无需凭据、不上传音频、模型缓存受 `HF_HOME` 控制（默认 `~/.cache/huggingface`）。

## 工作流

```bash
# 基本用法：输出到 MP3 同目录的 <歌曲名>.srt
python scripts/mp3_to_srt.py "song.mp3"

# 指定输出路径
python scripts/mp3_to_srt.py "song.mp3" -o "out.srt"

# 指定转写语言（仅兜底时生效）
python scripts/mp3_to_srt.py "song.mp3" --language zh

# 仅查词，禁用转写兜底（查不到就失败）
python scripts/mp3_to_srt.py "song.mp3" --no-fallback

# 先识别歌曲、报告将走的分支，不发网络/不写文件
python scripts/mp3_to_srt.py "song.mp3" --dry-run
```

运行后，进度信息输出到 stderr，最终 SRT 路径输出到 stdout（便于脚本化）。

## 降级管线

```
MP3
 ├─ ffprobe → 时长 + ID3(title/artist/album)
 ├─ [有标签] → LRCLIB /api/get (精确, 带时长)
 │             失败 → /api/search (模糊, 按 duration 挑最佳) → syncedLyrics (LRC)
 ├─ [无标签] → fpcalc 指纹 → AcoustID 反查 title/artist → 回到 LRCLIB
 └─ [全查不到] → 本地 faster-whisper 转写(句级时间戳, 无需凭据/不上传)
                              ↓
        LRC→SRT  或  segments→SRT → 输出 <歌曲名>.srt (UTF-8)
```

- **LRC → SRT**：每行 `[mm:ss.xx]` 作 cue 起点，下一行起点作终点，末行用总时长补齐；`[offset:±ms]` 先应用；间奏空档（>8s）插空文本 cue。
- **faster-whisper → SRT**：取句级 `start`/`end`/`text`，最小清洗；段间与首尾空档（>8s）插空文本 cue 占位间奏。

## 关键参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `mp3` | （位置参数） | 输入音频路径 |
| `-o/--out` | 同名 `.srt` | 输出路径 |
| `--language` | 自动检测 | 转写语言代码（zh/en/ja…），仅兜底生效 |
| `--interlude` | `8` | 间奏判定阈值（秒），超过插空 cue |
| `--no-fallback` | 关 | 禁用 faster-whisper 转写兜底 |
| `--no-vad` | 关 | 转写时只跑 VAD-off 单遍（默认 VAD-on+VAD-off 双跑取段数多者；单跑省时但间奏处更易幻听） |
| `--dry-run` | 关 | 仅识别 + 报告分支，不写文件 |
| `-q/--quiet` | 关 | 仅输出 SRT 路径 |

## 排错

- **`ffprobe 读取失败`**：检查 ffmpeg/ffprobe 在 PATH，或设 `FFPROBE` 环境变量。
- **查不到歌词但应能查到**：确认 ID3 标签完整（`ffprobe -show_entries format_tags "song.mp3"`）；标签缺失时装 fpcalc 走指纹。
- **`未安装 faster-whisper`**：仅当查词失败走兜底时报。`pip install faster-whisper`，或用 `--no-fallback` 仅查词。
- **转写文本不准**：唱歌识别本就受限（Whisper 训练在多语种语音/唱歌混杂数据，对歌曲仍幻觉/漏字/错字）。热门歌优先确保走查词路径；冷门音频可加 `--language` 提示。
- **转写慢/卡顿**：CPU 默认 `medium` 模型（~770MB）。提速设 `WHISPER_MODEL=small` 或 `tiny`；有 GPU 设 `WHISPER_DEVICE=cuda` 走 `large-v3`。
- **模型下载失败（401 Unauthorized / `cas-server.xethub.hf.co`）**：中国大陆必须设 `HF_ENDPOINT=https://hf-mirror.com` **且** `HF_HUB_DISABLE_XET=1`（禁用 hf_xet CAS 走镜像 HTTP）；缓存目录可由 `HF_HOME` 覆盖。

## 参考文档（按需读取）

- [references/lrclib-api.md](references/lrclib-api.md) — LRCLIB 端点、参数、返回字段、时长容差策略
- [references/whisper-local.md](references/whisper-local.md) — faster-whisper 安装、模型选择、设备/计算类型自动检测、转写参数、准确度预期、环境变量
