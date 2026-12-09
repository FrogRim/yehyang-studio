"""Find source-backed visual candidates and translate them to project time."""

import math
import re
import subprocess
import tempfile
from pathlib import Path

from . import analysis, local_ai, project, render

SIZE = 288


def _ff(args, *, data=None):
    command = [render._tool("ffmpeg"), "-hide_banner", "-nostdin", *map(str, args)]
    child = subprocess.run(command, stdin=subprocess.DEVNULL if data is None else None, input=data,
                           capture_output=True, check=False, timeout=90, creationflags=local_ai.NO_WINDOW)
    if child.returncode:
        raise ValueError("영상의 해당 구간을 읽을 수 없습니다. " + child.stderr.decode("utf-8", "replace")[-250:])
    return child


def voiced_end(source, match):
    start, end = match["at"], match["speech_end"]
    if end <= start:
        return end
    child = _ff(["-ss", start, "-t", end-start, "-i", source, "-vn",
                 "-af", "silencedetect=noise=-40dB:d=0.45", "-f", "null", "-"])
    events = re.findall(r"silence_start: ([0-9.]+).*?silence_end: ([0-9.]+)", child.stderr.decode("utf-8", "replace"), re.S)
    for left, right in events:
        if float(left) > 0 and abs(start + float(right) - end) < 0.08:
            return round(start + float(left), 3)
    return end


def _frame(source, at):
    image = _ff(["-v", "error", "-ss", max(0, at), "-i", source, "-map", "0:v:0", "-frames:v", "1",
                 "-vf", f"scale={SIZE}:{SIZE}:force_original_aspect_ratio=decrease,pad={SIZE}:{SIZE}:(ow-iw)/2:(oh-ih)/2",
                 "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]).stdout
    return image if len(image) == SIZE * SIZE * 3 else None


def _difference(a, b):
    # Sample RGB pixels throughout the frame, including the center of small hand movements.
    return sum(abs(x-y) for x, y in zip(a[::47], b[::47])) / len(a[::47])


def _board(frames, path):
    row = SIZE*3
    pixels = b"".join(f[y:y+row] for y in range(0, row*SIZE, row) for f in frames)
    image = f"P6\n{SIZE*len(frames)} {SIZE}\n255\n".encode() + pixels
    _ff(["-v", "error", "-y", "-f", "image2pipe", "-i", "pipe:0", "-frames:v", 1, path], data=image)


def _ranges(rows, phrase, position, directory):
    if not phrase:
        return [(position, position + 30)], "현재 재생 위치부터 30초 안", False
    anchors = []
    uncertain = False
    for c in rows:
        if c["kind"] != "video" or not render.probe(c["path"])["has_audio"]:
            continue
        hits = analysis.find_speech(c["path"], phrase, start=c["start"], end=c["start"]+c["duration"],
                                    cache_dir=directory)
        uncertain = uncertain or any(h["kind"] != "speech" for h in hits)
        anchors.extend(c["at"] - c["start"] + voiced_end(c["path"], h) for h in hits)
    return [(t, t+18) for t in anchors], f"‘{phrase}’라는 말이 끝난 뒤 18초 안", uncertain


def _collect(rows, windows):
    found = []
    for left, right in windows:
        for c in rows:
            begin, finish = max(left, c["at"]), min(right, c["end"])
            if finish-begin < 0.12:
                continue
            offset = c["at"]-c["start"]
            first, last = begin-offset, finish-offset
            photo = c["kind"] == "image"
            cuts = [] if photo else analysis.find_events(c["path"], "화면 전환 장면",
                                        start=max(c["start"], math.floor(first)), end=last, limit=25)
            shots = [first, *sorted(e["at"] for e in cuts if first+0.12 < e["at"] < last-0.12), last]
            for a, b in zip(shots, shots[1:]):
                previous = None
                for i in range(1 if photo else max(1, math.ceil((b-a)/2.5))):
                    t = a + 2.5*i
                    frame = _frame(c["path"], 0 if photo else min(t+0.24, (t+b)/2))
                    if frame is None or previous is not None and _difference(previous, frame) < 3:
                        continue
                    previous = frame
                    at = round(t+offset, 3)
                    if any(x[0]["clip"] == c["id"] and abs(x[0]["at"]-at) < 0.12 for x in found):
                        continue
                    found.append(({"at": at, "start": max(c["at"], at-0.6), "end": min(c["end"], at+2.2),
                                   "clip": c["id"], "label": f"{c['name']}  /  {project.time_text(at)}"},
                                  frame, c["path"], t, t if photo else b))
                    if len(found) >= 10:
                        return found
    return found


def _movement(item, cue, work):
    _, _, path, start, end = item
    span = min(1.5, end-start-0.06)
    if span < 0.25:
        return False
    frames = [_frame(path, start+0.03+span*i/3) for i in range(4)]
    if any(frame is None for frame in frames) or max(_difference(a, b) for a, b in zip(frames, frames[1:])) < 1.4:
        return False
    board = work / "motion.jpg"
    _board(frames, board)
    return local_ai.motion(board, cue)


def find(directory, timeline, plan, position):
    rows = project.timeline(timeline)
    cue = plan["query"]
    windows, scope, uncertain_speech = _ranges(rows, plan["phrase"], position, directory)
    if not windows:
        return [], False, f"영상에서 ‘{plan['phrase']}’라는 말을 찾지 못했습니다."
    items = _collect(rows, windows[:3])
    if not items:
        return [], False, f"{scope}에서 확인할 영상이 없습니다."
    limited = len(items) > 9 or len(windows) > 3
    items = items[:9]
    winners, uncertain = [], []
    kinetic = re.search(r"박수|손뼉|흔들|흔드|걸어|걷|뛰|춤|달리|일어서|움직", cue)
    with tempfile.TemporaryDirectory(dir=directory, prefix="frames-") as folder:
        work = Path(folder)
        for index in range(0, len(items), 3):
            group = items[index:index+3]
            board = work / "choices.jpg"
            _board([x[1] for x in group], board)
            verdict = local_ai.pick(board, cue, len(group))
            if verdict == "ambiguous":
                uncertain.extend(x[0] for x in group)
            elif verdict != "none":
                winner = group["ABC".index(verdict)]
                if not kinetic or _movement(winner, cue, work):
                    winners.append(winner[0])
                else:
                    uncertain.append(winner[0])
    unique = len(winners) == 1 and not uncertain and not limited and not uncertain_speech
    choices = sorted(winners + uncertain, key=lambda c: c["at"])
    if choices and uncertain_speech:
        return choices, False, f"‘{plan['phrase']}’와 비슷하게 들리는 말 뒤에서 찾았습니다. 구간을 재생해 확인해 주세요."
    if len(choices) == 1 and not unique and kinetic:
        return choices, False, f"{scope}에서 ‘{cue}’ 동작을 확인하기 어렵습니다. 이 구간을 재생해 보세요."
    message = (f"{scope}에서 ‘{cue}’ 장면을 찾았습니다." if unique else
               f"{scope}에서 ‘{cue}’에 해당하는 구간을 골라 주세요." if choices else
               f"{scope}에서 ‘{cue}’ 장면을 찾지 못했습니다.")
    return choices, unique, message
