"""Save the local timeline as editable tracks in an official FilmCraft project."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
from html import escape
import json
import math
import os
from pathlib import Path
import subprocess
import tempfile
from threading import Lock

from . import layers
from .project import duration, timeline, validate


TICKS = 254_016_000_000
_STATE = "church.editor.v1"
_DIGEST = "church.editor.v1.sha256"
_SOURCE = "church.editor.v1.source"
_CLI = (
    Path(__file__).resolve().parents[1] / "vendor" / "filmcraft" / "filmcraft-cli.exe"
)
_revisions = {}
_save_lock = Lock()


class NativeProjectError(ValueError):
    """Keep the original file when FilmCraft cannot apply a save."""


def _json(obj):
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def _ticks(seconds):
    value = round(seconds * TICKS)
    if abs(value) > 2**63 - 1:
        raise NativeProjectError("시간이 FilmCraft에서 지원하는 범위를 벗어났습니다.")
    return value


def _cli(args, data_dir, *, commands=None):
    if not _CLI.is_file():
        raise NativeProjectError(
            "설치 폴더에 FilmCraft 엔진이 없습니다. ZIP을 전부 풀어 주세요."
        )
    stdin = (
        None
        if commands is None
        else "".join(_json(c) + "\n" for c in commands).encode()
    )
    result = subprocess.run(
        [str(_CLI), "--data-dir", str(data_dir), "--compact", *map(str, args)],
        input=stdin,
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        detail = (
            (result.stderr + b"\n" + result.stdout).decode("utf-8", "replace").strip()
        )
        raise NativeProjectError(
            f"FilmCraft가 프로젝트를 처리하지 못했습니다 ({result.returncode}).\n{detail}"
        )
    return [
        json.loads(line)
        for line in result.stdout.decode("utf-8-sig").splitlines()
        if line.strip()
    ]


def _command(command_id, **params):
    return {"id": command_id, "params": params}


def _curve(asset, *, audio):
    """Translate amplitude to native dB keyframes. FilmCraft samples effects in media time."""
    env = asset.get("envelope") or asset
    leading, trailing = env.get("fade_in", 0), env.get("fade_out", 0)
    if not (leading or trailing):
        return []
    offset, span, length = env.get("offset", 0), env["duration"], asset["duration"]

    def gain(t):
        phase = offset + t
        start = max(0, min(1, phase / leading)) if leading else 1
        end = max(0, min(1, (span - phase) / trailing)) if trailing else 1
        return start * end

    def level(g):
        return max(-96, 20 * math.log10(max(1e-12, g))) if audio else 100 * g

    # Native audio automation interpolates in dB. Add points where that would
    # differ from the timeline's linear amplitude by more than 0.2 percent.
    points = {}

    def segment(left, right, depth):
        a, b = gain(left), gain(right)
        points[left], points[right] = level(a), level(b)
        mid = (left + right) / 2
        approx = 10 ** ((points[left] + points[right]) / 40) if audio else (a + b) / 2
        if depth < 14 and abs(approx - gain(mid)) > 0.002:
            segment(left, mid, depth + 1)
            segment(mid, right, depth + 1)

    bounds = sorted(
        {
            0.0,
            length,
            *(max(0, min(length, t - offset)) for t in (leading, span - trailing)),
        }
    )
    for left, right in zip(bounds, bounds[1:]):
        segment(left, right, 0)
    keys = [
        {"time": _ticks(asset["start"] + t), "value": {"Float": v}, "interp": "Linear"}
        for t, v in sorted(points.items())
    ]
    param = "level" if audio else "opacity"
    return [
        {
            "effect": "volume" if audio else "opacity",
            "enabled": True,
            "params": {param: {"value": keys[0]["value"], "keyframes": keys}},
        }
    ]


def _item(
    new_id,
    item,
    name,
    at,
    source,
    length,
    *,
    video,
    volume=1.0,
    effects=None,
    link=None,
):
    return {
        "id": new_id(),
        "item": item["id"],
        "label": item["label"],
        "name": name,
        "start": _ticks(at),
        "source_in": _ticks(source),
        "duration": _ticks(length),
        "speed": 1.0,
        "enabled": video or volume > 0,
        "link": link,
        "gain_db": 0.0 if video or not volume else 20 * math.log10(volume),
        "scale_to_frame": video,
        "effects": effects or [],
    }


def _available_lane(ends, at):
    for i, previous_end in enumerate(ends):
        if previous_end <= at:
            return i
    ends.append(0)
    return len(ends) - 1


def _clips(project, sources, sequence, new_id):
    video, audio = sequence["video_tracks"][0], sequence["audio_tracks"][0]
    video["name"], audio["name"] = "영상과 사진", "영상 원음"
    rows = timeline(project)
    incoming = {t["right"]: t["duration"] for t in project["transitions"]}
    outgoing = {t["left"]: t["duration"] for t in project["transitions"]}
    tracks_by_clip = {}
    for row in rows:
        media = sources[row["path"]]
        info = media["kind"]["Media"]["info"]
        if not info.get("video"):
            raise NativeProjectError(
                f"FilmCraft에서 영상 정보를 찾을 수 없습니다.\n{row['path']}"
            )
        # FilmCraft transitions straddle one cut. Trim half the overlap off each
        # nominal clip; the actual render reads the untrimmed source handles.
        front = incoming.get(row["id"], 0) / 2
        back = outgoing.get(row["id"], 0) / 2
        at = row["at"] + front
        source = row["start"] + front
        length = row["duration"] - front - back
        link = new_id() if info.get("audio_streams") else None
        picture = _item(
            new_id,
            media,
            row["name"],
            at,
            source,
            length,
            video=True,
            link=link,
            effects=_curve(row, audio=False),
        )
        video["items"].append(picture)
        sound = None
        if link is not None:
            sound = _item(
                new_id,
                media,
                row["name"],
                at,
                source,
                length,
                video=False,
                link=link,
                volume=row.get("volume", 1),
            )
            audio["items"].append(sound)
        tracks_by_clip[row["id"]] = row, picture["id"], sound and sound["id"]
    for transition in project["transitions"]:
        left, right = (
            tracks_by_clip[transition["left"]],
            tracks_by_clip[transition["right"]],
        )
        style = transition.get("style", "fade")
        directions = {"left": 1, "right": 3, "up": 2, "down": 0}
        for index, track, effect in (
            (1, video, "cross_dissolve"),
            (2, audio, "constant_gain"),
        ):
            params = {}
            if index == 1 and style in directions:
                effect = "wipe"
                params["direction"] = {"value": {"Choice": directions[style]}}
            elif index == 1 and style == "mosaic":
                effect = "mosaic_transition"
                size = min(layers.canvas_size(project)) * 25 / 540
                params["block_size"] = {"value": {"Float": size}}
                params["dissolve"] = {"value": {"Bool": False}}
            elif index == 1 and style == "zoom":
                effect = "cross_zoom"
                params["strength"] = {"value": {"Float": 11.5}}
            elif index == 1 and style == "dot":
                # The studio's dot-grid mask has no native FilmCraft equivalent.
                continue
            if left[index] is not None or right[index] is not None:
                track["transitions"].append(
                    {
                        "id": new_id(),
                        "effect": {"effect": effect, "enabled": True, "params": params},
                        "start": _ticks(right[0]["at"]),
                        "duration": _ticks(transition["duration"]),
                        "from": left[index],
                        "to": right[index],
                        "align": "CenterAtCut",
                    }
                )


def _music(project, sources, sequence, new_id):
    lanes = sequence["audio_tracks"]
    ends = []
    for m in sorted(project["music"], key=lambda s: s["at"]):
        media = sources[m["path"]]
        if not media["kind"]["Media"]["info"].get("audio_streams"):
            raise NativeProjectError(
                f"FilmCraft에서 소리 트랙을 찾을 수 없습니다.\n{m['path']}"
            )
        at = m["at"]
        index = _available_lane(ends, _ticks(at))
        if index + 1 == len(lanes):
            lanes.append(
                {
                    **deepcopy(lanes[0]),
                    "id": new_id(),
                    "name": f"배경 음악 {index + 1}",
                    "items": [],
                    "transitions": [],
                }
            )
        lanes[index + 1]["items"].append(
            _item(
                new_id,
                media,
                m["name"],
                at,
                m["start"],
                m["duration"],
                video=False,
                volume=m.get("volume", 1),
                effects=_curve(m, audio=True),
            )
        )
        ends[index] = _ticks(at + m["duration"])


def _captions(project, sequence, new_id):
    ends = []
    tracks = sequence["caption_tracks"]
    style = layers.caption_style(project)
    for c in sorted(project["captions"], key=lambda s: s["at"]):
        at, end = _ticks(c["at"]), _ticks(c["end"])
        i = _available_lane(ends, at)
        if i == len(tracks):
            tracks.append(
                {
                    "id": new_id(),
                    "name": f"한국어 자막 {i + 1}",
                    "format": "Subtitle",
                    "language": "ko",
                    "style": {
                        "font": "Nanum Gothic",
                        "size": float(style["size"]),
                        "color": [int(style["color"][k : k + 2], 16) for k in (1, 3, 5)]
                        + [255],
                        "outline": float(style["outline"]),
                        "align": style["align"].title(),
                        "background": True,
                        "margin": min(0.85, 0.07 + 0.095 * i),
                    },
                    "enabled": True,
                    "locked": False,
                    "captions": [],
                }
            )
        tracks[i]["captions"].append(
            {
                "id": new_id(),
                "start": at,
                "duration": end - at,
                "text": escape(c["text"], quote=False),
            }
        )
        ends[i] = end


def _cached_source(path, data_dir):
    source = Path(path).resolve()
    try:
        stat = source.stat()
    except FileNotFoundError as exc:
        raise NativeProjectError(f"원본 파일을 찾을 수 없습니다.\n{source}") from exc
    # A new release or an externally replaced source requires another native
    # import. Cache metadata only; never cache proxy frames or decoded media.
    key = sha256(
        _json(
            [
                "0.21.0",
                str(source),
                stat.st_dev,
                stat.st_ino,
                stat.st_size,
                stat.st_mtime_ns,
                stat.st_ctime_ns,
            ]
        ).encode()
    ).hexdigest()
    cache = data_dir / ("import-" + key + ".json")
    try:
        record = json.loads(cache.read_bytes())
        item = record["item"]
        if record["digest"] == sha256(_json(item).encode()).hexdigest():
            if "File" in item["kind"]["Media"]["media"]:
                return cache, item
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return cache, None


def _cache_source(cache, item):
    payload = _json({"digest": sha256(_json(item).encode()).hexdigest(), "item": item})
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=cache.parent, delete=False) as f:
            temp = Path(f.name)
            f.write(payload.encode())
        os.replace(temp, cache)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def _media_assets(project):
    return [
        *project["clips"],
        *project["music"],
        *(e for e in project.get("effects", []) if e["kind"] == "overlay"),
    ]


def _effect(kind, **values):
    return {
        "effect": kind,
        "enabled": True,
        "params": {k: {"value": v} for k, v in values.items()},
    }


def _motion(scale, x, y):
    return _effect(
        "motion", scale={"Float": 100 * scale}, position={"Vec2": {"x": x, "y": y}}
    )


def _dimensions(media):
    v = media["kind"]["Media"]["info"]["video"]
    par = v["par"]
    return v["width"] * par[0] / max(1, par[1]), v["height"]


def _empty_video_track(template, new_id, name):
    return {
        **{
            k: deepcopy(v)
            for k, v in template.items()
            if k not in {"items", "transitions"}
        },
        "id": new_id(),
        "name": name,
        "items": [],
        "transitions": [],
    }


def _canvas(project, items, sequence, new_id):
    canvas = layers.canvas_settings(project)
    if (
        canvas["zoom"] == 1
        and canvas["pan"] == 0
        and canvas["fit"] == "contain"
        and not canvas["blur"]
    ):
        return
    w, h = layers.canvas_size(project)
    foreground = sequence["video_tracks"][0]
    background = (
        _empty_video_track(foreground, new_id, "흐린 배경") if canvas["blur"] else None
    )
    ids = {}
    for clip in foreground["items"]:
        sw, sh = _dimensions(items[str(clip["item"])])
        size = (max if canvas["fit"] == "cover" else min)(w / sw, h / sh) * canvas[
            "zoom"
        ]
        if background is not None:
            back = deepcopy(clip)
            back["id"] = ids[clip["id"]] = new_id()
            back["link"] = None
            back["scale_to_frame"] = False
            cover = max(w / sw, h / sh)
            back["effects"].extend(
                [
                    _motion(cover, w / 2, h / 2),
                    _effect(
                        "gaussian_blur",
                        blurriness={"Float": float(canvas["blur"]) / cover},
                        repeat_edge={"Bool": True},
                    ),
                ]
            )
            background["items"].append(back)
        clip["scale_to_frame"] = False
        clip["effects"].append(
            _motion(size, w / 2 + abs(w - sw * size) * canvas["pan"] / 2, h / 2)
        )
    if background is not None:
        for original in foreground["transitions"]:
            tr = deepcopy(original)
            tr.update(
                id=new_id(), **{"from": ids.get(tr["from"]), "to": ids.get(tr["to"])}
            )
            background["transitions"].append(tr)
        sequence["video_tracks"].insert(0, background)


def _visual_tracks(project, sources, sequence, new_id):
    width, height = layers.canvas_size(project)
    tracks = sequence["video_tracks"]
    template = tracks[0]
    for e in project.get("effects", []):
        if e["kind"] != "overlay":
            continue
        media = sources[e["path"]]
        if not media["kind"]["Media"]["info"].get("video"):
            raise NativeProjectError(f"오버레이에 쓸 화면이 없습니다.\n{e['path']}")
        sw, sh = _dimensions(media)
        size = min(width / sw, height / sh) * e.get("scale", 0.36)
        x = (width - sw * size) * e.get("x", 0.5) + sw * size / 2
        y = (height - sh * size) * e.get("y", 0.5) + sh * size / 2
        fx = [
            _motion(size, x, y),
            _effect("opacity", opacity={"Float": 100 * e.get("opacity", 1)}),
        ]
        if e.get("remove_black"):
            fx.append(
                _effect("luma_key", threshold={"Float": 1.0}, cutoff={"Float": 8.0})
            )
        track = _empty_video_track(
            template, new_id, "오버레이 · " + Path(e["path"]).name
        )
        clip = _item(
            new_id,
            media,
            media["name"],
            e["at"],
            e.get("source_start", 0),
            e["end"] - e["at"],
            video=True,
            effects=fx,
        )
        clip["scale_to_frame"] = False
        clip["enabled"] = e.get("enabled", True)
        track["items"].append(clip)
        tracks.append(track)
    calls = []
    for number in (1, 2):
        ends = []
        base = len(tracks)
        for t in sorted(
            (t for t in project.get("titles", []) if t.get("track", 1) == number),
            key=lambda t: t["at"],
        ):
            lane = _available_lane(ends, _ticks(t["at"]))
            if base + lane == len(tracks):
                tracks.append(_empty_video_track(template, new_id, f"제목 {number}"))
            ends[lane] = _ticks(t["end"])
            calls.extend(_title_commands(t, base + lane, width, height))
    return calls


def _title_commands(title, lane, w, h):
    t = {**layers._TITLE, **title}
    size = t["size"] * h / 1080
    align = t["align"]
    x = {"left": w * 0.055, "center": w / 2, "right": w * 0.945}[align]
    body = layers._wrap(t["text"], w * 0.89 / size)
    line_height = size * 1.2
    block_height = (body.count("\n") + 1) * line_height
    y = {
        "top": h * 0.07 + size,
        "center": (h - block_height) / 2 + size,
        "bottom": h * 0.93 - block_height + size,
    }[t["position"]]
    font = "Batang" if t["font"] == "바탕" else "Malgun Gothic"
    calls = [
        _command(
            "graphics.newText",
            text=body,
            newClip=True,
            position=[x, y],
            track=lane,
            size=size,
            font=font,
            fontStyle="Bold" if t["font"] == "맑은 고딕 굵게" else "Regular",
            seconds=t["end"] - t["at"],
            time=_ticks(t["at"]),
        ),
        _command(
            "graphics.set",
            props={
                "align": align,
                "fill_color": t["color"],
                "stroke": t["appearance"] == "outline",
                "stroke_color": "#000000",
                "stroke_width": max(1, size * 0.047),
                "background": t["appearance"] == "box",
                "background_opacity": 64,
                "background_size": size / 5,
            },
        ),
    ]
    phase = t.get("phase", 0)
    length = t["animation_duration"]
    tail = min(t["end"] - t["at"], max(0, length - phase))
    if t["animation"] == "slide" and tail > 0:
        for at in (0, tail):
            calls.append(
                _command(
                    "graphics.set",
                    time=_ticks(t["at"] + at),
                    keyframe=True,
                    props={
                        "position": [
                            x,
                            y + h * 0.13 * max(0, 1 - (at + phase) / length),
                        ]
                    },
                )
            )
    if t["animation"] == "typewriter" and tail > 0:
        steps = min(len(body), max(1, math.ceil(length * 30)))
        for i in range(steps):
            start = length * i / steps
            if start + length / steps <= phase or start >= phase + tail:
                continue
            calls.append(
                _command(
                    "graphics.set",
                    time=_ticks(t["at"] + max(0, start - phase)),
                    keyframe=True,
                    props={"text": body[: math.ceil((i + 1) * len(body) / steps)]},
                )
            )
    return calls


def _make_project(project, stage, data_dir, name):
    paths = list(dict.fromkeys(a["path"] for a in _media_assets(project)))
    fade = bool(project["fade_in"] or project["fade_out"])

    def new_sequence(title):
        w, h = layers.canvas_size(project)
        return _command(
            "file.newSequence", name=title, video=1, audio=1, fps=30, width=w, height=h
        )

    commands = [new_sequence("장면 편집" if fade else name)]
    if fade:
        commands.append(new_sequence(name))
    cached = {path: _cached_source(path, data_dir) for path in paths}
    missing = [p for p, (_, item) in cached.items() if item is None]
    commands.extend(
        _command("file.import", paths=[str(Path(p).resolve())]) for p in missing
    )
    seed = stage / "sources.fcproj"
    results = [
        r["result"]
        for r in _cli(["run", "-", "--save-as", seed], data_dir, commands=commands)
    ]
    doc = json.loads(seed.read_text(encoding="utf-8"))
    native = doc["project"]
    native["name"] = native["root"]["name"] = name
    items = native["items"]
    sources = {}
    for path, result in zip(missing, results[1 + int(fade) :], strict=True):
        if result.get("errors") or len(result["items"]) != 1:
            detail = _json(result.get("errors") or result)
            raise NativeProjectError(
                f"FilmCraft가 원본을 열지 못했습니다.\n{path}\n{detail}"
            )
        media = items[str(result["items"][0])]
        media["kind"]["Media"]["media"] = {"File": {"path": str(Path(path).resolve())}}
        _cache_source(cached[path][0], media)
        sources[path] = media

    def new_id():
        key = native["next_id"]
        native["next_id"] += 1
        return key

    for path, (_, item) in cached.items():
        if item is not None:
            item["id"] = item["created"] = new_id()
            item["kind"]["Media"]["media"] = {
                "File": {"path": str(Path(path).resolve())}
            }
            items[str(item["id"])] = item
            native["root"]["children"].append({"Item": item["id"]})
            sources[path] = item
        sources[path].setdefault("metadata", {})[_SOURCE] = path

    assembly = items[str(results[0]["sequence"])]
    sequence = assembly["kind"]["Sequence"]
    _clips(project, sources, sequence, new_id)
    _music(project, sources, sequence, new_id)
    _captions(project, sequence, new_id)
    _canvas(project, items, sequence, new_id)
    calls = _visual_tracks(project, sources, sequence, new_id)
    if calls:
        calls.insert(0, _command("sequence.open", item=assembly["id"]))
    native_only = []
    if any(
        e["kind"] == "spectrum" and e.get("enabled", True)
        for e in project.get("effects", [])
    ):
        native_only.append("음원 스펙트럼")
    if any(
        e["kind"] == "light" and e.get("enabled", True)
        for e in project.get("effects", [])
    ):
        native_only.append("빛과 입자")
    if any(t.get("style") == "dot" for t in project["transitions"]):
        native_only.append("점 전환")
    cs = layers.caption_style(project)
    if (cs["transition"] != "cut" or cs["shadow"]) and project["captions"]:
        native_only.append("자막 애니메이션과 그림자")
    if native_only:
        native["notes"] = (
            "다음 효과를 포함한 최종 영상은 예향Studio에서 내보내세요. "
            + ", ".join(native_only)
        )
    if fade:
        # A master sequence fades the full composite, including its captions.
        # The inner sequence retains all individually editable tracks and clips.
        master = items[str(results[1]["sequence"])]["kind"]["Sequence"]
        length = duration(project)
        curve = _curve(
            {
                "start": 0,
                "duration": length,
                "fade_in": project["fade_in"],
                "fade_out": project["fade_out"],
            },
            audio=False,
        )
        link = new_id()
        for key, video in (("video_tracks", True), ("audio_tracks", False)):
            track = master[key][0]
            track["name"] = "전체 화면 페이드" if video else "전체 소리"
            track["items"].append(
                _item(
                    new_id,
                    assembly,
                    assembly["name"],
                    0,
                    0,
                    length,
                    video=video,
                    link=link,
                    effects=curve if video else None,
                )
            )
        if calls:
            calls.append(_command("sequence.open", item=results[1]["sequence"]))
    assembly["metadata"][_STATE] = _json(project)
    return doc, calls


def _metadata(doc):
    if doc.get("format") != "filmcraft.project" or doc.get("schema_version") != 19:
        raise NativeProjectError(
            "이 버전의 교회 편집기로 열 수 있는 FilmCraft 프로젝트를 선택해 주세요."
        )
    entries = [item.get("metadata", {}) for item in doc["project"]["items"].values()]
    matches = [m for m in entries if _STATE in m]
    if len(matches) != 1:
        raise NativeProjectError(
            "이 프로젝트에는 교회 편집기의 편집 기록이 없습니다. FilmCraft에서 열어 주세요."
        )
    return matches[0]


def _digest(doc):
    return sha256(_json(doc["project"]).encode()).hexdigest()


def _decode(raw, *, location=None):
    try:
        doc = json.loads(raw)
        meta = _metadata(doc)
        seal = meta.pop(_DIGEST, None)
        if _digest(doc) != seal:
            raise NativeProjectError(
                "다른 프로그램에서 편집한 프로젝트입니다. 기존 편집을 보호하려면 다른 이름으로 저장해 주세요."
            )
        project = json.loads(meta[_STATE])
        if meta.get("church.editor.v1.bundle") == "1" and location is not None:
            from .project_bundle import expand_bundle_paths

            project = expand_bundle_paths(project, Path(location))
        return doc, meta, validate(project)
    except (
        KeyError,
        TypeError,
        AttributeError,
        UnicodeDecodeError,
        json.JSONDecodeError,
    ) as error:
        raise NativeProjectError(
            "프로젝트 파일의 편집 기록을 읽을 수 없습니다."
        ) from error


def _rebase(doc, meta, project, source, target):
    meta.pop("church.editor.v1.bundle", None)
    mapped = {}
    for entry in doc["project"]["items"].values():
        media = entry["kind"].get("Media", {}).get("media", {}).get("File")
        if not media:
            continue
        joined = source.parent / media["path"]
        if not layers.local_file(str(joined)):
            raise NativeProjectError(
                "프로젝트의 원본 파일이 이 PC에 있지 않습니다. 네트워크 위치의 파일은 PC로 복사한 뒤 다시 연결해 주세요."
            )
        absolute = joined.resolve()
        info = entry.get("metadata", {})
        if _SOURCE in info:
            recorded = info[_SOURCE]
            if Path(recorded) != absolute:
                info[_SOURCE] = str(absolute)
                mapped[recorded] = str(absolute)
        try:
            # FilmCraft also relativizes sibling and parent media on this volume.
            media["path"] = Path(os.path.relpath(absolute, target.parent)).as_posix()
        except ValueError:
            media["path"] = str(absolute)
    for asset in _media_assets(project):
        asset["path"] = mapped.get(asset["path"], asset["path"])
    meta[_STATE] = _json(project)
    active = doc.get("view", {}).get("active_sequence")
    if active is not None:
        doc["project"]["items"][str(active)]["name"] = target.stem
    doc["project"]["name"] = doc["project"]["root"]["name"] = target.stem
    meta[_DIGEST] = _digest(doc)


def relocate_bytes(source_path, destination_path):
    """Rebase a verified project's editable media paths before copying its file."""
    source, target = Path(source_path).resolve(), Path(destination_path).resolve()
    doc, meta, project = _decode(source.read_bytes(), location=source)
    _rebase(doc, meta, project, source, target)
    return _json(doc).encode()


def read_project(path):
    file = Path(path).resolve()
    raw = file.read_bytes()
    doc, meta, result = _decode(raw, location=file)
    _rebase(doc, meta, result, file, file)
    with _save_lock:
        _revisions[file] = sha256(raw).digest()
    return result


def write_project(project, path, *, cache_dir=None):
    """Atomically replace a verified native document after FilmCraft has saved it."""
    validate(project)
    file = Path(path).resolve()
    if file.suffix.lower() != ".fcproj":
        raise NativeProjectError("프로젝트 파일 이름은 .fcproj로 끝나야 합니다.")
    with _save_lock:
        original = file.read_bytes() if file.exists() else None
        revision = sha256(original).digest() if original is not None else None
        if file in _revisions and revision != _revisions[file]:
            raise NativeProjectError(
                "열어 둔 프로젝트가 밖에서 바뀌었습니다. 다른 이름으로 저장해 주세요."
            )
        if original is not None:
            _decode(original, location=file)
    with tempfile.TemporaryDirectory(prefix=".church-edit-", dir=file.parent) as folder:
        stage = Path(folder)
        data_dir = (
            Path(cache_dir) if cache_dir is not None else stage
        ) / "filmcraft-data"
        data_dir.mkdir(parents=True, exist_ok=True)
        doc, graphics = _make_project(project, stage, data_dir, file.stem)
        draft = stage / "timeline.fcproj"
        draft.write_text(_json(doc), encoding="utf-8")
        # Preserve the final project name. Rebase any paths made relative to
        # the staging directory by FilmCraft before installing the document.
        edited = stage / "verified" / file.name
        edited.parent.mkdir()
        action = ["run", "-"] if graphics else ["exec", "project.inspect"]
        _cli(
            ["--project", draft, *action, "--save-as", edited],
            data_dir,
            commands=graphics or None,
        )
        final = json.loads(edited.read_bytes())
        meta = _metadata(final)
        _rebase(final, meta, json.loads(meta[_STATE]), edited, file)
        payload = _json(final).encode()
        with edited.open("wb") as out:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
        with _save_lock:
            last = file.read_bytes() if file.exists() else None
            if last != original:
                raise NativeProjectError(
                    "저장하는 동안 프로젝트가 바뀌었습니다. 다른 이름으로 저장해 주세요."
                )
            os.replace(edited, file)
            _revisions[file] = sha256(payload).digest()
    return file
