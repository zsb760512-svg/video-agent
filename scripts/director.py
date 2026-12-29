"""Standalone, offline-by-default B-roll director. Timecodes are on the edited timeline."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import tempfile

import director_api as api
import director_plan as planner
import director_render as render
import director_review as review
import screencut as sc

ROOT=render.ROOT
ART=render.ART
dump=render.dump
NAMES={"diagram":"动态图解","cut":"波形剪点","timeline":"剪辑时间线","compare":"对照","steps":"流程",
       "number":"数据","cause":"因果","demo":"演示回看"}


def read(file):
    return json.loads(file.read_text(encoding="utf-8-sig"))


def digest(obj):
    return hashlib.sha256(json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def setup(args):
    base=ROOT/".director"
    if base.exists() or base.is_symlink():
        raise ValueError("技能已存在 .director，请检查 director-doctor 或另设 VIDEO_AGENT_CANVAS")
    with tempfile.TemporaryDirectory(dir=ROOT,prefix=".canvas-") as td:
        temp=Path(td)
        stage=temp/"runtime"
        stage.mkdir()
        if args.from_modules:
            src=args.from_modules.resolve()/"@napi-rs"
            if not (src/"canvas").is_dir():
                raise ValueError("请提供包含 @napi-rs/canvas 及当前平台二进制包的可信 node_modules")
            for item in [src/"canvas",*src.glob("canvas-*")]:
                if any(p.is_symlink() for p in [item,*item.rglob("*")]):
                    raise ValueError("不复制带链接的依赖，请改用完整本地模块")
                shutil.copytree(item,stage/"node_modules"/"@napi-rs"/item.name)
        else:
            sp.run(["npm","install","--prefix",str(stage),"--cache",str(temp/"cache"),
                    "--no-fund","--no-audit","--ignore-scripts","--no-save","@napi-rs/canvas@0.1.100"],check=True)
        env=render.runtime()
        env["NODE_PATH"]=str(stage/"node_modules")
        sp.run(["node",str(ART/"frames.cjs"),"--check"],env=env,check=True)
        stage.rename(base)
    return dict(canvas=True)


def cli():
    p=argparse.ArgumentParser(description="本地语义导演 · 全屏动画与原声")
    sub=p.add_subparsers(dest="command",required=True)
    q=sub.add_parser("direct",help="从原视频、口播计划或结构化分镜实际出片")
    q.add_argument("input",nargs="?",type=Path)
    q.add_argument("--plan",type=Path,help="已有 talk 目录下的 plan.json")
    q.add_argument("--board","--storyboard",dest="board",type=Path,help="导入或调整已有 storyboard.json")
    q.add_argument("--changes",type=Path,help="审片页下载的 changes.json")
    q.add_argument("--demo",action="append",default=[],help="为 demo 镜头绑定本机视频，形如 s01=demo.mp4")
    q.add_argument("--out",required=True,type=Path,help="新目录")
    q.add_argument("--cache",type=Path,help="本地专用素材缓存，失败后用相同参数重新执行")
    q.add_argument("--draft",action="store_true",help="长边最多 540 像素的预览")
    q.add_argument("--plan-only",action="store_true",help="仅输出导演分镜")
    q.add_argument("--chapter",action="append",default=[],help="只显示所选章节的动画，其他章节保留原画")
    q.add_argument("--profile",choices=("safe","standard","tight"),default="standard")
    q.add_argument("--transcript",type=Path,help="原片时间轴的 SRT 或 JSON")
    q.add_argument("--asr",choices=("off","auto","required"),default="auto")
    q.add_argument("--vad",choices=("off","auto","required"),default="auto")
    q.add_argument("--framing",choices=("auto","portrait","original"),default="auto")
    q.add_argument("--keep",action="append",default=[])
    q.add_argument("--model")
    q.add_argument("--base-url")
    q.add_argument("--brief",help="交给已选择的规划模型的导演意图，默认离线规则不使用")
    q.add_argument("--provider",help="显式选择规划模型，发送文字和时间码。可用预设名或本地配置 JSON")
    q=sub.add_parser("director-doctor",help="离线自检，无需密钥")
    q.add_argument("--provider")
    q.add_argument("--model")
    q.add_argument("--base-url")
    q=sub.add_parser("setup-director",help="为当前技能准备本地 Canvas 模块")
    modes=q.add_mutually_exclusive_group(required=True)
    modes.add_argument("--from-modules",type=Path)
    modes.add_argument("--download",action="store_true")
    return p.parse_args()


def provider_for(args):
    if not args.provider:
        if args.model or args.base_url:raise ValueError("请同时指定 --provider")
        return None
    cfg=api.load_config(args.provider)
    if args.model:cfg["model"]=args.model
    if args.base_url:
        cfg.pop("url")
        cfg["base_url"]=args.base_url
    return api.normalize(cfg)


def bundle_hash(folder):
    return digest([(p.relative_to(folder).as_posix(),sc.fingerprint(p)) for p in sorted(folder.rglob("*")) if p.is_file()])


def validate_cache(folder):
    try:
        manifest=read(folder/"checksums.json")
        if not all(name in manifest for name in ("clip.mp4","scene.json")):
            return False
        return all(isinstance(name,str) and name not in (".","..") and Path(name).name==name and
                   not (folder/name).is_symlink() and sc.fingerprint(folder/name)==value
                   for name,value in manifest.items())
    except (OSError,ValueError,TypeError,AttributeError):
        return False


def copy_assets(slot,dst):
    dst.mkdir()
    for name in read(slot/"checksums.json"):
        if name.endswith((".mp4",".json",".jpg",".ass")):
            shutil.copyfile(slot/name,dst/name)
    shutil.copyfile(ART/"scene.js",dst/"scene.js")
    html=ROOT/"assets/scene_preview.html"
    if html.is_file():
        data=json.dumps(read(dst/"scene.json"),ensure_ascii=True).replace("<","\\u003c").replace(">","\\u003e")
        (dst/"index.html").write_text(html.read_text("utf8").replace("__SCENE__",data),"utf8")


def one_shot(project,cache,basis,source,shot,fps,w,h,cues,demo):
    a,b=[round(shot[k]*fps) for k in ("start","end")]
    local=[c for c in cues if round(c["end"]*fps)>a and round(c["start"]*fps)<b]
    key=digest([basis,w,h,fps,local,shot,sc.fingerprint(demo) if demo else None])
    slot=cache/key
    reused=validate_cache(slot)
    if not reused:
        with tempfile.TemporaryDirectory(dir=cache,prefix=".shot-") as td:
            stage=Path(td)/"shot"
            stage.mkdir()
            data=render.prepare(stage,source,shot,fps,w,h,local,demo)
            render.encode(stage,data)
            count=int(render.run(["ffprobe","-v","error","-select_streams","v:0","-count_frames",
                "-show_entries","stream=nb_read_frames","-of","csv=p=0",str(stage/"clip.mp4")]))
            if count!=b-a:
                raise ValueError(f"{shot['id']} 的动画长度与分镜不符")
            dump(stage/"checksums.json",{f.name:sc.fingerprint(f) for f in stage.iterdir() if f.is_file()})
            if slot.exists():
                if slot.is_symlink() or not slot.is_dir():
                    raise ValueError("缓存位置异常，请换新目录")
                slot.rename(Path(td)/"invalid")
            stage.rename(slot)
    dst=project/shot["id"]
    copy_assets(slot,dst)
    return (a,b,dst/"clip.mp4"),dict(id=shot["id"],start_frame=a,end_frame=b,cache_hit=reused,
                                    key=key,template=shot["kind"],frames=b-a)


def run_talk(args,folder,cache):
    src=args.input.expanduser().resolve()
    if not src.is_file():raise ValueError("请指定存在的本地视频")
    opts=["--profile",args.profile,"--asr",args.asr,"--vad",args.vad,"--framing",args.framing]
    for item in args.keep:opts.extend(["--keep",item])
    if args.transcript:opts.extend(["--transcript",str(args.transcript.expanduser().resolve())])
    # The first cut is a recoverable checkpoint even when a planning service fails.
    key=digest([str(src),sc.fingerprint(src),opts,sc.fingerprint(args.transcript) if args.transcript else "",
                [sc.fingerprint(p) for p in sorted((ROOT/"scripts").glob("talk*.py"))],
                sc.fingerprint(ROOT/"scripts/local_asr.py"),
                render.run([sys.executable,"-B",str(ROOT/"video_agent.py"),"asr","doctor"]).decode("utf8","replace")])
    root=cache/"edits";root.mkdir(exist_ok=True)
    dest=root/key
    if not all((dest/n).is_file() for n in ["plan.json","final.mp4","clean.mp4"]):
        if dest.exists():raise ValueError("首剪缓存不完整，请换新缓存目录")
        sp.run([sys.executable,"-B",str(ROOT/"video_agent.py"),"talk",str(src),"--out",str(dest),*opts],
               check=True,stdout=sys.stderr)
    shutil.copytree(dest,folder/"talk")
    # All outputs are moved together after QA, so the relative links remain valid.
    path=folder/"talk/plan.json"
    plan=read(path)
    plan["source"]=plan["input"]=Path(os.path.relpath(src,path.parent)).as_posix()
    import talk
    talk.write_review(path.parent,plan)
    return path


def patch(story,file):
    obj=read(file)
    if (not isinstance(obj.get("board_id"),str) or obj["board_id"]!=story.get("board_id")
            or digest([story["timeline_id"],story["shots"]])!=story.get("board_id")):
        raise ValueError("修改清单与当前分镜不符")
    if not isinstance(obj.get("shots"),list) or len(obj["shots"])!=len(story["shots"]):
        raise ValueError("修改清单缺少镜头")
    for s,r in zip(story["shots"],obj["shots"]):
        if r["id"]!=s["id"] or type(r["enabled"]) is not bool:
            raise ValueError("修改清单引用了无效镜头")
        s["enabled"]=r["enabled"]


def table(folder,board):
    with (folder/"storyboard.csv").open("w",encoding="utf-8-sig",newline="") as f:
        writer=csv.writer(f)
        writer.writerow(["章","镜号","入秒","出秒","选择","画面","原话","动作词与成片秒","选择依据"])
        for s in board["shots"]:
            row=[s["chapter"],s["id"],s["start"],s["end"],"动画" if s["enabled"] else "真人",
                 NAMES[s["kind"]],s["quote"]," / ".join(f"{x['label']} {x['at']:.3f}" for x in s["actions"]),s["reason"]]
            writer.writerow(["'"+x if isinstance(x,str) and x.lstrip().startswith(("=","+","-","@")) else x for x in row])


def gallery(project,board):
    from html import escape as e
    clips=[]
    for s in board["shots"]:
        if not s["enabled"]:continue
        sid=s["id"]
        card=f"""<article><a href="{sid}/index.html" aria-label="打开镜头 {e(sid)}">
        <video preload="metadata" muted playsinline src="{sid}/clip.mp4#t=0.25"></video></a>
        <div><small>{e(sid.upper())}　/　{NAMES[s['kind']]}　 ·　{s["start"]:.2f}–{s["end"]:.2f} 秒</small>
        <h2>{e(s["quote"])}</h2><p>{e(s["reason"])}</p>
        <footer><a href="{sid}/index.html">逐帧预览 ↗</a><a href="{sid}/scene.json">参数</a><a href="{sid}/scene.js">绘制代码</a></footer></div></article>"""
        clips.append(card)
    body="".join(clips) or "<p>本版保留真人画面，未插入动画。</p>"
    page="""<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>全屏动画工程</title><style>
    *{box-sizing:border-box}body{margin:0 auto;padding:clamp(20px,5vw,72px);max-width:1300px;color:#f1f7fb;background:#0c1119;font:16px/1.65 system-ui,sans-serif}
    h1{font-size:clamp(27px,4vw,42px);line-height:1.3;margin:34px 0 6px}h2{font-size:20px;line-height:1.45;overflow-wrap:anywhere}
    a{color:#70e6cc;text-decoration:none}a:hover{text-decoration:underline}a:focus-visible{outline:2px solid #c3fbed}nav,footer{display:flex;gap:18px;flex-wrap:wrap}nav{border-bottom:1px solid #2e3c4b;padding-bottom:17px}
    main{display:grid;gap:24px;grid-template-columns:repeat(auto-fit,minmax(min(360px,100%),1fr));margin:28px 0}
    article{background:#151e2b;border:1px solid #304050;border-radius:20px;overflow:hidden}
    video{display:block;width:100%;height:min(43vh,405px);background:#070c12;object-fit:contain}
    article div{padding:23px}small{color:#94d6ca}p{color:#aabacc;max-width:58em;margin:.5em 0 1em}footer{font-size:14px;border-top:1px solid #314054;padding-top:14px}
    </style><nav><a href="../review.html">导演审片</a><a href="../broll.mp4">完整成片</a><a href="../storyboard.json">分镜数据</a><a href="../storyboard.csv">分镜表</a></nav>
    <h1>全屏动画工程</h1><p>单镜预览无声，完整成片保留同期声。可逐帧查看动作、导入调整后的参数，或在审片页切换回真人。</p><main>"""+body+"""</main>
    <p>正式修改请编辑分镜数据的副本，让剪辑助手重新导出。画面文件在各镜头目录，修改预览副本不会覆盖成片。正式渲染只使用本地技能内受信任的绘制模板。</p></html>"""
    (project/"index.html").write_text(page,"utf8")


def check_windows(movie,actor,clips,w,h,fps,frames):
    """Decode a small luma plane and compare every insert plus each surrounding cut."""
    if not clips:return dict(checked_inserts=0,checked_edges=0)
    plane=(80,44) if w>=h else (44,80)
    size=plane[0]*plane[1]
    def decode(path,file):
        cmd=[*render.FF,*sc.LOCAL,"-i",str(path),"-an","-vf",
            f"scale={plane[0]}:{plane[1]}:flags=area,format=gray","-fps_mode","passthrough",
            "-threads","1","-f","rawvideo","pipe:1"]
        sp.run(cmd,stdout=file,check=True)
        file.seek(0)
    def diff(one,two):
        if len(one)!=size or len(two)!=size:raise ValueError("校验时发现镜头缺帧")
        return sum(abs(i-j) for i,j in zip(one,two))/size
    cuts=set()
    for a,b,_ in clips:
        if a:cuts.add(a-1)
        if b<frames:cuts.add(b)
    for a,b,_ in clips:
        cuts.discard(a);cuts.discard(b-1)
    worst=0; before=0; count=0
    with tempfile.TemporaryFile(dir=movie.parent) as dest, tempfile.TemporaryFile(dir=movie.parent) as ref:
        decode(movie,dest)
        for a,b,path in clips:
            with tempfile.TemporaryFile(dir=movie.parent) as segment:
                decode(path,segment)
                dest.seek(a*size)
                for i in range(a,b):
                    gap=diff(dest.read(size),segment.read(size))
                    worst=max(worst,gap)
                    count+=1
                    if gap>14:raise ValueError(f"第 {i} 帧与分镜画面不一致")
        if cuts:
            decode(actor,ref)
            for i in sorted(cuts):
                dest.seek(i*size);ref.seek(i*size)
                gap=diff(dest.read(size),ref.read(size))
                before=max(before,gap)
                if gap>15:raise ValueError(f"第 {i} 帧真人画面未按时恢复")
    return dict(checked_inserts=count,checked_edges=len(cuts),max_insert_mad=round(worst,4),
                max_edge_mad=round(before,4),comparison_size=plane)


def audio_hash(path):
    return render.run([*render.FF,*sc.LOCAL,"-i",str(path),"-map","0:a:0","-c:a","copy",
                       "-f","hash","-hash","sha256","-"]).decode().strip().split("=")[-1]


def process(args,folder,cache):
    if args.input and args.plan:raise ValueError("原视频与既有剪辑清单只需提供一项")
    if args.board and args.provider:raise ValueError("导入分镜时无需再次调用模型")
    if args.brief and not args.provider:raise ValueError("离线规则不解析自由意图。可用 --provider 指定规划模型，或直接导入分镜")
    if args.changes and not args.board:raise ValueError("请同时提供 --board 和对应修改清单")
    story=read(args.board) if args.board else None
    if args.changes:patch(story,args.changes)
    if args.input:
        path=run_talk(args,folder,cache)
    elif args.plan:
        path=args.plan.resolve()
    elif story and story.get("edit_plan"):
        path=(args.board.resolve().parent/story["edit_plan"]).resolve()
    else:
        raise ValueError("需要本地视频、--plan 或包含 edit_plan 的 --board")
    plan=read(path)
    if plan.get("schema")!="video-agent/talk/1" or not plan.get("verified"):
        raise ValueError("需要已导出的 talk 剪辑清单及其成片")
    src=path.parent/"clean.mp4"
    actor=path.parent/"final.mp4"
    if not all(p.is_file() for p in [src,actor]):raise ValueError("请保留清单同目录下的 clean.mp4 和 final.mp4")
    fps=plan["fps"]
    frames=plan["verified"]["frames"]
    if fps not in sc.FPS or type(frames) is not int or frames<1 or abs(frames/fps-plan["output_duration"])>.001:
        raise ValueError("首剪帧数与时间轴不符")
    provider=provider_for(args)
    options=dict(provider=provider,cache=cache/"planning",storyboard=story)
    if args.brief:options["brief"]=args.brief
    if not plan["captions"]:
        if story or provider:
            raise ValueError("没有可定位的原话。请先导入带时间码的原片字幕。")
        board=dict(schema=planner.SCHEMA,fps=fps,duration=frames/fps,timeline_id=digest(plan["ranges"]),
                   chapters=[dict(id="c01",title="保留真人",start=0,end=frames/fps)],shots=[],mode="no-text")
    else:
        board=planner.build(plan,**options)
    if args.chapter:
        if set(args.chapter)-{c["id"] for c in board["chapters"]}:raise ValueError("未知章节")
        for s in board["shots"]:
            if s["chapter"] not in args.chapter:s["enabled"]=False
    board["edit_plan"]=Path(os.path.relpath(path,folder)).as_posix()
    board["board_id"]=digest([board["timeline_id"],board["shots"]])
    dump(folder/"storyboard.json",board)
    table(folder,board)
    report=dict(mode=board["mode"],board_id=board["board_id"],chapters=len(board["chapters"]),
                proposed=len(board["shots"]),rendered=[],duration=frames/fps,draft=args.draft,
                warnings=plan["evidence"].get("warnings",[]))
    # Count enabled full-screen inserts once on the final frame grid.
    used=sum(round(x["end"]*fps)-round(x["start"]*fps) for x in board["shots"] if x["enabled"])
    need=(frames*3+9)//10
    report["broll"]=dict(frames=used,total=frames,minimum=need,percent=round(100*used/frames,3),
                         passed=used>=need,missing_frames=max(0,need-used))
    if used<need:
        report["warnings"]=list(report["warnings"])+[f"待补镜：全屏 B-roll 占 {used/frames:.2%}，距 30% 还差 {need-used} 帧。请补相关演示或图解后重导出。"]
    if provider:report.update(protocol=provider["protocol"],model=provider["model"])
    if args.plan_only:
        dump(folder/"report.json",report)
        return report
    fps=plan["fps"]
    w,h=[plan["verified"]["files"]["clean.mp4"][k] for k in ("width","height")]
    if args.draft:
        ratio=min(1,540/max(w,h))
        w,h=[max(2,round(n*ratio/2)*2) for n in (w,h)]
    project=folder/"project"
    project.mkdir()
    clips=[]
    demos={}
    if story and story.get("demo_files"):
        for sid,v in story["demo_files"].items():
            if sid in {s["id"] for s in board["shots"] if s["kind"]=="demo"}:
                demos[sid]=(args.board.resolve().parent/v).resolve()
    for row in args.demo:
        sid,sep,pathstr=row.partition("=")
        if not sep or sid not in {s["id"] for s in board["shots"] if s["kind"]=="demo"}:
            raise ValueError("演示素材请用 --demo 有效镜号=文件路径")
        demos[sid]=Path(pathstr).expanduser().resolve()
    if any(s["enabled"] for s in board["shots"]) and not render.ready():
        raise ValueError("缺少 Node.js 或 Canvas，先运行 director-doctor，再用 setup-director 恢复依赖")
    store=cache/"clips"
    store.mkdir(exist_ok=True)
    basis=[sc.fingerprint(src),bundle_hash(ART),sc.fingerprint(ROOT/"scripts/director_render.py"),
           sc.fingerprint(ROOT/"scripts/talk_render.py"),render.runtime().get("VIDEO_AGENT_FONT","")]
    if demos:
        board["demo_files"]={k:Path(os.path.relpath(v,folder)).as_posix() for k,v in demos.items()}
        dump(folder/"storyboard.json",board)
    for s in board["shots"]:
        if not s["enabled"]:continue
        if s["kind"]=="demo" and s["id"] not in demos:
            report["warnings"].append(f"{s['id']} 未指定外部操作素材，使用同一时刻的原片回看，请核对是否包含演示。")
        clip,info=one_shot(project,store,basis,src,s,fps,w,h,plan["captions"],demos.get(s["id"]))
        if clips and clip[0]<clips[-1][1]:raise ValueError("镜头重叠")
        clips.append(clip);report["rendered"].append(info)
    movie=folder/"broll.mp4"
    render.assemble(movie,actor,clips,fps,frames,w,h)
    report["verified"]=render.speech.verify(movie,frames,fps,w,h)
    a,b=audio_hash(movie),audio_hash(actor)
    if a!=b:raise ValueError("同期声音轨核验不一致")
    report["verified"].update(audio_sha256=a,audio_copy=True)
    if (path.parent/"final.srt").is_file():shutil.copyfile(path.parent/"final.srt",folder/"broll.srt")
    report['verified'].update(check_windows(movie,actor,clips,w,h,fps,frames))
    gallery(project,board)
    review.write(folder,board,actor,movie)
    dump(folder/"report.json",report)
    return report


def main():
    args=cli()
    if args.command=="director-doctor":
        data=dict(node=shutil.which("node"),canvas=render.ready(),ffmpeg=shutil.which("ffmpeg"),
                  ffprobe=shutil.which("ffprobe"),local_default=True)
        if args.provider or args.base_url or args.model:data["provider"]=api.doctor(provider_for(args))
        print(json.dumps(data,ensure_ascii=False,indent=2))
        return 0 if all(data[k] for k in ("node","canvas","ffmpeg","ffprobe")) else 1
    if args.command=="setup-director":
        print(json.dumps(setup(args)))
        return 0
    out=args.out.expanduser().absolute()
    if os.path.lexists(out):raise ValueError("输出目录已存在，请选新目录")
    out.parent.mkdir(parents=True,exist_ok=True)
    cache=(args.cache or out.parent/".director-cache").expanduser().resolve()
    if cache==out or out in cache.parents:raise ValueError("请将可复用缓存置于新输出目录外")
    cache.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent,prefix=".director-") as tmp:
        folder=Path(tmp)
        report=process(args,folder,cache)
        if out.exists():raise ValueError("输出目标已存在")
        folder.rename(out)
    print(json.dumps(dict(directory=str(out),seconds=report["duration"],chapters=report["chapters"],
                          shots=report["proposed"],rendered=len(report["rendered"]),
                          reused=sum(s["cache_hit"] for s in report["rendered"]),
                          movie=None if args.plan_only else "broll.mp4",warnings=report["warnings"]),ensure_ascii=False))
    return 0


if __name__=="__main__":
    try:sys.exit(main())
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OSError,sp.SubprocessError,OverflowError) as e:
        sys.exit(f"导演任务失败 · {e}")
