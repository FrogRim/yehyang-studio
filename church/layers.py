"""Editable canvas, title and graphic layers shared by the local editor and export."""

from __future__ import annotations

from copy import deepcopy
import math
import os
from pathlib import Path, PurePosixPath, PureWindowsPath
import re
import shutil
import unicodedata


OPERATIONS = frozenset(
    {
        "set_canvas",
        "set_title",
        "remove_title",
        "set_effect",
        "remove_effect",
        "set_caption_style",
    }
)
_SIZES = {
    "16:9": (1920, 1080),
    "9:16": (1080, 1920),
    "1:1": (1080, 1080),
    "4:3": (1440, 1080),
}
_CANVAS = {"ratio": "16:9", "fit": "contain", "zoom": 1.0, "pan": 0.0, "blur": 0.0}
_CAPTION = {
    "size": 57.0,
    "color": "#FFFFFF",
    "outline": 0.0,
    "shadow": False,
    "align": "center",
    "transition": "cut",
    "transition_duration": 0.3,
}
_FONTS = {
    "맑은 고딕": "malgun.ttf",
    "맑은 고딕 굵게": "malgunbd.ttf",
    "바탕": "batang.ttc",
}
_TITLE = {
    "track": 1,
    "text": "",
    "size": 82.0,
    "color": "#FFFFFF",
    "align": "center",
    "position": "center",
    "font": "맑은 고딕 굵게",
    "appearance": "outline",
    "animation": "none",
    "animation_duration": 0.5,
}
_EFFECT = {
    "enabled": True,
    "opacity": 1.0,
    "scale": 0.36,
    "x": 0.5,
    "y": 0.5,
    "color": "#FFE4A5",
    "source_start": 0.0,
    "remove_black": False,
}


def canvas_settings(project):
    return {**_CANVAS, **project.get("canvas", {})}


def canvas_size(project, preview=False):
    width, height = _SIZES[canvas_settings(project)["ratio"]]
    return (width // 3, height // 3) if preview else (width, height)


def caption_style(project):
    return {**_CAPTION, **project.get("caption_style", {})}


def _number(value, field, low, high=None):
    if (
        type(value) not in (float, int)
        or not math.isfinite(value)
        or value < low
        or (high is not None and value > high)
    ):
        limit = f"{low:g} 이상" if high is None else f"{low:g}~{high:g}"
        raise ValueError(f"{field} 값은 {limit}이어야 합니다.")


def _choice(value, field, choices):
    if not isinstance(value, str) or value not in choices:
        raise ValueError(f"{field} 값은 다음 중 하나여야 합니다. {', '.join(choices)}")


def _color(value):
    if not isinstance(value, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", value):
        raise ValueError("색상은 #RRGGBB 형식으로 선택해 주세요.")


def _timed(item):
    _number(item.get("at"), "시작 시간", 0)
    _number(item.get("end"), "종료 시간", 0)
    if item["end"] <= item["at"]:
        raise ValueError("종료 시간은 시작 시간보다 뒤여야 합니다.")
    if not isinstance(item.get("id"), str) or not item["id"].strip():
        raise ValueError("편집할 레이어의 ID가 필요합니다.")


def validate(project):
    for key in ("canvas", "caption_style"):
        if key in project and not isinstance(project[key], dict):
            raise ValueError("화면 또는 자막 설정의 형식을 읽을 수 없습니다.")
    c = canvas_settings(project)
    _choice(c["ratio"], "화면 비율", _SIZES)
    _choice(c["fit"], "영상 배치", ("contain", "cover"))
    _number(c["zoom"], "화면 확대", 1, 3)
    _number(c["pan"], "좌우 이동", -1, 1)
    _number(c["blur"], "흐림", 0, 30)
    s = caption_style(project)
    _number(s["size"], "자막 크기", 12, 220)
    _number(s["outline"], "자막 외곽선", 0, 20)
    _number(s["transition_duration"], "자막 전환 시간", 0, 3)
    _choice(s["transition"], "자막 전환", ("cut", "fade", "dissolve"))
    _choice(s["align"], "자막 정렬", ("left", "center", "right"))
    _color(s["color"])
    if type(s["shadow"]) is not bool:
        raise ValueError("자막 그림자를 켜거나 꺼 주세요.")
    for key in ("titles", "effects"):
        items = project.get(key, [])
        if not isinstance(items, list) or any(
            not isinstance(item, dict) for item in items
        ):
            raise ValueError("레이어 목록의 형식을 읽을 수 없습니다.")
        ids = set()
        for item in items:
            _timed(item)
            if item["id"] in ids:
                raise ValueError("같은 레이어 ID가 두 번 나왔습니다.")
            ids.add(item["id"])
            if key == "titles":
                t = {**_TITLE, **item}
                if type(t["track"]) is not int or t["track"] not in (1, 2):
                    raise ValueError("제목 트랙은 1 또는 2를 선택해 주세요.")
                if not isinstance(t["text"], str) or not t["text"].strip():
                    raise ValueError("제목 문구를 입력해 주세요.")
                _number(t["size"], "제목 크기", 12, 220)
                _number(t["animation_duration"], "제목 등장 시간", 0.05, 5)
                _number(t.get("phase", 0), "제목 시작점", 0)
                _choice(t["align"], "제목 정렬", ("left", "center", "right"))
                _choice(t["position"], "제목 위치", ("top", "center", "bottom"))
                _choice(t["font"], "제목 글꼴", _FONTS)
                _choice(t["appearance"], "제목 모양", ("plain", "outline", "box"))
                _choice(t["animation"], "제목 등장", ("none", "slide", "typewriter"))
                _color(t["color"])
            else:
                e = {**_EFFECT, **item}
                _choice(e.get("kind"), "효과", ("spectrum", "light", "overlay"))
                _number(e["opacity"], "불투명도", 0, 1)
                _number(e["scale"], "효과 크기", 0.05, 1)
                _number(e["x"], "효과 가로 위치", 0, 1)
                _number(e["y"], "효과 세로 위치", 0, 1)
                _number(e["source_start"], "효과 원본 시작점", 0)
                _color(e["color"])
                if (
                    type(e["enabled"]) is not bool
                    or type(e["remove_black"]) is not bool
                ):
                    raise ValueError("효과 또는 검정 배경 제거를 켜거나 꺼 주세요.")
                if e["kind"] == "overlay":
                    path = e.get("path")
                    if (
                        not isinstance(path, str)
                        or "\0" in path
                        or not (
                            PureWindowsPath(path).is_absolute()
                            or PurePosixPath(path).is_absolute()
                        )
                    ):
                        raise ValueError(
                            "오버레이로 사용할 사진이나 영상 파일을 골라 주세요."
                        )
                if e["kind"] == "light":
                    _choice(e.get("style", "glow"), "빛 효과", ("glow", "particles"))
                if e["kind"] == "spectrum":
                    _choice(e.get("style", "bars"), "스펙트럼 모양", ("bars", "line"))
    return project


def duration(project):
    return max(
        [
            0,
            *(t["end"] for t in project.get("titles", [])),
            *(e["end"] for e in project.get("effects", []) if e.get("enabled", True)),
        ]
    )


def _next_id(used, prefix):
    n = len(used) + 1
    while f"{prefix}{n}" in used:
        n += 1
    return f"{prefix}{n}"


def apply(project, op, position=0):
    name = op["op"]
    if name in ("set_canvas", "set_caption_style"):
        key, fields = (
            ("canvas", _CANVAS) if name == "set_canvas" else ("caption_style", _CAPTION)
        )
        changes = {k: op[k] for k in fields if k in op}
        if not changes:
            raise ValueError("바꿀 화면 또는 자막 설정을 선택해 주세요.")
        project[key] = {**project.get(key, {}), **changes}
        return
    title = name in {"remove_title", "set_title"}
    key, prefix, defaults = (
        ("titles", "title", _TITLE) if title else ("effects", "effect", _EFFECT)
    )
    items = project.setdefault(key, [])
    item = next((i for i in items if i["id"] == op.get("id")), None)
    if op.get("id") and item is None:
        raise ValueError("선택한 레이어를 찾을 수 없습니다.")
    if name.startswith("remove_"):
        if item is None:
            raise ValueError("지울 레이어를 골라 주세요.")
        items.remove(item)
        return
    if item is None:
        item = {
            **defaults,
            "id": _next_id({i["id"] for i in items}, prefix),
            "at": float(op.get("at", position)),
            "end": float(op.get("at", position)) + 3,
        }
        items.append(item)
    fields = {*defaults, "at", "end"} | (set() if title else {"kind", "path", "style"})
    item.update({k: op[k] for k in fields if k in op})


def crop(project, ranges):
    """Ripple timed layers through the same kept intervals as the audio tracks."""
    ranges = list(ranges)
    for key, prefix, cursor in (
        ("titles", "title", "phase"),
        ("effects", "effect", "source_start"),
    ):
        items = project.get(key)
        if not items:
            continue
        used = {i["id"] for i in items}
        result = []
        for item in items:
            offset, first = 0.0, True
            for start, stop in ranges:
                left, right = max(start, item["at"]), min(stop, item["end"])
                if right > left:
                    piece = deepcopy(item)
                    piece["at"], piece["end"] = (
                        round(offset + left - start, 9),
                        round(offset + right - start, 9),
                    )
                    elapsed = round(item.get(cursor, 0) + left - item["at"], 9)
                    if elapsed:
                        piece[cursor] = elapsed
                    if not first:
                        piece["id"] = _next_id(used, prefix)
                        used.add(piece["id"])
                    result.append(piece)
                    first = False
                offset += stop - start
        project[key] = result


def _active(item, begin, end):
    return item.get("enabled", True) and item["at"] < end and item["end"] > begin


def needs_spectrum(project, begin, end):
    return any(
        e["kind"] == "spectrum" and _active(e, begin, end)
        for e in project.get("effects", [])
    )


def _font(work, name):
    filename = _FONTS[name]
    target = work / ("title-" + filename)
    if not target.exists():
        origin = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / filename
        if not origin.exists():
            return "font=sans"
        try:
            os.link(origin, target)
        except OSError:
            shutil.copyfile(origin, target)
    return "fontfile=" + target.name


def _wrap(text, units):
    width, out = 0, []
    for c in text.replace("\r\n", "\n").replace("\r", "\n"):
        advance = 1.0 if unicodedata.east_asian_width(c) in ("F", "W") else 0.55
        if c != "\n" and width + advance > units and width:
            out.append("\n")
            width = 0
        out.append(c)
        width = 0 if c == "\n" else width + advance
    return "".join(out)


def _fmt(value):
    return f"{value:.8f}".rstrip("0").rstrip(".") or "0"


def _gate(start, end):
    return f"enable='gte(t,{_fmt(start)})*lt(t,{_fmt(end)})'"


def _title_filters(t, index, begin, end, w, h, fps, work):
    t = {**_TITLE, **t}
    size = max(8, round(t["size"] * h / 1080))
    horizontal, vertical = t["align"], t["position"]
    margin_x, margin_y = round(w * 0.055), round(h * 0.07)
    x = {
        "left": str(margin_x),
        "center": "(w-text_w)/2",
        "right": f"w-text_w-{margin_x}",
    }[horizontal]
    y = {
        "top": str(margin_y),
        "center": "(h-text_h)/2",
        "bottom": f"h-text_h-{margin_y}",
    }[vertical]
    text = _wrap(t["text"], w * 0.89 / size)
    t0, t1 = max(begin, t["at"]), min(end, t["end"])
    start = t["at"] - t.get("phase", 0)
    length = t["animation_duration"]
    if t["animation"] == "slide":
        y += f"+{round(h * 0.13)}*clip(1-(t+{_fmt(begin - start)})/{_fmt(length)},0,1)"
    options = [
        _font(work, t["font"]),
        f"fontsize={size}",
        "fontcolor=0x" + t["color"][1:],
        f"x='{x}'",
        f"y='{y}'",
        "line_spacing=" + str(max(1, size // 5)),
        "fix_bounds=1",
    ]
    if t["appearance"] == "box":
        options.extend(
            ["box=1", "boxcolor=black@0.64", f"boxborderw={max(2, size // 5)}"]
        )
    elif t["appearance"] == "outline":
        options.extend(
            [f"borderw={max(1, round(size * 0.047))}", "bordercolor=black@0.85"]
        )
    spans = [(t0, t1, text)]
    if t["animation"] == "typewriter" and start + length > t0:
        # No more changes than display frames. Each interval contains literal
        # UTF-8 text, including user-entered percent signs and quotes.
        steps = min(len(text), max(1, math.ceil(length * fps)))
        spans = []
        for k in range(steps):
            left, right = (
                max(t0, start + length * k / steps),
                min(t1, start + length * (k + 1) / steps),
            )
            if right > left:
                spans.append(
                    (left, right, text[: math.ceil(len(text) * (k + 1) / steps)])
                )
        if t1 > start + length:
            spans.append((max(t0, start + length), t1, text))
    filters = []
    for j, (left, right, fragment) in enumerate(spans):
        file = work / f"title-{index}-{j}.txt"
        file.write_text(fragment, encoding="utf-8")
        opts = [
            *options,
            "textfile=" + file.name,
            "expansion=none",
            _gate(left - begin, right - begin),
        ]
        filters.append("drawtext=" + ":".join(opts))
    return filters


def _light(graph, e, width, height, fps, span, phase, output):
    # Draw at a small working resolution. Bilinear scaling smooths the glow.
    r, g, b = (int(e["color"][k : k + 2], 16) for k in (1, 3, 5))
    phase = _fmt(phase)
    if e.get("style", "glow") == "particles":
        terms = []
        for n in range(11):
            x = f"mod({n * 59 + 11}+(T+{phase})*{3 + n % 5},128)"
            y = f"mod({n * 37 + 23}+96-mod((T+{phase})*{4 + n % 4},96),96)"
            terms.append(f"exp(-((X-{x})^2+(Y-{y})^2)/{2 + 2 * (n % 3)})")
        alpha = "min(1," + "+".join(terms) + ")"
    else:
        alpha = (
            f"exp(-(((X-64)/33)^2+((Y-48)/27)^2)*2)*(0.84+0.16*sin((T+{phase})*2.1))"
        )
    graph.append(
        f"color=c=black:s=128x96:r={fps}:d={_fmt(span)},format=gbrap,"
        f"geq=r={r}:g={g}:b={b}:a='255*{_fmt(e['opacity'])}*{alpha}',"
        f"scale={width}:{height}:flags=bilinear,format=rgba[{output}]"
    )


def compose(
    project, *, graph, inputs, picture, audio, work, begin, end, width, height, fps
):
    """Append foreground graph nodes. Inputs and outputs use the section's local clock."""
    from .render import probe

    effects = [
        {**_EFFECT, **e} for e in project.get("effects", []) if _active(e, begin, end)
    ]
    spectra = sum(e["kind"] == "spectrum" for e in effects)
    spectrum_inputs = [audio]
    if spectra and not audio:
        raise ValueError("스펙트럼에 사용할 실제 오디오 믹스를 찾을 수 없습니다.")
    if spectra > 1:
        spectrum_inputs = [f"layer_fft{i}" for i in range(spectra)]
        graph.append(
            f"[{audio}]asplit={spectra}" + "".join(f"[{i}]" for i in spectrum_inputs)
        )
    for i, e in enumerate(effects):
        label, output = f"layer_src{i}", f"layer_comp{i}"
        left, right = max(begin, e["at"]), min(end, e["end"])
        phase = e.get("source_start", 0) + left - e["at"]
        w = max(2, round(width * e["scale"] / 2) * 2)
        h = max(2, round(height * e["scale"] / 2) * 2)
        shift = _fmt(left - begin)
        if e["kind"] == "overlay":
            path = str(Path(e["path"]).resolve())
            info = probe(path)
            if info.get("video_index") is None:
                raise ValueError("오버레이에는 영상이나 사진이 필요합니다.")
            args = ["-protocol_whitelist", "file,pipe", "-threads", "2"]
            if info.get("format") == "image2":
                args += ["-pattern_type", "none"]
            if info["kind"] != "image":
                args += ["-ss", _fmt(phase), "-t", _fmt(right - left + 1 / fps)]
            idx = len(inputs)
            inputs.append([*args, "-i", path])
            filters = [
                f"fps={fps}",
                f"scale=w='max(2,trunc(min({w},{h}*dar)/2)*2)':h=-2",
                "setsar=1",
                "format=rgba",
            ]
            if info["kind"] == "image":
                filters[:1] = [
                    "loop=loop=-1:size=1:start=0",
                    f"setpts=N/({fps}*TB)",
                    f"fps={fps}",
                ]
            if e.get("remove_black"):
                filters.append("colorkey=0x000000:0.12:0.05")
            filters += [
                f"colorchannelmixer=aa={_fmt(e['opacity'])}",
                f"trim=duration={_fmt(right - left)}",
                f"setpts=PTS-STARTPTS+{shift}/TB",
            ]
            graph.append(
                f"[{idx}:{info['video_index']}]" + ",".join(filters) + f"[{label}]"
            )
        elif e["kind"] == "light":
            _light(graph, e, w, h, fps, right - left, phase, label + "base")
            graph.append(f"[{label}base]setpts=PTS-STARTPTS+{shift}/TB[{label}]")
        else:
            fft = spectrum_inputs.pop(0)
            sh = max(12, round(h * 0.34 / 2) * 2)
            mode = "line" if e.get("style") == "line" else "bar"
            # Render frequency bands wide enough to survive chroma subsampling
            # in a phone-sized H.264 preview. Only this analysis copy is boosted.
            bands = min(w, max(18, min(72, w // 7)))
            resample = "bilinear" if mode == "line" else "neighbor"
            color = "0x" + e["color"][1:]
            graph.append(
                f"[{fft}]volume=2,showfreqs=s={bands}x{sh}:r={fps}:mode={mode}:ascale=cbrt:fscale=log:"
                # showfreqs uses white for an unspecified stereo channel.
                f"win_size=2048:colors={color}|{color}:cmode=combined,"
                f"scale={w}:{sh}:flags={resample},setsar=1,format=rgba,"
                f"colorchannelmixer=aa={_fmt(e['opacity'])}[{label}]"
            )
        x, y = _fmt(e["x"]), _fmt(e["y"])
        graph.append(
            f"[{picture}][{label}]overlay=x='(W-w)*{x}':y='(H-h)*{y}':"
            f"eof_action=pass:repeatlast=0:{_gate(left - begin, right - begin)}[{output}]"
        )
        picture = output
    filters = []
    for i, t in enumerate(
        sorted(project.get("titles", []), key=lambda t: t.get("track", 1))
    ):
        if _active(t, begin, end):
            filters += _title_filters(t, i, begin, end, width, height, fps, work)
    if filters:
        graph.append(f"[{picture}]" + ",".join(filters) + "[layer_titles]")
        picture = "layer_titles"
    return picture
