# yansh-subtitle

英文视频 → 中文配音 mp3。Claude (ICA) 翻译 + Edge TTS 合成 + 音频基频识别男女声。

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
# YouTube 视频（最常用）
yansh-subtitle "https://www.youtube.com/watch?v=xxx" -o output\name.mp3

# 知道全是男声/女声，跳过自动识别
yansh-subtitle "<url>" -o output\name.mp3 --force-gender male

# 本地视频文件 + 已有英文字幕
yansh-subtitle .\lecture.mp4 --srt .\lecture.en.srt -o output\name.mp3

# 本地视频，没有字幕，用 Whisper 转录（CPU 慢，10-15min/小时视频）
yansh-subtitle .\lecture.mp4 --whisper -o output\name.mp3

# 失败后接着跑（保留临时目录）
yansh-subtitle "<url>" -o output\name.mp3 --keep-temp --temp-dir .\work --resume
```

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `<input>` | 必填 | YouTube URL 或本地视频/音频路径 |
| `-o, --output PATH` | `<title>_zh.mp3` | 输出 mp3 路径 |
| `--srt PATH` | — | 用现成英文 SRT，跳过下载/转录 |
| `--whisper` | false | 强制用 Whisper 本地转录 |
| `--whisper-model NAME` | `medium.en` | Whisper 模型 |
| `--no-speaker-detect` | false | 不识别男女声，全用 `--voice` |
| `--force-gender {male,female}` | — | 跳过识别，全部强制男/女声 |
| `--voice VOICE` | `zh-CN-XiaoxiaoNeural` | 默认声音（识别失败/unknown 时用）|
| `--keep-srt` | false | 保留中文 SRT 文件 |
| `--keep-temp` | false | 保留临时目录（配 `--resume` 续传）|
| `--temp-dir PATH` | `%TEMP%\...` | 自定义临时目录 |
| `--batch-size N` | 50 | 翻译批大小（失败会自动二分降级）|
| `--model NAME` | `claude-haiku-4-5` | 翻译模型，质量优先用 `claude-sonnet-4-6` |
| `--resume` | false | 复用已有翻译/TTS 缓存 |
| `-v, --verbose` | false | 详细日志 |

## 男女声识别

默认：跑 librosa pyin 算每条字幕的中位 F0，<165Hz 男 / >165Hz 女。

加保护：先看**全局** F0 中位数：
- < 160Hz → 全部男声（避免单男主播偶尔音高冲高被误判女）
- \> 195Hz → 全部女声
- 中间 → 走逐条阈值

知道说话人构成时直接 `--force-gender male/female` 最准。

## 文件命名

- mp3：你 `-o` 指定的路径，或默认 `<视频标题>_zh.mp3`
- srt：默认不输出，加 `--keep-srt` 才在 mp3 同目录生成 `<stem>_zh.srt`

## 多进程并行

最多 **3 个终端同时跑**。每个进程：
- 给不同 `-o` 路径
- 临时目录自带 UUID 不冲突

更多会撞 ICA / Edge TTS 限流，反而变慢。

## 故障排查

| 现象 | 原因 | 解决 |
|---|---|---|
| `ffmpeg not found` | PATH 没刷新 | 重启 shell；或 PowerShell 跑 `$env:Path = [System.Environment]::GetEnvironmentVariable("Path","Machine") + ";" + [System.Environment]::GetEnvironmentVariable("Path","User")` |
| `API key not set` | `.env` 没读到 | 确认 `.env` 在工作目录或项目根；用 `CLAUDE_API_KEY` 名字 |
| `model returned X entries, expected Y` | Haiku 返回不全 | 自动二分重试已内置；持续失败用 `--model claude-sonnet-4-6` |
| TTS `NoAudioReceived` | 翻译产出只剩标点 | 已自动降级为 0.3s 静音 |
| 男女声识别错 | F0 阈值不准 | 用 `--force-gender male` 或 `female` 覆盖 |
| YouTube 无字幕 | 视频没开字幕 | 加 `--whisper`（慢）或手动 `--srt path.srt` |

## 流程

```
input
  → yt-dlp 下音频 + 字幕（音频 only，不下视频）
  → en SRT 拿到（YouTube 自带 / Whisper 兜底 / --srt 指定）
  → Haiku/Sonnet 翻译成 zh SRT，逐批 50 条
  → librosa pyin 算每条 F0，定男女声
  → Edge TTS 并发 8 路合成（标点段跳过）
  → ffmpeg atempo 加速 + 静音填充对齐时间轴
  → 拼成 mp3
```

8 分钟视频典型耗时 **~3-4 分钟**。
