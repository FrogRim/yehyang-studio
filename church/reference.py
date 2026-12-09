"""Measure the timing of a local reference and apply that timing to still photos."""

from __future__ import annotations

import math
import re
from bisect import bisect_right
from copy import deepcopy
from pathlib import Path
from statistics import mean, median

from . import analysis, project, render


def analyze(path):
    """Detect visual changes at six samples per second, independently of the audio track."""
    source = Path(path).resolve()
    info = render.probe(source)
    if info["kind"] != "video":
        raise ValueError("화면 전환을 살펴볼 참고 영상 파일을 선택해 주세요.")
    duration = info["duration"]
    # scdet marks individual cut frames. Passing every frame to the null muxer also
    # gives the true picture endpoint if the soundtrack continues after the last image.
    graph = ("setpts=PTS-STARTPTS,fps=6,scale=240:-2,scdet=threshold=8,"
             f"metadata=print:key=lavfi.scd.time{analysis.META_PIPE}")
    log = analysis._run([
        *analysis._input(source, 0, duration), "-map", f"0:{info['video_index']}",
        "-vf", graph, "-progress", "pipe:1", "-nostats", "-f", "null", "-",
    ])
    progress = re.findall(r"^out_time_us=(\d+)", log, re.MULTILINE)
    visual_end = min(duration, int(progress[-1]) / 1_000_000) if progress else 0
    times = sorted({float(value) for value in re.findall(
        rf"^lavfi\.scd\.time=({analysis.NUMBER})", log, re.MULTILINE
    )})
    cuts = [at for at in times if 0 < at < visual_end]
    result = {"cuts": len(cuts), "duration": round(duration, 3), "typical": None}
    summary = f"참고 영상은 {project.time_text(duration)}이고, 뚜렷한 화면 변화가 {len(cuts)}곳에서 감지됐습니다."
    if len(cuts) < 2:
        result["message"] = summary + " 사진 길이를 정할 만큼 장면이 자주 바뀌지 않았습니다."
        return result
    edges = [0.0, *cuts, visual_end]
    spans = [right - left for left, right in zip(edges, edges[1:])]
    typical = round(median(spans), 3)
    result.update(typical=typical, message=(
        f"{summary} 장면 길이의 중앙값은 {project.time_text(typical)}, 평균은 {project.time_text(mean(spans))}입니다. "
        "이 속도를 쓰려면 ‘참고 영상처럼 사진 길이를 맞춰줘’라고 말씀해 주세요."
    ))
    return result


def _clock_map(before, after):
    anchors = {}
    for old, new in zip(before, after):
        for edge in ("at", "end"):
            time = old[edge]
            if time in anchors and abs(anchors[time] - new[edge]) > project.EPSILON:
                raise ValueError("사진의 양쪽 전환이 맞닿아 있습니다. 전환을 줄인 후 사진 길이를 맞춰 주세요.")
            anchors[time] = new[edge]
    old_times = sorted(anchors)
    new_times = [anchors[key] for key in old_times]
    if any(right - left <= project.EPSILON for left, right in zip(new_times, new_times[1:])):
        raise ValueError("참고 영상의 장면이 이 사진의 전환보다 짧습니다. 먼저 전환 시간을 줄여 주세요.")

    def moved(time):
        i = bisect_right(old_times, time) - 1
        if i == len(old_times) - 1:
            return round(new_times[i] + time - old_times[i], 9)
        fraction = (time - old_times[i]) / (old_times[i + 1] - old_times[i])
        return round(new_times[i] + fraction * (new_times[i + 1] - new_times[i]), 9)

    return moved


def match_photos(document, stats):
    """Return one validated edit. Keep video source timing and music playback speed."""
    project.validate(document)
    length = stats.get("typical") if isinstance(stats, dict) else None
    if type(length) not in (float, int) or not math.isfinite(length) or length <= 0:
        raise ValueError("먼저 장면이 여러 번 바뀌는 참고 영상을 분석해 주세요.")
    result = deepcopy(document)
    photos = [clip for clip in result["clips"] if clip["kind"] == "image"]
    if not photos:
        raise ValueError("타임라인에 길이를 맞출 사진을 추가해 주세요.")
    for clip in photos:
        if abs(clip["duration"] - length) <= project.EPSILON:
            continue
        if clip.get("envelope") or max(clip.get("fade_in", 0), clip.get("fade_out", 0)) > length:
            raise ValueError(f"‘{clip['name']}’의 페이드 구간을 먼저 조정해 주세요. 참고 장면은 {project.time_text(length)}입니다.")
        clip["duration"] = length

    before, after = project.timeline(document), project.timeline(result)
    move = _clock_map(before, after)
    for caption in result["captions"]:
        caption["at"], caption["end"] = move(caption["at"]), move(caption["end"])
    for track in result["music"]:
        track["at"] = move(track["at"])
    project._refit_music(result)
    project._fit_global_fades(result)
    return project.validate(result)


def request(masked, history=None, get_times=None):
    """Identify a reference analysis, an explicit timing change, or an ordinary import."""
    marker = (r"(?:참고|참조)\s*(?:용|할|한|영상|동영상|파일|자료|속도|스타일|리듬)|"
              r"(?:영상|파일)(?:을|를)?\s*(?:참고|참조)|레퍼런[스쓰]|샘플\s*영상|예시\s*영상|본보기")
    named = bool(re.search(marker, masked))
    asking_bounds = "참고 영상에서 쓸 부분의 시작과 끝을 알려 주세요."
    last = (history or [])[-1] if history else {}
    last_text = last.get("text") or last.get("content") or "" if isinstance(last, dict) else ""
    if (not named and last_text.startswith(asking_bounds) and re.search(r"초|분|\d:\d", masked)
            and not re.search(r"음량|음악|사진|자막|재생|편집점|페이드|전환|되돌", masked)):
        masked = f"참고 영상의 {masked} 재료로 사용"
        named = True
    tracks = r"사진|슬라이드|정지\s*화면|이미지"
    has_photos = bool(re.search(tracks, masked))
    if not named:
        if not has_photos or not re.search(r"그\s*(?:속도|길이|리듬)|그\s*영상처럼|방금\s*본\s*영상", masked):
            return None
        if not any(re.search(marker, str(entry.get("text") or entry.get("content") or ""))
                   for entry in (history or [])[-6:] if isinstance(entry, dict)):
            return None
    explicit_material = re.search(r"재료로|소재로|소스로|타임라인에|클립으로", masked)
    material_verb = re.search(r"써|쓰|사용|넣|추가|가져|붙|배치|삽입", masked)
    bounds = re.search(r"부터|까지|사이|~|범위|구간|일부|조각|잘라서|떼어", masked)
    negative = re.search(r"[가-힣]+지\s*(?:마|말)|안\s*(?:넣|붙|쓰|써|바꾸|맞추)|대신", masked)
    if not negative and material_verb and (explicit_material or bounds and not has_photos):
        if get_times is None:
            from .chat import _times as get_times
        times = get_times(masked)
        if times or bounds:
            normalized_range = re.sub(r"(\d|초|분)\s*[-–]\s*(?=\d)", r"\1~", masked)
            if (len(times) != 2 or not all(math.isfinite(t) for t in times) or not 0 <= times[0] < times[1]
                    or re.search(r"[-−]\s*\d", normalized_range)):
                return {"type": "reply", "message": asking_bounds + " 예를 들어 ‘참고 영상 2초부터 4초까지 재료로 붙여줘’라고 말씀해 주세요."}
            return {"type": "action", "action": "import", "srcStart": times[0], "srcEnd": times[1],
                    "message": f"원본 {project.time_text(times[0])}부터 {project.time_text(times[1])}까지 쓸 참고 영상을 선택해 주세요."}
        return {"type": "action", "action": "import", "message": "편집 재료로 쓸 영상 파일을 선택해 주세요."}
    match = re.search(r"맞춰|맞추|맞게|적용|바꿔|바꾸|따라\s*해", masked)
    timing = re.search(r"길이|시간|속도|박자|리듬|간격|템포", masked)
    if has_photos and timing and match and not negative:
        if re.search(r"면\s*(?:어때|어떨)|어떻게|수\s*있나요|방법|될까|맞출까", masked):
            return {"type": "reply", "message": "‘참고 영상처럼 사진 길이를 맞춰줘’라고 하면 모든 사진의 길이를 분석한 장면 길이에 맞춥니다."}
        if re.search(r"(?:첫|마지막|선택한|이\s*사진만|(?:번|번째)\s*사진|한\s*장만|제외|빼고)", masked):
            return {"type": "reply", "message": "참고 속도는 타임라인의 모든 사진에 함께 적용할 수 있습니다."}
        return {"type": "action", "action": "match_reference", "message": "타임라인 사진의 길이를 참고 영상에 맞춥니다."}
    if negative and not re.search(r"분석|확인|보기|봐|살펴|스타일만|리듬만|속도만|참고용", masked):
        return {"type": "reply", "message": "참고 영상의 장면 길이는 ‘참고 영상 분석해줘’로 확인할 수 있습니다."}
    return {"type": "action", "action": "reference", "message": "장면 길이를 분석할 참고 영상을 선택해 주세요."}
