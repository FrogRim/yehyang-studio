"""Find edit points in local media. All returned times are source seconds."""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import wave
from array import array
from difflib import SequenceMatcher
from functools import lru_cache
from pathlib import Path
from statistics import median


class AnalysisError(ValueError):
    """A message that the editor can display when media analysis fails."""


ROOT = Path(__file__).resolve().parent.parent
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:e[-+]?\d+)?"
META_PIPE = r":file='pipe\:1'"
# Bump when the recognizer options, timestamp conversion or stored row layout changes.
TRANSCRIPT_FORMAT = 2
LOG = logging.getLogger(__name__)


def _tool(name):
    executable = name + (".exe" if os.name == "nt" else "")
    roots = [ROOT, Path(sys.executable).resolve().parent]
    for root in roots:
        for directory in (
            root / "vendor" / "ffmpeg",
            root / "vendor" / "ffmpeg" / "bin",
            root / "bin",
            root,
        ):
            candidate = directory / executable
            if candidate.is_file():
                return str(candidate)
    system_tool = shutil.which(name)
    if system_tool:
        return system_tool
    raise AnalysisError(
        f"{name} 실행 파일을 찾을 수 없습니다. 프로그램 폴더를 확인해 주세요."
    )


def _whisper():
    for root in [ROOT, Path(sys.executable).resolve().parent]:
        directory = root / "vendor" / "whisper"
        exe = directory / ("whisper-cli.exe" if os.name == "nt" else "whisper-cli")
        model = directory / "ggml-model.bin"
        if exe.is_file() and model.is_file():
            return exe, model
    raise AnalysisError(
        "한국어 음성 인식 파일을 찾을 수 없습니다. vendor/whisper 폴더를 확인해 주세요."
    )


def _run(args, *, cwd=None):
    result = subprocess.run(
        args,
        cwd=cwd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        creationflags=NO_WINDOW,
        check=False,
    )
    if result.returncode:
        detail = result.stderr.decode("utf-8", errors="replace").strip()
        raise AnalysisError(
            f"{Path(args[0]).name} 실행 실패 ({result.returncode})\n{detail}"
        )
    return result.stdout.decode("utf-8", errors="replace")


def _source_window(path, start, end):
    source = Path(path).resolve()
    if not source.is_file():
        raise AnalysisError(f"원본 파일을 찾을 수 없습니다. {source}")
    info = json.loads(
        _run(
            [
                _tool("ffprobe"),
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-show_entries",
                "format=duration:stream=index,codec_type,duration:stream_disposition=attached_pic",
                "-of",
                "json",
                str(source),
            ]
        )
    )
    streams = info.get("streams", [])
    durations = []
    for item in [info.get("format", {}), *streams]:
        try:
            value = float(item.get("duration", 0))
        except (ValueError, TypeError):
            continue
        if math.isfinite(value):
            durations.append(value)
    length = max(durations, default=0)
    if length <= 0:
        raise AnalysisError(
            "재생 길이를 확인할 수 없습니다. 영상 또는 소리 파일을 골라 주세요."
        )
    start = float(start)
    end = length if end is None else float(end)
    if (
        not math.isfinite(start)
        or not math.isfinite(end)
        or start < 0
        or min(end, length) <= start
    ):
        raise AnalysisError("분석 구간의 시작과 끝을 확인해 주세요.")
    streams_by_type = {}
    for stream in streams:
        if not stream.get("disposition", {}).get("attached_pic", 0):
            streams_by_type.setdefault(stream["codec_type"], stream["index"])
    return source, start, min(end, length), streams_by_type


def _input(source, start, end):
    return [
        _tool("ffmpeg"),
        "-hide_banner",
        "-nostdin",
        "-v",
        "error",
        "-protocol_whitelist",
        "file,pipe",
        "-ss",
        str(start),
        "-t",
        str(end - start),
        "-i",
        str(source),
    ]


def _audible(wav):
    # Digital silence can otherwise make Whisper invent a sentence.
    with wave.open(str(wav), "rb") as sound:
        while block := sound.readframes(16000):
            samples = array("h", block)
            if sys.byteorder != "little":
                samples.byteswap()
            if max(samples) > 32 or min(samples) < -32:
                return True
    return False


def _key(text):
    return "".join(
        ch for ch in unicodedata.normalize("NFKC", text).casefold() if ch.isalnum()
    )


def _seconds(bounds, offset, end):
    left = min(end, max(offset, round(offset + bounds["from"] / 1000, 3)))
    right = min(end, max(left, round(offset + bounds["to"] / 1000, 3)))
    return left, right


def _read_transcript(file, start, end):
    # Some BPE tokens contain partial UTF-8 characters. The complete segment text is valid.
    data = json.loads(file.read_text(encoding="utf-8-sig", errors="replace"))
    result = []
    for segment in data["transcription"]:
        text = segment["text"].strip()
        left, right = _seconds(segment["offsets"], start, end)
        if right <= left or not _key(text) or re.fullmatch(r"[\[(].*?[\])]", text):
            continue
        timed = []
        for token in segment.get("tokens", []):
            piece = token["text"].strip()
            if piece.startswith("[_") or not _key(piece):
                continue
            tok_start, tok_end = _seconds(token["offsets"], start, end)
            tok_start = min(right, max(left, tok_start))
            timed.append((_key(piece), tok_start, max(tok_start, min(right, tok_end))))
        if "".join(item[0] for item in timed) != _key(text):
            timed = []
        result.append({"start": left, "end": right, "text": text, "timed": timed})
    return result


@lru_cache(maxsize=4)
def _transcript(source, start, end, audio_index, model, exe, signature):
    # The signature invalidates the in-process cache when media or tools change.
    with tempfile.TemporaryDirectory(prefix="filmcraft-voice-") as temp:
        work = Path(temp)
        wav = work / "audio.wav"
        _run(
            [
                *_input(source, start, end),
                "-map",
                f"0:{audio_index}",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-c:a",
                "pcm_s16le",
                str(wav),
            ]
        )
        if not _audible(wav):
            return []
        # The command line tool uses narrow paths in some Windows builds.
        # Run in a Unicode-capable working directory with ASCII argument names.
        if str(model).isascii():
            model_argument = str(model)
        else:
            local_model = work / "model.bin"
            try:
                os.link(model, local_model)
            except OSError:
                shutil.copyfile(model, local_model)
            model_argument = local_model.name
        _run(
            [
                str(exe),
                "-m",
                model_argument,
                "-f",
                wav.name,
                "-l",
                "ko",
                "-ng",
                "-mc",
                "0",
                "-sns",
                "-ml",
                "24",
                "-sow",
                "-t",
                str(min(8, os.cpu_count() or 1)),
                "-np",
                "-ojf",
                "-of",
                "speech",
            ],
            cwd=work,
        )
        output = work / "speech.json"
        if not output.is_file():
            raise AnalysisError("음성 인식기가 결과를 기록하지 못했습니다.")
        return _read_transcript(output, start, end)


def _json_bytes(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":")
    ).encode("utf-8")


def _signature(source, start, end, audio_index, model, exe):
    identity = [TRANSCRIPT_FORMAT, start, end, audio_index]
    dependencies = [
        source,
        model,
        exe,
        Path(_tool("ffmpeg")),
        *sorted(exe.parent.glob("*.dll")),
    ]
    for path in dependencies:
        stat = path.stat()
        identity.append(
            [os.path.normcase(str(path)), stat.st_size, stat.st_mtime_ns, stat.st_ino]
        )
    return hashlib.sha256(_json_bytes(identity)).hexdigest()


def _load_cached(file):
    try:
        record = json.loads(file.read_bytes())
        rows = record["rows"]
        if (
            not isinstance(rows, list)
            or record["id"] != file.stem
            or record["sha256"] != hashlib.sha256(_json_bytes(rows)).hexdigest()
        ):
            raise ValueError("저장한 분석 결과가 일치하지 않습니다.")
        return rows
    except FileNotFoundError:
        return None
    except (OSError, ValueError, TypeError, KeyError) as error:
        LOG.warning("한국어 음성을 다시 분석합니다. %s", error)
        return None


def _save_cached(file, rows):
    record = {
        "id": file.stem,
        "sha256": hashlib.sha256(_json_bytes(rows)).hexdigest(),
        "rows": rows,
    }
    temp = None
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=file.parent, suffix=".tmp", delete=False
        ) as target:
            temp = Path(target.name)
            target.write(_json_bytes(record))
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp, file)
    except OSError as error:
        LOG.warning("한국어 음성 분석 결과를 임시 저장하지 못했습니다. %s", error)
    finally:
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
            except OSError as error:
                LOG.warning("음성 분석 임시 파일을 정리하지 못했습니다. %s", error)


def _timed_speech(path, start, end, cache_dir=None):
    source, start, end, streams = _source_window(path, start, end)
    if "audio" not in streams:
        raise AnalysisError("이 영상에는 소리 트랙이 없습니다.")
    exe, model = _whisper()
    args = source, start, end, streams["audio"], model, exe
    signature = _signature(*args)
    if cache_dir is None:
        return _transcript(*args, signature)
    file = Path(cache_dir) / "speech-cache" / (signature + ".json")
    cached = _load_cached(file)
    if cached is not None:
        return cached
    rows = _transcript(*args, signature)
    if _signature(*args) != signature:
        raise AnalysisError(
            "분석하는 동안 원본 또는 음성 인식기가 변경되었습니다. 다시 시도해 주세요."
        )
    _save_cached(file, rows)
    return rows


def transcribe(path, *, start=0, end=None, cache_dir=None):
    """Return Korean captions as {start, end, text}, clipped to the source range."""
    return [
        {k: row[k] for k in ("start", "end", "text")}
        for row in _timed_speech(path, start, end, cache_dir)
    ]


def _caption_groups(rows):
    groups = []
    current = []
    for row in rows:
        if current and row["start"] - current[-1]["end"] > 1.5:
            groups.append(current)
            current = []
        current.append(row)
    if current:
        groups.append(current)
    return groups


def _matching_offsets(haystack, needle):
    position = haystack.find(needle)
    while position != -1:
        yield position, position + len(needle) - 1
        position = haystack.find(needle, position + len(needle))


def _speech_matches(rows, query):
    points = []
    for group in _caption_groups(rows):
        chars = []
        owners = []
        for index, row in enumerate(group):
            pieces = row.get("timed") or [(_key(row["text"]), row["start"], row["end"])]
            for piece, start, end in pieces:
                chars.append(piece)
                owners.extend([(start, end, index)] * len(piece))
        for left, right in _matching_offsets("".join(chars), query):
            at, _, first = owners[left]
            _, finish, last = owners[right]
            if at >= group[-1]["end"]:
                continue
            preview_start = max(group[0]["start"], round(at - 0.45, 3))
            preview_end = min(group[-1]["end"], round(max(at, finish) + 0.5, 3))
            if preview_end <= preview_start:
                continue
            if points and points[-1]["at"] == at:
                continue
            points.append(
                {
                    "start": preview_start,
                    "end": preview_end,
                    "at": at,
                    "speech_end": finish,
                    "kind": "speech",
                    "label": " ".join(row["text"] for row in group[first : last + 1]),
                }
            )
    return points


def search_speech(segments, query, *, limit=5):
    """Find exact or close transcribed phrases. Never guess a point for unmatched speech."""
    needle = _key(query)
    if not needle:
        raise AnalysisError("찾을 말을 입력해 주세요.")
    points = _speech_matches(segments, needle)
    if points or len(needle) < 4:
        return points[:limit]
    similar = []
    for row in segments:
        line = _key(row["text"])
        anchor = SequenceMatcher(
            None, needle, line, autojunk=False
        ).find_longest_match()
        offset = max(0, anchor.b - anchor.a)
        sample = line[offset : offset + len(needle)]
        match = SequenceMatcher(None, needle, sample, autojunk=False).ratio()
        if match >= 0.76:
            similar.append(
                (
                    match,
                    {
                        "start": row["start"],
                        "end": row["end"],
                        "at": row["start"],
                        "speech_end": row["end"],
                        "kind": "similar-speech",
                        "label": f"비슷하게 들리는 말 “{row['text']}”",
                    },
                )
            )
    similar.sort(key=lambda item: -item[0])
    return [item[1] for item in similar[:limit]]


def find_speech(path, query, *, start=0, end=None, limit=5, cache_dir=None):
    """Find a spoken phrase using the recognizer's token timings when available."""
    return search_speech(_timed_speech(path, start, end, cache_dir), query, limit=limit)


def _levels(source, start, end, index, *, audio):
    key = "lavfi.astats.Overall.RMS_level" if audio else "lavfi.scd.score"
    if audio:
        graph = (
            "aformat=channel_layouts=mono,aresample=8000,asetpts=PTS-STARTPTS,"
            "asetnsamples=n=2000:p=0,astats=metadata=1:reset=1:"
            "measure_perchannel=none:measure_overall=RMS_level,ametadata"
        )
    else:
        graph = "setpts=PTS-STARTPTS,fps=6,scale=240:-2,scdet=threshold=8:sc_pass=1,metadata"
    output = _run(
        [
            *_input(source, start, end),
            "-map",
            f"0:{index}",
            "-af" if audio else "-vf",
            f"{graph}=print:key={key}{META_PIPE}",
            "-f",
            "null",
            "-",
        ]
    )
    pattern = rf"pts_time:({NUMBER})[^\n]*\n{re.escape(key)}=(-inf|{NUMBER})"
    return [
        (float(t) + start, max(-90.0, float(x))) for t, x in re.findall(pattern, output)
    ]


def _audio_events(levels, end, query):
    quiet = any(word in query for word in ("무음", "침묵", "조용", "멈", "끊", "묵음"))
    resume = any(word in query for word in ("다시", "시작", "끝나", "끝난", "끝날"))
    if quiet or resume:
        events = []
        quiet_since = None
        for t, level in [*levels, (end, 0)]:
            if level < -43:
                if quiet_since is None:
                    quiet_since = t
                continue
            if quiet_since is not None and t - quiet_since >= 0.5:
                if resume and t < end:
                    events.append(
                        (t - quiet_since, t, "소리가 다시 시작되는 부분", "sound-start")
                    )
                elif not resume:
                    events.append(
                        (
                            t - quiet_since,
                            quiet_since,
                            f"{t - quiet_since:.1f}초간 조용한 부분",
                            "silence",
                        )
                    )
            quiet_since = None
        return events
    events = []
    if "웃" in query:
        label = "소리가 커진 부분. 웃음인지 들어 보세요."
    elif "박수" in query:
        label = "소리가 커진 부분. 박수인지 들어 보세요."
    else:
        label = "소리가 커진 부분"
    for i in range(2, len(levels)):
        t, level = levels[i]
        baseline = median(item[1] for item in levels[max(0, i - 8) : i])
        # The cut point is the onset, rather than a later equally loud window.
        rise = level - max(-60, baseline)
        onset = level - max(-60, levels[i - 1][1])
        if level > -40 and rise >= 5 and onset >= 3:
            events.append((rise + 0.15 * level, t, label, "sound-rise"))
    return events


def find_events(path, query, *, start=0, end=None, limit=5):
    """Return real audio or image changes. Sound changes need a listener to identify laughter."""
    source, start, end, streams = _source_window(path, start, end)
    sound = any(
        word in query
        for word in (
            "웃",
            "박수",
            "소리",
            "음량",
            "침묵",
            "무음",
            "묵음",
            "조용",
            "말",
            "음악",
            "노래",
        )
    )
    visual = any(
        word in query for word in ("장면", "화면", "전환", "모습", "등장", "컷")
    )
    events = []
    if "audio" in streams and (sound or not visual):
        levels = _levels(source, start, end, streams["audio"], audio=True)
        events.extend(_audio_events(levels, end, query))
    if "video" in streams and (not sound or visual and not events):
        for t, score in _levels(source, start, end, streams["video"], audio=False):
            events.append((score, t, "화면이 바뀌는 부분", "scene"))
    selected = []
    for _, t, label, kind in sorted(events, key=lambda item: -item[0]):
        if start <= t < end and all(abs(t - item["at"]) >= 1.25 for item in selected):
            selected.append(
                {
                    "at": round(t, 3),
                    "start": round(max(start, t - 0.8), 3),
                    "end": round(min(end, t + 2), 3),
                    "label": label,
                    "kind": kind,
                }
            )
            if len(selected) >= limit:
                break
    return sorted(selected, key=lambda item: item["at"])


def _main():
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        options = {"start": request.get("start", 0), "end": request.get("end")}
        action = request["action"]
        if action in ("speech", "transcribe"):
            options["cache_dir"] = request.get("cache_dir")
        if action == "transcribe":
            results = transcribe(request["path"], **options)
        elif action in ("speech", "events"):
            operation = find_speech if action == "speech" else find_events
            results = operation(request["path"], request["query"], **options)
        else:
            raise AnalysisError("분석 요청의 종류를 확인해 주세요.")
    except (ValueError, KeyError, TypeError, OSError, wave.Error) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False))
        return 1
    print(json.dumps({"ok": True, "results": results}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
