"""Probe local media and render the church editor's timeline to H.264/AAC MP4."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import unicodedata
from functools import lru_cache
from pathlib import Path

from . import layers
from .project import duration, timeline


_ROOT = Path(__file__).resolve().parents[1]
_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".jfif", ".png", ".bmp", ".tif", ".tiff",
                     ".webp", ".heic", ".heif", ".avif", ".ppm", ".pbm"}
_RATE = 48000
_QUALITIES = {"small": (27, "128k"), "standard": (19, "192k"), "high": (16, "256k")}


class RenderError(ValueError):
    """A media problem that the editor can show to the user."""


def _tool(name):
    filename = name + (".exe" if os.name == "nt" else "")
    for directory in (_ROOT / "vendor" / "ffmpeg", _ROOT / "vendor" / "ffmpeg" / "bin"):
        candidate = directory / filename
        if candidate.is_file():
            return str(candidate)
    found = shutil.which(name)
    if not found:
        raise RenderError(f"{name} 실행 파일을 찾을 수 없습니다. 설치 폴더를 확인해 주세요.")
    return found


def _run(args, *, cwd=None, progress=None):
    if progress is not None:
        # Keep stderr separate: a verbose decoder must never fill its pipe while
        # the progress reader waits for stdout. Preserve full diagnostics on failure.
        args = [args[0], "-progress", "pipe:1", "-stats_period", "0.4", "-nostats", *args[1:]]
        with tempfile.TemporaryFile() as errors, subprocess.Popen(
            args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as child:
            try:
                for line in child.stdout:
                    key, _, value = line.strip().partition(b"=")
                    if key == b"out_time_us" and value.lstrip(b"-").isdigit():
                        progress(max(0, int(value)) / 1_000_000)
            except BaseException:
                child.kill()
                raise
            code = child.wait()
            if code:
                errors.seek(0)
                detail = errors.read().decode("utf-8", "replace").strip()
                raise RenderError(f"{Path(args[0]).stem} 오류 ({code})\n{detail}")
        return b""
    result = subprocess.run(
        args, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip()
        raise RenderError(f"{Path(args[0]).stem} 오류 ({result.returncode})\n{message}")
    return result.stdout


def _seconds(value):
    try:
        number = float(value)
        return number if math.isfinite(number) and number > 0 else 0.0
    except (ValueError, TypeError):
        return 0.0


@lru_cache(maxsize=256)
def _metadata(filename, size, mtime_ns):
    # Stat fields in the cache key invalidate metadata after a file is replaced.
    raw = _run([_tool("ffprobe"), "-v", "error", "-protocol_whitelist", "file,pipe",
                "-show_streams", "-show_format", "-of", "json", filename])
    info = json.loads(raw)
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"
                  and not s.get("disposition", {}).get("attached_pic")), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    container = info.get("format", {})
    format_name = container.get("format_name", "")
    image = bool(video and not audio and (
        format_name.endswith("_pipe") or format_name == "image2" or
        (Path(filename).suffix.lower() in _IMAGE_EXTENSIONS and
         video.get("nb_frames", "1") in ("1", "N/A"))
    ))
    if not (video or audio):
        raise RenderError(f"재생할 영상이나 소리가 없습니다. {Path(filename).name}")
    length = max(_seconds(s.get("duration")) for s in (video, audio, container))
    if not image and not length:
        raise RenderError(f"길이를 읽을 수 없습니다. {Path(filename).name}")
    video_length = _seconds(video.get("duration"))
    return {
        "kind": "image" if image else "video" if video else "audio",
        "duration": 5.0 if image else length, "has_audio": bool(audio),
        "width": video.get("width", 0), "height": video.get("height", 0),
        "video_index": video.get("index"), "audio_index": audio.get("index"),
        "video_end": _seconds(video.get("start_time")) + video_length if video_length else 0,
        "format": format_name,
    }


def probe(path):
    """Return media kind, playable duration, streams and display dimensions."""
    file = Path(path).resolve()
    if not file.is_file():
        raise RenderError(f"원본 파일을 찾을 수 없습니다.\n{file}")
    stat = file.stat()
    return _metadata(str(file), stat.st_size, stat.st_mtime_ns).copy()


def _fmt(value):
    return f"{float(value):.9f}".rstrip("0").rstrip(".") or "0"


def export_settings(project, options=None, *, start=0, end=None):
    if options is None:
        options = {}
    if not isinstance(options, dict) or set(options) - {"ratio", "resolution", "quality", "start", "end"}:
        raise RenderError("내보내기 설정을 확인해 주세요.")
    ratio = options.get("ratio", (project.get("canvas") or {}).get("ratio", "16:9"))
    if "ratio" in options and ratio not in ("16:9", "9:16"):
        raise RenderError("출력 화면 비율은 16:9 또는 9:16을 선택해 주세요.")
    if ratio not in ("16:9", "9:16", "4:3", "1:1"):
        raise RenderError("화면 비율을 확인해 주세요.")
    resolution = options.get("resolution", 1080)
    if type(resolution) is not int or resolution not in (540, 720, 1080):
        raise RenderError("해상도는 540p, 720p 또는 1080p를 선택해 주세요.")
    quality = options.get("quality", "standard")
    if not isinstance(quality, str) or quality not in _QUALITIES:
        raise RenderError("파일 크기는 용량 작게, 표준 또는 고화질을 선택해 주세요.")
    total = duration(project)
    start = options.get("start", start)
    end = options.get("end", end)
    end = total if end is None else end
    if (type(start) not in (int, float) or type(end) not in (int, float) or
        not math.isfinite(start) or not math.isfinite(end) or start < 0 or min(end, total) <= start):
        raise RenderError("재생하거나 내보낼 구간이 없습니다. 시작과 끝 시간을 확인해 주세요.")
    if "end" in options and end > total + 1e-7:
        raise RenderError("내보낼 구간의 끝이 영상 길이를 넘습니다.")
    return dict(ratio=ratio, resolution=resolution, quality=quality, start=float(start),
                end=float(min(end, total)))


def _dimensions(ratio, short):
    w, h = (int(v) for v in ratio.split(":"))
    return tuple(2 * round(short * v / min(w, h) / 2) for v in (w, h))


def _wrap_caption(text, units):
    lines = []
    for paragraph in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = ""
        count = 0
        for char in paragraph:
            extra = 2 if unicodedata.east_asian_width(char) in ("F", "W") else 1
            if line and count + extra > units:
                before, space, after = line.rpartition(" ")
                if space and before.strip():
                    lines.append(before.rstrip())
                    line = after
                else:
                    lines.append(line)
                    line = ""
                count = sum(2 if unicodedata.east_asian_width(c) in ("F", "W") else 1
                            for c in line)
            line += char
            count += extra
        lines.append(line.rstrip())
    return "\n".join(lines)


def _caption_files(project, work, width, height, start, end):
    style = layers.caption_style(project)
    size = max(1, round(style["size"] * height / 1080))
    gap = max(3, round(size * 0.20))
    rows = []
    active = []
    cues = sorted(project.get("captions", []), key=lambda c: c["at"])
    cross = [0.0] * (len(cues) + 1)
    fx = style.get("transition", "cut")
    span = style.get("transition_duration", 0.3)
    if fx == "dissolve":
        for i, (left, right) in enumerate(zip(cues, cues[1:]), 1):
            if abs(left["end"] - right["at"]) <= 0.04:
                cross[i] = min(span, left["end"] - left["at"], right["end"] - right["at"]) / 2
    for i, cue in enumerate(cues):
        at, stop = cue["at"] - cross[i], cue["end"] + cross[i + 1]
        if not cue["text"] or stop <= start or at >= end:
            continue
        text = _wrap_caption(cue["text"], int(1.70 * width / size))
        file = work / f"caption{len(rows)}.txt"
        file.write_text(text, encoding="utf-8")
        active = [(stop, bottom, top) for stop, bottom, top in active if stop > cue["at"]]
        bottom = max((top for _, _, top in active), default=round(height * 0.07))
        active.append((cue["end"], bottom, bottom + (text.count("\n") + 1) * (size + gap) + gap * 3))
        fade = min(span, (stop - at) / 2) if fx == "fade" else 0
        rows.append((at, stop, file.name, bottom, fade or 2 * cross[i], fade or 2 * cross[i + 1]))
    if rows:
        fonts = [
            Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "malgunbd.ttf",
            Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),
        ]
        font = next((f for f in fonts if f.is_file()), None)
        if font:
            try:
                os.link(font, work / "caption-font.ttf")
            except OSError:
                shutil.copyfile(font, work / "caption-font.ttf")
    return rows, size, gap, style


def _envelope(filters, item, offset, *, audio):
    env = item.get("envelope") or item
    phase = max(0, offset + float(env.get("offset", 0)))
    length = max(0, float(env["duration"]))
    leading = min(length, max(0, float(env.get("fade_in", 0))))
    trailing = min(length, max(0, float(env.get("fade_out", 0))))
    if not leading and not trailing:
        return
    setpts = "asetpts" if audio else "setpts"
    fade = "afade" if audio else "fade"
    filters.append(f"{setpts}=PTS-STARTPTS+{_fmt(phase)}/TB")
    if leading:
        filters.append(f"{fade}=t=in:st=0:d={_fmt(leading)}")
    if trailing:
        filters.append(f"{fade}=t=out:st={_fmt(length - trailing)}:d={_fmt(trailing)}")
    filters.append(f"{setpts}=PTS-STARTPTS")


def _source(inputs, item, offset, seconds, fps):
    filename = str(Path(item["path"]).resolve())
    media = probe(filename)
    args = ["-protocol_whitelist", "file,pipe", "-threads", "2"]
    if media["kind"] == "image":
        # Loop the decoded first frame in the graph. This also handles still HEIF/AVIF.
        if media["format"] == "image2":
            args += ["-pattern_type", "none"]
        args += ["-i", filename]
    else:
        seek = max(0, item.get("start", 0) + offset)
        if seek:
            args += ["-ss", _fmt(seek)]
        args += ["-t", _fmt(seconds + 2 / fps), "-i", filename]
    index = len(inputs)
    inputs.append(args)
    return index, media


def _frame_source(graph, source, index, width, height, canvas, image):
    zoom = float(canvas.get("zoom", 1))
    pan = float(canvas.get("pan", 0))
    blur = float(canvas.get("blur", 0))
    mode = "max" if canvas.get("fit") == "cover" else "min"
    scale = (f"scale=w='max(2,2*round({mode}({width},{height}*dar)*{_fmt(zoom)}/2))':"
             f"h='max(2,2*round({mode}({height},{width}/dar)*{_fmt(zoom)}/2))',setsar=1")
    crop = (f"crop=w='min(iw,{width})':h='min(ih,{height})':"
            f"x='(iw-ow)*{_fmt((1 - pan) / 2)}':y=(ih-oh)/2")
    # Positive pan moves the image to the right, revealing its left edge.
    place = f"(ow-iw)*{_fmt((1 + pan) / 2)}"
    if blur > 0:
        graph.append(f"[{source}]split[fore{index}][back{index}]")
        back = (f"scale=w='max(2,2*ceil(max({width},{height}*dar)/2))':"
                f"h='max(2,2*ceil(max({height},{width}/dar)/2))',setsar=1")
        sigma = _fmt(max(0.1, blur * min(width, height) / 1080))
        graph.append(f"[back{index}]{back},crop={width}:{height},gblur=sigma={sigma}[blur{index}]")
        graph.append(f"[fore{index}]{scale},{crop}[fit{index}]")
        graph.append(f"[blur{index}][fit{index}]overlay=x='(W-w)*{_fmt((1 + pan) / 2)}':"
                     f"y=(H-h)/2:shortest=1[frame{index}]")
    else:
        alpha = ",format=gbrap,premultiply=inplace=1" if image else ""
        graph.append(f"[{source}]{scale},{crop}{alpha},"
                     f"pad={width}:{height}:x='{place}':y=(oh-ih)/2:color=black[frame{index}]")
    return f"frame{index}"


def _picture(graph, inputs, clip, begin, span, frames, width, height, fps, canvas):
    local = max(0.0, begin - clip["at"])
    index, media = _source(inputs, clip, local, span, fps)
    if media["video_index"] is None:
        raise RenderError(f"화면 트랙에서 영상을 읽을 수 없습니다. {clip['name']}")
    filters = ["setpts=PTS-STARTPTS"]
    video_index = index
    hold = (media["kind"] != "image" and media["video_end"] > 0
            and clip.get("start", 0) + local >= media["video_end"] - 0.00001)
    if hold:
        # Audio can outlast the picture. Decode the last picture separately so seeking
        # directly into the audio tail renders the same held frame as continuous playback.
        video_index = len(inputs)
        inputs.append(["-protocol_whitelist", "file,pipe", "-threads", "2", "-ss",
                       _fmt(max(0, media["video_end"]-1)), "-noaccurate_seek", "-t", "1.1",
                       "-i", str(Path(clip["path"]).resolve())])
        filters += ["reverse", "trim=end_frame=1"]
    if hold or media["kind"] == "image":
        filters += ["loop=loop=-1:size=1:start=0", f"setpts=N/({fps}*TB)"]
    filters.append(f"fps={fps}:eof_action=pass")
    graph.append(f"[{video_index}:{media['video_index']}]" + ",".join(filters) + f"[source{index}]")
    picture = _frame_source(graph, f"source{index}", index, width, height, canvas, media["kind"] == "image")
    filters = ["format=yuv420p", f"tpad=stop_mode=clone:stop_duration={_fmt(span)}",
               f"trim=end_frame={frames}", f"settb=1/{fps}", "setpts=PTS-STARTPTS"]
    _envelope(filters, clip, local, audio=False)
    name = f"v{index}"
    graph.append(f"[{picture}]" + ",".join(filters) + f"[{name}]")
    return name, index, media


def _sound(graph, index, media, item, local, seconds, delay, transition=None):
    if media["audio_index"] is None or not item.get("volume", 1):
        return None
    filters = [f"aresample={_RATE}:async=1:first_pts=0",
               f"aformat=sample_fmts=fltp:sample_rates={_RATE}:channel_layouts=stereo",
               "asetpts=PTS-STARTPTS", f"atrim=duration={_fmt(seconds)}",
               f"volume={_fmt(item.get('volume', 1))}"]
    if transition is None:
        _envelope(filters, item, local, audio=True)
    else:
        _envelope(filters, transition, local, audio=True)
    if delay:
        filters.append(f"adelay={round(delay * _RATE)}S:all=1")
    name = f"a{index}"
    graph.append(f"[{index}:{media['audio_index']}]" + ",".join(filters) + f"[{name}]")
    return name


def _sections(project, start, end, fps, layout):
    count = max(1, math.ceil((end - start) * fps - 1e-7))
    points = {0, count}
    for clip in layout:
        for boundary in (clip["at"], clip["end"]):
            frame = round((boundary - start) * fps)
            if 0 < frame < count:
                points.add(frame)
    # Bound the number of simultaneous drawtext filters for hour-long transcripts.
    if len(project.get("captions", [])) > 75:
        points.update(range(90 * fps, count, 90 * fps))
    points = sorted(points)
    return list(zip(points, points[1:]))


def _transition(style, weight):
    if style == "fade":
        return f"A*(1-{weight})+B*{weight}"
    borders = {
        "left": f"gte(X/W,1-{weight})", "right": f"lt(X/W,{weight})",
        "up": f"gte(Y/H,1-{weight})", "down": f"lt(Y/H,{weight})",
    }
    if style == "dot":
        # W and H refer to the current image plane. Chroma and luma therefore use
        # the same positions even when the input uses 4:2:0 chroma subsampling.
        spacing = "(38*min(W,H)/540)"
        x, y = (f"(mod({axis}/{spacing}+0.5,1)-0.5)" for axis in "XY")
        mask = f"lt({x}*{x}+{y}*{y},pow(0.74*{weight},2))"
    else:
        mask = borders[style]
    return f"if({mask},B,A)"


def _transition_frames(graph, left, right, style, local, duration, width, height, fps, output):
    # Each encoded section starts its own clock. local locates its first frame
    # within the original transition, including a preview that starts halfway in.
    def progress(clock):
        return f"clip(({clock}+{_fmt(local)})/{_fmt(duration)},0,1)"

    if style == "zoom":
        p = progress(f"on/{fps}")
        centred = f"x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={width}x{height}:fps={fps}"
        graph.append(f"[{left}]zoompan=z='1+0.35*{p}':{centred}[zoomleft]")
        graph.append(f"[{right}]zoompan=z='1+0.32*(1-{p})':{centred}[zoomright]")
        left, right = "zoomleft", "zoomright"

    mode = "fade" if style in ("zoom", "mosaic") else style
    blend = _transition(mode, progress("T"))
    chain = f"[{left}][{right}]blend=all_expr='{blend}':shortest=1"
    if style == "mosaic":
        # The reference blends both scenes on the same coarse grid, then draws
        # the result without smoothing. Area averaging is linear, so one grid
        # after the blend works for both inputs. 4:4:4 aligns all three planes.
        p = progress(f"n/{fps}")
        block = f"((1+24*sin(PI*{p}))*{min(width,height)}/540)"
        chain += (f",format=yuv444p,scale=w='ceil({width}/{block})':h='ceil({height}/{block})'"
                  f":eval=frame:flags=area,scale={width}:{height}:flags=neighbor:eval=frame,setsar=1,format=yuv420p")
    graph.append(f"{chain}[{output}]")
    return output


def _section(project, layout, edges, caption_data, work, output, start, first, last,
             width, height, fps, preview, total, quality, final_length=None, progress=None):
    begin = start + first / fps
    frames = last - first
    span = frames / fps
    end = begin + span
    graph, inputs, picture, audio = [], [], None, []
    # A frame belongs to a section according to its centre. Clip boundaries were
    # already snapped to the nearest frame; tiny rounding differences cannot add a cut.
    mid = (begin + end) / 2
    for clip in layout:
        if not clip["at"] <= mid < clip["end"]:
            continue
        name, index, media = _picture(graph, inputs, clip, begin, span, frames, width, height, fps,
                                      layers.canvas_settings(project))
        local = max(0, begin - clip["at"])
        incoming, outgoing, style = edges[clip["id"]]
        env = {"duration": clip["duration"], "fade_in": incoming, "fade_out": outgoing}
        sound = _sound(graph, index, media, clip, local, span, 0, env)
        if sound:
            audio.append(sound)
        if picture is None or not incoming:
            if picture is not None:
                graph.append(f"[{picture}]nullsink")
            picture = name
        else:
            picture = _transition_frames(graph, picture, name, style, local, incoming,
                                         width, height, fps, f"mixv{index}")
    if picture is None:
        graph.append(f"color=c=black:s={width}x{height}:r={fps}:d={_fmt(span)},"
                     "format=yuv420p[black]")
        picture = "black"
    for track in project.get("music", []):
        left, right = max(begin, track["at"]), min(end, track["at"] + track["duration"])
        if right <= left or not track.get("volume", 1):
            continue
        local = left - track["at"]
        index, media = _source(inputs, track, local, right - left, fps)
        if media["audio_index"] is None:
            raise RenderError(f"음악 트랙에 소리가 없습니다. {track['name']}")
        sound = _sound(graph, index, media, track, local, right - left, left - begin)
        if sound:
            audio.append(sound)

    samples = round(frames * _RATE / fps)
    graph.append(f"anullsrc=r={_RATE}:cl=stereo,atrim=end_sample={samples}[silence]")
    if audio:
        graph.append("[silence]" + "".join(f"[{name}]" for name in audio) +
                     f"amix=inputs={len(audio) + 1}:duration=first:normalize=0[mixed]")
    else:
        graph.append("[silence]anull[mixed]")
    spectrum = None
    if layers.needs_spectrum(project, begin, end):
        graph.append("[mixed]asplit=2[outa][spectrum_audio]")
        spectrum = "spectrum_audio"
    else:
        graph.append("[mixed]anull[outa]")
    picture = layers.compose(project, graph=graph, inputs=inputs, picture=picture, audio=spectrum,
                             work=work, begin=begin, end=end, width=width, height=height, fps=fps)
    captions, font_size, gap, style = caption_data
    effects = []
    font = "fontfile=caption-font.ttf" if (work / "caption-font.ttf").is_file() else "font=sans"
    margin = max(5, round(width * 0.05))
    horizontal = {"center": "(w-text_w)/2", "left": str(margin), "right": f"w-text_w-{margin}"}[style["align"]]
    color = "0x" + style["color"].lstrip("#")
    outline = round(style["outline"] * height / 1080)
    shadow = max(1, round(height / 350)) if style["shadow"] else 0
    for at, stop, filename, bottom, leading, trailing in captions:
        if stop <= begin or at >= end:
            continue
        alpha = ["1"]
        if leading:
            alpha.append(f"clip((t-({_fmt(at-begin)}))/{_fmt(leading)},0,1)")
        if trailing:
            alpha.append(f"clip((({_fmt(stop-begin)})-t)/{_fmt(trailing)},0,1)")
        effects.append(
            f"drawtext={font}:textfile={filename}:expansion=none:fontsize={font_size}:"
            f"fontcolor={color}:box=1:boxcolor=black@0.62:boxborderw={gap * 2}:"
            f"borderw={outline}:bordercolor=black:shadowcolor=black@0.7:shadowx={shadow}:shadowy={shadow}:"
            f"line_spacing={gap}:x={horizontal}:y=h-text_h-{bottom}:fix_bounds=1:alpha='{'*'.join(alpha)}':"
            f"enable='gte(t,{_fmt(at - begin)})*lt(t,{_fmt(stop - begin)})'"
        )
    _envelope(effects, {"duration": total, "fade_in": project.get("fade_in", 0),
                        "fade_out": project.get("fade_out", 0)}, begin, audio=False)
    effects.append(f"trim=end_frame={frames}")
    graph.append(f"[{picture}]" + ",".join(effects) + "[outv]")
    script = work / "graph.txt"
    script.write_text(";\n".join(graph), encoding="utf-8")
    cmd = [_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
           "-filter_complex_threads", "2"]
    for args in inputs:
        cmd.extend(args)
    cmd += ["-/filter_complex", str(script), "-map", "[outv]", "-map", "[outa]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "ultrafast" if preview else "veryfast",
            "-crf", "23" if preview else str(_QUALITIES[quality][0]), "-threads", "4", "-bf", "0", "-g", str(2 * fps)]
    if final_length is None:
        cmd += ["-c:a", "pcm_s16le"]
    else:
        cmd += ["-c:a", "aac", "-b:a", "128k" if preview else _QUALITIES[quality][1], "-movflags", "+faststart",
                "-t", _fmt(final_length), "-video_track_timescale", "90000"]
    _run(cmd + [str(output)], cwd=work, progress=progress)


def render(project, path, *, start=0, end=None, preview=False, options=None, progress=None):
    """Render [start, end) in project time. Keep sources and any previous export intact on failure."""
    output = Path(path).absolute()
    if output.suffix.lower() != ".mp4":
        raise RenderError("내보낼 파일 이름은 .mp4로 끝나야 합니다.")
    if not output.parent.is_dir():
        raise RenderError(f"저장 폴더를 찾을 수 없습니다.\n{output.parent}")
    overlays = [item for item in project.get("effects", []) if item.get("path")]
    for item in (*project.get("clips", []), *project.get("music", []), *overlays):
        source = Path(item["path"])
        if source.resolve() == output.resolve() or (
            output.exists() and source.exists() and os.path.samefile(source, output)
        ):
            raise RenderError("원본 영상과 다른 파일 이름으로 저장해 주세요.")
    settings = export_settings(project, options, start=start, end=end)
    start, end = settings["start"], settings["end"]
    quality = settings["quality"]
    total = duration(project)
    project = {**project, "canvas": {**(project.get("canvas") or {}), "ratio": settings["ratio"]}}
    width, height = _dimensions(settings["ratio"], 360 if preview else settings["resolution"])
    fps = 24 if preview else 30
    layout = timeline(project)
    edges = {c["id"]: [0.0, 0.0, "fade"] for c in layout}
    for transition in project.get("transitions", []):
        edges[transition["left"]][1] = transition["duration"]
        edges[transition["right"]][0] = transition["duration"]
        edges[transition["right"]][2] = transition.get("style", "fade")
    intervals = _sections(project, start, end, fps, layout)
    with tempfile.TemporaryDirectory(prefix=".church-render-", dir=output.parent) as folder:
        work = Path(folder)
        captions = _caption_files(project, work, width, height, start, end)
        staged = work / "result.mp4"
        manifest = ["ffconcat version 1.0"]
        if progress:
            progress("rendering", 0.0, end - start)
        for number, (first, last) in enumerate(intervals):
            single = len(intervals) == 1
            part = staged if single else work / f"part{number:06d}.mkv"
            def report(seconds):
                progress("rendering", min(end - start, first / fps + min(seconds, (last - first) / fps)),
                         end - start)

            _section(project, layout, edges, captions, work, part, start, first, last,
                     width, height, fps, preview, total, quality, (end - start) if single else None,
                     report if progress else None)
            if not single:
                manifest += [f"file {part.name}", f"duration {_fmt((last - first) / fps)}"]
        if progress:
            progress("finalizing", end - start, end - start)
        if len(intervals) > 1:
            (work / "parts.ffconcat").write_text("\n".join(manifest) + "\n", encoding="ascii")
            _run([_tool("ffmpeg"), "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                  "-f", "concat", "-safe", "1", "-protocol_whitelist", "file,pipe", "-i", "parts.ffconcat",
                  "-map", "0:v", "-map", "0:a", "-c:v", "copy", "-c:a", "aac",
                  "-b:a", "128k" if preview else _QUALITIES[quality][1], "-t", _fmt(end - start),
                  "-movflags", "+faststart", "-video_track_timescale", "90000", str(staged)], cwd=work)
        os.replace(staged, output)
        if progress:
            progress("done", end - start, end - start)
    return str(output)
