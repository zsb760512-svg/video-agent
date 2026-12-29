#!/usr/bin/env python3
"""Reversible, local talking-head editor. All editable coordinates are source-relative."""
import argparse
from bisect import bisect_right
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

import screencut as sc
import talk_analysis as ta
import talk_render as renderer

SCHEMA = "video-agent/talk/1"
HERE = Path(__file__).resolve().parent


def dump(p, obj):
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)+"\n", "utf-8")


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def ranges(plan):
    f, n = plan["fps"], plan["source_frames"]
    cursor = 0
    parts = []
    prev = 0
    for i, d in enumerate(plan["decisions"], 1):
        a, b = (round(d[t]*f) for t in ("start", "end"))
        if d["id"] != i or not prev <= a < b <= n or type(d["remove"]) is not bool:
            raise ValueError(f"第 {i} 项决策边界有误")
        prev = b
        if d["remove"]:
            if d["locked"]:
                raise ValueError(f"第 {i} 项受手动保护")
            if cursor < a:
                parts.append([cursor,a])
            cursor = b
    if cursor < n:
        parts.append([cursor,n])
    if not parts or sum(b-a for a,b in parts) < min(n,round(.30*f)):
        raise ValueError("可保留的内容不足，请恢复至少一段原话。")
    return parts


def phrases(words):
    """Find balanced breaks without breaking a Latin acronym or trailing particle."""
    if len(words)>100:
        # Limit recursion for fast continuous speech without acoustic gaps.
        return [s for n in range(0,len(words),80) for s in phrases(words[n:n+80])]
    if len(words)<2 or (len(ta.join_text(words))<=11 and words[-1]["anchor"]-words[0]["anchor"]<3.45):
        return [words]
    def score(i):
        a = ta.join_text(words[:i])
        b = ta.join_text(words[i:])
        gap = words[i]["anchor"]-words[i-1]["anchor"]
        return (abs(len(a)-8)+max(0,4-len(b))*3-4*min(.45,gap)
                -6*bool(re.search(r"[。！？；，,.!?]$",a))
                -3*bool(re.match(r"而且|但是|因为|可是|如果|所以|然后|不过|比如|还是|现在|要|也|怎么|什么|啥|那就",b))
                +5*bool(re.search(r"[的和与把是就又不很在了跟给也]$",a))
                +7*bool(re.match(r"[的呢吗吧啊了嘛着]|[，。、！？]",b))
                +9*(a[-1].isascii() and b[0].isascii()))
    i = min(range(1,min(len(words),13)),key=score)
    return [words[:i]] + phrases(words[i:])


def title_source(evidence, words, fps):
    # Keep all source cues, including rejected takes, so undo also restores captions.
    rows = []
    groups = {}
    for w in words:
        if "region" not in w or not w["granular"]:
            rows.append({k:w[k] for k in ("start","end","text","highlight")})
        else:
            groups.setdefault(w["region"],[]).append(w)
    for k,g in groups.items():
        a,b = evidence["regions"][k]
        lines=phrases(g)
        for i,line in enumerate(lines):
            text = ta.join_text(line)
            start = max(0,a-.065) if not i else line[0]["anchor"]-.065
            end = lines[i+1][0]["anchor"]-.065 if i+1<len(lines) else b+.14
            accent = next(iter(re.findall(r"[A-Z]{2,8}|\d+(?:\.\d+)?%?",text)), "")
            rows.append(dict(start=round(start,4),end=round(end,4),text=text,highlight=accent))
    rows.sort(key=lambda r:r["start"])
    for i,r in enumerate(rows[:-1]):
        nxt = rows[i+1]["start"]
        if nxt-r["end"]<.18:
            r["end"]=nxt
    return rows


def retime(titles, parts, fps):
    # A cue crossing a removed pause is emitted once over the remaining time.
    starts = [a for a,b in parts]
    prefix = [0]
    for a,b in parts:
        prefix.append(prefix[-1]+b-a)
    def locate(t):
        n = round(t*fps)
        i = bisect_right(starts,n)-1
        return 0 if i<0 else prefix[i]+min(n,parts[i][1])-parts[i][0]
    cues = []
    for row in titles:
        a,b = locate(row["start"]),locate(row["end"])
        if b-a<2 and prefix[-1]>2:
            continue
        if b<=a:
            continue
        if cues:
            prev = cues[-1]
            end = round(prev["end"]*fps)
            if end>a:
                raise ValueError("字幕区间重叠，请检查时间戳")
            if a-end<=round(.15*fps):
                prev["end"]=round(a/fps,6)
        cues.append(dict(start=round(a/fps,6), end=round(b/fps,6), text=row["text"],
                         highlight=row.get("highlight","")))
    if cues:
        if cues[0]["start"]<.22:
            cues[0]["start"]=0
        if prefix[-1]/fps-cues[-1]["end"]<.23:
            cues[-1]["end"]=round(prefix[-1]/fps,6)
    return cues


def srt(rows):
    def stamp(t):
        h,t=divmod(round(t*1000),3600000)
        m,t=divmod(t,60000)
        s,ms=divmod(t,1000)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"
    return "\n".join(f"{i}\n{stamp(r['start'])} --> {stamp(r['end'])}\n{r['text']}\n"
                     for i,r in enumerate(rows,1))


def voice_analysis(source,meta,args,tmp):
    fps = args.fps
    seconds = meta["duration"]
    frames = max(1,round(seconds*fps))
    duration = frames/fps
    if any(not 0<=a<b<=seconds+1/fps for a,b in args.keep):
        raise ValueError("--keep 必须是原片范围内的秒数")
    wav = tmp/"aligned.wav"
    asr = tmp/"recognition.json"
    engine = "none"
    words = []
    if meta["audio"]:
        af = f"aresample=16000:async=1:first_pts=0,apad,atrim=end_sample={round(duration*16000)}"
        sc.run([*sc.FF,"-v","error",*sc.source_args(source),"-map",f"0:{meta['audio'][0]}",
                "-af",af,"-ac","1","-c:a","pcm_s16le",str(wav)])
        evidence=ta.listen(wav,args.vad,args.vad_model)
    else:
        evidence=dict(regions=[],vad=None,energy=[],warnings=["无音轨，保留原片并导出静音音轨"])
    if args.transcript:
        words=ta.transcript(args.transcript, duration)
        engine="input/"+args.transcript.suffix.lower().lstrip(".")
    elif args.asr!="off" and meta["audio"] and evidence["regions"]:
        cmd=[sys.executable,"-B",str(HERE/"local_asr.py"),"transcribe",str(wav),"--output",str(asr)]
        if args.model:
            cmd+=["--model",str(args.model)]
        p=subprocess.run(cmd,capture_output=True,text=True)
        if p.returncode:
            if args.asr=="required" or args.model:
                raise ValueError(p.stderr[-1200:] or "本地转写失败")
            evidence["warnings"].append("本地转写不可用，仅做保守停顿剪辑。可用 --transcript 导入原片 SRT/JSON。")
        else:
            engine=read(asr)["engine"]
            words=ta.transcript(asr,duration)
    if not words:
        evidence["warnings"].append("没有可用文字，两个视频均不烧录字幕")
    if len(meta["audio"])>1:
        evidence["warnings"].append("只选用第一条音轨，导出单声道")
    decisions=ta.decide(evidence,words,engine,duration,fps,args.profile,args.keep)
    titles=title_source(evidence,words,fps)
    portrait=args.framing=="portrait" or (args.framing=="auto" and meta["height"]>=1.4*meta["width"])
    identity=hashlib.sha256(json.dumps(decisions,ensure_ascii=True,sort_keys=True).encode()).hexdigest()
    return dict(schema=SCHEMA,sha256=sc.fingerprint(source),decision_set=identity,engine=engine,
                profile=args.profile,duration=round(seconds,6),fps=fps,source_frames=frames,
                audio_start=float(meta["streams"][1].get("start_time",0)) if meta["audio"] else None,
                portrait=portrait,keep=args.keep,decisions=decisions,evidence=evidence,
                tokens=words,titles=titles,proofread=False,preview=bool(args.preview))


def update(plan, args):
    decisions=plan["decisions"]
    if args.decisions:
        new=read(args.decisions)
        if new["sha256"]!=plan["sha256"] or new.get("decision_set")!=plan["decision_set"]:
            raise ValueError("修改清单不属于当前原片或分析版本")
        patch=new["decisions"]
        if len(patch)!=len(decisions):
            raise ValueError("修改清单项目数量不匹配")
        for d,r in zip(decisions,patch):
            if d["id"]!=r["id"] or type(r["remove"]) is not bool:
                raise ValueError("段号或操作不匹配")
            d["remove"]=r["remove"]
    if args.restore:
        ids=set(range(1,len(decisions)+1)) if args.restore=="all" else {int(j) for j in args.restore.split(",")}
        if not ids.issubset(set(range(1,len(decisions)+1))):
            raise ValueError("找不到需要恢复的编号")
        for d in decisions:
            if d["id"] in ids:
                d["remove"]=False
    for phrase in args.restore_text:
        term=ta.compact(phrase)
        hits=[d for d in decisions if d["remove"] and term and term in ta.compact(d["text"])]
        semantic=[d for d in hits if d["kind"] in ("review","filler","retake")]
        hits=semantic or hits
        if len(hits)!=1:
            raise ValueError(f"无法唯一定位原话 {phrase!r}，候选编号 {[d['id'] for d in hits]}。请核对清单按编号恢复。")
        hits[0]["remove"]=False
    if args.titles:
        # Corrections use original timestamps; they never enter the speech detector.
        rows=ta.transcript(args.titles,plan["source_frames"]/plan["fps"])
        if not rows:
            raise ValueError("校正字幕为空")
        plan["titles"]=[{k:w[k] for k in ("start","end","text","highlight")} for w in rows]
        plan["proofread"]=True
    if args.preview or args.plan_only:
        plan["preview"]=args.preview


def proxy(source,folder,meta,plan):
    cmd=[*sc.FF,"-v","error",*sc.source_args(source),"-map",f"0:{meta['video']}"]
    if meta["audio"]:
        cmd+=["-map",f"0:{meta['audio'][0]}","-af",sc.audio_normalized(plan["source_frames"],plan["fps"]),
              "-c:a","aac","-ar","48000","-ac","1","-b:a","112k"]
    fps=plan["fps"]
    vf=f"fps={fps}:start_time=0,tpad=stop_mode=clone:stop={plan['source_frames']},trim=end_frame={plan['source_frames']}"
    vf+=",scale=w=640:h=720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
    cmd+=["-map_metadata","-1","-map_chapters","-1","-vf",vf,"-c:v","libx264","-crf","22",
          "-preset","veryfast","-pix_fmt","yuv420p","-movflags","+faststart",str(folder/"source-preview.mp4")]
    sc.run(cmd)
    plan["source"]="source-preview.mp4"


def write_review(folder,plan):
    with (folder/"timeline.csv").open("w",encoding="utf-8-sig",newline="") as f:
        out=csv.writer(f)
        out.writerow(["编号","原片起秒","原片止秒","自动判定","当前操作","置信度","依据","原话或上下文"])
        for d in plan["decisions"]:
            t=d["text"]
            if t.startswith(("=","+","-","@")):
                t="'"+t
            out.writerow([d["id"],d["start"],d["end"],"删除" if d["default_remove"] else "保留",
                          "删除" if d["remove"] else "保留",d["confidence"],d["reason"],t])
    dump(folder/"plan.json",plan)
    dump(folder/"transcript.json",{"engine":plan["engine"],"words":plan["tokens"]})
    dump(folder/"source-titles.json",plan["titles"])
    if plan["captions"]:
        (folder/"final.srt").write_text(srt(plan["captions"]),"utf-8-sig")
    template = (HERE.parent/"assets/talk_review.html").read_text("utf-8")
    public = {k:v for k,v in plan.items() if k not in ("evidence","tokens","titles","verified","render_basis")}
    safe=json.dumps(public,ensure_ascii=True).replace("<","\\u003c").replace(">","\\u003e")
    (folder/"review.html").write_text(template.replace("__PLAN__",safe),"utf-8")


def parse():
    parser=argparse.ArgumentParser(description="本地口播精剪")
    sub=parser.add_subparsers(dest="cmd",required=True)
    p=sub.add_parser("talk",help="按声音和语意自动剪辑口播")
    p.add_argument("input",type=Path)
    p.add_argument("--profile",choices=ta.PROFILE,default="standard",help="保守 safe、标准 standard、紧凑 tight")
    p.add_argument("--asr",choices=("auto","required","off"),default="auto",help="本地中文识别")
    p.add_argument("--model",type=Path,help="SenseVoice 模型文件或目录")
    p.add_argument("--vad",choices=("auto","required","off"),default="auto",help="本地人声检测")
    p.add_argument("--vad-model",type=Path)
    p.add_argument("--transcript",type=Path,help="原片时间轴的 SRT 或 JSON，优先于 ASR")
    p.add_argument("--keep",type=sc.keep_range,action="append",default=[],help="手动保护原片秒数，例如 3:6.5")
    p.add_argument("--fps",type=int,choices=sc.FPS,default=25)
    p.add_argument("--framing",choices=("auto","portrait","original"),default="auto",help="竖屏上半身特写或保留全幅构图")
    r=sub.add_parser("talk-render",help="应用审片页决策或恢复原话")
    r.add_argument("plan",type=Path)
    r.add_argument("--source",type=Path,help="原片被移动后指定新位置")
    r.add_argument("--decisions",type=Path,help="审片页保存的决策 JSON")
    r.add_argument("--restore",help="恢复指定编号，例如 2,3 或 all")
    r.add_argument("--restore-text",action="append",default=[],help="恢复唯一匹配的原话，可重复")
    r.add_argument("--titles",type=Path,help="校正后的原片时间轴字幕 JSON 或 SRT，仅改字幕")
    for x in (p,r):
        x.add_argument("--out",type=Path,required=True,help="新建目录，保留已有版本")
        x.add_argument("--plan-only",action="store_true",help="只分析和输出清单")
        x.add_argument("--preview",action="store_true",help="额外创建含被删内容的 H.264 原片预览供本机审片")
    return parser.parse_args()


def main():
    args=parse()
    out=args.out.expanduser().resolve()
    if os.path.lexists(out):
        raise ValueError("输出目录已存在，请选新目录")
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".talk-") as tmp:
        tmp=Path(tmp)
        folder=tmp/"delivery"
        folder.mkdir()
        if args.cmd=="talk":
            source=args.input.expanduser().resolve()
            meta=sc.probe(source)
            plan=voice_analysis(source,meta,args,tmp)
        else:
            plan=read(args.plan)
            if plan["schema"]!=SCHEMA or plan["fps"] not in sc.FPS:
                raise ValueError("剪辑清单版本或帧率错误")
            source=(args.source or args.plan.parent/plan["input"]).expanduser().resolve()
            if sc.fingerprint(source)!=plan["sha256"]:
                raise ValueError("原片内容与清单不匹配")
            meta=sc.probe(source)
            if max(1,round(meta["duration"]*plan["fps"]))!=plan["source_frames"]:
                raise ValueError("原片时间基准不匹配")
            renderer.inherit_basis(plan,meta)
            update(plan,args)
        plan["source"]=plan["input"]=Path(os.path.relpath(source,out)).as_posix()
        plan["ranges"]=ranges(plan)
        plan["output_duration"]=round(sum(b-a for a,b in plan["ranges"])/plan["fps"],6)
        plan["captions"]=retime(plan["titles"],plan["ranges"],plan["fps"])
        plan["output"]=plan["clean"]=None
        plan.pop("verified",None)
        if not args.plan_only:
            plan["verified"]=renderer.render(source,folder,plan)
            plan["clean"]="clean.mp4"
            plan["output"]="final.mp4" if plan["captions"] else "clean.mp4"
        if plan.get("preview"):
            proxy(source,folder,meta,plan)
        write_review(folder,plan)
        if out.exists():
            raise ValueError("输出目录已被使用")
        folder.rename(out)
    print(json.dumps(dict(directory=str(out),movie=plan["output"],engine=plan["engine"],
        vad="Silero" if plan["evidence"].get("vad") is not None else "energy",
        input_seconds=plan["duration"],output_seconds=plan["output_duration"],
        removed=[d["id"] for d in plan["decisions"] if d["remove"]],
        captions=len(plan["captions"]),warnings=plan["evidence"]["warnings"]),ensure_ascii=False,indent=2))


if __name__=="__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, IndexError, subprocess.SubprocessError) as ex:
        sys.exit(f"口播剪辑失败 · {ex}")
