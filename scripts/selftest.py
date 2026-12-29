#!/usr/bin/env python3
"""Recheck the supplied synthetic fixture and local interfaces, without an AI model."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
CLI = [sys.executable, "-B", str(ROOT / "video_agent.py")]
DEMO = ROOT / "demo"
FF = ["ffmpeg", "-nostdin", "-v", "error", "-n"]


def command(args, fail=False):
    result = subprocess.run(args, capture_output=True, text=True)
    if (result.returncode == 0) == fail:
        raise RuntimeError(f"结果不符 {args}\n{result.stderr[-800:]}")
    return result.stdout


def require(value, message):
    if not value:
        raise ValueError(message)


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def test_edit(base):
    ref = load(DEMO / "truth.json")
    dest = base / "剪辑"
    command([*CLI, "edit", DEMO / ref["source"], "--out", dest])
    plan = load(dest / "edit.json")
    fps = plan["fps"]
    waits = [s for s in plan["segments"] if s["speed"] > 1]
    require(len(waits) == 1, "应当只找到一处等待")
    begin, end = (waits[0][k] / fps for k in ("start_frame", "end_frame"))
    require(end - begin >= 4, "未有效压缩等待")
    for event in ref["events"]:
        if event["keep"]:
            require(end <= event["start"] or begin >= event["end"], "误压了声音或无声操作")
    require(plan["verified"]["frames"] == plan["output_frames"] < ref["frames"], "成片帧数异常")
    require(len(plan["verified"]["stream_seconds"]) == 2, "缺少音轨")
    command([*CLI, "render", dest / "edit.json", "--restore", "all", "--out", base / "恢复"])
    restored = load(base / "恢复/edit.json")
    require(restored["verified"]["frames"] == ref["frames"], "恢复原速失败")
    print(f"通过 · 仅加速 {begin:.2f}–{end:.2f} 秒，导出 {plan['output_duration']:.2f} 秒，已复原。")
    project = base / "代码工程"
    command([*CLI, "hyperframes", dest / "cut.mp4", "--project", project,
             "--code", DEMO / "example.py", "--highlight", "3"])
    require((project / "assets/edit.mp4").read_bytes() == (dest / "cut.mp4").read_bytes(),
            "工程视频与剪辑版本不一致")
    require((project / "index.html").is_file(), "缺少工程页面")
    print("通过 · 生成 HyperFrames 工程，本次自检不执行浏览器渲染。")


def test_transfer(base):
    # Only disposable test patterns and noise below. This test never calls inference.
    muse = [*CLI, "musetalk"]
    video, still, wav = base / "图形.mp4", base / "静帧.mp4", base / "noise.wav"
    for src, dest in (("testsrc2", video), ("color", still)):
        command([*FF, "-f", "lavfi", "-i", f"{src}=size=320x180:rate=25:d=2",
                 "-c:v", "libx264", dest])
    command([*FF, "-f", "lavfi", "-i", "anoisesrc=d=1.6:a=0.03:r=48000", wav])
    job = base / "任务"
    args = [*muse, "prepare", "--job", job, "--audio", wav, "--video"]
    command([*args, video], fail=True)
    command([*args, still, "--authorized"], fail=True)
    command([*args, video, "--authorized"])
    dry = json.loads(command([sys.executable, "-B", job / "musetalk.py", "run",
                              "--job", job, "--dry-run"]))
    require(not dry["inference_run"] and "scripts.inference" in dry["argv"]
            and "v15" in dry["argv"], "任务预览参数错误")
    # A synthetic return fixture tests the importer only. Discard it at test exit.
    mp4 = base / "mock.mp4"
    command([*FF, "-i", job / "source.mp4", "-i", job / "driver.wav",
             "-c:v", "copy", "-c:a", "aac", mp4])
    def sha(path):
        return hashlib.sha256(path.read_bytes()).hexdigest()
    receipt = {"schema": load(job / "job.json")["schema"], "job_sha256": sha(job / "job.json"),
               "result_sha256": sha(mp4)}
    mp4.with_suffix(".json").write_text(json.dumps(receipt), encoding="utf8")
    ingest = [*muse, "import", "--job", job, "--result", mp4, "--output"]
    command([*ingest, base / "verified.mp4"])
    receipt["job_sha256"] = "wrong"
    mp4.with_suffix(".json").write_text(json.dumps(receipt), encoding="utf8")
    command([*ingest, base / "wrong.mp4"], fail=True)
    print("通过 · 非人物任务打包、命令预览、模拟回执导入，拒绝无授权、静帧和错配回执。未运行口型模型。")


def main():
    with tempfile.TemporaryDirectory(prefix="video_agent_check_") as temp:
        test_edit(Path(temp))
        test_transfer(Path(temp))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"自检失败 · {exc}")
