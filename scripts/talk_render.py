"""Render a frame-based talking-head edit locally, with identical sound on both copies."""
from array import array
from fractions import Fraction
from pathlib import Path
import glob
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unicodedata
import wave

if __package__:
    from . import screencut as sc
else:
    import screencut as sc


def ff(folder, *args, verbose=False):
    result = subprocess.run([*sc.FF, "-v", "info" if verbose else "error", "-n", *args],
                            cwd=folder, capture_output=True)
    log = result.stderr.decode("utf-8", "replace")
    if result.returncode:
        raise ValueError(log[-1800:] or "FFmpeg 合成失败。")
    if "failed to find any fallback with glyph" in log:
        raise ValueError("中文字体缺字，请安装完整的中文字体或调整字幕符号。")
    return log


def font(folder):
    # Some macOS CoreText providers return private fallback paths libass cannot read.
    candidates = [
        ("/System/Library/AssetsV2/com_apple_MobileAsset_Font*/*/AssetData/Lantinghei.ttc", "Lantinghei SC"),
        ("/System/Library/AssetsV2/com_apple_MobileAsset_Font*/*/AssetData/PingFang.ttc", "PingFang SC"),
        ("/System/Library/Fonts/PingFang.ttc", "PingFang SC"),
        ("/usr/share/fonts/*/noto/NotoSansCJK-Bold.ttc", "Noto Sans CJK SC"),
        ("C:/Windows/Fonts/msyhbd.ttc", "Microsoft YaHei"),
    ]
    (folder / "fonts").mkdir()
    for pattern, name in candidates:
        paths = glob.glob(pattern)
        if paths:
            src = Path(paths[0])
            dest = folder / "fonts" / src.name
            try:
                dest.symlink_to(src)
            except OSError:
                shutil.copyfile(src, dest)
            return name
    return "Noto Sans CJK SC"


def units(text):
    return sum(1 if unicodedata.east_asian_width(c) in "WF" else
               .34 if c == " " else .74 if c.isupper() else .59 for c in text)


def wrap(text, limit):
    if units(text) <= limit:
        return [text]
    # Balance the two lines while preferring punctuation and whole words.
    def cost(i):
        a, b = text[:i], text[i:]
        broken = (a[-1] + b[0]).isascii() and a[-1].isalnum() and b[0].isalnum()
        return (abs(units(a) - units(b)) + 9 * broken + 7 * (b[0] in "，。！？；、：,.!?")
                - 2 * (a[-1] in "，。！？；、：,.!? "))
    idx = min(range(1, len(text)), key=cost)
    return [text[:idx], text[idx:]]


def stamp(frame, fps):
    # Round down so the first eligible decoded frame sees the event.
    sec, cs = divmod(frame * 100 // fps, 100)
    return f"{sec//3600}:{sec//60%60:02}:{sec%60:02}.{cs:02}"


def captions(folder, cues, fps, count, w, h):
    # ASS uses its own virtual resolution, independent of the encoding dimensions.
    face = font(folder)
    x = 720 if w < h else 1280
    y = round(x * h / w)
    base = min(76 if w < h else 64, int(.078 * y))
    data = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {x}
PlayResY: {y}
WrapStyle: 2
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Voice,{face},{base},&H00FAFDFF,&H00FAFDFF,&H00191310,&H92000000,-1,0,0,0,100,100,0,0,1,4,3,5,20,20,20,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""
    end = 0
    for cue in cues:
        a, b = (round(cue[k] * fps) for k in ("start", "end"))
        text = " ".join(cue["text"].split())
        if not (end <= a < b <= count and 0 < len(text) <= 256):
            raise ValueError("字幕为空、过长、重叠或超出成片时间。")
        end = b
        lines = wrap(text, x * .98 / base * 1.27)
        size = min(base, int(x * .94 / max(map(units, lines))))
        if size < min(36, base * .55):
            raise ValueError("单条字幕太长，请拆分成较短的短句。")
        highlight = cue.get("highlight") or ""
        first = text.find(highlight) if highlight else -1
        chars = []
        for j, ch in enumerate(text):
            if j == len(lines[0]):
                chars.append(r"\N")
            if j == first:
                chars.append(r"{\c&H64DBFF&}")
            chars.append({"{": "｛", "}": "｝", "\\": "＼"}.get(ch, ch))
            if first >= 0 and j + 1 == first + len(highlight):
                chars.append(r"{\c&HFAFDFF&}")
        style = rf"{{\an5\pos({x//2},{round(y*.837)})\fs{size}\blur0.4}}"
        data += f"Dialogue: 0,{stamp(a,fps)},{stamp(b,fps)},Voice,,0,0,0,,{style}{''.join(chars)}\n"
    (folder / "titles.ass").write_text(data, encoding="utf-8-sig")
    return face


def voice(tmp, source, meta, ranges, fps, frames, gain=None):
    rate = sc.RATE
    block = rate // fps
    if meta["audio"]:
        ff(tmp, *sc.source_args(source), "-map", f"0:{meta['audio'][0]}", "-af",
           sc.audio_normalized(frames, fps), "-ac", "1", "-c:a", "pcm_s16le", "aligned.wav")
    else:
        ff(tmp, "-f", "lavfi", "-i", f"anullsrc=r={rate}:cl=mono", "-af",
           f"atrim=end_sample={frames*block}", "-c:a", "pcm_s16le", "aligned.wav")
    with wave.open(str(tmp/"aligned.wav"), "rb") as src, wave.open(str(tmp/"cut.wav"), "wb") as dst:
        dst.setparams(src.getparams())
        for i, (a, b) in enumerate(ranges):
            src.setpos(a * block)
            length = (b-a) * block
            fade_in = min(length//2, 7*rate//1000)
            fade_out = min(length//2, (32 if i+1 == len(ranges) else 10)*rate//1000)
            for start, stop in [(0, fade_in), (fade_in, length-fade_out), (length-fade_out, length)]:
                left = stop-start
                while left > 0:
                    chunk = src.readframes(min(left, rate))
                    if not chunk:
                        raise ValueError("同期声采样数不足。")
                    if start == 0 or stop == length:
                        samples = array("h", chunk)
                        if sys.byteorder != "little":
                            samples.byteswap()
                        for k in range(len(samples)):
                            idx = k if start == 0 else -1-k
                            samples[idx] = round(samples[idx] * (.5-.5*math.cos(math.pi*k/left)))
                        if sys.byteorder != "little":
                            samples.byteswap()
                        chunk = samples.tobytes()
                    dst.writeframesraw(chunk)
                    left -= len(chunk)//2
    if gain is None:
        log = ff(tmp, "-i", "cut.wav", "-af", "ebur128", "-f", "null", "-", verbose=True)
        loudness = float(re.findall(r"I:\s+(-?[0-9.]+) LUFS", log)[-1])
        gain = 0 if loudness < -55 else max(-12, min(15, -16.5-loudness))
    chain = (f"highpass=f=58,volume={gain:.2f}dB,"
             "alimiter=limit=0.80:attack=5:release=85:level=false:latency=1")
    ff(tmp, "-i", "cut.wav", "-af", chain, "-c:a", "pcm_s16le", "sync.wav")
    return round(gain, 2)


def first_shots(meta, ranges, portrait):
    """Freeze the first cut's crop rectangles in source frames, never edit order."""
    w, h = (meta[k] // 2 * 2 for k in ("width", "height"))
    shots = []
    for i, (a, b) in enumerate(ranges):
        scale = (.725, .668)[i % 2] if portrait else (1, .962)[i % 2]
        cw, ch = max(2, round(w * scale/2)*2), max(2, round(h * scale/2)*2)
        y = round(h * (.453-scale/2)) if portrait else (h-ch)//2
        shots.append([a, b, (w-cw)//2, max(0, y), cw, ch])
    return shots


def inherit_basis(plan, meta):
    """Upgrade a v1 rendered plan BEFORE replacing its ranges and verified fields."""
    report = plan.get("verified") or {}
    if "render_basis" not in plan and "gain_db" in report:
        plan["render_basis"] = dict(version=1, gain_db=report["gain_db"],
            shots=first_shots(meta, plan["ranges"], plan.get("portrait", False)))
    if "render_basis" not in plan:
        return  # No prior render. A plan-only draft acquires its anchor at first export.
    basis = plan["render_basis"]
    if not isinstance(basis, dict) or basis.get("version") != 1:
        raise ValueError("不支持的首版渲染参数")
    gain = basis.get("gain_db")
    if type(gain) not in (float, int) or not -12 <= gain <= 15:
        raise ValueError("首版音量增益无效")
    shots = basis.get("shots")
    if not isinstance(shots, list) or not shots:
        raise ValueError("缺少首版景别记录")
    prev = 0
    for shot in shots:
        if not isinstance(shot, list) or len(shot)!=6 or any(type(k) is not int for k in shot):
            raise ValueError("首版构图记录格式错误")
        a, b, x, y, cw, ch = shot
        if not (prev <= a < b <= plan["source_frames"] and x >= 0 and y >= 0 and
                cw >= 2 and ch >= 2 and cw%2 == ch%2 == 0 and
                x+cw <= meta["width"] and y+ch <= meta["height"]):
            raise ValueError("首版景别或源帧范围无效")
        prev = b


def camera_spans(shots, ranges, frames):
    """Intersect the current selection with an immutable source-clock camera path.

    Head/tail extensions inherit the nearest framing. A restored interior gap
    alone can move the camera. Even a partial restore uses the full gap clock.
    """
    path = []
    def hold(a, b, rect):
        if a >= b:
            return
        if path and path[-1][1] == a and path[-1][2] == rect and path[-1][3] is None:
            path[-1][1] = b
        else:
            path.append([a, b, rect, None])
    prev = 0
    last = shots[0][2:]
    for start, stop, *rect in shots:
        if start > prev and rect != last:
            path.append([prev, start, last, rect])
        else:
            hold(prev, start, last)
        hold(start, stop, rect)
        prev, last = stop, rect
    hold(prev, frames, last)
    j = 0
    for lo, hi in ranges:
        while j < len(path) and path[j][1] <= lo:
            j += 1
        i = j
        while i < len(path) and path[i][0] < hi:
            a, b, left, right = path[i]
            yield max(lo,a), min(hi,b), left, right, a, b
            i += 1


def reframe(span, w, h):
    lo, hi, left, right, a, b = span
    if right is None:
        x, y, cw, ch = left
        return f"crop={cw}:{ch}:{x}:{y}:exact=1,scale={w}:{h}:flags=lanczos"
    # perspective's 'on' starts at 1. Fixed end poses sit one frame outside
    # the gap. Match scale's pixel-centre convention, interpolate in subpixels.
    t = f"((1-cos(PI*(on+{lo-a})/{b-a+1}))/2)"
    def corners(rect):
        x, y, cw, ch = rect
        x += (cw/w-1)/2
        y += (ch/h-1)/2
        return (x, y, x+cw, y, x, y+ch, x+cw, y+ch)
    opts = []
    for key, p, q in zip(("x0","y0","x1","y1","x2","y2","x3","y3"), corners(left), corners(right)):
        opts.append(f"{key}='{p:.8f}+({q-p:.8f})*{t}'")
    return (f"crop={w}:{h}:0:0:exact=1,perspective=" + ":".join(opts)
            + ":sense=source:eval=frame:interpolation=cubic")



def shot_graph(meta, spans, fps, w, h, offset=0):
    # Using the global CFR clock before trimming preserves VFR frame selection.
    n = len(spans)
    frames = spans[-1][1]-offset
    graph = [f"[0:{meta['video']}]fps={fps}:start_time={offset/fps:.9f},tpad=stop_mode=clone:stop={frames},"
             f"trim=end_frame={frames},split={n}" + "".join(f"[s{i}]" for i in range(n))]
    for i, span in enumerate(spans):
        a, b = span[:2]
        graph.append(f"[s{i}]trim=start_frame={a-offset}:end_frame={b-offset},setpts=PTS-STARTPTS,"
                     + reframe(span, w, h) + f",setsar=1[v{i}]")
    graph.append("".join(f"[v{i}]" for i in range(n)) +
                 f"concat=n={n}:v=1:a=0,settb=1/{fps},setpts=N")
    return ";".join(graph)


def picture(tmp, meta, spans, fps, frames, portrait, has_text):
    w, h = (meta[k] // 2 * 2 for k in ("width", "height"))
    with (tmp/"shade.rgba").open("wb") as dest:
        for y in range(h):
            t = min(1, max(0, (y/h-.697)/.297))
            alpha = round((242 if portrait else 142)*t*t*(3-2*t))
            dest.write(bytes((10, 13, 19, alpha)) * w)
    graph = ["[0:v]" if not spans else shot_graph(meta, spans, fps, w, h)+","]
    graph[0] += ("eq=contrast=1.018:saturation=0.986:brightness=0.007,"
                 "unsharp=5:5:0.23:3:3:0.0[grade]")
    graph.append("[grade][1:v]overlay=eof_action=repeat:format=yuv420,format=yuv420p" +
                 (",split=2[clean][copy];[copy]ass=titles.ass:fontsdir=fonts[final]"
                  if has_text else "[clean]"))
    return w, h, ";".join(graph)


def batches(spans, fps):
    """Bound both graph fan-out and the distance decoded per seek."""
    group = []
    for a,b,*pose in spans:
        while a < b:
            if group and (len(group) >= 16 or a-group[0][0] >= fps*120):
                yield group
                group = []
            end = min(b, (group[0][0] if group else a) + fps*120)
            group.append((a, end, *pose))
            a = end
    if group:
        yield group


def long_picture(tmp, source, meta, spans, fps, w, h, outputs):
    """Feed contiguous raw frames to a single encoder. No per-part AAC padding,
    caption resets, repeated video compression or intermediate raw files."""
    encode = [*sc.FF, "-v", "info", "-n", "-f", "rawvideo", "-pixel_format", "yuv420p",
              "-video_size", f"{w}x{h}", "-framerate", str(fps), "-i", "pipe:0", *outputs]
    with tempfile.TemporaryFile(dir=tmp) as log:
        pipeline = subprocess.Popen(encode, cwd=tmp, stdin=subprocess.PIPE,
                                    stdout=subprocess.DEVNULL, stderr=log)
        try:
            for group in batches(spans, fps):
                # Seek to an earlier keyframe, retaining source timestamps. The fps
                # filter discards preroll and uses precisely the same global grid.
                offset = max(0, group[0][0]-fps)
                seek = ["-ss", f"{offset/fps:.9f}", "-noaccurate_seek"] if offset else []
                graph = shot_graph(meta, group, fps, w, h, offset)
                cmd = [*sc.FF, "-v", "error", "-copyts", "-start_at_zero", *seek, *sc.LOCAL,
                       "-threads", "2", "-i", str(source), "-filter_complex_threads", "2",
                       "-filter_complex", graph+"[out]", "-map", "[out]", "-an", "-threads", "1",
                       "-fps_mode", "passthrough", "-pix_fmt", "yuv420p", "-f", "rawvideo", "pipe:1"]
                p = subprocess.run(cmd, cwd=tmp, stdout=pipeline.stdin, stderr=subprocess.PIPE)
                if p.returncode:
                    if pipeline.poll() is not None:
                        break
                    raise ValueError("长片分段解码失败：" + p.stderr.decode("utf-8", "replace")[-900:])
            pipeline.stdin.close()
            status = pipeline.wait()
        finally:
            if pipeline.poll() is None:
                pipeline.kill()
                pipeline.wait()
            pipeline.stdin.close()
        log.seek(0)
        detail = log.read().decode("utf-8", "replace")
        if status or "failed to find any fallback with glyph" in detail:
            raise ValueError("长片编码或字幕字体检查失败：" + detail[-1200:])


def check_sound(tmp, file, ranges, fps):
    """Compare AAC against the timeline after decoding, one shot at a time."""
    decoded = file + ".wav"
    ff(tmp, "-i", file, "-map", "0:a:0", "-c:a", "pcm_s16le", decoded)
    scores = []
    with wave.open(str(tmp/"sync.wav"), "rb") as ref, wave.open(str(tmp/decoded), "rb") as dst:
        for a, b in ranges:
            left = (b-a)*(sc.RATE//fps)
            xx = yy = xy = 0
            while left:
                n = min(left, sc.RATE)
                x, y = (array("h", stream.readframes(n)) for stream in (ref, dst))
                if len(x) != n or len(y) != n:
                    raise ValueError("解码后的音频采样数不足。")
                if sys.byteorder != "little":
                    x.byteswap()
                    y.byteswap()
                for u, v in zip(x[::7], y[::7]):
                    xx += u*u
                    yy += v*v
                    xy += u*v
                left -= n
            # Ignore near-silence where correlation is not defined or meaningful.
            if xx > (b-a)*(sc.RATE//fps)/7 * 100**2:
                score = xy / math.sqrt(max(1, xx*yy))
                if score < .87:
                    raise ValueError(f"{file} 第 {a}–{b} 源帧的同期声波形校验失败。")
                scores.append(score)
    return round(min(scores), 5) if scores else None


def faststart(path):
    with path.open("rb") as stream:
        while True:
            head = stream.read(8)
            if len(head) != 8:
                return False
            size, tag = struct.unpack(">I4s", head)
            if tag in (b"moov", b"mdat"):
                return tag == b"moov"
            if size < 8:
                return False
            stream.seek(size-8, 1)


def verify(path, total, fps, w, h):
    sc.run([*sc.FF, "-v", "error", "-i", str(path), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"])
    streams = json.loads(sc.run(["ffprobe", "-v", "error", "-count_frames", "-show_streams",
                                 "-of", "json", str(path)]).stdout)["streams"]
    v, a = streams
    delta = abs(float(v["duration"]) - float(a["duration"]))
    if not (v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p"
            and (v["width"], v["height"]) == (w, h) and Fraction(v["avg_frame_rate"]) == fps
            and int(v["nb_read_frames"]) == total and a["codec_name"] == "aac"
            and a.get("profile") == "LC" and int(a["sample_rate"]) == sc.RATE
            and all(abs(float(s["start_time"])) < .001 and
                    abs(float(s["duration"])-total/fps) < .002 for s in streams) and faststart(path)):
        raise ValueError(f"{path.name} 帧数、编码、音画时长或 faststart 检查失败。")
    return dict(frames=total, fps=fps, width=w, height=h, duration=round(total/fps, 6),
                av_delta_ms=round(delta*1000, 3), faststart=True, video="H.264 yuv420p", audio="AAC-LC")


def render(source: Path, out: Path, plan: dict) -> dict:
    source, out = source.resolve(), out.resolve()
    names = ("clean.mp4", "final.mp4")
    if any(os.path.lexists(out/name) for name in names):
        raise ValueError("输出视频已存在，请新建目录。")
    meta = sc.probe(source)
    ranges, fps, cues = plan["ranges"], plan["fps"], plan.get("captions", [])
    if type(fps) is not int or fps not in sc.FPS or not ranges:
        raise ValueError("不支持的帧率或没有可渲染片段。")
    frames = max(1, round(meta["duration"]*fps))
    if any(type(a) is not int or type(b) is not int or not 0 <= a < b <= frames for a,b in ranges):
        raise ValueError("剪辑区间超出源文件范围。")
    total = sum(b-a for a,b in ranges)
    with tempfile.TemporaryDirectory(prefix=".voice-", dir=out) as tmpdir:
        tmp = Path(tmpdir)
        family = captions(tmp, cues, fps, total, meta["width"], meta["height"]) if cues else None
        portrait = plan.get("portrait", False)
        basis = plan.get("render_basis")
        gain = voice(tmp, source, meta, ranges, fps, frames, basis["gain_db"] if basis else None)
        if basis is None:
            basis = dict(version=1, gain_db=gain, shots=first_shots(meta, ranges, portrait))
            plan["render_basis"] = basis
        spans = list(camera_spans(basis["shots"], ranges, frames))
        if sum(b-a for a,b,*_ in spans) != total:
            raise ValueError("景别映射未覆盖全部源帧")
        batch = len(spans)>24 or frames>fps*120
        w, h, graph = picture(tmp, meta, None if batch else spans, fps, frames, portrait, bool(cues))
        opts = ["-map", "2:a", "-map_metadata", "-1", "-map_chapters", "-1", "-r", str(fps),
                "-c:v", "libx264", "-crf", "16", "-preset", "medium", "-pix_fmt", "yuv420p",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-c:a", "aac", "-profile:a", "aac_low", "-b:a", "160k", "-ar", str(sc.RATE),
                "-movflags", "+faststart"]
        outputs = ["-f", "rawvideo", "-pixel_format", "rgba",
           "-video_size", f"{w}x{h}", "-framerate", str(fps), "-i", "shade.rgba",
           "-i", "sync.wav", "-filter_complex_threads", "2", "-filter_complex", graph, "-map", "[clean]", *opts,
           "clean.mp4", *(["-map", "[final]", *opts, "final.mp4"] if cues else [])]
        if batch:
            long_picture(tmp, source, meta, spans, fps, w, h, outputs)
        else:
            ff(tmp, *sc.source_args(source), *outputs, verbose=True)
        if not cues:
            shutil.copyfile(tmp/names[0], tmp/names[1])
        report = {name: verify(tmp/name, total, fps, w, h) for name in names}
        for name in names:
            report[name]["min_audio_correlation"] = check_sound(tmp, name, ranges, fps)
        for name in names:
            with (tmp/name).open("rb") as src, (out/name).open("xb") as dst:
                shutil.copyfileobj(src, dst)
    return dict(files=report, frames=total, fps=fps, duration=round(total/fps, 6),
                font=family, captions=len(cues), gain_db=gain, original_sound=bool(meta["audio"]),
                transition_frames=[[a,b] for a,b,_,r,_,_ in spans if r is not None])
