# Video Agent · 中文口播自动剪辑与代码动画

把一段讲解剪成带字幕的短片。说到「请求挤在一个入口」时，画面可以切到队列，再跟着讲解拆成两路。人声继续，动画结束切回本人。

![请求排队与分流的代码动画](demo/diagram/preview.gif)

[复现这段动画](demo/diagram/README.md) · [编辑分镜](demo/diagram/request-flow.json) · [中文使用说明](GUIDE.md)

上图由手工分镜和本地 Canvas 代码生成。你也可以让离线规则或指定模型根据逐字稿选镜。

## 先剪一段合成录屏

建议 Python 3.12，安装 FFmpeg 和 ffprobe。完整渲染需要 libx264、AAC、libass、perspective、alimiter 和本机中文字体。基础试跑无需模型或 API 密钥。

~~~sh
git clone https://github.com/zsb760512-svg/video-agent.git
cd video-agent
python3 video.py doctor
python3 video.py edit demo/source.mp4 --out outputs/first
~~~

在 outputs/first 中对照剪辑清单和成片。录屏模式结合音量与画面变化，保留无声打字，只压缩等待。

## 剪自己的口播

动画需要 Node.js 和 npm。下面的安装命令会联网下载 Canvas 依赖。已有与原片对齐的字幕时可以直接运行第二行。

~~~sh
python3 video.py setup-director --download
python3 video.py direct input.mp4 --transcript input.srt --asr off --out outputs/episode
~~~

没有字幕时按[本地语音识别指南](references/asr.md)准备 uv、curl 和模型，去掉上述命令的 --transcript input.srt --asr off。只想剪停顿可将 direct 改为 talk。

打开 outputs/episode/review.html 查看选镜理由，播放 broll.mp4 检查成片。全屏动画默认目标为 30%，检查 report.json 中的 broll.passed。素材不足时可能低于目标，需要补分镜再导出。

## 作为 Skill 使用

把完整仓库放在可信项目的 .agents/skills/video-agent/ 下，或直接用 Codex 打开仓库。试着说「帮我剪一下这段口播，保留开场的吐槽，讲到排队时用动画解释」。独立命令行无需 Codex 或 GPT 登录。

默认离线规划。启用[外部模型](references/providers.md)会将部分文字发送至配置的服务，可能产生费用。密钥只用环境变量。审片页、逐字稿和渲染工程可能含私人信息，请留在本地。

## 测试与许可

~~~sh
python3 video.py selftest
python3 video.py test-talk
python3 scripts/test_director_plan.py
~~~

原创代码采用 [MIT](LICENSE)，可修改、商用和再分发，请保留版权与许可声明。外部程序、字体、模型及素材各自适用其许可。
