#!/usr/bin/env python3
"""Offline equivalence check at seek boundaries using generated motion, not user media."""
import sys
import tempfile
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import video_agent
from scripts import screencut as sc, talk_render as renderer


def compare(tmp, source, ranges, restore):
    fps = 25
    meta = sc.probe(source)
    w, h = meta["width"], meta["height"]
    frames = round(meta["duration"]*fps)
    shots = renderer.first_shots(meta, ranges, False)
    kept = [[0,frames]] if restore else ranges
    spans = list(renderer.camera_spans(shots, kept, frames))
    batches = list(renderer.batches(spans, fps))
    if len(batches)<2 or max(map(len,batches))>16:
        raise ValueError("样例未正确触发分批渲染")
    # The reference is decoded once, with no seek. Compare every pixel of every
    # pre-encoding frame so a one-frame drift cannot be hidden by a length check.
    graph = renderer.shot_graph(meta, spans, fps, w, h)
    renderer.ff(tmp, *sc.source_args(source), "-filter_complex_threads", "2",
                "-filter_complex", graph+"[ref]", "-map", "[ref]", "-pix_fmt", "yuv420p",
                "-fps_mode", "passthrough", "-f", "framemd5", "ref.md5")
    renderer.long_picture(tmp,source,meta,spans,fps,w,h,
                          ["-map", "0:v", "-f", "framemd5", "batch.md5"])

    def hashes(name):
        rows = (tmp/name).read_text().splitlines()
        return [r.split(",")[-1].strip() for r in rows if r and not r.startswith("#")]
    expected, actual = hashes("ref.md5"), hashes("batch.md5")
    if len(actual) != len(expected) or len(expected) != sum(b-a for a,b in kept):
        raise ValueError(f"帧总数不一致，参考 {len(expected)}，分批 {len(actual)}")
    for n,(a,b) in enumerate(zip(expected, actual)):
        if a != b:
            raise ValueError(f"分批定位偏移，源片 {source.name}，首个不一致的输出帧 {n}")
    print(f"通过 · {source.name}，{len(spans)} 个镜头，{len(batches)} 批，{len(actual)} 帧逐帧一致。")


def test_boundaries(tmp_path):
    video_agent.configure_path()
    for case in ("many", "restore", "vfr", "long"):
        folder = tmp_path / case
        folder.mkdir()
        source = folder / (case+".mp4")
        duration = 122 if case == "long" else 12
        vf = ["-vf", "select='not(eq(mod(n,13),7))'", "-fps_mode", "vfr"] if case=="vfr" else []
        renderer.ff(folder, "-f", "lavfi", "-i", f"testsrc2=s=160x90:r=25:d={duration}", *vf,
                    "-c:v", "libx264", "-preset", "veryfast", "-g", "29", "-threads", "2", str(source))
        ranges = [[n, n+7] for n in range(0,300,10)] if case!="long" else [[0, duration*25]]
        compare(folder, source, ranges, case=="restore")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="talk-batches-") as scratch:
        test_boundaries(Path(scratch))
