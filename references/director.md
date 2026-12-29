# 全屏动画导演

**直接说** “给这段口播加能讲清内容的全屏动画，保留原声。情绪段留我本人。” 有剪过的版本时，把剪辑结果目录一起提供。助手能先交付成片，也能先给你看分镜。普通精剪仍可单独使用 `talk`。

## 一次出片

在项目根目录用 `python3 video.py`。如果只有技能目录，换成 `python3 video_agent.py`。命令直接调用 Python 和本地渲染器，无需助手客户端、GPT 账号或模型 SDK。路径有空格时加引号。每次使用新的输出目录。

```sh
python3 video.py director-doctor
python3 video.py direct "原片.mov" --out first
python3 video.py direct --plan first/talk/plan.json --out second
```

首条仅检查，不读取密钥值。第二条先剪口播，再做分镜、渲染和核验。第三条复用已有精剪。可给原片添加 `--transcript 原片.srt` 或带时间的 JSON。`--profile safe`、`--keep 8:12`、`--framing original` 等与[口播参数](talk.md)一致。没有可定位的原话时，离线模式只交付现有剪辑并提示缺字，不补造分镜。

| 想做的事 | 打开的文件 |
| --- | --- |
| 看完整片和字幕 | `broll.mp4` 和 `broll.srt`。保留剪辑版原声，SRT 是单独副本 |
| 看原话、理由、时间和切回效果 | 双击 `review.html`，可按章选镜头，标记“保留真人”，保存修改清单 |
| 看每个动作如何生成 | 双击 `project/index.html`。各镜目录有 Canvas 绘制代码、`scene.json`、必要的图像、无声预览及带字幕的 `clip.mp4` |
| 修改分镜或交给另一套工具 | `storyboard.csv` 便于阅读，`storyboard.json` 用于重导出，`report.json` 留存命中缓存、帧数、切点与声音校验 |
| 改口播本身 | 用户从原片一键出片时打开 `talk/review.html`，先用 `talk-render` 修改原声剪点或字幕，再用新计划重定位分镜 |

## 用动画解释过程

[请求从排队到分流](../demo/diagram/README.md) 使用 [8 个节点、9 条连线、22 个事件](../demo/diagram/request-flow.json)。没有模型时可以手写或由宿主给出受限图解，让本地绘图器按话音执行。模型也可通过相同的 `diagram` 字段提议新场景。参阅[完整重画步骤](../demo/diagram/README.md)和[图解声明规则](planning.md)。

## 只改一个镜头

说“第二个动画换回真人，其他不动”。也可把审片页保存的 `changes.json` 和对应结果目录交给助手。独立运行时可用以下命令。

```sh
python3 video.py direct --board first/storyboard.json --changes changes.json --out revised
python3 video.py direct --board first/storyboard.json --plan recut/plan.json --out relocated
python3 video.py direct --board first/storyboard.json --chapter c02 --draft --out check
```

- 已导出的分镜记录剪辑清单的相对位置。移动文件后显式传入 `--plan`。若原话重复无法唯一定位或已剪掉，程序停止并报告，便于复核。
- 改文字和入出点时，编辑 `storyboard.json` 副本后重新运行 `--board`。未变更的镜头会直接复用。`--changes` 需搭配生成该页面时的原版分镜。测试时先用 `--plan-only` 查镜号和时间。部分镜头关闭后仍留在清单里。
- `--demo "s03=本地实录.mp4"` 只接受 `demo` 镜头，取外部实录开头所需时长，保留口播音轨。请提供与实际步骤对应且时长足够的本地文件。未提供时只展示同一时刻的原片回看，检查画面确实包含操作，否则切回真人。外部演示素材的相对路径留在本地工程。
- 工程中可修改 `scene.json` 后在单镜页面载入，或用代码编辑器修改单镜的 `scene.js` 做本地预览。正式重导出从分镜重新取数。可信开发者要改模板时编辑技能内 `assets/director/scene.js`，再重导出。不会执行模型或分镜提供的代码。浏览器的字体、进度和字幕样式以渲染片为准。

## 规划模式

默认离线。可直接导入经过核对的结构化分镜，或显式指定模型。远程模型会接收有限的已剪字幕、章节摘要、相对时间和意图，可能收费。只有在允许发送这些文本后才选择远程服务。禁止把密钥写入参数、分镜、日志和工程。以下是**可选**配置方式。

```sh
python3 video.py director-doctor --provider deepseek-flash
python3 video.py direct --plan first/talk/plan.json --provider deepseek-flash --brief "着重展示操作步骤，人物反应保留" --out planned
python3 video.py direct --plan first/talk/plan.json --provider local --base-url http://127.0.0.1:1234/v1 --model local-model --out local
python3 video.py direct --plan first/talk/plan.json --provider my-provider.json --out custom
```

`--brief` 仅传给显式配置的规划模型。只要求离线规则时，通过结构化分镜指定修改，不假装理解自由文本。模型输出只允许经验证的镜头类别、原词与时间轴引用。HTTP 错误不会触发换模型。切换服务请看[配置与安全](providers.md)，分章、选镜和原话定位见[规划说明](planning.md)。

## 长片与恢复

- `--draft` 把成片长边降到最多 540 像素，保持全片时间轴。`--chapter c02` 只在选中章节显示动画，其他章节保留原画，仍输出完整时长的审片版。此选项可重复。
- 口播画面超过 120 秒或 24 个构图区间时，按关键帧定位分批解码，单批最多 16 个区间、120 秒。成片声音和字幕连续处理。动画逐镜渲染，一次只加载单镜的帧数据，合成使用一条稀疏视频轨。
- 用 `--cache 工作区/缓存` 指定私有缓存。默认在输出目录旁的 `.director-cache`。首剪、模型窗口和单镜完成后分别留存。失败时保留缓存，使用相同参数重跑。损坏的单镜会自动重建。修改画面、字幕、模板或选择模型会影响对应的缓存键。
- 工程、审片页、字幕、缩略图和缓存可能包含敏感内容。发送成片时只分享需要的视频。桌面原件、旧成片和旧工程保持不变。

## 环境

需要 Python 3.9+、含 libass 和 libx264 的 FFmpeg 与 ffprobe、可显示中文的字体、Node.js 和 `@napi-rs/canvas`。移动项目后先运行 `doctor` 和 `director-doctor`。FFmpeg 和本地识别见[离线恢复](talk.md)。动画依赖可用以下方式之一恢复。

- 已有可信的本机 `node_modules` 时，用 `python3 video.py setup-director --from-modules "本机的/node_modules"`。需要包含匹配系统和 CPU 的 `@napi-rs/canvas` 与原生平台包。也可设置 `VIDEO_AGENT_CANVAS` 指向其父目录，`VIDEO_AGENT_FONT` 可指定本地中文字体文件。
- 如允许联网获取依赖，`python3 video.py setup-director --download` 用 npm 安装指定版本到技能的 `.director` 目录。无全局安装。剪辑和审片不会自动下载软件。
- 生成的动画采用原创 Canvas 2D 代码和本地逐帧渲染。单镜 HTML 可按时间寻址，用于查看和调整画面。[HyperFrames](hyperframes.md) 的原有独立工程和渲染入口保留。

## 回归

从技能目录运行 `python3 -B scripts/test_director_plan.py`、`scripts/test_director_api.py`、`scripts/test_director_http.py`、`scripts/test_long_talk.py`。每个文件单独以 `python3 -B` 执行。两项 HTTP 测试只监听本机回环地址，使用合成数据，不需要真实密钥。
