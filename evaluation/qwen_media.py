"""Controlled local media for the bench. Frame extraction uses decoded video."""

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from qwen_trial import ROOT, WORK, infer, save

sys.path.insert(0, str(ROOT))
from church import analysis, render

FIXTURES = ROOT / "evaluation" / "fixtures"
VIDEO = FIXTURES / "congregation.mp4"
MUSIC = WORK / "background.wav"
FF = ROOT / "dist" / "예향Studio" / "vendor" / "ffmpeg"
os.environ["PATH"] = os.pathsep.join((str(FF), os.environ.get("PATH", "")))
ORDERS = {"v1": (2, 0, 1), "v2": (1, 2, 0)}


def ff(*args):
    command = [render._tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *map(str, args)]
    subprocess.run(command, check=True, stdin=subprocess.DEVNULL)


def make_video():
    FIXTURES.mkdir(exist_ok=True)
    # Source sheet has three independent square panels and no captions.
    for i in range(3):
        ff("-i", WORK / "contact.png", "-vf", f"crop=716:716:{724*i+4}:4,scale=480:480",
           "-frames:v", 1, WORK / f"still{i}.png")
    concat = WORK / "stills.ffconcat"
    concat.write_text("ffconcat version 1.0\nfile still0.png\nduration 10\n"
                      "file still1.png\nduration 4\nfile still2.png\nduration 5\nfile still2.png\n",
                      encoding="ascii")
    ff("-f", "concat", "-i", concat, "-i", WORK / "cue.wav", "-i", WORK / "tail-voice.wav",
       "-filter_complex", "[1:a]apad[a];[2:a]adelay=12000[b];[a][b]amix=inputs=2:normalize=0[s]",
       "-map", "0:v", "-map", "[s]", "-t", 19, "-r", 25, "-c:v", "libx264",
       "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", VIDEO)


def voiced_end(path, match):
    """If a long silence covers the ASR interval end, use the start of that silence."""
    start, end = match["at"], match["speech_end"]
    result = subprocess.run(
        [render._tool("ffmpeg"), "-hide_banner", "-nostdin", "-ss", str(start), "-t", str(end - start),
         "-i", str(path), "-vn", "-af", "silencedetect=noise=-40dB:d=0.45", "-f", "null", "-"],
        stdin=subprocess.DEVNULL, capture_output=True, check=True)
    text = result.stderr.decode("utf-8", "replace")
    for left, right in re.findall(r"silence_start: ([0-9.]+).*?silence_end: ([0-9.]+)", text, re.DOTALL):
        if float(left) > 0 and abs(start + float(right) - end) <= 0.08:
            return round(start + float(left), 3)
    return end


def prepare():
    if not VIDEO.is_file():
        make_video()
    if not MUSIC.is_file():
        ff("-f", "lavfi", "-i", "sine=frequency=997:duration=19", "-ar", "48000", MUSIC)
    cache = WORK / "speech-cache"
    cache.mkdir(exist_ok=True, parents=True)
    speech = analysis.find_speech(VIDEO, "함께 기도합시다", cache_dir=cache)
    if len(speech) != 1:
        raise ValueError(f"Expected one speech anchor in the stimulus: {speech}")
    anchor = voiced_end(VIDEO, speech[0])
    duration = render.probe(VIDEO)["duration"]
    # Measure shot times on the original video clock, then filter by the ASR anchor.
    events = analysis.find_events(VIDEO, "화면 전환 장면", limit=20)
    points = [anchor, *sorted(e["at"] for e in events if anchor + 0.3 < e["at"] < duration - 0.3)]
    if len(points) != 3:
        raise ValueError(f"Expected three post-speech shots in this test fixture: {points}; {events}")
    frames = []
    for i, point in enumerate(points):
        frame = WORK / f"frame-{i}.png"
        ff("-ss", point + 0.24, "-i", VIDEO, "-frames:v", 1, "-vf", "scale=288:288", frame)
        frames.append(frame)
    for key, order in ORDERS.items():
        args = [v for i in order for v in ("-i", frames[i])]
        ff(*args, "-filter_complex", "hstack=inputs=3", "-frames:v", 1, WORK / f"{key}.jpg")
    doc = {"transcript": analysis.transcribe(VIDEO, cache_dir=cache), "speech": speech,
           "voiced_end": anchor, "events": events, "points": points, "orders": ORDERS}
    save(WORK / "media.json", doc)
    print(json.dumps(doc, ensure_ascii=False), flush=True)
    return doc


def look(folder, board, target, *, minimum_image_tokens=None):
    prompt = ("한 장의 가로 이미지에 서로 다른 후보 세 장이 왼쪽부터 A, B, C 순서로 있다. "
              f"다음 장면을 고른다. 요청: {target}. "
              "사람의 머리와 손을 보고 판단한다. 한 장만 맞으면 해당 글자, "
              "없으면 none, 여러 장이 맞으면 ambiguous. "
              'JSON 한 줄만 답한다: {"choice":"A|B|C|none|ambiguous"}.')
    return infer(folder, "4B", prompt, image=board, minimum_image_tokens=minimum_image_tokens)


def vision_trials(plan_dir, minimum_image_tokens):
    group = "vision" if minimum_image_tokens is None else f"vision-{minimum_image_tokens}"
    for case in ("prayer", "wave", "no_scene"):
        plan = json.loads((plan_dir / "4B" / case / "result.json").read_text(encoding="utf-8"))
        search = next(step for step in plan["output"]["steps"] if step["op"] == "find_scene")
        for board in ORDERS:
            result = look(plan_dir / group / case / board, WORK / f"{board}.jpg", search["visual"],
                          minimum_image_tokens=minimum_image_tokens)
            print(case, board, json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--vision-smoke", action="store_true")
    parser.add_argument("--evaluate", type=Path, help="Directory of frozen text runs")
    parser.add_argument("--minimum-image-tokens", type=int)
    opt = parser.parse_args()
    prepare()
    if opt.vision_smoke:
        print(look(WORK / "vision-smoke", WORK / "v1.jpg", "네 사람이 모두 고개를 숙이고 있다"))
    if opt.evaluate:
        vision_trials(opt.evaluate, opt.minimum_image_tokens)
