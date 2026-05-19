# yansh-subtitle

英文视频 → 中文配音 mp3。Claude (ICA) 翻译 + Edge TTS 合成 + 音频基频识别说话人。

## 前置

1. ffmpeg 装好（在 PATH）
   ```powershell
   winget install Gyan.FFmpeg
   # 装完重启 shell
   ```

2. `.env` 文件放在项目根目录：
   ```
   CLAUDE_API_KEY=sk-xxx
   CLAUDE_BASE_URL=https://api.nextgen-beta.ica.ibm.com/ica
   ```

3. 安装：
   ```powershell
   pip install -e .
   ```

## 常用命令

```cmd
# 单人讲述（最常用）
yansh-subtitle "https://www.youtube.com/watch?v=xxx" -o output\name.mp3

# 双人对话/采访（自动聚类，给两人不同声音）
yansh-subtitle "<url>" --speakers 2 -o output\name.mp3

# 三人会议
yansh-subtitle "<url>" --speakers 3 -o output\name.mp3

# 知道全是男声/女声，跳过自动识别
yansh-subtitle "<url>" --force-gender male -o output\name.mp3

# 本地视频文件 + 已有英文字幕
yansh-subtitle .\lecture.mp4 --srt .\lecture.en.srt -o output\name.mp3

# 本地视频，没有字幕，用 Whisper 转录（CPU 慢，10-15min/小时视频）
yansh-subtitle .\lecture.mp4 --whisper -o output\name.mp3
```

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `<input>` | 必填 | YouTube URL 或本地视频/音频路径 |
| `-o, --output PATH` | `<title>_zh.mp3` | 输出 mp3 路径 |
| `--srt PATH` | — | 用现成英文 SRT，跳过下载/转录 |
| `--whisper` | false | 强制用 Whisper 本地转录 |
| `--whisper-model NAME` | `medium.en` | Whisper 模型 |
| `--no-merge` | false | 不合并句子，每条 SRT 独立翻译/合成 |
| `--merge-max-duration N` | 18 (秒) | 合并单元最长时长 |
| `--merge-max-chars N` | 600 | 合并单元最长字符数 |
| `--speakers N` | 1 | 预期说话人数；≥2 启用 F0 聚类，每人不同声音 |
| `--force-gender {male,female}` | — | 跳过识别，全部强制男/女声 |
| `--no-speaker-detect` | false | 完全不识别说话人，全部用 `--voice` |
| `--voice VOICE` | `zh-CN-XiaoxiaoNeural` | 默认/兜底声音 |
| `--align-to-video` | false | 按原视频时间轴对齐（默认背靠背更自然） |
| `--inter-pause N` | 0.3 (秒) | 句间停顿时长（背靠背模式） |
| `--keep-srt` | false | 保留中文 SRT 文件 |
| `--keep-temp` | false | 保留临时目录（配 `--resume` 续传） |
| `--temp-dir PATH` | `%TEMP%\...` | 自定义临时目录 |
| `--batch-size N` | 50 | 翻译批大小（失败自动二分降级） |
| `--model NAME` | `claude-haiku-4-5` | 翻译模型；要更高质量用 `claude-sonnet-4-6` |
| `--resume` | false | 复用已有翻译/TTS 缓存 |
| `-v, --verbose` | false | 详细日志 |

## 流程

```
input
  → yt-dlp 下音频 + 字幕（不下视频）
  → 拿到 en SRT（YouTube 自带 / Whisper / --srt 指定）
  → 按句号合并相邻短条目成完整句子（默认开启）
  → Haiku/Sonnet 翻译成 zh SRT
  → librosa pyin 算每句 F0 → k-means 聚类成 N 个说话人 → 每人分配不同声音
  → Edge TTS 并发 8 路合成
  → 句子背靠背 + 300ms 自然停顿拼成 mp3
```

8 分钟视频典型耗时 **~45-90 秒**，输出长度接近原视频。

## 说话人识别原理

每条字幕在原音频里对应一段，跑 `librosa.pyin` 算基频中位数。

**单说话人 (`--speakers 1`)**：
- 全局 F0 中位 < 160Hz → 全男声
- 全局 F0 中位 > 195Hz → 全女声
- 中间 → 逐条阈值（165Hz 分男女）

**多说话人 (`--speakers N`，N≥2)**：
- 1D k-means 把句子按 F0 分成 N 簇
- 每簇按 F0 中位决定男/女
- 同性别多簇分配不同声音池里的不同音色

**声音池**：
- 男：YunxiNeural / YunjianNeural / YunyangNeural / YunfengNeural
- 女：XiaoxiaoNeural / XiaoyiNeural / XiaomengNeural

## 多进程并行

最多 **3 个终端同时跑**。每个进程：
- 给不同 `-o` 路径
- 临时目录自带 UUID 不冲突

更多会撞 ICA / Edge TTS 限流。

## 故障排查

| 现象 | 原因 | 解决 |
|---|---|---|
| `ffmpeg not found` | PATH 没刷新 | 重启 shell |
| `API key not set` | `.env` 没读到 | 确认 `.env` 在工作目录或项目根 |
| `model returned X entries, expected Y` | Haiku 返回不全 | 自动二分重试已内置；持续失败用 `--model claude-sonnet-4-6` |
| TTS `NoAudioReceived` | 翻译产出只剩标点 | 自动降级为 0.3s 静音 |
| 男女声识别错 | F0 阈值不准 | 用 `--force-gender male/female` 覆盖 |
| 双人对话只有一个声音 | 默认 `--speakers 1` | 改成 `--speakers 2` |
| 同性别两人区分不开 | F0 太接近 | F0 聚类极限场景；可考虑后续上 pyannote |
| YouTube 无字幕 | 视频没开字幕 | 加 `--whisper`（慢）或手动 `--srt path.srt` |
| 文件名有空格报错 | shell 拆参数 | 整个路径加引号 `-o "path with space.mp3"` |
