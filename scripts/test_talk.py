#!/usr/bin/env python3
"""Offline regression for talk mode. Test patterns, seeded noise and fixture text only."""
from array import array
import json
import math
from pathlib import Path
import random
import sys
import tempfile
import wave

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import video_agent
from scripts import screencut, talk_analysis as analysis
from scripts.selftest import CLI, FF, command, load, require

FPS, DURATION = 25, 7.4
BURSTS = [(.64, 1.48), (1.80, 2.68), (4.8, 5.6), (5.84, 6.76)]


def noise(path, level, bed=0, bursts=BURSTS):
    """Identical, non-tonal noise envelopes across gains. Time grid is 10 ms."""
    rand = random.Random(13)
    pcm = array("h")
    for i in range(round(DURATION * 100)):
        peak = level if any(a <= i/100 < b for a, b in bursts) else bed
        pcm.extend(round(rand.uniform(-peak, peak)) for _ in range(160))
    if sys.byteorder != "little":
        pcm.byteswap()
    with wave.open(str(path), "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        wav.writeframes(pcm.tobytes())


def detect(path, policy="standard", keep=()):
    evidence = analysis.listen(path, vad_mode="off")
    require(evidence["vad"] is None, "意外调用了外部模型")
    return analysis.decide(evidence, [], "off", DURATION, FPS, policy, keep)


def check_pauses(rows):
    removed = [r for r in rows if r["remove"]]
    pauses = [r for r in removed if r["kind"] == "pause"]
    require(len(pauses) == 1 and pauses[0]["start"] >= 2.76 and pauses[0]["end"] <= 4.72
            and pauses[0]["end"] - pauses[0]["start"] > 1.3, "应只压缩长等待，保留两个短停顿")
    require(all(r["end"] <= a or r["start"] >= b for r in removed for a, b in BURSTS),
            "误剪了有效信号")
    return pauses[0]


def check_waveform(base):
    wav = base / "signal.wav"
    for level, bed in [(0, 0), (500, 500)]:
        noise(wav, level, bed)
        require(not any(r["remove"] for r in detect(wav)), "全静音或均匀底噪不可自动删除")
    cuts = []
    for level, bed in [(90, 0), (30000, 0), (6000, 320)]:
        noise(wav, level, bed)
        rows = detect(wav)
        check_pauses(rows)
        cuts.append([(r["start"], r["end"]) for r in rows if r["remove"]])
    require(cuts[0] == cuts[1] == cuts[2], "固定包络在增益或底噪变化后剪点漂移")
    protected = detect(wav, keep=[(3.2, 3.6)])
    require(any(r["locked"] and not r["remove"] and r["start"] < 3.6 and r["end"] > 3.2
                for r in protected), "手动保护区间未生效")
    print("通过 · 音量变化、稳定底噪、全静音、短停顿、长等待、手动保护。")


def check_semantics(base):
    path = base / "词级文本.json"
    zones = [(.24, .92), (1.32, 1.96), (2.32, 3.08), (3.48, 4.16)]

    def decide(left, right, profile="standard", score=1, next_score=1, keep=()):
        words = [dict(start=a, end=b, text=t, confidence=c)
                 for (a, b), t, c in zip(zones, ("先建目录", left, right, "关闭窗口"),
                                         (1, score, next_score, 1))]
        path.write_text(json.dumps({"words": words}), "utf-8")
        tokens = analysis.transcript(path, 4.6)
        return analysis.decide({"regions": zones, "warnings": []}, tokens, "manual",
                               4.6, FPS, profile, keep)

    def hit(rows, index=1):
        a, b = zones[index]
        return [r for r in rows if r["remove"] and r["start"] < b and r["end"] > a]

    repeated = "请保留导出记录"
    require(any(r["kind"] == "retake" and not r["remove"] for r in decide(repeated, repeated)),
            "普通模式下重说应交给用户复查")
    tight = decide(repeated, repeated, "tight")
    require(len(hit(tight)) == 1 and not hit(tight, 2), "紧凑模式应仅删除首个完整重复")
    require(not hit(decide(repeated, repeated, "tight", next_score=.25)), "低可信度重说不能自动剪")
    require(not hit(decide("导出", "导出失败", "tight")), "局部重复不能当成完整重说")
    require(not hit(decide("然后", "所以", "tight")) and not hit(decide("嗯", "已经保存")),
            "连接词及独立回应可能有实际含义")
    require(not hit(decide("这个文件夹", "然后打开它", "tight")), "不可对句中子串做机械删除")
    require(hit(decide("呃", "再做备份")), "应识别两侧有明确停顿的独立填充音")
    for opts in ({"profile": "safe"}, {"score": .2}, {"keep": [(1.4, 1.5)]}):
        require(not hit(decide("呃", "再做备份", **opts)), "安全模式、低置信度或保护区中不应删词")
    words = [dict(start=.3, end=2.1, text="占位词"), dict(start=2.55, end=3., text="终点")]
    for key in ("segments", "words"):
        path.write_text(json.dumps({key: words}), "utf-8")
        tokens = analysis.transcript(path, 3.5)
        rows = analysis.decide({"regions": [[.2, .8], [2.5, 3.1]], "warnings": []},
                               tokens, "manual", 3.5, FPS)
        require(not any(r["remove"] and r["start"] < 2.1 and r["end"] > .3 for r in rows),
                f"跨越低能量区的手工 {key} 时间戳未受保护")
    path.write_text(json.dumps({"words": words[::-1]}), "utf-8")
    try:
        analysis.transcript(path, 3.5)
    except ValueError:
        pass
    else:
        raise ValueError("时间戳逆序的词级文本应拒绝导入")
    print("通过 · 完整重说、局部修正、连接词、回应、填充音、低置信度及手工时间戳保护。")


def check_files(folder, plan):
    expected = sum(b-a for a, b in plan["ranges"])
    for name in ("final.mp4", "clean.mp4"):
        data = json.loads(command(["ffprobe", "-v", "error", "-count_frames", "-show_streams",
                                   "-of", "json", folder/name]))
        v, a = data["streams"]
        require(v["codec_name"] == "h264" and v["pix_fmt"] == "yuv420p"
                and int(v["nb_read_frames"]) == expected and a["codec_name"] == "aac"
                and a["profile"] == "LC" and abs(float(a["duration"])-expected/plan["fps"]) < .002,
                f"{name} 帧数、编码或音画同步错误")
    return expected


def check_cli(base):
    no_audio = base / "动画 无音轨.mp4"
    source = base / "动画 #音轨.mp4"
    command([*FF, "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={FPS}:d={DURATION}",
             "-an", "-c:v", "libx264", "-preset", "ultrafast", no_audio])
    command([*FF, "-i", no_audio, "-i", base/"signal.wav", "-c:v", "copy", "-c:a", "aac", source])

    def run(video, dst, *flags):
        command([*CLI, "talk", video, "--out", dst, "--asr", "off", "--vad", "off", *flags])
        require((dst/"review.html").stat().st_size > 100, "缺少复查页面")
        return load(dst/"plan.json")

    silent = run(no_audio, base/"无声", "--plan-only")
    require(silent["ranges"] == [[0, round(DURATION*silent["fps"])]], "无音轨动态画面被误删")
    require(not (base/"无声/final.mp4").exists(), "仅分析时意外渲染了视频")
    check_pauses(run(source, base/"波形", "--plan-only")["decisions"])

    srt = base / "时间轴.srt"
    def stamp(sec):
        return f"00:00:{sec:06.3f}".replace(".", ",")
    labels = ["Input", "Check", "Save", "Done"]
    srt.write_text("\n\n".join(f"{i}\n{stamp(a)} --> {stamp(b)}\n{text}"
                               for i, ((a,b), text) in enumerate(zip(BURSTS, labels), 1)),
                   encoding="utf-8-sig")
    folder, back = base/"成片", base/"撤回"
    first = run(source, folder, "--transcript", srt, "--profile", "standard")
    pause = check_pauses(first["decisions"])
    frames = check_files(folder, first)
    def subtitle_band(name):
        return screencut.run([*FF, "-i", folder/name, "-an", "-vf",
                              "crop=iw:ih/4:0:3*ih/4", "-pix_fmt", "gray",
                              "-f", "rawvideo", "-"]).stdout
    changed = sum(abs(u-v) > 80 for u, v in zip(subtitle_band("final.mp4"),
                                               subtitle_band("clean.mp4")))
    require(changed > frames*10, "解码后底部未检测到烧录字幕")
    command([*CLI, "talk-render", folder/"plan.json", "--restore", str(pause["id"]), "--out", back])
    revised = load(back/"plan.json")
    old = {r["id"] for r in first["decisions"] if r["remove"]}
    new = {r["id"] for r in revised["decisions"] if r["remove"]}
    require(len(old) > 1 and new == old - {pause["id"]}, "撤销一个剪点不应改变其他决定")
    require(check_files(back, revised) - frames == round((pause["end"]-pause["start"])*first["fps"]),
            "恢复的实际帧数不等于被移除的区间")
    require(load(folder/"plan.json") == first, "回滚修改了原清单")
    print("通过 · 动态画面、无音轨、手工 SRT、双版本导出、单项撤回和原清单保护。")

    labels = ["打开文件", "呃", "重新命名", "保存副本"]
    rows = [dict(start=a, end=b, text=text) for (a, b), text in zip(BURSTS, labels)]
    manual = base / "附带文本.json"
    manual.write_text(json.dumps({"segments": rows}), "utf-8")
    opts = ["--transcript", manual, "--plan-only"]
    draft = run(source, base/"初稿", *opts)
    require([c["text"] for c in draft["captions"]] == [labels[i] for i in (0, 2, 3)],
            "独立填充音的字幕未同步移除")
    reedit = [*CLI, "talk-render", base/"初稿/plan.json", "--plan-only"]
    command([*reedit, "--restore-text", labels[1], "--out", base/"恢复填充音"])
    restored = load(base/"恢复填充音/plan.json")
    require([c["text"] for c in restored["captions"]] == labels, "恢复原话后字幕未一同恢复")
    command([*reedit, "--source", no_audio, "--out", base/"错配"], fail=True)
    locked = run(source, base/"保护", *opts, "--keep", "1.88:2.12")
    changes = [dict(id=r["id"], remove=r["remove"] or r["locked"]) for r in locked["decisions"]]
    require(any(r["locked"] and not r["remove"] for r in locked["decisions"]), "未找到保护项")
    patch = base / "冲突修改.json"
    patch.write_text(json.dumps(dict(sha256=locked["sha256"], decision_set=locked["decision_set"],
                                     decisions=changes)), "utf-8")
    command([*CLI, "talk-render", base/"保护/plan.json", "--decisions", patch,
             "--out", base/"冲突", "--plan-only"], fail=True)
    require(not (base/"错配").exists() and not (base/"冲突").exists(), "失败任务留下了半成品")
    print("通过 · 手工 JSON、按原话恢复字幕、拒绝错配原片与强删受保护内容。")


def retained_frames(folder, plan):
    """Index both picture and audio by source frame, independent of restored duration."""
    cmd = [*FF, "-i", folder/"clean.mp4"]
    raw = screencut.run([*cmd, "-an", "-vf", "scale=144:256:flags=area", "-pix_fmt",
                         "gray", "-f", "rawvideo", "-"]).stdout
    audio = array("h", screencut.run([*cmd, "-vn", "-ac", "1", "-ar", "8000",
                                       "-f", "s16le", "-"]).stdout)
    if sys.byteorder != "little":
        audio.byteswap()
    ids = [i for a,b in plan["ranges"] for i in range(a,b)]
    size, block = 144*256, 8000 // plan["fps"]
    require(len(raw) == len(ids)*size, "修订片解码帧数异常")
    pictures = {i: raw[k*size:(k+1)*size] for k,i in enumerate(ids)}
    # Measure inside a retained burst, away from AAC or fade boundaries.
    power = sum(v*v for k,i in enumerate(ids) if 2.84 <= i/plan["fps"] < 3.2
                for v in audio[k*block:(k+1)*block])
    require(power > 0, "保留段缺少测试音频")
    return pictures, 10 * math.log10(power)


def check_revisions(base):
    # A fixed white bar in the moving pattern makes zoom measurable without
    # knowing the renderer's crop factors. Restoring a loud filler changes LUFS.
    bursts = [(.4, 1.), (1.36, 2.08), (2.6, 3.4), (4.52, 5.4), (5.7, 6.84)]
    noise(base/"levels.wav", 6000, 320, bursts)
    pattern = (f"testsrc2=s=288x512:r={FPS}:d={DURATION},"
               "drawbox=x=0:y=192:w=288:h=84:color=black:t=fill,"
               "drawbox=x=60:y=192:w=168:h=84:color=white:t=fill")
    movie, words, folder = base/"framing.mp4", base/"framing.json", base/"首版"
    command([*FF, "-f", "lavfi", "-i", pattern, "-i", base/"levels.wav",
             "-af", "volume=3:enable='between(t,1.15,2.29)'",
             "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", movie])
    rows = [dict(start=a, end=b, text=t) for (a,b),t in zip(bursts, ["A","呃","B","C","D"])]
    words.write_text(json.dumps(rows), "utf-8")
    command([*CLI, "talk", movie, "--out", folder, "--asr", "off", "--vad", "off",
             "--transcript", words, "--fps", str(FPS), "--framing", "portrait"])
    first = load(folder/"plan.json")
    removed = {d["kind"]: d for d in first["decisions"] if d["remove"]}
    require(len(first["ranges"]) == 3 and {"filler", "pause"} <= removed.keys(),
            "测试片应形成三个独立镜头")
    reference, level = retained_frames(folder, first)
    # Simulate an older delivery without any stored framing basis. Preserve the
    # original relative media path by saving the legacy plan in the same folder.
    previous = folder/"legacy.json"
    previous.write_text(json.dumps({k:v for k,v in first.items() if k != "render_basis"}), "utf-8")
    for kind, count in (("filler", 2), ("pause", 1)):
        change, dst = removed[kind], base/("恢复-" + kind)
        command([*CLI, "talk-render", previous, "--restore", str(change["id"]), "--out", dst])
        previous = dst/"plan.json"
        plan = load(previous)
        require(len(plan["ranges"]) == count, "恢复后保留区间应合并")
        pics, measured = retained_frames(dst, plan)
        require(reference.keys() <= pics.keys(), "恢复意外丢失原先保留的帧")
        # Compare decoded luma, tolerating small losses from independent encodes.
        worst = max(sum(abs(a-b) for a,b in zip(frame[::9], pics[i][::9])) / len(frame[::9])
                    for i,frame in reference.items())
        gain = first["verified"]["gain_db"]
        require(worst < 3, f"恢复 {kind} 后原镜头景别变化，最大帧平均亮度差 {worst:.2f}")
        require(plan["verified"]["gain_db"] == gain and abs(measured-level) < .35,
                f"恢复 {kind} 后首版增益漂移，实测差值 {measured-level:+.2f} dB")
        left, right = [round(change[k]*FPS) for k in ("start", "end")]
        require(all(i in pics for i in range(left-1, right+1)), "恢复区间缺帧")
        widths = [sum(v > 128 for v in pics[i][128*144:129*144]) for i in range(left-1, right+1)]
        travel = abs(widths[-1]-widths[0])
        steps = [abs(a-b) for a,b in zip(widths, widths[1:])]
        require(travel >= 5 and max(steps) <= .5*travel and sum(steps) <= travel+4
                and len(set(widths)) >= 4, f"恢复 {kind} 的镜头缺少连续过渡")
        # Preserve each source frame's first appearance across future restores.
        reference = {**pics, **reference}
    print("通过 · 旧清单连续两次恢复，保留源帧景别、过渡平滑度与实际增益。")


def test_offline(tmp_path):
    video_agent.configure_path()
    check_waveform(tmp_path)
    check_semantics(tmp_path)
    check_cli(tmp_path)
    check_revisions(tmp_path)


def main():
    with tempfile.TemporaryDirectory(prefix="talk_check_") as temp:
        test_offline(Path(temp))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError) as exc:
        sys.exit(f"口播自检失败 · {exc}")
