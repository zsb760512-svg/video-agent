#!/usr/bin/env python3
"""Detect quiet, static waits in screen recordings and render a reversible edit."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import quote

SCHEMA = "video-agent/screencut/1"
FPS = (24, 25, 30, 50, 60)
RATE = 48000
AUDIO, MOTION, MANUAL = 1, 2, 4
FF = ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-xerror"]
# Limit demuxer protocols to local files and pipes, including nested references.
LOCAL = ["-protocol_whitelist", "file,pipe"]


def run(cmd):
    p = subprocess.run(cmd, capture_output=True)
    if p.returncode:
        raise ValueError(p.stderr.decode("utf-8", "replace")[-2000:].strip() or "媒体处理失败")
    return p


def probe(path):
    if not path.is_file():
        raise ValueError(f"找不到本地文件 {path}")
    p = run(["ffprobe", "-v", "error", *LOCAL, "-show_streams", "-show_format",
             "-of", "json", str(path)])
    info = json.loads(p.stdout)
    fmt = info.get("format", {})
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"
              and not s.get("disposition", {}).get("attached_pic")), None)
    if not v:
        raise ValueError("没有可用视频轨。")
    audio = [s for s in streams if s.get("codec_type") == "audio"]
    # Recording tracks may start at different times or end on a held frame.
    start = float(fmt.get("start_time", 0))
    ends = [float(s.get("start_time", start)) - start + float(s["duration"])
            for s in [v, *audio] if s.get("duration") not in (None, "N/A")]
    duration = max(ends) if len(ends) == len(audio) + 1 else float(fmt.get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("无法读取有效时长，请先将录制流封装为带时长的本地视频。")
    rotation = next((d["rotation"] for d in v.get("side_data_list", []) if "rotation" in d),
                    v.get("tags", {}).get("rotate", 0))
    w, h = v["width"], v["height"]
    if int(float(rotation)) % 180 == 90:
        w, h = h, w
    return {"duration": duration, "video": v["index"], "width": w, "height": h,
            "audio": [a["index"] for a in audio], "streams": [v, *audio]}


def fingerprint(path):
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def source_args(source):
    return ["-copyts", "-start_at_zero", *LOCAL, "-i", str(source)]


def audio_normalized(frames, fps):
    samples = frames * (RATE // fps)
    return f"aresample={RATE}:async=1:first_pts=0,apad,atrim=end_sample={samples}"


def mark(mask, hz, start, end, flag):
    if end > start:
        for i in range(max(0, math.floor(start * hz)), min(len(mask), math.ceil(end * hz))):
            mask[i] |= flag


def audio_activity(source, track, mask, hz, db, frames, fps):
    af = audio_normalized(frames, fps) + f",silencedetect=n={db}dB:d=0.10"
    p = run([*FF, "-v", "info", *source_args(source), "-map", f"0:{track}",
             "-af", af, "-f", "null", "-"])
    events = re.findall(rb"^\[(?:Parsed_)?silencedetect[^\]]*\]\s+silence_(start|end):\s*"
                        rb"([0-9.+eE-]+)", p.stderr, re.M)
    begin = 0.0
    # No silence events means continuous audio. Fail conservatively on unknown logs.
    for kind, value in events:
        t = float(value)
        if kind == b"start":
            mark(mask, hz, begin, t, AUDIO)
        else:
            begin = t
    if not events or events[-1][0] == b"end":
        mark(mask, hz, begin, frames / fps, AUDIO)


def caret_shape(frame, count, width):
    """Accept only a small, solid, vertical strip in the thresholded difference."""
    if not 5 <= count <= 108:
        return None
    top, left = divmod(frame.find(b"\xff"), width)
    bottom, right = divmod(frame.rfind(b"\xff"), width)
    w, h = right - left + 1, bottom - top + 1
    if (1 <= w <= 3 and 5 <= h <= 36 and w * h == count
            and all(frame[y*width+left:y*width+right+1] == b"\xff" * w
                    for y in range(top, bottom+1))):
        return (left, top, w, h)
    return None


def suppress_blinks(events, hz):
    # Only consecutive, equally spaced events in exactly the same pixels qualify.
    # Keep each sequence's first and last transitions, plus all audio/keep flags.
    i = 0
    while i < len(events):
        j = i + 1
        while (events[i][1] and j < len(events) and events[j][1] == events[i][1]
               and 0.30 <= (events[j][0] - events[j-1][0]) / hz <= 0.75
               and abs((events[j][0] - events[j-1][0]) -
                       (events[i+1][0] - events[i][0])) <= 1):
            j += 1
        if j - i >= 6:
            yield from (events[k][0] for k in range(i + 1, j - 1))
        i = j


def video_activity(source, meta, mask, opts):
    width, height = meta["width"], meta["height"]
    k = min(1.0, opts.analysis_width / width, opts.analysis_width / height)
    w, h = max(1, round(width * k)), max(1, round(height * k))
    hz = opts.sample_fps
    filters = [f"fps={hz}:start_time=0", f"scale={w}:{h}:flags=area", "format=gray"]
    for x, y, rw, rh in opts.ignore:
        filters.append(f"drawbox=x={int(x*w)}:y={int(y*h)}:w={max(1,math.ceil(rw*w))}"
                       f":h={max(1,math.ceil(rh*h))}:color=black:t=fill")
    filters += ["tblend=all_mode=difference", f"lut=y='if(gte(val,{opts.pixel_delta}),255,0)'"]
    cmd = [*FF, "-v", "error", *source_args(source), "-map", f"0:{meta['video']}",
           "-vf", ",".join(filters), "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"]
    size = w * h
    reads = 0
    events = []
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=errors) as child:
        # The first output of tblend compares frames 0 and 1. Cover both sample bins.
        try:
            while True:
                frame = child.stdout.read(size)
                if not frame:
                    break
                if len(frame) != size:
                    raise ValueError("视频分析帧不完整，已停止。")
                count = frame.count(b"\xff")
                if count >= opts.motion_pixels:
                    shape = caret_shape(frame, count, w) if opts.ignore_caret else None
                    events.append((reads, shape))
                reads += 1
        except BaseException:
            child.kill()
            raise
        if child.wait():
            errors.seek(0)
            raise ValueError(errors.read().decode("utf-8", "replace")[-2000:] or "画面分析失败")
    if not reads and meta["duration"] > 1:
        raise ValueError("读取不到足够画面以判断变化，已停止。")
    skipped = set(suppress_blinks(events, hz)) if opts.ignore_caret else set()
    for n, _ in events:
        if n not in skipped:
            for j in (n, n + 1):
                if j < len(mask):
                    mask[j] |= MOTION
    return w, h, sorted(skipped)


def spans(values):
    i = 0
    while i < len(values):
        j = i + 1
        while j < len(values) and values[j] == values[i]:
            j += 1
        yield i, j, values[i]
        i = j


def build_segments(mask, frames, opts):
    hz, fps = opts.sample_fps, opts.fps
    margin = math.ceil(opts.padding * fps)
    minimum = math.ceil(opts.min_wait * hz)
    parts = []

    def append(start, end, speed):
        if end <= start:
            return
        region = mask[start * hz // fps: math.ceil(end * hz / fps)]
        parts.append(dict(id=len(parts) + 1, start_frame=start, end_frame=end, speed=speed,
                          detected_speed=speed, audio_bins=sum(bool(m & AUDIO) for m in region),
                          motion_bins=sum(bool(m & MOTION) for m in region),
                          protected_bins=sum(bool(m & MANUAL) for m in region)))

    cursor = 0
    idle = bytearray(not b for b in mask)
    for i, j, waiting in spans(idle):
        if not waiting or j - i < minimum:
            continue
        lo, hi = math.ceil(i * fps / hz), min(frames, j * fps // hz)
        if hi - lo < math.ceil(opts.min_wait * fps):
            continue
        begin, end = lo + margin, hi - margin
        if end - begin < max(2, opts.speed):
            continue
        append(cursor, begin, 1)
        append(begin, end, opts.speed)
        cursor = end
    append(cursor, frames, 1)
    return parts


def analyze(source, meta, opts):
    fps, hz = opts.fps, opts.sample_fps
    frames = max(1, round(meta["duration"] * fps))
    mask = bytearray(math.ceil(frames * hz / fps))
    for begin, end in opts.keep:
        if not (0 <= begin < end <= meta["duration"] + 1 / fps):
            raise ValueError(f"--keep {begin}:{end} 超出原片时长。")
        mark(mask, hz, begin, end, MANUAL)
    for track in meta["audio"]:
        audio_activity(source, track, mask, hz, opts.db, frames, fps)
    w, h, skipped = video_activity(source, meta, mask, opts)
    config = {key: getattr(opts, key) for key in ("db", "sample_fps", "motion_pixels",
              "pixel_delta", "min_wait", "padding", "speed", "keep", "ignore", "analysis_width", "ignore_caret")}
    return {"schema": SCHEMA, "sha256": fingerprint(source), "fps": fps,
            "source_frames": frames, "source_duration": meta["duration"],
            "dimensions": [meta["width"], meta["height"]], "analysis_dimensions": [w, h],
            "audio_tracks": len(meta["audio"]), "settings": config,
            "segments": build_segments(mask, frames, opts), "ignored_blink_bins": skipped,
            "activity": [[a, b, val] for a, b, val in spans(mask)]}


def finalize(plan, meta, restore):
    if plan["schema"] != SCHEMA or plan["fps"] not in FPS or type(plan["fps"]) is not int:
        raise ValueError("无法识别此剪辑清单或帧率。")
    fps = plan["fps"]
    total = max(1, round(meta["duration"] * fps))
    parts = plan["segments"]
    ids = {i for i, part in enumerate(parts, 1) if part["detected_speed"] > 1}
    selected = ids if restore == "all" else ({int(i) for i in restore.split(",")} if restore else set())
    if not selected.issubset(ids):
        raise ValueError(f"--restore 只能使用候选等待段编号 {sorted(ids)}。")
    start = out = 0
    for i, part in enumerate(parts, 1):
        end, speed = part["end_frame"], part["speed"]
        if (part["id"] != i or type(end) is not int or part["start_frame"] != start
                or not start < end <= total or type(speed) is not int or not 1 <= speed <= 32):
            raise ValueError(f"第 {i} 段边界或速度无效。")
        if speed > 1 and (i not in ids or any(part[k] for k in ("audio_bins", "motion_bins",
                                                                "protected_bins"))):
            raise ValueError("仅允许压缩无声且无操作的候选等待。")
        if i in selected:
            speed = part["speed"] = 1
        part["output_start_frame"] = out
        out += (end - start + speed - 1) // speed
        part["output_end_frame"] = out
        start = end
    if start != total or total != plan["source_frames"]:
        raise ValueError("清单未完整覆盖原片。")
    plan.update(output_frames=out, output_duration=round(out / fps, 6))


def selection(parts):
    """Balanced expression keeps FFmpeg's per-frame select cost logarithmic."""
    if not parts:
        return "1"
    mid = len(parts) // 2
    p = parts[mid]
    a, b, k = p["start_frame"], p["end_frame"], p["speed"]
    return (f"if(lt(n,{a}),{selection(parts[:mid])},"
            f"if(lt(n,{b}),not(mod(n-{a},{k})),{selection(parts[mid+1:])}))")


def render(source, meta, plan, output):
    fps, frames = plan["fps"], plan["source_frames"]
    expr = selection([p for p in plan["segments"] if p["speed"] > 1])
    # CFR and exact 48 kHz audio blocks share a frame number, even on VFR recordings.
    # Only the quiet middle of a wait skips blocks. No speed change on speech or actions.
    vf = (f"fps={fps}:start_time=0,tpad=stop_mode=clone:stop={frames},trim=end_frame={frames},"
          f"select='{expr}',settb=1/{fps},setpts=N,pad=ceil(iw/2)*2:ceil(ih/2)*2")
    af = (audio_normalized(frames, fps) + f",asetnsamples=n={RATE//fps}:p=1,"
          f"aselect='{expr}',asetpts=N/SR/TB")
    cmd = [*FF, "-v", "error", *source_args(source), "-map", f"0:{meta['video']}"]
    for idx in meta["audio"]:
        cmd += ["-map", f"0:{idx}"]
    cmd += ["-map_chapters", "-1", "-map_metadata", "-1", "-vf", vf,
            "-c:v", "libx264", "-preset", "fast", "-crf", "17", "-pix_fmt", "yuv420p"]
    if meta["audio"]:
        cmd += ["-af", af, "-c:a", "aac", "-b:a", "192k"]
    cmd += ["-movflags", "+faststart", "-n", str(output)]
    run(cmd)
    result = probe(output)
    actual = result["streams"]
    if (len(result["audio"]) != len(meta["audio"])
            or int(actual[0].get("nb_frames", -1)) != plan["output_frames"]
            or any(abs(float(s["duration"]) - plan["output_duration"]) > max(1/fps, 0.04)
                   for s in actual)):
        raise ValueError("输出帧数、音轨或同步时长校验失败。")
    plan["verified"] = {"frames": int(actual[0]["nb_frames"]),
                        "stream_seconds": [float(s["duration"]) for s in actual]}


def reason(p):
    if p["speed"] > 1:
        return "静音且画面稳定，候选等待"
    if p["detected_speed"] > 1:
        return "已恢复原速"
    flags = [name for key, name in (("audio_bins", "声音"), ("motion_bins", "画面变化"),
             ("protected_bins", "手动保护")) if p[key]]
    return "、".join(flags) or "短停顿或首尾缓冲"


def write_review(folder, source, plan, plan_only):
    plan["source"] = os.path.relpath(source, folder)
    plan["output"] = None if plan_only else "cut.mp4"
    with (folder / "timeline.csv").open("w", encoding="utf-8-sig", newline="") as f:
        csvout = csv.writer(f)
        csvout.writerow(["段号", "原片起秒", "原片止秒", "成片起秒", "成片止秒", "倍速", "依据"])
        for p in plan["segments"]:
            p["reason"] = reason(p)
            times = [f"{p[key] / plan['fps']:.4f}" for key in
                     ("start_frame", "end_frame", "output_start_frame", "output_end_frame")]
            csvout.writerow([p["id"], *times, p["speed"], p["reason"]])
    (folder / "edit.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", "utf-8")
    template = Path(__file__).resolve().parents[1] / "assets/review.html"
    data = {k: plan[k] for k in ["fps", "source_frames", "output_frames", "segments", "output"]}
    data.update(original=quote(plan["source"]), name=source.name)
    payload = json.dumps(data, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")
    (folder / "review.html").write_text(template.read_text("utf-8").replace("__PLAN__", payload), "utf-8")


def keep_range(text):
    try:
        a, b = map(float, text.split(":"))
    except ValueError:
        raise argparse.ArgumentTypeError("请用秒数，如 10:15.5")
    return a, b


def rect(text):
    try:
        x, y, w, h = map(float, text.split(","))
        if not (0 <= x < x+w <= 1 and 0 <= y < y+h <= 1):
            raise ValueError
    except ValueError:
        raise argparse.ArgumentTypeError("用归一化的 x,y,宽,高，例如 0.9,0,0.1,0.1")
    return x, y, w, h


def parse():
    parser = argparse.ArgumentParser(description="编程录屏自动剪辑。所有时间以原片秒数计。")
    sub = parser.add_subparsers(dest="action", required=True)
    edit = sub.add_parser("edit", help="分析并剪辑")
    edit.add_argument("input", type=Path)
    edit.add_argument("--plan-only", action="store_true", help="只分析，输出可复查清单")
    edit.add_argument("--keep", type=keep_range, action="append", default=[], help="保护原速区间，可重复，例如 3:14")
    edit.add_argument("--ignore", type=rect, action="append", default=[], help="分析时遮挡区域 x,y,w,h（0–1），可重复")
    edit.add_argument("--ignore-caret", action="store_true", help="忽略固定窄光标的规律闪烁，保留首尾变化")
    edit.add_argument("--min-wait", type=float, default=3.0, help="候选等待最短秒数，默认 3")
    edit.add_argument("--padding", type=float, default=0.5, help="等待两端各留的原速秒数，默认 0.5")
    edit.add_argument("--speed", type=int, default=6, help="等待段整数倍速，默认 6，范围 2–32")
    edit.add_argument("--db", type=float, default=-42.0, help="静音上限 dBFS，默认 -42")
    edit.add_argument("--motion-pixels", type=int, default=5, help="最小变化像素数，默认 5")
    edit.add_argument("--pixel-delta", type=int, default=14, help="灰度差阈值，默认 14")
    edit.add_argument("--analysis-width", type=int, default=960, help="分析帧长边上限，默认 960")
    edit.add_argument("--sample-fps", type=int, default=8, help="画面每秒采样数，默认 8")
    edit.add_argument("--fps", type=int, choices=FPS, default=30, help="成片帧率，默认 30")
    reedit = sub.add_parser("render", help="复用清单或恢复指定等待")
    reedit.add_argument("plan", type=Path)
    reedit.add_argument("--restore", default="", help="恢复原速的等待段编号，如 2,4 或 all")
    reedit.add_argument("--source", type=Path, help="原片移位时指定其新路径，会校验 SHA-256")
    for p in (edit, reedit):
        p.add_argument("--out", required=True, type=Path, help="新的输出目录")
    args = parser.parse_args()
    if args.action == "edit" and not (
            0.25 <= args.min_wait <= 86400 and 0 <= args.padding <= 86400
            and 2 <= args.speed <= 32 and -100 <= args.db < 0
            and 1 <= args.motion_pixels and 1 <= args.pixel_delta <= 255
            and 64 <= args.analysis_width <= 8192 and 1 <= args.sample_fps <= 120):
        parser.error("分析参数超出范围，请检查 --help。")
    return args


def main():
    args = parse()
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise ValueError("找不到 " + tool + "。请用 python3 video_agent.py doctor 检查。")
    dest = args.out.expanduser().resolve()
    if dest.exists():
        raise ValueError("输出目录已存在。请指定新目录，以免覆盖文件。")
    if args.action == "edit":
        source = args.input.expanduser().resolve()
        meta = probe(source)
        plan = analyze(source, meta, args)
        restore, plan_only = "", args.plan_only
    else:
        path = args.plan.expanduser().resolve()
        plan = json.loads(path.read_text("utf-8"))
        source = (args.source or path.parent / plan["source"]).expanduser().resolve()
        if fingerprint(source) != plan["sha256"]:
            raise ValueError("原片校验未通过。请使用 --source 指定正确的原片。")
        meta = probe(source)
        restore, plan_only = args.restore, False
        plan.pop("verified", None)
    finalize(plan, meta, restore)
    dest.parent.mkdir(parents=True, exist_ok=True)
    # Commit the whole directory only after a successful encode and validation.
    with tempfile.TemporaryDirectory(prefix=".screencut-", dir=dest.parent) as tmp:
        folder = Path(tmp)
        if not plan_only:
            render(source, meta, plan, folder / "cut.mp4")
        write_review(folder, source, plan, plan_only)
        if dest.exists():
            raise ValueError("输出目录被占用，请换一个新目录。")
        folder.rename(dest)
    print(json.dumps({"directory": str(dest), "input_seconds": round(meta["duration"], 4),
                      "output_seconds": plan["output_duration"], "movie": plan["output"],
                      "compressed_ids": [p["id"] for p in plan["segments"] if p["speed"] > 1]},
                     ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        sys.exit("剪辑失败：" + str(error))
