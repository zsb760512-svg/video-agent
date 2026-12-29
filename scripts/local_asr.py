#!/usr/bin/env python3
"""Offline SenseVoice ASR. Accept 16 kHz WAV, preserve CTC times and disfluencies."""
import argparse
import json
import math
import os
from pathlib import Path
import sys
import wave

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
RATE = 16000
ENGINE = "sherpa-onnx/SenseVoice"


def home_path():
    explicit = os.environ.get("VIDEO_AGENT_ASR_HOME")
    if explicit:
        return Path(explicit).expanduser().resolve()
    default = ROOT / ".asr"
    return default


def interpreter(home):
    return home / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def model_paths(home, path):
    location = path.expanduser().resolve() if path else home
    if location.is_dir():
        options = [location / MODEL_DIR, location]
        options.extend(sorted(location.glob("sherpa-onnx-sense-voice-*"), reverse=True))
        location = next((d / f for d in options for f in ("model.int8.onnx", "model.onnx")
                         if (d / f).is_file()), options[0] / "model.int8.onnx")
    return location, location.with_name("tokens.txt")


def check(home, model, tokens):
    state = dict(engine=ENGINE, home=str(home), python=sys.executable, model=str(model),
                 tokens=str(tokens), silero_vad=(home / "silero_vad.onnx").is_file(),
                 ready=False, errors=[])
    for f in (model, tokens):
        if not f.is_file() or f.stat().st_size < 1024:
            state["errors"].append(f"模型或词表缺失或不完整：{f}")
    try:
        import numpy
        import sherpa_onnx
        state.update(numpy=numpy.__version__, sherpa_onnx=sherpa_onnx.__version__)
        if not hasattr(sherpa_onnx.OfflineRecognizer, "from_sense_voice"):
            state["errors"].append("sherpa-onnx 不支持 SenseVoice。")
    except (ImportError, OSError) as e:
        state["errors"].append(str(e))
    state["ready"] = not state["errors"]
    return state


def windows(wav, np):
    """Use a single decode for short clips. Split long audio in quiet areas with context."""
    total = wav.getnframes()
    if not total:
        raise ValueError("WAV 为空。")
    start = 0
    while start < total:
        left = max(0, start - RATE // 2)
        wav.setpos(left)
        count = min(total - left, 28 * RATE + start - left)
        audio = np.frombuffer(wav.readframes(count), dtype="<i2").astype(np.float32) / 32768
        if len(audio) != count:
            raise ValueError("WAV 数据不完整。")
        end = total
        if total - start > 28 * RATE:
            step = RATE // 100
            # Seek the quietest 180 ms between 18 and 27 seconds, keeping every sample.
            section = audio[start - left + 18 * RATE:start - left + 27 * RATE]
            energy = np.mean(section.reshape(-1, step) ** 2, axis=1)
            valley = int(np.argmin(np.convolve(energy, np.ones(18), mode="valid"))) + 9
            end = start + 18 * RATE + valley * step
        right = min(total, end + RATE // 2)
        yield audio[:right - left], left / RATE, start / RATE, end / RATE
        start = end


def recognize(recognizer, wav, np):
    # Leave lexical fillers intact. CTC gives a time point, not a forced alignment interval.
    points = []
    whitespace = ""
    for audio, base, start, end in windows(wav, np):
        if not np.any(audio):
            continue
        stream = recognizer.create_stream()
        stream.accept_waveform(RATE, audio)
        recognizer.decode_stream(stream)
        r = stream.result
        if len(r.tokens) != len(r.timestamps) or (r.text.strip() and not r.tokens):
            raise ValueError("模型未返回与文字匹配的时间戳，请更换对应的 SenseVoice 模型。")
        scores = r.ys_log_probs if len(r.ys_log_probs) == len(r.tokens) else None
        for i, (token, time) in enumerate(zip(r.tokens, r.timestamps)):
            time = base + max(0, time)
            if not start <= time < end or token.startswith("<|"):
                continue
            token = token.replace("▁", " ")
            if not token.strip():
                whitespace = " "
                continue
            confidence = None
            if scores is not None and math.isfinite(scores[i]) and scores[i] <= 0:
                confidence = round(math.exp(scores[i]), 5)
            text = (" " if whitespace or token.startswith(" ") else "") + token.strip()
            whitespace = ""
            points.append((round(time, 3), text, confidence))
    return points


def group_tokens(points, duration):
    """Break for readability after long gaps. Keep the model's time axis unchanged."""
    segments = []
    group = []
    for i, (start, token, score) in enumerate(points):
        nxt = points[i + 1][0] if i + 1 < len(points) else duration
        end = round(min(nxt, start + .24, duration), 3)
        if end <= start:
            continue
        group.append(dict(start=start, end=end, text=token, confidence=score))
        if (nxt - start >= .5 or i + 1 == len(points)
                or end - group[0]["start"] >= 12):
            text = "".join(w["text"] for w in group).strip()
            segments.append(dict(start=group[0]["start"], end=end, text=text,
                                 confidence=None, words=group))
            group = []
    return segments


def transcribe(a, model, tokens):
    import numpy as np
    import sherpa_onnx
    if a.output.exists() or a.output.is_symlink():
        raise ValueError(f"输出已存在，请换一个新路径：{a.output}")
    with wave.open(str(a.input), "rb") as wav:
        if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (1, RATE, 2):
            raise ValueError("输入必须是单声道、16 kHz、16 位 PCM WAV。")
        duration = wav.getnframes() / RATE
        recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=str(model), tokens=str(tokens), language=a.language, provider="cpu",
            num_threads=a.threads, use_itn=False)
        points = recognize(recognizer, wav, np)
    segments = group_tokens(points, duration)
    result = dict(engine=ENGINE, segments=segments, duration=duration, language=a.language,
                  model=model.parent.name, timing="ctc_emission_seconds_estimated_end")
    a.output.parent.mkdir(parents=True, exist_ok=True)
    with a.output.open("x", encoding="utf8") as dst:
        json.dump(result, dst, ensure_ascii=False, indent=2, allow_nan=False)
        dst.write("\n")
    print(json.dumps(dict(output=str(a.output), duration=duration, segments=len(segments),
                          tokens=sum(len(s["words"]) for s in segments)), ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="检查本地模型和运行环境")
    trans = commands.add_parser("transcribe", help="离线生成含逐字时刻的 JSON")
    for sub in (doctor, trans):
        sub.add_argument("--model", type=Path, help="含词表的模型目录，或其中的 ONNX 文件")
    trans.add_argument("input", type=Path)
    trans.add_argument("--output", type=Path, required=True)
    trans.add_argument("--language", choices=["auto", "zh", "yue", "en", "ja", "ko"], default="auto")
    trans.add_argument("--threads", type=int, default=3)
    args = parser.parse_args()

    home = home_path()
    python = interpreter(home)
    if python.is_file() and Path(sys.prefix).resolve() != (home / ".venv").resolve():
        if os.environ.get("_VA_ASR_VENV") == str(python):
            raise ValueError(f"无法启动本地虚拟环境：{python}")
        os.execve(str(python), [str(python), "-B", str(Path(__file__).resolve()), *sys.argv[1:]],
                  dict(os.environ, _VA_ASR_VENV=str(python)))
    model, tokens = model_paths(home, args.model)
    state = check(home, model, tokens)
    if args.command == "doctor":
        print(json.dumps(state, ensure_ascii=False, indent=2))
        return
    if not state["ready"]:
        raise ValueError("；".join(state["errors"]) + "。请先运行 python3 scripts/setup_asr.py。")
    if args.threads < 1:
        raise ValueError("线程数必须为正数。")
    transcribe(args, model, tokens)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, wave.Error, EOFError) as exc:
        sys.exit(f"离线 ASR · {exc}")
