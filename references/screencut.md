# 录屏剪辑细节

从技能目录运行。输入、输出都支持带空格的路径，路径加引号即可。

```sh
python3 video_agent.py edit "录屏.mov" --out pass1 --keep 0:12 --keep 42:48.5 --plan-only
python3 video_agent.py render pass1/edit.json --out final
```

剪辑借鉴 [Auto-Editor 的声音与运动判断](https://auto-editor.com/ref/edit) 及 [边缘留白与最小时长](https://auto-editor.com/ref/options)。实现直接调用 FFmpeg 的 [silencedetect](https://ffmpeg.org/ffmpeg-filters.html#silencedetect) 和 [tblend](https://ffmpeg.org/ffmpeg-filters.html#tblend)，不依赖 Auto-Editor。

| 需要 | 选项和默认行为 |
| --- | --- |
| 保留阅读和思考时间 | `--keep 12.5:22` 用原片秒数，可重复。`--min-wait 3` 是完整候选区间阈值，`--padding 0.5` 让两端各保留至少半秒。`--speed 6` 仅影响中段，可设为 2–32 的整数。 |
| 保护更轻的声音 | `--db -48` 会比默认 -42 dBFS 更敏感。风扇、键盘和背景音乐也会触发保护。每个音轨分别分析，任一轨有声即保留。输入无音轨时只检查画面，输出也无音轨。 |
| 保护极小的变化 | 默认每秒采样 8 次，长边最多 960 像素，有 5 个灰度差达到 14 的像素就视为操作。可用 `--analysis-width 1600 --sample-fps 15 --motion-pixels 3 --pixel-delta 10`。更高灵敏度也更容易保留压缩噪点。 |
| 固定的细光标反复闪烁 | 可加 `--ignore-caret`。只有同一位置和形状的窄实心竖条连续规律闪烁至少 6 次才忽略中间的闪烁，仍保留首次、末次变化及声音。默认关闭，忽略的采样编号写入 `ignored_blink_bins`。 |
| 角落的时钟或摄像头一直动 | 仅在确认区域内没有重要操作时用 `--ignore 0.9,0,0.1,0.1`，表示从左上角计的 x、y、宽、高比例。可重复，只影响分析，**不遮挡成片内容**。 |
| 成片帧率 | `--fps 30` 为默认值，也支持 24、25、50、60。首个非封面视频轨转为 H.264，奇数边补齐到偶数，所有音轨各转成 48 kHz AAC，章节、字幕和其他视频轨不带入。 |
| 撤销误判 | 如 `python3 video_agent.py render final/edit.json --out revised --restore 2,4`。只接受实际等待编号，`--restore all` 全部复原。原片移位加 `--source 新路径`，文件内容须通过 SHA-256 校验。 |

判定基于静音和像素差，无法理解阅读意图。极短操作、等亮度变色可能漏检，闪烁光标可能让等待保留原长。高动态或带持续背景音乐的录屏可能完全不加速。必要时先指定保护区间再重跑。倍速段按每隔若干帧保留一帧，音频同步保留对应的静音采样块。短片段按帧取整。

## 核对和留档

- `review.html` 离线打开即可按段跳转。浏览器无法读取原片时可本机重新选择文件。复查页与清单含原片文件名和相对位置，外发前确认没有敏感信息。
- `timeline.csv` 列出两条时间轴、速度和依据，区间左闭右开。`edit.json` 中 `segments` 的帧号均按成片 fps 表示，`verified` 记录编码后的核验结果，分析模式不写该字段。
- `activity` 每项是起始采样编号、结束采样编号和信号位之和。编号除以 `settings.sample_fps` 即原片秒数。声音为 1，画面变化为 2，手动保护为 4，零表示都未检测到。未压缩的相邻时段合并显示，具体信号以这里为准。
