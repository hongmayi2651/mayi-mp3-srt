# mayi-mp3-srt

> MP3 歌曲 → SRT 歌词文件。先查 LRCLIB 在线逐行对齐歌词，查不到用本地 faster-whisper 转写兜底。无需任何 API key、不上传音频。

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.8+-blue.svg)](https://www.python.org/)

一个把 MP3（或任意 ffmpeg 可解码音频）转成 SRT 歌词字幕的命令行工具。SRT 同时需要**歌词文本**与**每行时间戳**，本工具用混合路线兼顾两者质量：

- **先查** [LRCLIB](https://lrclib.net) 在线逐行对齐歌词（录音室级文本 + 专业对齐），把 LRC 时间戳转成 SRT。
- **查不到再转写**：用本地 [faster-whisper](https://github.com/SYSTRAN/faster-whisper)（CTranslate2 加速的 OpenAI Whisper）把唱词转成带时间戳的分段。纯本地运行，不上传音频。

**为什么这样设计？** 查词路径给的是**精确**歌词（热门歌命中率最高）；转写路径给的是**近似**歌词（Whisper 对唱歌的 ASR 本就受限，会幻觉/漏字/错字），仅作冷门/原创音频兜底。两条路都把器乐间奏输出为空文本 cue 占位。

---

## 目录

- [特性](#特性)
- [工作流](#工作流)
- [前置条件](#前置条件)
- [安装](#安装)
- [用法](#用法)
- [关键参数](#关键参数)
- [环境变量](#环境变量)
- [准确度预期](#准确度预期)
- [排错](#排错)
- [项目结构](#项目结构)
- [作为 Claude Code Skill 使用](#作为-claude-code-skill-使用)
- [许可证](#许可证)

## 特性

- **混合降级管线**：ID3 标签 → AcoustID 指纹 → LRCLIB 查词 → faster-whisper 转写，逐级兜底。
- **零凭据**：LRCLIB 免费、无需 key；AcoustID 指纹用 fpcalc 自带的公共只读 client（可 env 覆盖）；faster-whisper 纯本地。
- **不上传音频**：转写在本地完成，音频不离开本机。
- **句级时间戳**：查词路径用 LRC 行时间戳，转写路径用 Whisper segment 的 `start`/`end`。
- **间奏处理**：段间与首尾空档超过阈值（默认 8s）自动插空文本 cue 占位间奏。
- **VAD 双跑取细**：转写默认 VAD-on 与 VAD-off 各跑一遍，取段数多（时间轴更细）者——VAD 为语音设计，对唱歌常过度合并稀疏人声段，双跑自动择优。
- **设备自适应**：有 CUDA 走 `cuda`+`float16`+`large-v3`；无 CUDA 走 `cpu`+`int8`+`medium`。

## 工作流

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

## 前置条件

| 依赖 | 是否必需 | 说明 |
|---|---|---|
| ffmpeg + ffprobe | **必需** | 读时长、ID3 标签。需在 PATH，可用 `FFMPEG`/`FFPROBE` 环境变量覆盖路径 |
| Python 3.8+ | **必需** | 查词路径纯标准库；兜底需 `pip install faster-whisper` |
| fpcalc (Chromaprint) | 可选 | ID3 标签缺失时用音频指纹识别歌曲；缺失则跳过指纹直接转写，不报错 |
| `faster-whisper` (pip) | 仅兜底时需要 | 纯查词成功时不触发 |

## 安装

```bash
# 仅当需要兜底转写（查词失败）时安装
pip install faster-whisper
```

会拉取 `ctranslate2`、`tokenizers`、`av`（PyAV，自带 ffmpeg 库解码音频）、`onnxruntime`（VAD 用）。纯 CPU 也能跑（无 CUDA 时自动 int8）。

### 中国大陆模型下载镜像

faster-whisper 模型首次运行自动从 HuggingFace 下载。**中国大陆**必须先设镜像并禁用 Xet（否则 hf_xet 的 CAS 服务器返回 401 Unauthorized）：

```bat
:: cmd
set HF_ENDPOINT=https://hf-mirror.com
set HF_HUB_DISABLE_XET=1

:: PowerShell
$env:HF_ENDPOINT='https://hf-mirror.com'
$env:HF_HUB_DISABLE_XET='1'
```

```bash
# bash
export HF_ENDPOINT=https://hf-mirror.com
export HF_HUB_DISABLE_XET=1
```

下载位置受 `HF_HOME` 控制（默认 `~/.cache/huggingface`）。

## 用法

```bash
# 基本用法：输出到 MP3 同目录的 <歌曲名>.srt
python scripts/mp3_to_srt.py "song.mp3"

# 指定输出路径
python scripts/mp3_to_srt.py "song.mp3" -o "out.srt"

# 指定转写语言（仅兜底时生效）
python scripts/mp3_to_srt.py "song.mp3" --language zh

# 仅查词，禁用转写兜底（查不到就失败）
python scripts/mp3_to_srt.py "song.mp3" --no-fallback

# 转写时只跑 VAD-off 单遍（省一半时间，已确信该歌 VAD-off 更优时用）
python scripts/mp3_to_srt.py "song.mp3" --no-vad

# 先识别歌曲、报告将走的分支，不发网络/不写文件
python scripts/mp3_to_srt.py "song.mp3" --dry-run
```

运行后，进度信息输出到 stderr，最终 SRT 路径输出到 stdout（便于脚本化）。

### 示例输出

```
[1/3] 识别歌曲: 安和桥-宋冬野.mp3
      时长=320.4s 来源=id3 title='安和桥' artist='宋冬野'
[2/3] LRCLIB 查词: 安和桥
      命中（get, dur=320.5s）→ LRC→SRT

完成（路线=lrclib/get，39 段）→ 安和桥-宋冬野.srt
```

查不到时自动降级：

```
[2/3] LRCLIB 查词: 夜漫漫月弯弯
      未找到逐行对齐歌词
[3/3] faster-whisper 转写兜底
      转写出 45 段

完成（路线=whisper/local，46 段）→ 夜漫漫月弯弯-孙茹雪.srt
```

## 关键参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `mp3` | （位置参数） | 输入音频路径 |
| `-o/--out` | 同名 `.srt` | 输出路径 |
| `--language` | 自动检测 | 转写语言代码（zh/en/ja…），仅兜底生效 |
| `--interlude` | `8` | 间奏判定阈值（秒），超过此空档插空 cue |
| `--no-fallback` | 关 | 禁用 faster-whisper 转写兜底，仅查词 |
| `--no-vad` | 关 | 转写时只跑 VAD-off 单遍（省时，更易在间奏处幻听） |
| `--dry-run` | 关 | 仅识别 + 报告将走的分支，不查词/不转写/不写文件 |
| `-v/--verbose` | 开 | 输出进度 |
| `-q/--quiet` | 关 | 仅输出最终 SRT 路径 |

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `FFMPEG` / `FFPROBE` | `ffmpeg` / `ffprobe` | ffmpeg/ffprobe 可执行路径 |
| `FPCALC` | `fpcalc` | Chromaprint fpcalc 路径 |
| `ACOUSTID_CLIENT` | `fpcalc` | AcoustID client id（公共只读，可申请专属覆盖） |
| `WHISPER_MODEL` | cuda→`large-v3` / cpu→`medium` | 模型名覆盖（`tiny`/`base`/`small`/`medium`/`large-v3`） |
| `WHISPER_DEVICE` | 自动 | `cuda` / `cpu` 覆盖 |
| `WHISPER_COMPUTE_TYPE` | cuda→`float16` / cpu→`int8` | 计算类型覆盖 |
| `HF_ENDPOINT` | （HF 默认） | 中国大陆设 `https://hf-mirror.com` |
| `HF_HUB_DISABLE_XET` | （默认开） | 中国大陆必须设 `1`：禁用 hf_xet CAS 下载（否则 401），改走镜像 HTTP |
| `HF_HOME` | `~/.cache/huggingface` | 模型缓存目录 |

## 准确度预期

本工具分两档，请按预期使用：

- **精确档（查词路径）**：LRCLIB 提供录音室级歌词文本 + 专业逐行对齐。热门歌命中即准。
- **近似档（转写路径）**：Whisper 训练在多语种语音/唱歌混杂数据上，对歌曲转写**优于纯语音 ASR 但仍受限**——伴奏干扰、人声效果导致幻觉、漏字、错字；中文歌词可能识别为同音字或繁简混杂。**这是兜底路径的固有局限，非 bug。**

因此：

- 热门歌若误走转写，先检查 ID3 标签是否完整、是否装 fpcalc 走指纹识别。
- 冷门/原创音频只能走转写，可加 `--language` 略提准确度。
- 转写输出建议当**草稿**人工校对后再用。

## 排错

- **`ffprobe 读取失败`**：检查 ffmpeg/ffprobe 在 PATH，或设 `FFPROBE` 环境变量。
- **查不到歌词但应能查到**：确认 ID3 标签完整（`ffprobe -show_entries format_tags "song.mp3"`）；标签缺失时装 fpcalc 走指纹。
- **`未安装 faster-whisper`**：仅当查词失败走兜底时报。`pip install faster-whisper`，或用 `--no-fallback` 仅查词。
- **转写文本不准**：见上方[准确度预期](#准确度预期)。
- **转写慢/卡顿**：CPU 默认 `medium` 模型（~770MB）。提速设 `WHISPER_MODEL=small` 或 `tiny`；有 GPU 设 `WHISPER_DEVICE=cuda` 走 `large-v3`。默认双跑取细者会使转写时间约翻倍，确信 VAD-off 更优时用 `--no-vad` 单跑省时。
- **模型下载失败（401 Unauthorized / `cas-server.xethub.hf.co`）**：中国大陆必须设 `HF_ENDPOINT=https://hf-mirror.com` **且** `HF_HUB_DISABLE_XET=1`（禁用 hf_xet CAS 走镜像 HTTP）；缓存目录可由 `HF_HOME` 覆盖。
- **转写后半段歌词缺失/被压成一段**：默认双跑取细者已大幅缓解此问题；若仍出现，用 `--no-vad` 强制单跑 VAD-off 对比。

## 项目结构

```
mayi-mp3-srt/
├── SKILL.md                  # Claude Code Skill 定义（name + description + 工作流）
├── README.md                 # 本文件
├── LICENSE                   # MIT
├── .gitignore
├── scripts/
│   ├── mp3_to_srt.py         # 主编排器（识别→查词→转写→写 SRT）
│   ├── identify.py           # ffprobe ID3 + fpcalc 指纹 → AcoustID 反查
│   ├── lrclib.py             # LRCLIB /api/get + /api/search（swap 重试）
│   ├── asr_whisper.py        # faster-whisper 转写（VAD 双跑取细者）
│   ├── lrc.py                # LRC → SRT 解析
│   └── srtio.py              # Segment 数据类 + SRT 读写
└── references/
    ├── lrclib-api.md         # LRCLIB 端点、参数、返回字段、时长容差策略
    └── whisper-local.md      # faster-whisper 安装、模型、设备/计算类型、转写参数、准确度预期
```

## 作为 Claude Code Skill 使用

本仓库同时是一个 [Claude Code](https://claude.com/claude-code) Skill。把仓库放到 `.claude/skills/mayi-mp3-srt/` 下，Claude 会在用户提到"MP3转SRT / 生成歌词 / 提取歌词 / 歌词转写 / mayi-mp3-srt"时自动加载 [SKILL.md](SKILL.md) 并按其中工作流执行。`SKILL.md` 的 frontmatter 含 `name` 与 `description`，description 末尾的检索词决定触发时机。

## 许可证

[MIT](LICENSE) © 2026 hongmayi2651
