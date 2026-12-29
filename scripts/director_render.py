"""Offline full-frame Canvas inserts. Model data cannot supply code, paths or FFmpeg expressions."""
from array import array
from fractions import Fraction
import glob
import hashlib
import json
import math
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile
import wave
import screencut as sc
import talk_render as speech

ROOT=Path(__file__).resolve().parents[1]
ART=ROOT/"assets/director"
FF=[*sc.FF,"-v","error","-y"]


def runtime():
    roots=[ROOT/".director"]
    if os.environ.get("VIDEO_AGENT_CANVAS"):
        roots.insert(0,Path(os.environ["VIDEO_AGENT_CANVAS"]).expanduser())
    env={key:os.environ[key] for key in ("HOME","PATH","SYSTEMROOT","TMPDIR","LANG","LC_ALL") if key in os.environ}
    env["NODE_PATH"]=os.pathsep.join(str(f/"node_modules") for f in roots)
    fonts=([os.environ["VIDEO_AGENT_FONT"]] if os.environ.get("VIDEO_AGENT_FONT") else [])+[
        "/System/Library/AssetsV2/com_apple_MobileAsset_Font*/*/AssetData/PingFang.ttc",
        "/System/Library/Fonts/PingFang.ttc","/usr/share/fonts/*/noto/NotoSansCJK-Bold.ttc","C:/Windows/Fonts/msyhbd.ttc"]
    for f in fonts:
        matched=glob.glob(f)
        if matched:
            env["VIDEO_AGENT_FONT"]=str(Path(matched[0]).resolve())
            break
    return env


def ready():
    try:
        p=sp.run(["node",str(ART/"frames.cjs"),"--check"],env=runtime(),capture_output=True,timeout=25)
        return p.returncode==0
    except (OSError,sp.TimeoutExpired):
        return False


def dump(file,data):
    file.write_text(json.dumps(data,ensure_ascii=False,indent=2,allow_nan=False)+"\n","utf8")


def run(cmd,folder=None):
    p=sp.run(cmd,cwd=folder,stdout=sp.PIPE,stderr=sp.PIPE)
    if p.returncode:
        raise ValueError(p.stderr.decode("utf8","replace")[-1100:] or "媒体处理失败")
    return p.stdout


def waveform(src,start,end,bins=98):
    pcm=run([*FF,*sc.LOCAL,"-ss",str(start),"-i",str(src),"-t",str(end-start),
             "-map","0:a:0","-ar","16000","-ac","1","-f","s16le","-"])
    a=array("h",pcm)
    if sys.byteorder!="little":
        a.byteswap()
    def rms(v):
        return math.sqrt(sum(x*x for x in v)/max(len(v),1))
    vals=[rms(a[i*len(a)//bins:(i+1)*len(a)//bins]) for i in range(bins)]
    # Look for quiet between two active syllables; contrast the same waveform.
    limits=range(bins*36//100,bins*77//100)
    def valley(i):
        side=min(max(vals[i-17:i-2]),max(vals[i+2:i+17]))
        return (sum(vals[i-1:i+2])+1)/(1+side)+.1*abs(i/bins-.52)
    gap=min(limits,key=valley)
    peak=max(limits,key=lambda i:vals[i]*(1-.32*abs(i/bins-.57)))
    mx=max(1,max(vals))
    return dict(wave=[round((v/mx)**.66,4) for v in vals],gap=gap,peak=peak,
                measured={"start":start,"end":end,"bins":bins,"metric":"RMS","rate":16000})


def prepare(folder,src,shot,fps,w,h,captions,demo=None):
    a,b=[round(shot[k]*fps) for k in ("start","end")]
    n=b-a
    if not (1<=n<=fps*45):
        raise ValueError("单镜长度须为 1 帧至 45 秒")
    cues=[]
    for cue in captions:
        lo=max(a,round(cue["start"]*fps))
        hi=min(b,round(cue["end"]*fps))
        if hi>lo:
            cues.append(dict(cue,start=(lo-a)/fps,end=(hi-a)/fps))
    d=dict(shot,width=w,height=h,frames=n,fps=fps,cues=cues,preview=[],strip=[],**waveform(src,a/fps,b/fps))
    if shot["kind"] in ("timeline","demo"):
        if demo:
            if sc.probe(demo)["duration"]<(n-1)/fps:raise ValueError("演示视频比镜头短")
            d["demo"]=True
        cmd=[*FF,*sc.LOCAL,"-ss",str(0 if demo else a/fps),"-i",str(demo or src),"-an","-frames:v",str(n),
             "-vf",f"fps={fps}:start_time=0,scale=640:640:force_original_aspect_ratio=decrease:force_divisible_by=2",
             "-q:v","3","-threads","2","f%05d.jpg"]
        run(cmd,folder)
        images=sorted(x.name for x in folder.glob("f*.jpg"))
        if not images:raise ValueError("未读到预览图")
        d["preview"]=images
        d["strip"]=[images[round(i*(len(images)-1)/7)] for i in range(8)]
    dump(folder/"scene.json",d)
    return d


def encode(folder,d):
    w,h,fps=d["width"],d["height"],d["fps"]
    filters="format=yuv420p,setsar=1"
    if d["cues"]:
        speech.captions(folder,d["cues"],fps,d["frames"],w,h)
        filters+=",ass=titles.ass:fontsdir=fonts"
    cmd=[*FF,"-f","rawvideo","-pix_fmt","rgba","-s",f"{w}x{h}","-framerate",str(fps),"-i","pipe:0",
         "-vf",filters,"-an","-c:v","libx264","-bf","0","-crf","14","-preset","veryfast","-threads","3",
         "-movflags","+faststart","-colorspace","bt709","-color_trc","bt709","-color_primaries","bt709","clip.mp4"]
    with tempfile.TemporaryFile() as log:
        p=sp.Popen(["node",str(ART/"frames.cjs"),str(folder.resolve())],stdout=sp.PIPE,stderr=log,env=runtime())
        try:
            proc=sp.run(cmd,stdin=p.stdout,stderr=log,cwd=folder)
            if proc.returncode:
                p.kill()
            p.stdout.close()
            if p.wait() or proc.returncode:
                log.seek(0)
                raise ValueError(log.read().decode("utf8","replace")[-1600:] or "动画渲染失败")
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
    if (folder/"fonts").exists():
        shutil.rmtree(folder/"fonts")
    return folder/"clip.mp4"


def assemble(dst,original,clips,fps,frames,w,h):
    """One sparse overlay track, fixed input count; copy source audio packets."""
    if not clips:
        meta=sc.probe(original)
        if w==meta["width"] and h==meta["height"]:
            shutil.copyfile(original,dst)
        else:
            run([*FF,*sc.LOCAL,"-i",str(original),"-vf",f"scale={w}:{h},setsar=1","-c:v","libx264","-pix_fmt","yuv420p","-c:a","copy","-movflags","+faststart",str(dst)])
        return
    with tempfile.TemporaryDirectory(dir=dst.parent,prefix=".join-") as tmp:
        tmp=Path(tmp)
        lines=["ffconcat version 1.0"]
        terms=[]
        for i,(a,b,path) in enumerate(clips):
            name=f"s{i:05d}.mp4"
            try:os.link(path,tmp/name)
            except OSError:shutil.copyfile(path,tmp/name)
            nxt=clips[i+1][0] if i+1<len(clips) else b
            lines.extend(["file "+name,f"duration {(nxt-a)/fps:.8f}"])
            terms.append(f"between(n,{a},{b-1})")
        (tmp/"list.ffconcat").write_text("\n".join(lines)+"\n","ascii")
        graph=f"[0:v]scale={w}:{h},setsar=1,settb=1/{fps},setpts=N[base];"
        graph+=f"[1:v]settb=1/{fps},setpts=PTS+{clips[0][0]}[animation];"
        graph+="[base][animation]overlay=eof_action=repeat:format=yuv420:enable='"+"+".join(terms)+"'[v]"

        cmd=[*FF,*sc.LOCAL,"-i",str(original.resolve()),"-protocol_whitelist","file","-f","concat","-safe","1","-i","list.ffconcat",
             "-filter_complex",graph,"-map","[v]","-map","0:a:0","-map_metadata","-1",
             "-c:v","libx264","-crf","15","-threads","4","-preset","fast","-r",str(fps),"-pix_fmt","yuv420p",
             "-colorspace","bt709","-color_trc","bt709","-color_primaries","bt709","-c:a","copy","-movflags","+faststart",str(dst.resolve())]
        run(cmd,tmp)
