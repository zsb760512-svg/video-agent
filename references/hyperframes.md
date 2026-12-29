# HyperFrames 本地合成

在技能目录运行以下命令可以复现示例。已有剪辑后的 H.264 MP4 时跳过第一步并替换输入路径。工程目录和输出文件都需为新路径。

```bash
python3 video_agent.py edit demo/source.mp4 --out work/my-cut
python3 video_agent.py hyperframes work/my-cut/cut.mp4 --project work/walkthrough \
  --code demo/example.py --title "用 dict.fromkeys 去重，保留原始顺序" --highlight 3 \
  --start 7.45 --duration 4.70 --render work/walkthrough.mp4
```

- 标注按**剪辑后的秒数**定位，示例中从第 7.45 秒到第 12.15 秒。默认从开头显示 5 秒，剩余不足 5 秒就显示到片尾。标注出现时画面等比缩小，原视频和音轨连续播放。
- `--code` 读取 UTF-8 纯文本，最多 8 行、每行 84 列，汉字占两列。代码会转义并显示在画面中，不执行。先移除密钥等敏感信息。行号从 1 开始。可只给 `--title`，或省略所有标注参数保留原画面。
- 省略 `--render` 即只生成可编辑的 `index.html` 和 `assets/edit.mp4`，只需 Python 与 ffprobe。更改排版可直接编辑 HTML 和 CSS，移动工程时保留两者的相对路径。
- 加 `--render` 会运行本地 HyperFrames 的 `lint` 和 `render`，再用 ffprobe 核对分辨率、时长与源音轨是否保留。默认 30 fps，可用 `--fps` 调整。渲染失败时保留工程。

## 换机器或 CLI 缺失时

需要 FFmpeg、ffprobe、Node.js 22.19 以上和本地 Chromium。实测 Node.js 24.18.0 与 HyperFrames 0.10.78。可在单独目录安装，不用全局安装或账号。

```bash
npm install --prefix ./work/hf-tools --no-audit --no-fund hyperframes@0.10.78
export PATH="$PWD/work/hf-tools/node_modules/.bin:$PATH"
export HYPERFRAMES_NO_TELEMETRY=1 HYPERFRAMES_NO_UPDATE_CHECK=1 HYPERFRAMES_SKIP_SKILLS=1
hyperframes doctor --json
```

可用 `--cli /完整路径/hyperframes` 指定已安装的 CLI。若有本地浏览器，可将 `HYPERFRAMES_BROWSER_PATH` 指向其可执行文件。缺少浏览器时，CLI 可能联网下载渲染依赖。渲染需要允许本机回环端口。脚本关闭遥测与更新检查，无需上传素材。修改已有工程后，在能找到上述工具的终端里重新导出到新文件。

```bash
cd work/walkthrough
hyperframes lint && hyperframes render --fps 30 --output ../walkthrough-v2.mp4
```

官方参考见 [HTML 合成格式与音轨声明](https://github.com/heygen-com/hyperframes/blob/main/docs/reference/html-schema.mdx) 和 [本地 CLI 与渲染参数](https://github.com/heygen-com/hyperframes/blob/main/docs/packages/cli.mdx)。
