# 中文口播 · 运行和复核

## 先自检

技能目录用 `python3 video_agent.py`，项目根目录用 `python3 video.py`，二者接受相同参数。Python 3.9 及以上。把程序名和路径作为独立参数传入，含空格的路径加引号。每次选择新输出目录。

`doctor` 检查 FFmpeg、ffprobe、滤镜和识别文件。`asr doctor` 给出语音环境路径。需要 libx264、AAC、libass、支持逐帧计算的 `perspective` 滤镜、延迟补偿和可显示简体中文的字体。仅口型任务需要另查 GPU 等依赖。解压到新位置后优先复用本地工具。

- 已有完整工具时，设置 `VIDEO_AGENT_BIN` 指向二进制目录，或用 `setup-media --from-bin "可信目录"` 复制到技能内的 `.tools/bin` 并实测编码。Apple 芯片 macOS 12+ 可显式用 `setup-media --download`，脚本校验归档与程序摘要。其他系统请用本地版。
- 本地模型用 `VIDEO_AGENT_ASR_HOME` 指到单独的模型环境，或用 `setup-asr --offline-cache "缓存目录"` 在技能内重建。显式执行 `setup-asr` 会联网获取依赖和模型，需要 uv、Python 3.12 和 curl，见[安装详情](asr.md)。模型和包缓存不随项目分发。
- 剪辑、审片和检查都不会自动下载。用户要求离线时只用本地依赖和离线恢复。完成恢复后重新运行 `doctor`。中文字体缺字时换可用字体或先导出干净版和独立 SRT，再纠正烧录版本。

## 首剪

```sh
python3 video_agent.py talk "原片.mov" --out first --preview
python3 video_agent.py talk "原片.mov" --out relaxed --profile safe --keep 5:9.5
python3 video_agent.py talk "原片.mov" --out timed --transcript "原片.srt" --preview
```

- 依据音轨独立分析，采用 10 毫秒能量窗口、噪声底、可选 Silero VAD 和 SenseVoice 多语种字词时刻。按原片播放时间补齐音轨起点，结合实际发声区间校准识别偏差。输出恒定帧率，默认 25 fps，支持 `--fps 30` 等。用第一条音轨混为单声道，48 kHz，剪口做毫秒级淡入淡出、响度调整与限幅。若有多音轨或背景音乐，先确认目标轨。
- `safe` 留更多呼吸，保留语气音。`standard` 可移除独立填充音、证据充分的成组犹豫。`tight` 还会考虑更短停顿与重录。孤立回应、连接词、低置信度、疑似强调默认留给听审。置信度描述规则证据，不能当成模型概率。可重复使用 `--keep 起秒:止秒` 锁定原片区间。
- `--framing auto` 对竖长画面采用上半身特写，在跳剪处交替景别。`portrait` 强制特写，`original` 保留接近原构图的轻微变焦。没有人脸追踪，务必检查偏离中心、多人、头顶、嘴和画面边缘。横屏与录屏优先避免裁掉有用信息。
- `--preview` 生成低分辨率的未剪辑原片副本，帮助浏览器打开不兼容的原片。`--plan-only` 只供分析。默认实际导出。`--asr required --vad required` 可要求语音模型就绪，`off` 可禁用，默认 `auto`。
- 没模型时退到保守的能量判定，不凭音量猜词。无可靠发声、纯静音或无音轨时保留全长。无文字时 `final.mp4` 与 `clean.mp4` 均无字。提供原片 SRT/JSON，或者让能在本地听音的 Agent 复核 `source-preview.mp4`。无预览时可在本地提取 `ffmpeg -copyts -start_at_zero -i "原片.mov" -map 0:a:0 -af "aresample=16000:async=1:first_pts=0" -ac 1 -c:a pcm_s16le "听审.wav"`。听不清处不猜，必要时保留待确认并说明。

## 文字与复核

`--transcript` 指向原片时间轴的 UTF-8 SRT 或 JSON。时间从原片播放起点算，秒数递增，不能超出原片。句级输入用下面的格式，`highlight` 可省略。字词级输入支持 `{"segments":[{"words":[{"start":0.1,"end":0.4,"text":"好","confidence":0.95}]}]}`。句级 SRT 跨越停顿时为防切断字句，会保护该区间。先拆句可获得更精确的判定。

```json
[
  {"start":0.22,"end":1.62,"text":"今天试一下","highlight":"今天"},
  {"start":1.75,"end":3.20,"text":"新的拍法"}
]
```

检查 `timeline.csv` 和 `plan.json`。逐段对照 `review.html`，把修正后的文字、断句、点色和时间写入 `source-titles.json` 的新副本。保留被剪去片段的字幕，便于以后撤销。`--titles` 使用原片时间，不改变剪点。`final.srt` 已映射到成片时间，不能用于 `--titles`。

```sh
python3 video_agent.py talk-render first/plan.json --titles corrected.json --out proofread
python3 video_agent.py talk-render proofread/plan.json --restore 3,5 --out restored
python3 video_agent.py talk-render proofread/plan.json --restore-text "原话片段" --out by-words
python3 video_agent.py talk-render proofread/plan.json --decisions changes.json --out revision
```

直接按编号、按唯一原话或按审片页保存的清单修改。先匹配语义段，再看相邻文本。若一个短语对应多处、只有上下文匹配或字幕错字，请核对相邻内容，避免恢复错段。`--restore all` 撤销全部删减。`--source "移位的原片"` 要求原件 SHA-256 相符。清单会校验原件和决策集合。网页“试听修改”用原片跳播，浏览器定位可能有少量误差，字幕和景别以正式重导出为准。

`verified` 记录两份成片的实测帧数、音画时差、编码、faststart 和同期声校验。另查初始起音、末字、每个剪口、专名、字幕可读性和构图。脚本的波形校验以剪辑后的同步 PCM 为参照，不能替代对源片的听审。诊断回归可用 `test-talk` 和 `selftest`。

## 只改指定片段

继续修改时从**最近一次导出的清单**执行 `talk-render`，不要重新跑 `talk`。第一版实际渲染时会把增益和源帧裁切框保存在 `plan.json` 的 `render_basis`。此后的清单、校字、试听后应用修改和多轮撤销都沿用同一份记录。`shots` 每行存放原片起帧、止帧、裁切左上角横纵坐标、宽和高，止帧不计入区间。

- 其他原片帧沿用首版构图。首尾恢复沿用最近景别。两侧景别不同的内部缺口恢复后，只在原缺口内以余弦曲线平滑推拉，连续的原声不会在这些构图分界处再淡入淡出。可查 `verified.transition_frames` 的原片帧号。
- 兼容已有 `video-agent/talk/1` 旧清单。首次重导前按该清单的 `ranges`、构图模式和 `verified.gain_db` 还原其渲染参数。旧版已经过多轮修改且未记录最初参数时，以所提供的旧版为基准。尚未实际导出的新预案在第一次出片后才有基准。
- 锁定增益并不保证整片综合响度数值相等。新增或删去的声音、剪口毫秒级淡化、限幅器和 AAC 编码可能带来局部差异。视频重新编码也会有很小的像素误差。检查时按原片时间匹配同一帧，避免把时长变化当成构图变化。
