"""Frame-safe, waveform-first decisions for speech; optional Silero and timestamped text."""
import array
from bisect import bisect_left, bisect_right
import json
import math
import os
from pathlib import Path
import re
import statistics
import subprocess
import sys
import wave

# Minimum pause, retained tail, retained lead, head, final release in seconds.
PROFILE = {"safe": (.82, .24, .18, .18, .32), "standard": (.48, .14, .11, .11, .20),
           "tight": (.36, .105, .085, .09, .16)}
HERE = Path(__file__).resolve().parent
HOMES = [HERE.parent/".asr"]
if os.getenv("VIDEO_AGENT_ASR_HOME"):
    HOMES = [Path(os.environ["VIDEO_AGENT_ASR_HOME"]).expanduser().resolve()]


def vad_install(model=None):
    if model:
        path = Path(model).expanduser().resolve()
    else:
        path = next((d/"silero_vad.onnx" for d in HOMES if (d/"silero_vad.onnx").is_file()), None)
    exe = next((p for d in HOMES for p in (d/".venv/bin/python", d/".venv/Scripts/python.exe")
                if p.is_file()), Path(sys.executable))
    return exe, path if path and path.is_file() else None


def silero(wav, path, gain):
    import numpy as np
    import sherpa_onnx as so
    c = so.VadModelConfig()
    m = c.silero_vad
    m.model = str(path)
    m.threshold = .52
    m.min_silence_duration = .19
    m.min_speech_duration = .075
    m.max_speech_duration = 30
    if not c.validate():
        raise ValueError("Silero 模型不可用")
    vad = so.VoiceActivityDetector(c, buffer_size_in_seconds=64)
    spans = []

    def collect():
        while not vad.empty():
            item = vad.front
            spans.append((round(item.start/16000, 4), round((item.start+len(item.samples))/16000, 4)))
            vad.pop()

    with wave.open(str(wav)) as f:
        while True:
            raw = f.readframes(512)
            if not raw:
                break
            x = np.frombuffer(raw, "<i2").astype(np.float32) * (gain/32768)
            vad.accept_waveform(np.clip(x, -1, 1))
            collect()
    vad.flush()
    collect()
    return spans


def db_levels(wav):
    """10 ms RMS. No Python audio package is required in fallback mode."""
    with wave.open(str(wav)) as f:
        if (f.getnchannels(), f.getframerate(), f.getsampwidth()) != (1, 16000, 2):
            raise ValueError("分析音频须为 16 kHz 单声道 PCM16")
        values = []
        while True:
            raw = f.readframes(16000 * 10)
            if not raw:
                return values
            x = array.array("h", raw)
            if sys.byteorder != "little":
                x.byteswap()
            for i in range(0, len(x), 160):
                q = x[i:i+160]
                values.append(10*math.log10(max(1e-11, sum(v*v for v in q)/(len(q)*32768**2))))


def pct(xs, k):
    return xs[int((len(xs)-1)*k)]


def merge(spans, gap):
    out = []
    for a, b in sorted(spans):
        if b <= a:
            continue
        if out and a <= out[-1][1]+gap+1e-6:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def energy(level):
    if not level:
        return [], -110, -110
    order = sorted(level)
    floor, peak = pct(order, .12), pct(order, .94)
    # Do not let sparse speech disappear into long digital silence.
    peak = max(peak, pct(order, .999)-6, max(order)-14)
    if peak < -84:
        return [], floor, peak
    weak, active = [], []
    for i in range(0, len(level), 500):
        window = sorted(level[max(0, i-900):i+1400])
        noise = min(pct(window, .15), floor+10)
        voice = min(peak+8, max(peak-12, pct(window, .95)))
        hi = min(voice-5, max(noise+9, voice-20))
        lo = min(hi-1.8, max(noise+3, hi-6))
        for db in level[i:i+500]:
            weak.append(db >= lo)
            active.append(db >= hi)
    spans, i = [], 0
    while i < len(level):
        if not weak[i]:
            i += 1
            continue
        j = i+1
        while j < len(level) and weak[j]:
            j += 1
        if sum(active[i:j]) >= 3:
            spans.append([i/100, j/100])
        i = j
    return merge(spans, .09), floor, peak


def listen(wav, vad_mode="auto", model=None):
    levels = db_levels(wav)
    spans, floor, peak = energy(levels)
    evidence = {"floor_db": round(floor, 1), "voice_db": round(peak, 1),
                "energy": spans, "vad": None, "warnings": []}
    exe, path = vad_install(model)
    if vad_mode != "off" and path:
        try:
            gain = min(24, max(1, 10**((-19-peak)/20)))
            p = subprocess.run([str(exe), "-B", __file__, str(wav), str(path), str(gain)],
                               capture_output=True, text=True, check=True)
            evidence["vad"] = json.loads(p.stdout)
        except (ValueError, OSError, subprocess.CalledProcessError):
            evidence["warnings"].append("Silero 未成功加载，退回自适应音量分析")
    if vad_mode == "required" and evidence["vad"] is None:
        raise ValueError("需要可用的 Silero 模型及 sherpa-onnx，请检查 doctor。")
    vad = evidence["vad"] or []
    # Energy catches consonants and tails. VAD can recover a quiet utterance
    # entirely below the energy threshold, but its built-in hangover is not a cut.
    additions = []
    starts = [a for a,b in spans]
    for a,b in vad:
        j = bisect_left(starts, b)
        if not j or spans[j-1][1] <= a:
            additions.append([a,b])
    evidence["regions"] = merge(spans + additions, .09)
    return evidence


def transcript(path, duration):
    """Input timestamps are always relative to the original playback timeline."""
    if path.suffix.lower() == ".srt":
        src = path.read_text(encoding="utf-8-sig").strip()
        rows = []
        def seconds(t):
            h,m,s = t.replace(",",".").split(":")
            return int(h)*3600+int(m)*60+float(s)
        for block in re.split(r"\n\s*\n", src):
            m = re.fullmatch(r"(?:\d+\s+)?([\d:.,]+)\s*-->\s*([\d:.,]+)\s*\n(.+)", block.strip(), re.S)
            if not m:
                raise ValueError("无法解析 SRT 时间码")
            rows.append({"start":seconds(m[1]), "end":seconds(m[2]), "text":m[3]})
        obj = {"segments":rows}
    else:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(obj, list):
            obj = {"segments":obj}
        if "segments" not in obj and "words" in obj:
            obj["segments"] = [{"words":obj["words"]}]
    rows, last = [], -1
    for s in obj["segments"]:
        for token in s.get("words") or [s]:
            t = " ".join(str(token.get("text", token.get("word",""))).split())
            if not t:
                continue
            a, b = float(token["start"]), float(token["end"])
            c = token.get("confidence", token.get("probability"))
            if c is not None:
                c = float(c)
                if not 0 <= c <= 1:
                    raise ValueError("置信度须为 0 至 1")
            if not 0 <= a < b <= duration+.10 or a < last or a >= duration:
                raise ValueError(f"时间戳无效或超出原片时长 {a}–{b}")
            last = a
            rows.append(dict(start=a, end=min(b,duration), text=t, confidence=c,
                             granular=bool(s.get("words")), highlight=token.get("highlight", "")))
    return rows


def compact(t):
    return re.sub(r"[^\w\u3400-\u9fff]", "", t).lower()


def join_text(tokens):
    s = ""
    for item in tokens:
        t = item["text"]
        if s and s[-1].isascii() and t[0].isascii() and s[-1].isalnum() and t[0].isalnum():
            if not (t.isupper() and s[-1].isupper() and len(t) <= 3):
                s += " "
        s += t
    return s.strip()


def associate(evidence, tokens, engine):
    regs = [dict(a=a, b=b, tokens=[]) for a,b in evidence["regions"]]
    starts = [r["a"] for r in regs]
    shift = 0
    if "sensevoice" in engine.lower() and regs:
        pos = [w["start"] for w in tokens]
        deltas = []
        for i,a in enumerate(starts):
            if i and a-regs[i-1]["b"] < .22:
                continue
            j = bisect_left(pos, a-.35)
            if j < len(pos) and abs(pos[j]-a)<.35:
                deltas.append(a-pos[j])
        if len(deltas) >= 3:
            shift = max(-.15, min(.22, statistics.median(deltas)))
    evidence["alignment_shift"] = round(shift,3)
    for t in tokens:
        mid = t["start"] + shift + .035 if t["granular"] else (t["start"]+t["end"])/2
        i = bisect_right(starts, mid)
        if not regs:
            break
        idx = min(range(max(0,i-1),min(len(regs),i+1)),
                  key=lambda k:max(0, regs[k]["a"]-mid, mid-regs[k]["b"]))
        r = regs[idx]
        if max(r["a"]-mid,mid-r["b"]) > .34:
            t["unmatched"] = True
            continue
        t["region"] = idx
        t["anchor"] = round(max(r["a"], min(r["b"]-.01,t["start"]+shift)), 4)
        r["tokens"].append(t)
    for r in regs:
        r["text"] = join_text(r["tokens"])
        r["key"] = compact(r["text"])
    return regs


VOCAL = re.compile(r"[呃嗯额啊唔哎噢哦诶欸]+")
LINK = re.compile(r"(?:就是|那个|这个|然后|所以|怎么说呢|我想想|我想一下|我想一想|让我想想|那个啥|怎么讲呢)+")
DISFLUENT = re.compile(r"(?:呃|额|唔){1,4}")


def semantics(regs, policy):
    """Return isolated utterances, never free-text substring deletions."""
    events = {}
    i = 0
    while i < len(regs):
        r = regs[i]
        key = r["key"]
        if not key:
            i += 1
            continue
        j = i
        kind, confidence, auto, why = "review", "low", False, ""
        if VOCAL.fullmatch(key):
            # Require opening and closing vocalizations, a thinking/repair marker
            # and clear pauses on both sides. A standalone reply stays untouched.
            inner = ""
            for k in range(i+1, min(i+7,len(regs)-1)):
                item = regs[k]["key"]
                if regs[k]["a"]-regs[k-1]["b"]>1.35 or not item:
                    break
                if VOCAL.fullmatch(item) and inner:
                    if (i>0 and r["a"]-regs[i-1]["b"]>=.20 and regs[k+1]["a"]-regs[k]["b"]>=.20
                            and regs[k]["b"]-r["a"]<=7 and len(inner)>=5
                            and re.search(r"想|怎么|那个啥",inner) and re.search(r"然后|就是|那个|这个|所以",inner)):
                        j = k
                        kind,confidence,auto = "filler","medium",policy!="safe"
                        why="两侧独立语气音夹着思考停顿，前后均有明确断口"
                    break
                if not LINK.fullmatch(item):
                    break
                inner += item
            if not why:
                clear = (0<i<len(regs)-1 and r["a"]-regs[i-1]["b"]>=.20 and
                         regs[i+1]["a"]-r["b"]>=.20 and r["b"]-r["a"]<=1.6)
                if clear and DISFLUENT.fullmatch(key):
                    kind, confidence, auto, why = "filler","high",policy!="safe","独立填充音，两侧有停顿"
                else:
                    why = "独立语气音可能是回应或强调，默认保留"
        elif LINK.fullmatch(key):
            why = "连接词或思考用语可能有实际含义，默认保留"
        elif i+1<len(regs) and len(key)>=2 and regs[i+1]["a"]-r["b"]<=1.5:
            q = regs[i+1]["key"]
            if q.startswith(key):
                exact = q==key and len(q)>=6
                kind, confidence, auto = "retake", "medium" if exact else "low", exact and policy=="tight"
                why = "后一句完整重复，可能是重录" if exact else "下句重复开头，可能是修正或强调"
        if why:
            words = [t for p in regs[i:j+1] for t in p["tokens"]]
            if kind == "retake":
                words.extend(regs[i+1]["tokens"])
            if any(t["confidence"] is not None and t["confidence"] < .72 for t in words):
                confidence,auto,why = "low",False,why+"；识别可信度较低"
            events[i] = j,kind,confidence,auto,why
        i=j+1
    return events


def decide(evidence, tokens, engine, duration, fps, policy="standard", keep=()):
    n = max(1,round(duration*fps))
    regs = associate(evidence,tokens,engine)
    if not regs:
        evidence["warnings"].append("没有可靠发声区间，原片全长保留")
        return []
    minimum, tail, lead, head, release = PROFILE[policy]
    if not tokens and evidence.get("vad") is None:
        minimum,tail,lead = max(minimum,.59),max(.19,tail),max(.16,lead)
    if not tokens and evidence.get("vad")==[]:
        evidence["warnings"].append("未检测到语音，不按背景声切片")
        return []
    if not tokens and evidence["voice_db"]-evidence["floor_db"]<6:
        evidence["warnings"].append("音量缺少足够动态范围，保留原片")
        return []
    ev = semantics(regs,policy)
    result = []
    ends = {p[0] for p in ev.values()}
    def emit(a,b,kind,why,confidence,remove,idx,end=None):
        x,y = max(0,math.ceil(a*fps-1e-7)), min(n,math.floor(b*fps+1e-7))
        if y-x<max(2,round(.08*fps)):
            return
        last = idx if end is None else end
        content = join_text([t for r in regs[idx:last+1] for t in r["tokens"]]) if end is not None else ""
        context = " / ".join(p["text"] for p in regs[max(0,idx-1):last+2] if p["text"])[:140]
        locked = any(x/fps<hi and y/fps>lo for lo,hi in keep)
        if kind in ("pause","edge"):
            # Missing energy in the middle of a timed word must never erase it.
            conflicted = any((t.get("unmatched") and x/fps<t["end"] and y/fps>t["start"]) or
                             ((not t["granular"] or "sensevoice" not in engine.lower()) and x/fps<t["end"]-.03 and y/fps>t["start"]+.03)
                             for t in tokens_near(x/fps,y/fps))
            if conflicted:
                confidence,remove,why = "low",False,"与转写区间重叠，需要听审"
        if locked:
            why,remove = "用户指定保留区间",False
        result.append(dict(id=len(result)+1,start=round(x/fps,6),end=round(y/fps,6),
                           kind=kind,reason=why,confidence=confidence,remove=remove,
                           default_remove=remove,locked=locked,text=content or context,context=context))
    ts = [t["start"] for t in tokens]
    def tokens_near(a,b):
        return tokens[max(0,bisect_left(ts,a)-2):bisect_right(ts,b)]
    # Give pause candidates to neighboring vocal events, never overlapping decisions.
    if regs[0]["a"] > head+.12:
        emit(0,regs[0]["a"]-head,"edge","开场静音，首字前保留起音余量","high",True,0)
    i = 0
    while i<len(regs):
        r = regs[i]
        if i in ev:
            j,kind,conf,auto,why=ev[i]
            before = regs[i-1]["b"] if i else 0
            after = regs[j+1]["a"] if j+1<len(regs) else n/fps
            left = r["a"]-before
            right = after-regs[j]["b"]
            x = before+min(tail,left*.55)
            y = after-min(lead,right*.48)
            if i==0:
                x=max(x,r["a"]-min(.04,left*.35))
            elif i-1 in ends and result:
                x=round(result[-1]["end"]*fps)/fps
            if j==len(regs)-1:
                y=min(y,regs[j]["b"]+min(.04,right*.35))
            if result and result[-1]["end"]>x:
                x=round(result[-1]["end"]*fps)/fps
            if i==0 or j==len(regs)-1 or min(left,right)<.09:
                auto=False
            emit(x,y,kind,why,conf,auto,i,j)
            i=j+1
        else:
            if i+1<len(regs) and i+1 not in ev:
                nxt=regs[i+1]["a"]
                gap=nxt-r["b"]
                if gap>=minimum-1e-6:
                    # Very short right-hand particles often close the sentence.
                    keep_more = i+2==len(regs) and len(regs[i+1]["key"])<=2 and gap<.65
                    emit(r["b"]+tail,nxt-lead,"pause",
                         "句末短语前的语气停顿" if keep_more else "超过节奏阈值的停顿，两端保留呼吸",
                         "medium" if keep_more else "high",not keep_more or policy=="tight",i+1)
            i+=1
    if duration-regs[-1]["b"] > release+.12:
        emit(regs[-1]["b"]+release,n/fps,"edge","收尾静音，完整保留尾字和自然收音","high",True,len(regs)-1)
    evidence["utterances"]=[{"start":r["a"],"end":r["b"],"text":r["text"]} for r in regs]
    return result


if __name__=="__main__":
    print(json.dumps(silero(sys.argv[1],sys.argv[2],float(sys.argv[3]))))
