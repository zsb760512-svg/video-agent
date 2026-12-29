#!/usr/bin/env python3
"""Create a local, self-contained HyperFrames project from an edited MP4."""
import argparse
from html import escape
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unicodedata


def probe(path):
    if not path.is_file() or path.suffix.lower() != ".mp4":
        raise ValueError(f"需要本地 MP4 文件：{path}")
    data = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov",
        "-show_streams", "-show_format", "-of", "json", str(path.resolve())]))
    streams = data["streams"]
    v = next((s for s in streams if s["codec_type"] == "video" and
              not s.get("disposition", {}).get("attached_pic")), None)
    if not v or v.get("codec_name") != "h264":
        raise ValueError("请先用录屏剪辑脚本输出 H.264 MP4。")
    sec = float(v.get("duration") or data["format"].get("duration", 0))
    if not math.isfinite(sec) or sec <= 0:
        raise ValueError("无法确定视频时长。")
    audio = any(s["codec_type"] == "audio" for s in streams)
    return v["width"], v["height"], sec, audio


def cells(text):
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in text)


def panel(args, w, h, total):
    if not args.code and not args.title:
        if args.start or args.duration is not None or args.highlight is not None:
            raise ValueError("标注参数需配合 --title 或 --code 使用。")
        return "", ""
    start = args.start
    length = min(5, total - start) if args.duration is None else args.duration
    if not (0 <= start < total and 0 < length <= total - start + 1e-6):
        raise ValueError("--start 和 --duration 须在剪辑后的时间轴内，单位为秒。")
    lines = []
    if args.code:
        if not args.code.is_file() or args.code.stat().st_size > 16384:
            raise ValueError("--code 需要单个 UTF-8 短文本文件。")
        lines = args.code.read_text(encoding="utf-8-sig").expandtabs(4).splitlines()
        if not any(s.strip() for s in lines) or len(lines) > 8 or max(map(cells, lines)) > 84:
            raise ValueError("请选取 1–8 行非空代码片段，每行不超过 84 列，汉字占两列。")
    if args.highlight is not None and not 1 <= args.highlight <= len(lines):
        raise ValueError("--highlight 需指定代码片段中从 1 开始的有效行号。")
    name = args.title or args.code.name
    if "\n" in name or "\r" in name or cells(name) > 60:
        raise ValueError("标题请用 60 列以内的单行文本。")
    title = min(h * (.044 if lines else .062), w * .82 / max(1, cells(name)))
    size = min(.052 * h, .245 * h / (1.32 * max(1, len(lines))),
               .84 * w / (.65 * max([cells(s) for s in lines] + [1]) + 4))
    rows = []
    for i, line in enumerate(lines, 1):
        active = ' class="active"' if i == args.highlight else ''
        rows.append(f'<span{active}><b>{i:02}</b>{escape(line, quote=False)}</span>')
    inset = 62 if lines else 86
    # Animate the wrapper, leaving the only media element and its audio continuous.
    edge = min(15, 20 / length)
    # CSS time for a timed .clip is relative to data-start; the wrapper uses root time.
    timing = f"{length:.6f}s cubic-bezier(.35,0,.25,1)"
    css = f"""
#screen {{transform-origin: center top; animation: fit {timing} {start:.6f}s both;}}
@keyframes fit {{
  0%,100% {{ transform: scale(1); }}
  {edge:.7f}%,{100-edge:.7f}% {{ transform: scale({inset/100}); }}
}}
#note {{position:absolute; inset:{inset}% 0 0; display:flex; flex-direction:column;
  justify-content:center; padding:0 6%; background:#101c28; color:#e3eff9;
  animation: reveal {timing} both;}}
@keyframes reveal {{
  0%,100% {{transform:translateY(100%);}}
  {edge:.7f}%,{100-edge:.7f}% {{transform:translateY(0);}}
}}
.heading {{font:600 {title:.2f}px/1.2 system-ui,sans-serif; margin:0;
  color:#80e8cf; border-left:.18em solid currentColor; padding-left:.52em;}}
.code {{font:{size:.2f}px/1.32 Menlo,Consolas,monospace; white-space:pre; margin-top:{.018*h if lines else 0:.2f}px;}}
.code span {{display:block;}}
.code b {{display:inline-block; width:3.6ch; color:#92abbc; font-weight:400;}}
.active {{background:#1d3b46; color:#ffdb91;}}
"""
    markup = f"""<section class="clip" id="note" data-start="{start:.6f}" data-duration="{length:.6f}" data-track-index="1">
    <span class="heading">{escape(name)}</span>
    <code class="code">{''.join(rows)}</code>
  </section>"""
    return css, markup


def composition(args, info):
    w, h, total, audio = info
    attr = 'data-has-audio="true"' if audio else "muted"
    css, markup = panel(args, w, h, total)
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width={w},height={h}">
<title>{escape(args.title or "Code walkthrough")}</title>
<style>
body {{margin:0;}}
#root {{position:relative; width:{w}px; height:{h}px; overflow:hidden; background:#09121d;}}
#screen, video {{width:100%; height:100%; display:block; object-fit:contain;}}
{css}</style>
</head>
<body>
<div id="root" data-composition-id="main" data-start="0" data-duration="{total:.6f}" data-width="{w}" data-height="{h}" data-no-timeline>
  <div id="screen">
    <video id="recording" src="./assets/edit.mp4" data-start="0" data-duration="{total:.6f}" data-track-index="0" {attr} playsinline></video>
  </div>
  {markup}
</div>
</body>
</html>
"""


def render(args, info):
    cli = shutil.which(args.cli)
    if not cli:
        raise ValueError("工程已生成。未找到本地 hyperframes，请参考 references/hyperframes.md 配置 CLI。")
    exe = str(Path(cli).absolute())
    env = dict(os.environ, HYPERFRAMES_NO_TELEMETRY="1", HYPERFRAMES_NO_UPDATE_CHECK="1",
               HYPERFRAMES_SKIP_SKILLS="1", HYPERFRAMES_NO_AUTO_INSTALL="1")
    run = dict(env=env, cwd=args.project, check=True, stdin=subprocess.DEVNULL)
    subprocess.run([exe, "lint"], **run)
    out = args.render.absolute()
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".hf-", dir=out.parent) as tmp:
        mp4 = Path(tmp) / "render.mp4"
        subprocess.run([exe, "render", "--output", str(mp4), "--fps", str(args.fps)], **run)
        w, h, seconds, sound = probe(mp4)
        if ((w, h) != info[:2] or abs(seconds - info[2]) > 2 / args.fps + .05
                or (info[3] and not sound)):
            raise ValueError(f"输出尺寸、时长或音轨异常：{(w, h, seconds, sound)}")
        with mp4.open("rb") as src, out.open("xb") as dest:
            shutil.copyfileobj(src, dest)
    print(f"已验证本地渲染 {out}  {w}×{h}  {seconds:.3f}s  音轨={sound}")


def main():
    p = argparse.ArgumentParser(description="将剪辑后的 MP4 生成独立 HyperFrames 工程，可选本地渲染。")
    p.add_argument("input", type=Path, help="本地 H.264 MP4 成片")
    p.add_argument("--project", required=True, type=Path, help="新建工程目录，禁止覆盖")
    p.add_argument("--code", type=Path, help="UTF-8 文本片段，最多 8 行")
    p.add_argument("--title", help="单行标题，默认使用代码文件名")
    p.add_argument("--highlight", type=int, help="突出显示指定行，从 1 开始")
    p.add_argument("--start", type=float, default=0, help="标注在成片中的起点秒数")
    p.add_argument("--duration", type=float, help="标注秒数，默认 5 秒或剩余时长")
    p.add_argument("--render", type=Path, help="可选，调用本地 CLI 输出到新的 MP4")
    p.add_argument("--cli", default="hyperframes", help="本地 HyperFrames 可执行文件路径")
    p.add_argument("--fps", type=int, default=30, choices=[24, 25, 30, 50, 60])
    args = p.parse_args()
    if args.render and (os.path.lexists(args.render) or args.render.suffix.lower() != ".mp4" or
                        args.render.resolve() == (args.project / "assets/edit.mp4").resolve()):
        p.error("--render 需要新的 .mp4 输出路径，不能覆盖现有文件或工程素材。")
    info = probe(args.input)
    html = composition(args, info)
    args.project.mkdir(parents=True, exist_ok=False)
    assets = args.project / "assets"
    assets.mkdir()
    shutil.copyfile(args.input, assets / "edit.mp4")
    index = args.project / "index.html"
    index.write_text(html, encoding="utf-8")
    print(f"已生成可编辑工程 {index.resolve()}", flush=True)
    if args.render:
        render(args, info)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"HyperFrames 错误：{exc}")
