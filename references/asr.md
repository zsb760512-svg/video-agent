# 本地转录及语音检测

运行 `python3 scripts/local_asr.py doctor`。若 `ready` 为 true，转录依赖和模型文件已找到。`silero_vad` 单独表示人声检测模型是否存在。转录、检测和检查都只读取本地文件，不会安装软件、下载权重或上传音频。

## 换机或解压后恢复

在技能目录运行。第一次安装需要本机已有 uv、Python 3.12 和 curl。安装到技能自己的 `.asr` 目录，无需改动系统 Python。

```sh
python3 scripts/setup_asr.py
python3 scripts/local_asr.py doctor
```

安装器从 [sherpa-onnx 官方发行页](https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models)下载 [SenseVoice 多语种 int8 模型](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09.tar.bz2) 和 [Silero VAD v5](https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad_v5.onnx)，合计约 168 MB，另需 Python 包。安装器校验模型和词表的 SHA-256，试加载两个模型，已有非空目录只校验、不覆盖。已在同平台备好 `sense.tar.bz2`、`silero_vad.onnx` 和 `uv-cache/` 时，可以追加 `--offline-cache /缓存目录` 完全离线恢复。

自定义目录可运行 `python3 scripts/setup_asr.py --home /路径/到/asr`，随后设置 `export VIDEO_AGENT_ASR_HOME=/路径/到/asr`。脚本依次查找该环境变量、技能下的 `.asr`，自动启用其中的 `.venv`。只在可信目录运行。

## 单独转录

```sh
python3 scripts/local_asr.py transcribe input.wav --output transcript.json
```

输入为 16 kHz 单声道 16 位 PCM WAV。需沿用视频时间轴时，先在取音阶段处理音轨起点偏移。可选 `--language zh` 限定普通话，默认自动识别。可选 `--model /模型目录` 或 `--model /模型目录/model.int8.onnx`，词表 `tokens.txt` 需位于同一目录。

输出 `segments[].words` 含汉字或子词。起点使用模型的 CTC 输出时刻，终点粗估至下一字或最多 240 毫秒。无置信度时记录 `null`。这些时刻可能早于实际发声，剪切应结合音频能量、人声检测及听审。长音频按低能量位置分窗并保留上下文，停顿和语气词留给剪辑阶段判断。中英混说、专有名词和口头语请重点校对。
