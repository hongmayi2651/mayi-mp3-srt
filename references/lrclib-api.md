# LRCLIB API 参考

LRCLIB（`https://lrclib.net`）是免费、开源的同步歌词数据库，无需 API key，聚合了含中文在内的多语种曲库。返回的 `syncedLyrics` 为 LRC 格式（逐行 `[mm:ss.xx]` 对齐）。

## 端点

### 1. 精确查询 `GET /api/get`

按曲名 + 时长精确匹配。`duration`（秒）为必需，服务器内部做容差匹配。

**参数**：

| 参数 | 必需 | 说明 |
|---|---|---|
| `track_name` | 是 | 曲名 |
| `artist_name` | 否 | 艺术家 |
| `album_name` | 否 | 专辑 |
| `duration` | 是 | 时长（秒，整数） |

**成功**（200）返回单对象：

```json
{
  "id": 12345,
  "trackName": "夜空中最亮的星",
  "artistName": "逃跑计划",
  "albumName": "世界",
  "duration": 252.0,
  "syncedLyrics": "[ti:夜空中最亮的星]\n[ar:逃跑计划]\n[00:00.00]夜空中最亮的星...",
  "plainLyrics": "夜空中最亮的星 能否听清..."
}
```

**失败**（404）返回错误体；脚本中 `_get` 吞掉异常返回 `None`。

### 2. 模糊查询 `GET /api/search`

返回匹配列表，按 `duration` 差值挑最佳。`syncedLyrics` 非空者优先。

**参数**：

| 参数 | 必需 | 说明 |
|---|---|---|
| `q` | 是 | 查询串（曲名 + 艺术家） |
| `track_name` | 否 | 限定曲名 |
| `artist_name` | 否 | 限定艺术家 |

返回数组，元素结构同 `/get`。

## 字段说明

| 字段 | 说明 |
|---|---|
| `syncedLyrics` | LRC 格式逐行对齐歌词（含 `[mm:ss.xx]` 时间戳）。**这是我们要的**。可能为 `null`（库里仅有纯文本歌词） |
| `plainLyrics` | 纯文本歌词（无时间戳）。仅当 `syncedLyrics` 为 null 时作为参考 |
| `duration` | LRCLIB 记录的时长（秒），用于本地筛选匹配度 |
| `trackName`/`artistName`/`albumName` | 元信息 |

## 时长容差策略（脚本实现）

1. **优先 `/get`**：传 ffprobe 读到的时长（四舍五入到秒）。LRCLIB 服务器对 `duration` 做内部容差匹配，通常 ±5s 内能命中。
2. **退 `/search`**：`/get` 未命中或仅返回 `plainLyrics` 时，用 `/search?q=曲名 艺术家` 取列表。
3. **本地挑最佳**：候选按 `(是否有 syncedLyrics, |duration - 目标时长|)` 排序，synced 优先、时长差小者优先。
4. **最后兜底**：若仍无 synced，返回 `/get` 的 plain（无时间戳），交上层决定是否走 Whisper 兜底。

## LRC 格式要点

```
[ti:曲名]
[ar:艺术家]
[al:专辑]
[offset:500]          ← 全局偏移(ms)，正=歌词提前显示，解析时已应用到时间戳
[00:00.00]夜空中最亮的星
[00:12.30]能否听清
[00:23.50][01:45.20]那仰望的人  ← 多时间戳同行（副歌重复）
```

- 时间戳 `[mm:ss.xx]`，毫秒 1-3 位（`[mm:ss]`、`[mm:ss.xxx]` 均容忍）。
- `[offset:±ms]`：正偏移 = 歌词提前（时间戳减去 offset/1000）。
- 多时间戳同行：拆为多个独立 cue，共享同一文本。

详见 [scripts/lrc.py](../scripts/lrc.py)。

## 限速与可靠性

- LRCLIB 无官方限速文档，但建议合理使用。脚本超时设 15s。
- 无需 User-Agent 认证，但脚本发送 `User-Agent: mayi-mp3-srt/1.0` 以示友好。
- 服务偶有不可用时，脚本捕获异常返回 `None`，自动降级到 Whisper 兜底。
