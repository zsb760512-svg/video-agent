#!/usr/bin/env python3
"""Loopback only: synthetic A-roll -> talk -> mock model -> real Canvas/FFmpeg render."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import sys
import tempfile
import threading

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import video_agent
from scripts import screencut
from scripts.selftest import CLI, FF, command, load, require

FPS, LENGTH = 25, 60  # six captions of 60 frames each
LINES = ["今天整理社区书架", "第一步建索引，第二步核对库存", "找一张空白登记表",
         "按书架编号依次填写", "两个书架共有48本书", "最后核对登记结果"]
BRIEF = "按顺序讲清楚操作步骤"


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if (self.path != "/v1/chat/completions" or self.headers.get("Authorization")
                or int(self.headers.get("Content-Length", "0")) > 65536):
            self.send_error(400)
            return
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        payload = json.loads(body["messages"][-1]["content"])
        self.server.calls.append(payload)
        if payload["task"] == "outline":
            response = {"chapters":[dict(id=c["id"], title="整理书架", summary="建立索引并核对数量")
                                   for c in payload["chapters"]]}
        elif payload["task"] == "select":
            shots = []
            for row in payload["captions"]:
                if row["text"] == LINES[1]:
                    kind, terms = "steps", ["建索引", "核对库存"]
                elif row["text"] == LINES[4]:
                    kind, terms = "number", ["48本"]
                else:
                    continue
                shots.append(dict(first_id=row["id"], last_id=row["id"], kind=kind, quote=row["text"],
                                  anchors=terms, labels=terms, reason="对齐本句的关键内容", priority=90))
            if self.server.invalid:
                shots[0]["last_id"] = payload["window"]["last_id"]+1
            response = {"shots":shots}
        else:
            self.send_error(400)
            return
        result = dict(choices=[dict(message=dict(content=json.dumps(response)), finish_reason="stop")])
        data = json.dumps(result).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def fixture(base):
    def stamp(i):
        ms = i * LENGTH * 1000 // FPS
        return f"00:00:{ms//1000:02},{ms%1000:03}"
    srt = base/"讲解.srt"
    srt.write_text("\n\n".join(f"{i+1}\n{stamp(i)} --> {stamp(i+1)}\n{line}"
                               for i,line in enumerate(LINES)), "utf-8-sig")
    movie = base/"输入.mp4"
    seconds = LENGTH*len(LINES)/FPS
    command([*FF, "-f", "lavfi", "-i", f"testsrc2=s=320x180:r={FPS}:d={seconds}",
             "-f", "lavfi", "-i", f"anoisesrc=color=pink:amplitude=0.05:r=48000:seed=21:d={seconds}",
             "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", movie])
    command([*CLI, "talk", movie, "--transcript", srt, "--asr", "off", "--vad", "off",
             "--fps", str(FPS), "--out", base/"talk"])
    return base/"talk/plan.json"


def verify_movie(base, folder, board):
    source, result = base/"talk/final.mp4", folder/"broll.mp4"
    require(load(folder/"report.json") and (folder/"review.html").stat().st_size > 500,
            "缺少渲染报告或审片页")
    tracks = json.loads(command(["ffprobe", "-v", "error", "-count_frames", "-show_streams",
                                 "-of", "json", result]))["streams"]
    require(int(tracks[0]["nb_read_frames"]) == len(LINES)*LENGTH and tracks[0]["codec_name"] == "h264"
            and tracks[1]["codec_name"] == "aac", "片长或编码不符")
    def audio(path):
        return command([*FF, "-i", path, "-map", "0:a:0", "-c:a", "copy", "-f", "hash", "-"])
    require(audio(source) == audio(result), "音频数据发生改变")

    def gray(path):
        return screencut.run([*FF, "-i", path, "-an", "-vf", "scale=96:54:flags=area",
                              "-pix_fmt", "gray", "-f", "rawvideo", "-"]).stdout
    before, after = gray(source), gray(result)
    size = 96*54
    def mad(a, b):
        return sum(abs(x-y) for x,y in zip(a,b))/size
    require(len(before) == len(after) == size*len(LINES)*LENGTH, "解码帧数不同")
    active = set()
    for shot in board["shots"]:
        if not shot["enabled"]:
            continue
        clip = gray(folder/"project"/shot["id"]/"clip.mp4")
        start, end = [round(shot[k]*FPS) for k in ("start","end")]
        require(len(clip) == (end-start)*size, "动画帧数与分镜不符")
        active.update(range(start,end))
        left = ((start+end)//2)*size
        require(mad(after[left:left+size], before[left:left+size]) > 8,
                "成片未在分镜时段插入动画")
        shift = max(mad(after[i*size:(i+1)*size], clip[(i-start)*size:(i-start+1)*size])
                    for i in range(start,end))
        require(shift < 3, "成片内嵌动画与分镜素材未能逐帧对齐")
    drift = max(mad(before[i*size:(i+1)*size], after[i*size:(i+1)*size])
                for i in range(len(LINES)*LENGTH) if i not in active)
    require(drift < 3, "原镜头区域被误改或动画超出了指定帧")


def exercise(base, server):
    plan = fixture(base)
    cfg = base/"mock.json"
    cfg.write_text(json.dumps(dict(protocol="chat", model="local-mock", retries=0,
                                  url=f"http://127.0.0.1:{server.server_port}/v1/chat/completions")), "utf8")
    cli = [*CLI, "direct", "--plan", plan]
    online = [*cli, "--provider", cfg, "--cache", base/"cache"]
    def run(name, brief=BRIEF, fail=False, render=False):
        folder = base/name
        extra = [] if render else ["--plan-only"]
        command([*online, "--brief", brief, "--out", folder, *extra], fail=fail)
        require((folder/"broll.mp4").exists() == (render and not fail),
                "分镜规划阶段不应生成成片，合成阶段应有成片")
        if fail:
            return
        return load(folder/"storyboard.json")

    first = run("首版", render=True)
    require([s["kind"] for s in first["shots"]] == ["steps","number"], "模型分镜未生效")
    require([r["task"] for r in server.calls] == ["outline","select"] and
            all(r.get("brief") == BRIEF for r in server.calls), "提纲和分镜均应收到创作要求")
    require(str(base) not in json.dumps(server.calls, ensure_ascii=False), "请求含本地路径")
    verify_movie(base, base/"首版", first)
    print("通过 · 本机 HTTP 提纲、两段动画、逐帧位置与音轨一致性。")
    run("命中缓存")
    require(len(server.calls) == 2, "相同要求不应重复调用模型")
    server.invalid = True
    brief = "调整为强调数量和步骤"
    run("拒绝越界", brief, True)
    require(len(server.calls) == 4 and all(r.get("brief")==brief for r in server.calls[2:]),
            "改变创作要求后须重新规划提纲和镜头")
    server.invalid = False
    run("断点恢复", brief)
    require(len(server.calls) == 5 and server.calls[-1]["task"] == "select",
            "失败后仅应重新请求无效窗口")
    print("通过 · 缓存命中、要求变更、越界拒绝及断点恢复。")

    edited = base/"changes.json"
    changes = dict(board_id=first["board_id"], shots=[
        dict(id=s["id"], enabled=i != 0) for i,s in enumerate(first["shots"])
    ])
    edited.write_text(json.dumps(changes), "utf8")
    folder = base/"复用编辑"
    command([*CLI, "direct", "--storyboard", base/"首版/storyboard.json", "--changes", edited,
             "--cache", base/"cache", "--out", folder])
    reused = load(folder/"storyboard.json")
    require([s["enabled"] for s in reused["shots"]] == [False,True] and len(server.calls)==5,
            "复用时意外重新调用模型或忽略了编辑")
    rendered = load(folder/"report.json")["rendered"]
    require(len(rendered) == 1 and rendered[0]["cache_hit"], "未改变的动画应当复用已验证缓存")
    verify_movie(base, folder, reused)
    command([*CLI, "direct", "--board", folder/"storyboard.json", "--changes", edited,
             "--cache", base/"cache", "--out", base/"错误版本", "--plan-only"], fail=True)
    print("通过 · 复用人工编辑的分镜，已关闭的动画回到原片。")


def test_http(tmp_path):
    video_agent.configure_path()
    with ThreadingHTTPServer(("127.0.0.1",0), Model) as server:
        server.calls, server.invalid = [], False
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            exercise(tmp_path, server)
        finally:
            server.shutdown()
            t.join()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="director-http-") as d:
        test_http(Path(d))
