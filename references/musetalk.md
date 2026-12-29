# 用 MuseTalk 1.5 给实拍视频对口型

只处理本人或明确授权的动态视频和声音。选单人、正脸、嘴部清楚的镜头，确认人物同意这段台词。脚本能筛掉图片和近乎静止的视频，无法鉴别真人、授权或带运镜的照片。先看原片，别把照片做成视频送入模型。

## 1. 本地准备

在技能目录运行。准备和接入只需 Python 3.9+、带 libx264 和 AAC 的 FFmpeg 及 ffprobe。用新目录保存任务。

```sh
python3 video_agent.py musetalk doctor
python3 video_agent.py musetalk prepare --authorized --video clip.mp4 --audio voice.wav --job job01
python3 video_agent.py musetalk run --job job01 --repo /opt/MuseTalk --dry-run
```

`prepare_ready` 表示能准备任务。脚本从视频开头取与声音等长的画面，转为 25 fps，移除原声，驱动音转 48 kHz 单声道。声音至少 0.4 秒，超出视频长度会停止，避免倒放。建议先试 5 至 10 秒。预览命令不启动模型。

## 2. 在具备 CUDA 的机器运行

使用可信的 [MuseTalk 官方环境](https://github.com/TMElyralab/MuseTalk#installation)，按仓库说明预装依赖和[模型文件](https://github.com/TMElyralab/MuseTalk/blob/main/download_weights.sh)。预检也会查找[人脸检测权重](https://github.com/TMElyralab/MuseTalk/blob/main/musetalk/utils/face_detection/detection/sfd/sfd_detector.py) `s3fd.pth` 或对应 Torch Hub 缓存。仓库需能创建临时目录。

用 `doctor --repo /opt/MuseTalk` 指向已有仓库，也可以设置 `MUSETALK_REPO`。它静态核对入口文件、推理参数和关键源码，检查权重缺失、空文件及 Git LFS 指针，并用当前 Python 的 PyTorch 检查 CUDA、首张可见显卡和显存。缺 PyTorch 时 `cuda_available` 为 false。运行时开启 Hugging Face 离线模式，缺 S3FD 时在导入上游代码前停止。第三方依赖仍应在可信环境中运行，需要严格离线时请使用断网机器。

本机 `inference_ready` 为 false 时，保留原任务，将完整的 `job01` 目录移交给获授权的推理机。任务含声音、视频、校验清单、脚本和交接说明，不含模型。脚本不会上传、购买或自动安装。激活 MuseTalk 的 Python 环境，替换仓库路径。

```sh
python job01/musetalk.py doctor --repo /opt/MuseTalk
python job01/musetalk.py run --job job01 --repo /opt/MuseTalk
```

`inference_ready` 是依赖和文件预检。运行时按[官方 1.5 参数](https://github.com/TMElyralab/MuseTalk/blob/main/inference.sh)调用 [scripts.inference](https://github.com/TMElyralab/MuseTalk/blob/main/scripts/inference.py)。显存不足时尝试 `--batch-size 1 --fp16`。未生成合格的音视频文件会报错。

## 3. 接回结果

取回 `result.mp4` 和同目录的 `result.json`。本机直接运行时，将下方 `returned` 改成 `job01`。

```sh
python3 video_agent.py musetalk import --job job01 --result returned/result.mp4 --output dubbed.mp4
```

脚本核对任务、文件哈希、画幅、帧率和两轨时长，解码检查后用本地驱动音重新封装。哈希只能防止串单或传输损坏。请复核开头、中段、结尾的唇音、牙齿、下巴和遮挡处，再按授权范围使用并标注合成。
