#!/usr/bin/env python3
"""Explicit installer for the local ASR runtime. Never invoked during media processing."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

sys.dont_write_bytecode = True
from local_asr import MODEL_DIR, ROOT, interpreter

BASE = "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
ARCHIVE = MODEL_DIR + ".tar.bz2"
ARCHIVE_SHA = "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63"
VAD = "silero_vad.onnx"
VAD_SHA = "6b99cbfd39246b6706f98ec13c7c50c6b299181f2474fa05cbc8046acc274396"
FILES = {
    "model.int8.onnx": "12ca1a2ae7ecf3e0019ef2822307ee0b5cadc9196569e379b4c4026f8205276d",
    "tokens.txt": "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
    "README.md": "721841358d4faa38b0a674bdfc7d5d3cfdf0fafd314aea5dd3280eb09d1af828",
}
PACKAGES = ["sherpa-onnx==2.0.4", "sherpa-onnx-core==2.0.4", "numpy==2.5.5"]


def verify(path, expected):
    h = hashlib.sha256()
    with path.open("rb") as source:
        for part in iter(lambda: source.read(1024 * 1024), b""):
            h.update(part)
    if h.hexdigest() != expected:
        raise ValueError(f"SHA-256 校验失败，停止安装：{path}")


def fetch(name, dest, sha):
    subprocess.run(["curl", "--fail", "--silent", "--show-error", "--location", "--retry",
                    "3", "--proto", "=https", "--connect-timeout", "30", "--max-time", "900",
                    BASE + name, "--output", str(dest)], check=True)
    verify(dest, sha)


def unpack(archive, stage):
    verify(archive, ARCHIVE_SHA)
    folder = stage / MODEL_DIR
    folder.mkdir()
    # Only extract the three fixed regular files. Ignore bundled demos and all other paths.
    with tarfile.open(archive, "r|bz2") as tar:
        for member in tar:
            name = Path(member.name).name
            if member.name == f"{MODEL_DIR}/{name}" and member.isfile() and name in FILES:
                with tar.extractfile(member) as src, (folder / name).open("xb") as dst:
                    shutil.copyfileobj(src, dst)
    for name, sha in FILES.items():
        verify(folder / name, sha)


def install_env(stage, scratch, cache):
    uv = shutil.which("uv")
    if not uv:
        raise ValueError("请先准备 uv 和 Python 3.12，安装器不会改动系统环境。")
    uv_cache = cache / "uv-cache" if cache else scratch / "uv-cache"
    if cache and not uv_cache.is_dir():
        raise ValueError(f"离线缓存需要包含已下载 Python 包的目录：{uv_cache}")
    opts = ["--cache-dir", str(uv_cache), "--no-python-downloads"]
    subprocess.run([uv, "venv", "--python", "3.12", "--no-project", "--relocatable",
                    "--offline", *opts, str(stage / ".venv")], check=True)
    subprocess.run([uv, "pip", "install", *opts, *(["--offline"] if cache else []),
                    "--only-binary", ":all:", "--python", str(interpreter(stage)), *PACKAGES],
                   check=True)


def validate(home):
    for name, sha in FILES.items():
        verify(home / MODEL_DIR / name, sha)
    verify(home / VAD, VAD_SHA)
    if not interpreter(home).is_file():
        raise ValueError("缺少本地虚拟环境。")
    # Actually open both models. Loading these weights requires no audio and no network.
    subprocess.run([str(interpreter(home)), "-B", "-I", "-c", """
import sys, numpy, sherpa_onnx as so
model, tokens, vad = sys.argv[1:]
rec = so.OfflineRecognizer.from_sense_voice(model=model, tokens=tokens, provider='cpu')
config = so.VadModelConfig()
config.silero_vad.model = vad
config.sample_rate = 16000
detector = so.VoiceActivityDetector(config, buffer_size_in_seconds=30)
""", str(home / MODEL_DIR / "model.int8.onnx"), str(home / MODEL_DIR / "tokens.txt"),
                    str(home / VAD)], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home", type=Path, default=ROOT / ".asr",
                        help="新安装目录，默认使用技能目录下的 .asr")
    parser.add_argument("--offline-cache", type=Path, help="仅使用指定目录中的归档和 uv 缓存，禁止联网")
    args = parser.parse_args()
    if args.home.expanduser().is_symlink():
        raise ValueError("安装位置不能是符号链接。")
    home = args.home.expanduser().resolve()
    cache = args.offline_cache.expanduser().resolve() if args.offline_cache else None
    if home.exists() and (not home.is_dir() or any(home.iterdir())):
        try:
            validate(home)
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            raise ValueError(f"已有目录不完整或版本不符，请另选新的 --home。{exc}") from exc
        action = "existing_verified"
    else:
        home.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=home.parent, prefix=".setup_asr_") as tmp:
            scratch = Path(tmp)
            stage = scratch / "engine"
            stage.mkdir()
            install_env(stage, scratch, cache)
            if cache:
                archive = cache / "sense.tar.bz2"
                if not archive.exists():
                    archive = cache / ARCHIVE
                verify(cache / VAD, VAD_SHA)
                shutil.copyfile(cache / VAD, stage / VAD)
            else:
                archive = scratch / ARCHIVE
                fetch(ARCHIVE, archive, ARCHIVE_SHA)
                fetch("silero_vad_v5.onnx", stage / VAD, VAD_SHA)
            unpack(archive, stage)
            validate(stage)
            stage.rename(home)
        action = "installed"
    print(json.dumps(dict(home=str(home), action=action, ready=True, offline=bool(cache)),
                     ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, tarfile.TarError, subprocess.CalledProcessError) as exc:
        sys.exit(f"本地语音模型安装失败。{exc}")
