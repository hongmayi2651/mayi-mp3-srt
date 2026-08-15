# faster-whisper 本地转写参考

faster-whisper（CTranslate2 加速的 OpenAI Whisper）作为本技能查词失败时的转写兜底。本地运行、无需凭据、不上传音频、直接给句级时间戳。

## 安装

```bash
pip install faster-whisper
```

会拉取 ctranslate2、tokenizers、av（PyAV，自带 ffmpeg 库解码音频）、onnxruntime（VAD 用）。纯 CPU 也能跑（无 CUDA 时自动 int8）。

## 模型

| 名称 | 大小 | 适用 |
|---|---|---|
| `tiny` | ~40MB | 快速验证管线 |
| `medium` | ~770MB | CPU 默认（速度/质量平衡） |
| `large-v3` | ~1.5GB | GPU 默认（质量最好） |

模型首次运行自动从 HuggingFace 下载。**中国大陆**必须先设镜像并禁用 Xet（否则 hf_xet 的 CAS 服务器返回 401 Unauthorized）：

```bash
export HF_ENDPOINT=https://hf-mirror.com
export HF_HUB_DISABLE_XET=1
```

下载位置受 `HF_HOME` 控制（默认 `~/.cache/huggingface`）。

## 设备 / 计算类型自动检测

- 有 CUDA → `cuda` + `float16`
- 无 CUDA → `cpu` + `int8`
- 可用 `WHISPER_DEVICE` / `WHISPER_COMPUTE_TYPE` 覆盖。

## 转写参数

- **两遍对比取细者（默认）**：VAD-on 与 VAD-off 各转写一遍，取**段数多（时间轴更细）**者。VAD 为语音设计，对唱歌（伴奏+人声）常过度合并稀疏人声段成长跨度单段；实测 VAD-off 对唱歌常更优但间奏处易幻听——两遍对比自动择优，代价是转写时间约翻倍。并列（段数相同）时优先 VAD-off。
- `vad_filter`（需 onnxruntime）：VAD-on 那一遍用它过滤纯噪声/长静音；未装 onnxruntime 则只跑 VAD-off 单遍。
- **`--no-vad` 开关**：只跑 VAD-off 单遍（省一半时间）。已确信该歌 VAD-off 更优、或追求速度时用。代价是间奏/弱人声处更易出幻觉文本。
- `beam_size=5`：束搜索，略慢但更稳。
- `condition_on_previous_text=False`：不让前文累积进上下文，防长音频漂移幻觉。
- 段时间戳 `seg.start`/`seg.end` 单位**秒**（浮点），直接喂 `Segment`。

## 间奏处理

faster-whisper 结果只覆盖有人声段，无人声段（间奏）天然不出现。由主流程 `mp3_to_srt._interlude_cues` 按总时长在段间空档与首尾（超 `--interlude` 阈值，默认 8s）插入空文本 cue 占位，与查词路径一致。

## 准确度预期

Whisper 训练在多语种语音/唱歌混杂数据上，对歌曲转写**优于纯语音 ASR（如百度）但仍受限**：伴奏干扰、人声效果导致幻觉、漏字、错字；中文歌词可能识别为同音字。因此本技能**优先走查词路径**，faster-whisper 仅作冷门/原创音频兜底。传入 `--language` 可略提准确度。热门歌若误走转写，检查 ID3 标签是否完整、是否装 fpcalc 走指纹识别。

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `WHISPER_MODEL` | cuda→large-v3 / cpu→medium | 模型名覆盖（`tiny`/`base`/`small`/`medium`/`large-v3`） |
| `WHISPER_DEVICE` | 自动 | `cuda` / `cpu` 覆盖 |
| `WHISPER_COMPUTE_TYPE` | cuda→float16 / cpu→int8 | 计算类型覆盖 |
| `HF_ENDPOINT` | （HF 默认） | 中国大陆设 `https://hf-mirror.com` |
| `HF_HUB_DISABLE_XET` | （默认开） | 中国大陆必须设 `1`：禁用 hf_xet CAS 下载（否则 401 Unauthorized），改走镜像 HTTP |
| `HF_HOME` | `~/.cache/huggingface` | 模型缓存目录 |
| `FFMPEG` | `ffmpeg` | ffprobe 探时长用（识别/间奏步） |

详见 [scripts/asr_whisper.py](../scripts/asr_whisper.py)。
