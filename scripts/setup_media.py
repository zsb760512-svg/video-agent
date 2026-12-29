#!/usr/bin/env python3
"""Install private FFmpeg tools only on explicit request. Never called by editing commands."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
BIN = ROOT / ".tools" / "bin"
EXT = ".exe" if os.name == "nt" else ""
NEEDS = ("其他平台可将系统 ffmpeg 和 ffprobe 加入 PATH，或用 --from-bin 指定可信目录。"
         "需要 libx264、AAC、libass（ass 滤镜）、perspective 和带延迟补偿的 alimiter。")
# Pinned PyPI wheel and npm tarball. Never invoke pip, npm or package installation hooks.
WHEEL = ("https://files.pythonhosted.org/packages/2b/47/"
         "9f9b654f853598bae0850fa22bba168103e45d31b5a2a893ed474f28d54a/"
         "imageio_ffmpeg-0.8.1-py3-none-macosx_12_0_arm64.whl")
TGZ = ("https://registry.npmjs.org/@ffprobe-installer/darwin-arm64/"
       "-/darwin-arm64-5.0.1.tgz")
WHEEL_SHA256 = "5636d691e36e5274b13fe38182b1f627b2e35dcecc63944012c2470f9484fc45"
TGZ_SHA512 = ("bf0342363a241fc85f91b97a9bde732021f0912ce112f0c2dc6541714a791d7f"
              "3ee30b17d7448fdc1f9b1aeafb5d4cd3219e1c429809984200c7a4d4c117a932")
MAC_SHA256 = {
    "ffmpeg": "591260c945d0eef150e3bf82b0ef988bd36a9cecc18ff05d6679617159f0a95e",
    "ffprobe": "c846d5db9d3b5bc33f987725e21f3ea14953931221c191575918e907ad6c18ff",
}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(file, algorithm="sha256"):
    h = hashlib.new(algorithm)
    with file.open("rb") as src:
        for block in iter(lambda: src.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def download(url, file, size, algorithm, expected):
    with urllib.request.urlopen(url, timeout=90) as response:
        require(response.geturl().startswith("https://"), "下载地址必须使用 HTTPS。")
        data = response.read(size + 1)
    require(len(data) == size and hashlib.new(algorithm, data).hexdigest() == expected,
            f"{file.name} 大小或归档摘要不匹配，已停止。")
    file.write_bytes(data)


def extract(wheel, tgz, stage):
    with zipfile.ZipFile(wheel) as z:
        info = z.getinfo("imageio_ffmpeg/binaries/ffmpeg-macos-aarch64-v9.0")
        require(info.file_size == 52070376, "ffmpeg 大小不符。")
        with z.open(info) as src, (stage / "ffmpeg").open("xb") as dst:
            shutil.copyfileobj(src, dst)
    with tarfile.open(tgz, "r:gz") as t:
        info = t.getmember("package/ffprobe")
        require(info.isfile() and info.size == 18187448, "ffprobe 大小或类型不符。")
        with t.extractfile(info) as src, (stage / "ffprobe").open("xb") as dst:
            shutil.copyfileobj(src, dst)


def prepare(stage, source):
    if source is not None:
        folder = source.expanduser().resolve(strict=True)
        expected = {}
        for key in MAC_SHA256:
            file = folder / (key + EXT)
            require(file.is_file() and os.access(file, os.X_OK), f"缺少可执行文件：{file}")
            expected[key] = digest(file)
            shutil.copyfile(file, stage / file.name)
    else:
        require(sys.platform == "darwin" and platform.machine() == "arm64"
                and int(platform.mac_ver()[0].split(".")[0]) >= 12,
                "预编译下载仅支持 Apple 芯片的 macOS 12 或更高版本。" + NEEDS)
        wheel, tgz = stage.parent / "tools.whl", stage.parent / "probe.tgz"
        download(WHEEL, wheel, 22625474, "sha256", WHEEL_SHA256)
        download(TGZ, tgz, 8398999, "sha512", TGZ_SHA512)
        extract(wheel, tgz, stage)
        expected = MAC_SHA256
    for key, sha in expected.items():
        require(digest(stage / (key + EXT)) == sha, f"{key} 的 SHA-256 校验失败。")
    for key in expected:
        (stage / (key + EXT)).chmod(0o755)
    return expected


def run(folder, name, *args):
    p = subprocess.run([str(folder / "bin" / (name + EXT)), *args], cwd=folder,
                       env=dict(os.environ, XDG_CACHE_HOME=str(folder / "cache")),
                       stdin=subprocess.DEVNULL, timeout=30, capture_output=True,
                       text=True, errors="replace")
    require(p.returncode == 0, f"{name} 执行失败。{p.stderr[-500:]}\n{NEEDS}")
    return p.stdout


def validate(folder):
    versions = {}
    for name in MAC_SHA256:
        out = run(folder, name, "-version")
        require(out.startswith(name + " version "), f"工具名称不匹配：{name}")
        versions[name] = out.split(" Copyright")[0].splitlines()[0]
    filters = run(folder, "ffmpeg", "-hide_banner", "-filters")
    available = {r.split()[1] for r in filters.splitlines() if len(r.split()) >= 2}
    required = {"perspective", "ass", "ebur128", "alimiter", "highpass", "unsharp", "eq", "overlay",
                "fps", "tpad", "aselect", "silencedetect", "tblend", "lut", "concat"}
    require(required <= available, f"ffmpeg 缺少滤镜 {sorted(required - available)}。{NEEDS}")
    # Exercise the exact subtitle and audio-latency features used by the export path.
    (folder / "test.ass").write_text(
        "[Script Info]\nScriptType: v4.00+\nPlayResX: 160\nPlayResY: 90\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
        "Dialogue: 0,0:00:00.00,0:00:00.30,Default,,0,0,0,,Test\n", encoding="utf8")
    run(folder, "ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
        "color=c=black:s=160x90:r=25:d=0.4", "-f", "lavfi", "-i",
        "anullsrc=r=48000:cl=mono", "-t", "0.4", "-vf", "ass=test.ass",
        "-af", "alimiter=latency=1", "-c:v", "libx264", "-c:a", "aac", "test.mp4")
    data = json.loads(run(folder, "ffprobe", "-v", "error", "-of", "json",
                          "-show_entries", "stream=codec_name", "test.mp4"))
    require({s["codec_name"] for s in data["streams"]} == {"h264", "aac"},
            "合成测试未通过。" + NEEDS)
    return versions


def check_target():
    require(not BIN.parent.is_symlink() and not BIN.is_symlink() and not BIN.exists(),
            f"拒绝覆盖现有路径或写入链接：{BIN}")


def main():
    parser = argparse.ArgumentParser(description="手动恢复项目内的媒体工具。", epilog=NEEDS)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--from-bin", type=Path, metavar="DIR",
                       help="离线复制、运行并验证指定可信目录中的 ffmpeg 和 ffprobe")
    modes.add_argument("--download", action="store_true", help="显式下载，仅支持 Apple 芯片 macOS 12+")
    args = parser.parse_args()
    check_target()
    with tempfile.TemporaryDirectory(dir=ROOT, prefix=".setup_media_") as tmp:
        folder = Path(tmp)
        stage = folder / "bin"
        stage.mkdir()
        checksums = prepare(stage, args.from_bin)
        versions = validate(folder)
        check_target()
        BIN.parent.mkdir(exist_ok=True)
        stage.rename(BIN)
    print(json.dumps(dict(bin=str(BIN), source="download" if args.download else "local",
                          versions=versions, sha256=checksums, ready=True), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired, tarfile.TarError, zipfile.BadZipFile,
            KeyError, IndexError, EOFError) as exc:
        sys.exit(f"媒体工具安装失败。{exc}")
