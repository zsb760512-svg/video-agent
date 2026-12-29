#!/usr/bin/env python3
"""Local, portable MuseTalk 1.5 normal-inference jobs. No uploads or installs."""
import argparse
import ast
import hashlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import wave
from datetime import datetime, timezone
from fractions import Fraction
from pathlib import Path

SCHEMA = "video-agent/musetalk-v15/1"
VIDEO, AUDIO, RESULT = "source.mp4", "driver.wav", "result.mp4"
WEIGHTS = (
    "models/musetalkV15/unet.pth", "models/musetalkV15/musetalk.json",
    "models/dwpose/dw-ll_ucoco_384.pth",
    "models/face-parse-bisent/79999_iter.pth",
    "models/face-parse-bisent/resnet18-5c106cde.pth",
    "models/sd-vae/config.json", "models/sd-vae/diffusion_pytorch_model.bin",
    "models/whisper/config.json", "models/whisper/pytorch_model.bin",
    "models/whisper/preprocessor_config.json",
)
SOURCE_FILES = (
    "scripts/inference.py", "musetalk/models/vae.py", "musetalk/models/unet.py",
    "musetalk/utils/audio_processor.py", "musetalk/utils/preprocessing.py",
    "musetalk/utils/dwpose/rtmpose-l_8xb32-270e_coco-ubody-wholebody-384x288.py",
    "musetalk/utils/face_detection/detection/sfd/sfd_detector.py",
)
SFD = "musetalk/utils/face_detection/detection/sfd/s3fd.pth"
MODULES = ("torch torchvision cv2 numpy omegaconf diffusers transformers librosa "
           "einops tqdm PIL mmcv mmdet mmpose mmengine").split()
FF = ["ffmpeg", "-nostdin", "-hide_banner", "-v", "error", "-xerror", "-n"]
CLEAN = ["-map_metadata", "-1", "-map_chapters", "-1"]
OFFLINE = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               HF_HUB_DISABLE_TELEMETRY="1", NO_ALBUMENTATIONS_UPDATE="1", PYTHONDONTWRITEBYTECODE="1")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def execute(command):
    p = subprocess.run(command, capture_output=True, stdin=subprocess.DEVNULL, env=OFFLINE)
    require(p.returncode == 0, p.stderr.decode(errors="replace")[-1800:] or
            f"{command[0]} 退出码 {p.returncode}")
    return p.stdout


def encode(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False) + "\n"


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def new_path(path):
    require(not path.exists() and not path.is_symlink(), f"路径已存在，请换一个新路径：{path}")
    path.parent.mkdir(parents=True, exist_ok=True)


def media(path):
    require(path.is_file(), f"需要本地文件：{path}")
    return ["-protocol_whitelist", "file", "-i", str(path.resolve())]


def streams(path):
    data = json.loads(execute(["ffprobe", "-v", "error", "-of", "json", "-show_entries",
                               "stream=codec_type,width,height,nb_frames,avg_frame_rate,duration"
                               ":stream_disposition=attached_pic:format=format_name", *media(path)]))
    require(set(data["format"]["format_name"].split(",")) &
            {"mov", "mp4", "avi", "matroska", "webm", "flv", "mpeg", "mpegts", "asf"},
            "需要本地动态视频文件，不能用图片、动图或图片序列。")
    tracks = [s for s in data["streams"] if not s.get("disposition", {}).get("attached_pic")]
    video = next((s for s in tracks if s["codec_type"] == "video"), None)
    require(video, f"未找到有效视频轨：{path.name}")
    return video, next((s for s in tracks if s["codec_type"] == "audio"), None)


def check_motion(path):
    # Work on the actual 25 fps interval submitted to inference, including its tail.
    pixels = 64 * 48
    gray = execute([*FF, *media(path), "-map", "0:V:0", "-vf", "fps=8,scale=64:48",
                    "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"])
    changes = 0
    for i in range(pixels, len(gray), pixels):
        pairs = zip(gray[i - pixels:i], gray[i:i + pixels])
        if sum(abs(a - b) >= 8 for a, b in pairs) >= 5:
            changes += 1
            if changes >= 2:
                return
    raise ValueError("可见运动不足。请提供本人授权的动态实拍视频，不能用静态照片或冻结片段。")


def valid_file(path):
    if not path.is_file() or not path.stat().st_size:
        return False
    with path.open("rb") as f:
        return not f.read(64).startswith(b"version https://git-lfs.github.com/")


def check_entry(repo):
    # Importing scripts.inference --help already loads pose/face models in upstream code.
    # Parse flags without executing a supplied repository or allowing that import to fetch S3FD.
    missing = [p for p in SOURCE_FILES if not valid_file(repo / p)]
    if missing:
        return missing
    try:
        tree = ast.parse((repo / SOURCE_FILES[0]).read_text(encoding="utf8"))
    except (SyntaxError, UnicodeError) as e:
        return [str(e)]
    flags = {x.args[0].value for x in ast.walk(tree)
             if isinstance(x, ast.Call) and getattr(x.func, "attr", "") == "add_argument"
             and x.args and isinstance(x.args[0], ast.Constant)}
    return sorted({"--inference_config", "--result_dir", "--unet_model_path", "--unet_config",
                   "--version", "--batch_size", "--use_float16"} - flags)


def doctor(repo):
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    encoder = False
    if ffmpeg and ffprobe:
        try:
            execute([ffprobe, "-version"])
            encoders = execute([ffmpeg, "-hide_banner", "-encoders"]).split()
            encoder = b"libx264" in encoders and b"aac" in encoders
        except (OSError, ValueError):
            pass
    missing = [m for m in MODULES if not importlib.util.find_spec(m)]
    gpu = {"cuda_available": False}
    if "torch" not in missing:
        try:
            gpu = json.loads(execute([sys.executable, "-c", """
import torch, json
cuda = torch.cuda.is_available()
print(json.dumps(dict(torch=torch.__version__, cuda_available=cuda,
    gpu=torch.cuda.get_device_name(0) if cuda else None,
    vram_mib=torch.cuda.get_device_properties(0).total_memory//1048576 if cuda else None,
    torch_hub=torch.hub.get_dir())))
"""]))
        except (OSError, ValueError) as e:
            gpu["error"] = str(e)
    unavailable = [p for p in WEIGHTS if not valid_file(repo / p)]
    cache = Path(gpu.get("torch_hub", "~/.cache/torch/hub")).expanduser()
    if not (valid_file(repo / SFD) or valid_file(cache / "checkpoints/s3fd-619a316812.pth")):
        unavailable.append(SFD)
    problems = check_entry(repo)
    return dict(platform=platform.platform(), python=platform.python_version(), ffmpeg=ffmpeg,
                ffprobe=ffprobe, prepare_ready=encoder, repo=str(repo), inference_entry=not problems,
                missing_source_or_flags=problems,
                missing_modules=missing, missing_weights_or_configs=unavailable, **gpu,
                inference_ready=bool(encoder and gpu["cuda_available"] and not problems
                                     and not unavailable and not missing))


HANDOFF = """# MuseTalk 1.5 离线任务

仅供已获授权的操作者在可信推理机上使用。包内含视频和声音，请妥善保管。
激活已安装官方依赖的 Python 环境，进入本任务目录，替换下面的仓库路径。

    python musetalk.py doctor --repo /opt/MuseTalk
    python musetalk.py run --job . --repo /opt/MuseTalk

仅检查命令可在 run 后加 --dry-run。运行时需要 CUDA、完整权重、ffmpeg 和 ffprobe。
请将 result.mp4 和 result.json 一起交还。发起方保留原任务目录，用原脚本执行

    python3 video_agent.py musetalk import --job 原任务目录 --result 返回目录/result.mp4 --output dubbed.mp4

核对唇音、人物和授权范围后再使用。安装说明见 https://github.com/TMElyralab/MuseTalk#installation
"""


def prepare(a):
    require(a.authorized, "先确认人物肖像、素材和声音的合成授权，再传 --authorized。")
    job = a.job
    new_path(job)
    streams(a.video)
    with tempfile.TemporaryDirectory(dir=job.parent, prefix="muse_prepare_") as tmp:
        stage = Path(tmp)
        video, audio = stage / VIDEO, stage / AUDIO
        execute([*FF, *media(a.audio), "-map", "0:a:0", *CLEAN, "-ar", "48000",
                 "-ac", "1", "-c:a", "pcm_s16le", str(audio)])
        with wave.open(str(audio), "rb") as wav:
            samples = wav.getnframes()
            duration = samples / wav.getframerate()
            require(duration >= .4, "驱动声音过短，请提供至少 0.4 秒。")
            require(any(any(block) for block in iter(lambda: wav.readframes(48000), b"")),
                    "驱动声音为全静音。")
        execute([*FF, *media(a.video), "-map", "0:V:0", *CLEAN, "-an", "-t", str(duration),
                 "-vf", "setpts=PTS-STARTPTS,fps=25,pad=ceil(iw/2)*2:ceil(ih/2)*2",
                 "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(video)])
        v, _ = streams(video)
        require(int(v["nb_frames"]) >= samples * 25 // 48000,
                "视频比声音短，请换长一点的实拍视频或修剪音频，避免模型反向回放。")
        check_motion(video)
        manifest = dict(schema=SCHEMA, authorized=True, created=datetime.now(timezone.utc).isoformat(),
                        fps=25, width=v["width"], height=v["height"], duration=duration,
                        sha256={name: digest(stage / name) for name in (VIDEO, AUDIO)})
        (stage / "job.json").write_text(encode(manifest), encoding="utf8")
        (stage / "HANDOFF.md").write_text(HANDOFF, encoding="utf8")
        shutil.copyfile(__file__, stage / "musetalk.py")
        stage.rename(job)
    print(encode(dict(job=str(job), inference_run=False, **manifest)), end="")


def read_job(folder):
    manifest = json.loads((folder / "job.json").read_text(encoding="utf8"))
    require(manifest["schema"] == SCHEMA and manifest["authorized"] is True, "版本或授权记录无效。")
    for name in (VIDEO, AUDIO):
        path = folder / name
        require(not path.is_symlink() and digest(path) == manifest["sha256"][name],
                f"任务文件已变化：{name}")
    return manifest


def validate(path, job):
    v, audio = streams(path)
    require(audio, "返回视频缺少音轨。")
    require((v["width"], v["height"]) == (job["width"], job["height"]), "返回视频的分辨率不符。")
    require(abs(float(Fraction(v["avg_frame_rate"])) - 25) < .01, "返回视频帧率不符。")
    for track in (v, audio):
        require(abs(float(track["duration"]) - job["duration"]) < .085, "返回的视频或音频时长不符。")
    execute([*FF, *media(path), "-map", "0:V:0", "-map", "0:a:0", "-f", "null", "-"])


def plan(base, a):
    # Upstream calls os.system. Only generated relative names may enter its YAML or result_dir.
    config = {"task_0": {"video_path": f"{base}/{VIDEO}", "audio_path": f"{base}/{AUDIO}",
                         "result_name": RESULT}}
    args = [sys.executable, "-m", "scripts.inference", "--inference_config", f"{base}/task.yaml",
            "--result_dir", f"{base}/out", "--unet_model_path", WEIGHTS[0], "--unet_config",
            WEIGHTS[1], "--version", "v15", "--batch_size", str(a.batch_size)]
    if a.fp16:
        args.append("--use_float16")
    return config, args


def run(a):
    manifest = read_job(a.job)
    require(a.batch_size > 0, "batch-size 应为正整数。")
    if a.dry_run:
        config, args = plan("video_agent_preview", a)
        print(encode(dict(inference_run=False, cwd=str(a.repo), argv=args, config=config)), end="")
        return
    result = a.job / RESULT
    receipt = result.with_suffix(".json")
    new_path(result)
    new_path(receipt)
    status = doctor(a.repo)
    if not status["inference_ready"]:
        print(encode(status), end="", file=sys.stderr)
        raise ValueError("当前推理环境未就绪。请将完整任务目录交给已备好依赖、权重和 CUDA 的授权机器。")
    check_motion(a.job / VIDEO)
    with tempfile.TemporaryDirectory(dir=a.repo, prefix="video_agent_") as tmp:
        stage = Path(tmp)
        for name in (VIDEO, AUDIO):
            shutil.copyfile(a.job / name, stage / name)
        config, command = plan(stage.name, a)
        (stage / "task.yaml").write_text(encode(config), encoding="utf8")  # JSON is valid YAML.
        p = subprocess.run(command, cwd=a.repo, env=OFFLINE, stdin=subprocess.DEVNULL)
        output = stage / "out/v15" / RESULT
        # Upstream can catch a per-task exception and exit with status zero.
        require(p.returncode == 0 and output.is_file(),
                "MuseTalk 未生成结果。请检查上方日志、人脸可见性、显存和权重。")
        validate(output, manifest)
        with output.open("rb") as src, result.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        record = dict(schema=SCHEMA, job_sha256=digest(a.job / "job.json"), result_sha256=digest(result))
        with receipt.open("x", encoding="utf8") as f:
            f.write(encode(record))
    print(encode(dict(result=str(result), receipt=str(receipt))), end="")


def ingest(a):
    job = read_job(a.job)
    receipt = json.loads(a.result.with_suffix(".json").read_text(encoding="utf8"))
    require(receipt["schema"] == SCHEMA and receipt["job_sha256"] == digest(a.job / "job.json")
            and receipt["result_sha256"] == digest(a.result), "结果与任务或回执不匹配。")
    require(a.output.suffix.lower() == ".mp4", "输出应使用 .mp4。")
    new_path(a.output)
    validate(a.result, job)
    # Remux the original driver so the exported file does not depend on a returned audio track.
    with tempfile.TemporaryDirectory(dir=a.output.parent) as tmp:
        final = Path(tmp) / "dubbed.mp4"
        execute([*FF, *media(a.result), *media(a.job / AUDIO), "-map", "0:V:0", "-map", "1:a:0",
                 *CLEAN, "-c:v", "copy", "-c:a", "aac", "-b:a", "160k", "-movflags",
                 "+faststart", str(final)])
        validate(final, job)
        final.rename(a.output)
    print(encode(dict(output=str(a.output), duration=job["duration"], needs_visual_review=True)), end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("doctor", help="检查当前 Python、CUDA、权重与 FFmpeg")
    prep = commands.add_parser("prepare", help="生成可移交的本地任务目录")
    infer = commands.add_parser("run", help="在已配置的机器上运行官方 1.5 推理")
    take = commands.add_parser("import", help="校验结果及回执，接入驱动声音并导出")
    for command in (check, infer):
        command.add_argument("--repo", type=Path, default=os.getenv("MUSETALK_REPO", "MuseTalk"))
    for command in (prep, infer, take):
        command.add_argument("--job", type=Path, required=True)
    prep.add_argument("--authorized", action="store_true", help="确认已获视频、肖像和声音合成授权")
    prep.add_argument("--video", type=Path, required=True)
    prep.add_argument("--audio", type=Path, required=True)
    infer.add_argument("--dry-run", action="store_true", help="只检查任务并预览推理命令")
    infer.add_argument("--batch-size", type=int, default=4)
    infer.add_argument("--fp16", action="store_true")
    take.add_argument("--result", type=Path, required=True, help="与 result.json 同目录的 result.mp4")
    take.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if hasattr(args, "repo"):
        args.repo = args.repo.expanduser().resolve()
    if args.command == "doctor":
        print(encode(doctor(args.repo)), end="")
    else:
        {"prepare": prepare, "run": run, "import": ingest}[args.command](args)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, ZeroDivisionError, wave.Error, EOFError) as e:
        sys.exit(f"MuseTalk 1.5 · {e}")
