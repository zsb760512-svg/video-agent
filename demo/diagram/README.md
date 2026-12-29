# 用代码演示请求排队与分流

在仓库根目录运行以下命令。需要 FFmpeg、中文字体和 Canvas。示例使用合成底片、静音轨、四句字幕和手工编排的分镜，不依赖识别模型。

```sh
mkdir -p outputs
ffmpeg -n -f lavfi -i color=c=black:s=640x360:r=25:d=7.36 -f lavfi -i anullsrc=r=48000:cl=mono -t 7.36 -c:v libx264 -c:a aac outputs/base.mp4
python3 video.py direct outputs/base.mp4 --transcript demo/diagram/concept.srt --asr off --vad off --keep 0:7.36 --framing original --board demo/diagram/request-flow.json --out outputs/diagram
```

打开 outputs/diagram/broll.mp4 看成片，或双击 project/index.html 逐镜预览。修改 request-flow.json 的节点位置再用新的输出目录重跑。字段说明见[图解协议](../../references/planning.md)。
