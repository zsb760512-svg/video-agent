#!/usr/bin/env python3
"""Local CLI for a standalone Codex video workflow."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COMMANDS = {"direct":"director","director-doctor":"director","setup-director":"director",
            "setup-media":"setup_media", "setup-asr":"setup_asr",
            "talk":"talk", "talk-render":"talk", "asr":"local_asr", "test-talk":"test_talk",
            "selftest": "selftest", "edit": "screencut", "render": "screencut", "hyperframes": "hyperframes",
            "musetalk": "musetalk"}


def configure_path():
    # Keep media tools external to the portable skill. Never download or run an installer.
    paths = [os.environ.get("VIDEO_AGENT_BIN"), str(ROOT / ".tools/bin"), str(ROOT / ".venv/bin"), os.environ.get("PATH")]
    os.environ["PATH"] = os.pathsep.join(p for p in paths if p)


def main(args):
    configure_path()
    if not args or args[0] in ("--help", "-h"):
        print("""Video Agent · 本地视频工具
  python3 video_agent.py doctor
  python3 video_agent.py director-doctor [--provider deepseek-flash]
  python3 video_agent.py direct INPUT --out DIR [--transcript INPUT.srt]
  python3 video_agent.py direct --plan DIR/plan.json --out NEW_DIR
  python3 video_agent.py direct --board DIR/storyboard.json --changes changes.json --out NEW_DIR
  python3 video_agent.py talk INPUT --out DIR [--profile standard] [--preview]
  python3 video_agent.py talk-render DIR/plan.json --restore 2 --out NEW_DIR
  python3 video_agent.py asr doctor
  python3 video_agent.py setup-media --help
  python3 video_agent.py setup-asr --help
  python3 video_agent.py test-talk
  python3 video_agent.py selftest
  python3 video_agent.py edit INPUT --out DIR [--plan-only] [--keep 5:9]
  python3 video_agent.py render DIR/edit.json --out NEW_DIR [--restore 2,4]
  python3 video_agent.py hyperframes CUT.mp4 --project DIR [--code example.py]
  python3 video_agent.py musetalk {doctor,prepare,run,import} ...
在各命令后加 --help 查看参数。""")
        return 0
    if args[0] in ("selftest", "doctor", "test-talk") and len(args) > 1:
        print("selftest、test-talk 用非人物素材测试，doctor 检查工具。这些命令无需参数。")
        return 0 if args[1] in ("--help", "-h") else 2
    if args[0] == "doctor":
        ok = True
        print("Python", sys.version.split()[0])
        for binary in ("ffmpeg", "ffprobe", "hyperframes"):
            path = shutil.which(binary)
            print(binary, path or ("未发现（可选）" if binary == "hyperframes" else "未发现"))
            if binary != "hyperframes":
                if path:
                    p = subprocess.run([path, "-version"], capture_output=True, text=True)
                    print(" ", p.stdout.split(" Copyright")[0].split("\n")[0])
                    ok &= p.returncode == 0
                else:
                    ok = False
        if shutil.which("ffmpeg"):
            for option, needs in [("-encoders", ["libx264", "aac"]),
                                  ("-filters", ["silencedetect", "tblend", "lut", "aselect", "fps"])]:
                p = subprocess.run(["ffmpeg", "-hide_banner", option], capture_output=True, text=True)
                available = {r.split()[1] for r in p.stdout.splitlines() if len(r.split()) > 1}
                missing = set(needs) - available
                if missing:
                    print("FFmpeg 缺少", ", ".join(sorted(missing)))
                    ok = False
        print("录屏剪辑依赖正常" if ok else "请安装含 libx264 的完整 FFmpeg，或设置 VIDEO_AGENT_BIN。")
        a = subprocess.run([sys.executable,"-B",str(ROOT/"scripts/local_asr.py"),"doctor"], capture_output=True,text=True)
        try:
            status = json.loads(a.stdout)
        except ValueError:
            status = {}
        print("离线识别", "SenseVoice 已就绪" if status.get("ready") else "未配置，支持保守剪辑和导入 SRT/JSON")
        print("语音检测", "Silero 模型已找到" if status.get("silero_vad") else "启用自适应能量法")
        if shutil.which("ffmpeg"):
            required = {"perspective","ass","ebur128","highpass","alimiter","unsharp","eq","overlay","concat","aresample","tpad"}
            missing = required - available
            if missing:
                print("口播导出缺少滤镜", ", ".join(sorted(missing)))
                ok = False
            else:
                print("口播音频与字幕滤镜已找到，中文烧录还需要可用中文字体。")
        if not ok:
            print("可用 setup-media --from-bin 工具目录 恢复项目内依赖。")
        canvas = subprocess.run([sys.executable, "-B", str(ROOT/"scripts/director.py"), "director-doctor"], capture_output=True)
        print("全屏动画已就绪" if canvas.returncode==0 else "全屏动画依赖未就绪，运行 director-doctor 查看。")
        print("口型环境另用 python3 video_agent.py musetalk doctor 检查。")
        return 0 if ok else 1
    mod = COMMANDS.get(args[0])
    if not mod:
        print("未知命令。请用 --help 查看可用命令。", file=sys.stderr)
        return 2
    forwarded = args if mod in ("screencut", "talk", "director") else args[1:]
    return subprocess.call([sys.executable, "-B", str(ROOT / "scripts" / (mod + ".py")), *forwarded])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
