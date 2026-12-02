"""Read local SRT cues and match Korean lyric lines against local singing or speech."""

from __future__ import annotations

import codecs
import html
import math
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path
from statistics import median

from . import analysis


_CLOCK = r"(?:\d+:)?\d{1,2}:[0-5]\d(?:[,.]\d{1,3})?"
_TIMING = re.compile(rf"^\s*({_CLOCK})\s*-->\s*({_CLOCK})(?:\s+[^\r\n]*)?\s*$")
_SUBTITLE_TAG = re.compile(r"</?(?:i|b|u|s|font)(?:\s+[^>]*)?>|\{\\an[1-9]\}", re.I)


def _decode(data):
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        encodings = ["utf-32"]
    elif data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ["utf-16"]
    elif data.startswith(codecs.BOM_UTF8):
        encodings = ["utf-8-sig"]
    elif b"\x00" in data[:32] and len(data) % 2 == 0:
        # Some Windows editors save UTF-16 without a BOM. The first cue number and
        # timing line contain ASCII even when all subtitle text is Korean.
        encodings = ["utf-16-le" if data[1:2] == b"\x00" else "utf-16-be"]
    else:
        encodings = ["utf-8", "cp949"]
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            pass
    raise ValueError("SRT 문자 인코딩을 읽을 수 없습니다. UTF-8 또는 한글 Windows 인코딩으로 저장해 주세요.")


def _time(value):
    fields = value.replace(",", ".").split(":")
    if len(fields) == 3 and int(fields[1]) >= 60:
        raise ValueError("분 값은 0부터 59까지여야 합니다.")
    seconds = 0.0
    for field in fields:
        seconds = seconds * 60 + float(field)
    if not math.isfinite(seconds):
        raise ValueError("SRT 시간 값을 확인해 주세요.")
    return round(seconds, 3)


def import_srt(path):
    """Return project-time subtitles. Reject malformed cues before changing any state."""
    source = _decode(Path(path).read_bytes()).replace("\r\n", "\n").replace("\r", "\n").strip()
    if not source:
        raise ValueError("SRT 파일에 자막이 없습니다.")
    rows = []
    for number, block in enumerate(re.split(r"\n[ \t]*\n+", source), 1):
        lines = block.splitlines()
        if lines and lines[0].strip().isdigit():
            lines = lines[1:]
        stamp = _TIMING.fullmatch(lines[0]) if lines else None
        if not stamp or any("-->" in line and _TIMING.fullmatch(line) for line in lines[1:]):
            raise ValueError(f"SRT {number}번째 자막의 시간을 읽을 수 없습니다. 자막 사이는 빈 줄로 구분해 주세요.")
        at, end = (_time(value) for value in stamp.groups())
        content = html.unescape(_SUBTITLE_TAG.sub("", "\n".join(lines[1:]))).strip()
        if end <= at or not content:
            raise ValueError(f"SRT {number}번째 자막의 끝 시간과 문구를 확인해 주세요.")
        rows.append({"at": at, "end": end, "text": content})
    return sorted(rows, key=lambda row: row["at"])


def auto_lyrics(path, *, start=0, end=None, cache_dir=None):
    """Transcribe only the chosen music window. Return absolute source seconds."""
    rows = analysis.transcribe(path, start=start, end=end, cache_dir=cache_dir)
    if not rows:
        raise ValueError("이 음악 구간에서 한국어 가사를 인식하지 못했습니다. 노랫소리가 들리는 구간을 확인해 주세요.")
    return rows


def _heard(rows, start, end):
    chars, times = [], []
    last = start
    for cue in rows:
        left, right = max(last, cue["start"]), min(end, cue["end"])
        key = analysis._key(cue["text"])
        if not key or left >= right:
            continue
        tokens = cue.get("timed") or []
        good = (tokens and "".join(token[0] for token in tokens) == key
                and all(left <= a < b <= right for _, a, b in tokens)
                and all(a[2] <= b[1] for a, b in zip(tokens, tokens[1:])))
        pieces = tokens if good else [(key, left, right)]
        for part, first, limit in pieces:
            for i, ch in enumerate(part):
                a = first + (limit - first) * i / len(part)
                b = first + (limit - first) * (i + 1) / len(part)
                # If a line cuts through an untimed cue or subword token, the cue
                # really was heard, but its internal boundary is an interpolation.
                times.append((a, b, i == 0, i + 1 == len(part)))
                chars.append(ch)
        last = right
    return "".join(chars), times


def _match_lines(lines, rows, start, end):
    keys = [analysis._key(line) for line in lines]
    if any(not key for key in keys):
        bad = next(i for i, key in enumerate(keys, 1) if not key)
        raise ValueError(f"가사 {bad}번째 줄에는 부르는 말을 적어 주세요.")
    heard, clock = _heard(rows, start, end)
    if not heard:
        raise ValueError("이 구간에서 노랫말을 인식하지 못했습니다. 보컬이 들리는 음악 구간을 확인해 주세요.")
    expected = "".join(keys)
    # Global ordered matches let successive repeats use different physical cuts
    # of the same chorus. No recognized syllable can be assigned to two lines.
    offsets = [None] * len(expected)
    if expected == heard:
        offsets = list(range(len(expected)))
    else:
        # On long performances, avoid repeatedly exploring every pair of identical
        # syllables. On short songs keep even the most frequent chorus syllables.
        large = len(heard) * len(expected) > 16_000_000
        matcher = SequenceMatcher(None, expected, heard, autojunk=large)
        for a, b, count in matcher.get_matching_blocks():
            offsets[a:a + count] = range(b, b + count)
    repeats = Counter(keys)
    heard_counts = {key: heard.count(key) for key, n in repeats.items() if n > 1}
    aligned = []
    cursor = 0
    for line, key in zip(lines, keys):
        positions = [p for p in offsets[cursor:cursor + len(key)] if p is not None]
        cursor += len(key)
        fraction = len(positions) / len(key)
        row = {"text": line}
        if positions:
            first, last = positions[0], positions[-1]
            dense = len(positions) / (last - first + 1)
            contiguous = (len(key) < 3 or any(b - a == 1 for a, b in zip(positions, positions[1:])))
            exact = fraction == 1 and dense == 1
            anchor = (exact or len(key) >= 4 and fraction >= 0.65 and dense >= 0.65 and contiguous)
            if anchor and clock[last][1] - clock[first][0] <= max(20, len(key) * 1.5):
                reason = ""
                if not exact:
                    reason = "인식한 노랫말과 원문의 일부만 일치합니다."
                elif key in heard_counts and heard_counts[key] != repeats[key]:
                    reason = "인식된 후렴 반복 횟수가 원문과 다릅니다."
                elif not clock[first][2] or not clock[last][3]:
                    reason = "한 인식 구간을 여러 줄로 나누어 경계 시간을 추정했습니다."
                elif any(clock[i + 1][0] - clock[i][1] > 4 for i in range(first, last)):
                    reason = "한 줄 안에 긴 쉼이 있습니다."
                row.update(start=clock[first][0], end=clock[last][1], needs_review=bool(reason))
                if reason:
                    row["reason"] = reason
        aligned.append(row)
    return aligned


def _fill_gaps(rows, start, end):
    anchors = [row for row in rows if "start" in row]
    if len(anchors) < max(1, math.ceil(len(rows) * 0.18)):
        raise ValueError("원문과 맞는 소절을 충분히 찾지 못했습니다. 실제 부르는 순서와 후렴 반복을 확인해 주세요.")
    typical = median(row["end"] - row["start"] for row in anchors)
    i = 0
    while i < len(rows):
        if "start" in rows[i]:
            i += 1
            continue
        j = i + 1
        while j < len(rows) and "start" not in rows[j]:
            j += 1
        lower = rows[i - 1]["end"] if i else start
        upper = rows[j]["start"] if j < len(rows) else end
        # Preserve evidence-backed anchors. If the recognizer left no room for a
        # missing line, report the line instead of overwriting a neighboring time.
        if upper - lower < (j - i) / 30:
            raise ValueError(f"가사 {i + 1}번째 줄의 표시 시간을 확보하지 못했습니다. 노래 구간과 가사 순서를 확인해 주세요.")
        span = min(upper - lower, typical * (j - i) * 1.5)
        if i == 0:
            at = upper - span
        elif j == len(rows):
            at = lower
        else:
            at = (lower + upper - span) / 2
        for n, row in enumerate(rows[i:j]):
            row.update(start=at + span * n / (j - i), end=at + span * (n + 1) / (j - i),
                       needs_review=True, reason="노랫말을 찾지 못해 인접한 소절 사이에 임시 배치했습니다.")
        i = j
    for row in rows:
        row["start"] = max(start, min(end, round(row["start"], 3)))
        row["end"] = max(start, min(end, round(row["end"], 3)))
        if row["end"] <= row["start"]:
            raise ValueError("한 소절의 표시 시간이 너무 짧습니다. 노래 구간과 원문을 확인해 주세요.")
    return rows


def align_lyrics(path, text, *, start=0, end=None, cache_dir=None):
    """Place one original line per sung phrase and flag every inferred boundary."""
    if not isinstance(text, str):
        raise ValueError("가사 원문을 실제 부르는 순서대로 한 줄씩 넣어 주세요.")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        raise ValueError("가사 원문을 실제 부르는 순서대로 한 줄씩 넣어 주세요.")
    if len(lines) > 300 or sum(map(len, lines)) > 10000:
        raise ValueError("긴 공연은 곡별로 나누어 주세요. 한 번에 가사 300줄과 10,000자까지 맞출 수 있습니다.")
    source, left, right, streams = analysis._source_window(path, start, end)
    if "audio" not in streams:
        raise ValueError("선택한 자료에 음악이나 노랫소리 트랙이 없습니다.")
    heard = analysis._timed_speech(source, left, right, cache_dir)
    return _fill_gaps(_match_lines(lines, heard, left, right), left, right)


def request(text, heading, music=None):
    """Recognize a lyric tool request from its heading. Remaining lines are source text."""
    def has(pattern):
        return re.search(pattern, heading, re.IGNORECASE) is not None

    if not has(r"srt|가사|자막\s*파일|노랫말|노래.{0,10}받아\s*(?:쓰|적)"):
        return None
    if re.search(r'''["“「'‘『]''', text.splitlines()[0]) and not has(r"자동|원문|srt|자막\s*파일"):
        return None
    if has(r"[가-힣]+지\s*(?:마|말)"):
        return {"type": "reply", "message": "알겠습니다."}
    fields = {"music": music} if music else {}
    if has(r"srt|자막\s*파일") and has(r"불러|가져|열어|열기|추가|넣어|붙여|읽어|임포트|import"):
        return {"type": "action", "action": "import_srt", "message": "불러올 SRT 자막 파일을 선택해 주세요."}
    if has(r"가사|노랫말") and has(r"원문|싱크|동기화|시간.{0,10}맞|맞.{0,10}시간|타이밍"):
        first, _, rest = text.partition("\n")
        inline = first.partition(":")[2].strip() if ":" in first else ""
        original = "\n".join(s for s in (inline, rest) if s).strip()
        if not original:
            return {"type": "action", "action": "lyrics_tools", "message": "실제 부르는 순서대로 가사 원문을 한 줄씩 붙여 넣어 주세요.", **fields}
        return {"type": "action", "action": "align_lyrics", "text": original, **fields,
                "message": "선택한 음악을 듣고 원문 각 줄의 표시 시간을 맞춥니다."}
    if (has(r"가사|노랫말") and has(r"자동|인식|뽑아|추출|받아|만들|자막으로|달아|생성") or
            has(r"노래.{0,10}받아\s*(?:쓰|적)")):
        return {"type": "action", "action": "auto_lyrics", "message": "선택한 음악에서 한국어 가사를 인식합니다.", **fields}
    return None
