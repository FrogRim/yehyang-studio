"""One request on stdin, one UTF-8 JSON response. Each window owns one local session."""

from __future__ import annotations

import contextlib
from copy import deepcopy
import hashlib
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
import uuid

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from church import analysis, chat, edit_context, native, project as edits, render, scene_search, worship


def atomic_write(path, data):
    """Publish complete bytes in the destination directory, including on another drive."""
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as out:
        tmp = Path(out.name)
        try:
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def write_lock(directory, filename="editor.lock"):
    import msvcrt

    with (directory / filename).open("a+b") as handle:
        if not handle.tell():
            handle.write(b"0")
            handle.flush()
        expiry = time.monotonic() + 20
        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                break
            except OSError:
                if time.monotonic() >= expiry:
                    raise ValueError("다른 편집을 처리하고 있습니다. 잠시 후 다시 시도해 주세요.")
                time.sleep(0.1)
        try:
            yield
        finally:
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def initial():
    return {"project": edits.empty_project(), "revision": 0, "undo": [], "redo": [], "history": [],
            "native_file": None, "pending": None, "saved_path": None, "saved_hash": None}


def snapshot(directory):
    path = directory / "session.json"
    state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else initial()
    state.setdefault('redo', [])
    return state


def persist(directory, state):
    atomic_write(directory / "session.json",
                 json.dumps(state, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode())


def result(state, effect="reply", message="", **extra):
    project = state["project"]
    return {"ok": True, "project": project, "timeline": edits.timeline(project),
            "duration": edits.duration(project), "revision": state["revision"],
            "canUndo": bool(state["undo"]), "canRedo": bool(state.get('redo')), "can_redo": bool(state.get('redo')),
            "hasCandidates": bool(state.get("pending")),
            "effect": effect, "message": message, **extra}


def commit(directory, state, target, *, reset=False, existing_file=None):
    """Do not publish a revision unless FilmCraft has accepted its native project."""
    name = "timeline-" + uuid.uuid4().hex + ".fcproj"
    if existing_file is None:
        native.write_project(target, directory / name, cache_dir=directory)
    else:
        atomic_write(directory / name, native.relocate_bytes(existing_file, directory / name))
    if reset:
        state["undo"] = []
        state["history"] = []
    else:
        state["undo"] = (state["undo"] + [[state["project"], state["native_file"], state["history"]]])[-64:]
    state.pop('pending_relinks', None)
    state.pop('last_scene_cut', None)
    state.update(project=target, native_file=name, revision=state["revision"] + 1, pending=None, redo=[])


def _number(value):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError("시간을 초 단위로 입력해 주세요.")
    return value


def _inside(value, start, end):
    return min(max(_number(value), start), end)


def _file(request, suffix):
    path = Path(request["path"])
    if not path.is_absolute() or path.suffix.lower() != suffix or not path.parent.is_dir():
        raise ValueError(f"저장할 폴더와 {suffix} 파일 이름을 선택해 주세요.")
    return path.resolve()


def _is_source(project, path):
    return any(Path(item["path"]).resolve() == path for item in _media_rows(project))


def _media_rows(project):
    return project['clips'] + project['music'] + [
        row for row in project.get('effects', []) if row.get('kind') == 'overlay' and row.get('path')]


def _import(directory, state, request, position):
    paths = request.get("paths")
    if not isinstance(paths, list) or not paths:
        raise ValueError("추가할 영상, 사진 또는 음악 파일을 선택해 주세요.")
    ranged = "srcStart" in request or "srcEnd" in request
    if ranged and (len(paths) != 1 or "srcStart" not in request or "srcEnd" not in request):
        raise ValueError("구간을 가져올 영상 하나와 시작 및 끝 시간을 지정해 주세요.")
    video, sound = [], []
    at = position
    for item in paths:
        path = Path(item).resolve(strict=True)
        media = render.probe(path)
        if ranged:
            begin, end = _number(request["srcStart"]), _number(request["srcEnd"])
            if media["kind"] != "video" or not (0 <= begin < end <= media["duration"]):
                raise ValueError(f"이 영상에서 가져올 수 있는 범위는 0초부터 {edits.time_text(media['duration'])}까지입니다.")
            video.append({"op": "add_clip", "kind": "video", "path": str(path),
                          "start": begin, "duration": end - begin, 'source_duration': media['duration']})
            continue
        if request.get("musicOnly") and not media["has_audio"]:
            raise ValueError(f"선택한 파일에 소리가 없습니다. {path.name}")
        if media["kind"] == "audio" or request.get("musicOnly"):
            sound.append({"op": "add_music", "path": str(path), "duration": media["duration"], "at": at,
                          'source_duration': media['duration']})
            at += media["duration"]
        else:
            video.append({"op": "add_clip", "kind": media["kind"], "path": str(path),
                          "duration": 5 if media["kind"] == "image" else media["duration"],
                          **({'source_duration': media['duration']} if media['kind'] == 'video' else {})})
    target = state["project"]
    index, cursor = edits.insertion_point(target, position)
    start = cursor
    for op in video:
        target = edits.apply(target, {**op, "at": cursor, "dissolve": 0.5}, position)
        cursor = edits.timeline(target)[index]["end"]
        index += 1
    target = edits.apply(target, sound, position)
    commit(directory, state, target)
    if not video:
        return result(state, "changed", f"자료 {len(paths)}개를 타임라인에 추가했습니다.")
    return result(state, "changed", f"자료 {len(paths)}개를 {edits.time_text(start)} 위치에 넣었습니다.", position=cursor)


def _cache_analysis(directory, action, source, query):
    filename = Path(source["path"])
    window = {"start": source["start"], "end": source["start"] + source["duration"]}
    if action == "auto_captions":
        return analysis.transcribe(filename, cache_dir=directory, **window)
    if action == "search_speech":
        return analysis.find_speech(filename, query, cache_dir=directory, **window)
    stat = filename.stat()
    key = json.dumps([action, str(filename), stat.st_mtime_ns, stat.st_size, source["start"],
                      source["duration"], query], ensure_ascii=False).encode()
    cache = directory / ("analysis-" + hashlib.sha256(key).hexdigest() + ".json")
    if cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))
    rows = analysis.find_events(filename, query, **window)
    atomic_write(cache, json.dumps(rows, ensure_ascii=False).encode())
    return rows


def _analyze(directory, state, plan, position, selected):
    project = state["project"]
    action = plan["action"]
    query = plan.get("query", "")
    visual_event = action == "events" and any(t in query for t in ("장면", "화면", "경계"))
    sources = [clip for clip in edits.timeline(project) if clip["kind"] == "video"]
    if not visual_event:
        sources = [clip for clip in sources if render.probe(clip["path"])["has_audio"]]
    if not sources or (action == "auto_captions" and project["music"]
                       and any(w in query for w in ("찬양", "가사", "음악"))):
        sources = project["music"]
    # The selected clip and the playhead are tie-breakers. A search spans the complete sequence.
    sources = sorted(sources, key=lambda c: (c["id"] != selected,
                     not (c["at"] <= position < c["at"] + c["duration"]), c["at"]))
    matches = []
    for source in sources:
        offset = source["at"] - source["start"]
        for item in _cache_analysis(directory, action, source, query):
            start = max(source["at"], offset + item["start"])
            end = min(source["at"] + source["duration"], offset + item["end"])
            if end <= start:
                continue
            if action == "auto_captions":
                matches.append({"op": "add_caption", "at": start, "end": end, "text": item["text"]})
            else:
                boundary = item.get("speech_end", item["at"]) if plan.get("boundary") == "end" else item["at"]
                matches.append({**item, "start": start, "end": end,
                                "at": _inside(offset + boundary, start, end),
                                "label": source["name"] + "  /  " + item["label"]})
        if action != "auto_captions" and len(matches) >= 5:
            break
    if not matches:
        state["pending"] = None
        return result(state, message="이 구간에서 일치하는 소리나 화면을 찾지 못했습니다. 다른 말로 찾거나 타임라인에서 위치를 골라 주세요.")
    if action == "auto_captions":
        existing = {(round(c["at"], 2), round(c["end"], 2), c["text"]) for c in project["captions"]}
        new = []
        for match in sorted(matches, key=lambda c: c["at"]):
            key = (round(match["at"], 2), round(match["end"], 2), match["text"])
            if key not in existing:
                existing.add(key)
                new.append(match)
        if not new:
            return result(state, message="인식한 자막이 이미 타임라인에 있습니다.")
        commit(directory, state, edits.apply(project, new, position))
        return result(state, "changed", f"소리에서 한국어 자막 {len(new)}개를 만들었습니다. 재생하면서 문구를 확인해 주세요.")
    choices = matches[:5]
    intent = plan.get("intent", "preview")
    if action == "search_speech" and len(choices) == 1 and choices[0].get("kind") == "speech" and not plan.get("other_edits"):
        hit = choices[0]
        state["pending"] = None
        if plan.get("audition"):
            response = _preview(directory, state, hit["start"], hit["end"])
            response.update(effect="audition", message=f"‘{query}’가 들리는 구간을 재생합니다.")
            return response
        return _boundary(directory, state, intent, hit["at"], [])
    state["pending"] = {"choices": choices, "intent": intent, "revision": state["revision"]}
    suffix = {"keep_from": "선택하면 그 지점부터 끝까지 남깁니다.",
              "keep_until": "선택하면 처음부터 그 지점까지 남깁니다.",
              "split": "선택하면 그 지점에서 장면을 나눕니다."}.get(intent, "선택하면 그 위치로 이동합니다.")
    return result(state, "candidates", f"후보 {len(choices)}곳을 찾았습니다. 먼저 짧게 재생해 보세요. {suffix}",
                  candidates=choices)


def _preview(directory, state, start, end):
    length = edits.duration(state["project"])
    if length <= 0:
        raise ValueError("미리 볼 자료를 먼저 추가해 주세요.")
    start = _inside(start, 0, max(0, length - 1 / 30))
    end = _inside(end, start + 0.001, length)
    name = f"preview-{state['revision']}-{start:.6f}-{end:.6f}.mp4"
    output = directory / name
    if not output.is_file():
        render.render(state["project"], output, start=start, end=end, preview=True)
    return result(state, media=str(output), start=start, end=end)


def _revision_file(directory, name):
    path = directory / (name or "")
    if path.parent != directory or path.suffix != ".fcproj" or not path.is_file():
        raise ValueError("기록된 편집본을 다시 열 수 없습니다.")
    return path


def _compare_versions(state):
    previous = next((entry for entry in reversed(state["undo"]) if entry[1] and entry[0] != state["project"]), None)
    if not previous or not state["native_file"]:
        return result(state, message="비교할 직전 편집본이 없습니다.")
    choices = []
    current = state["project"]
    for label, p, filename in (("현재 편집본", current, state["native_file"]),
                               ("직전 편집본", previous[0], previous[1])):
        duration = edits.duration(p)
        if duration <= 0:
            return result(state, message="재생할 수 있는 두 편집본이 필요합니다.")
        other = previous[0] if p is current else current
        rows = edits.timeline(p)
        changed = next((c["at"] for i, c in enumerate(rows) if i >= len(other["clips"]) or
                        p["clips"][i] != other["clips"][i]), None)
        if changed is None and p["captions"] != other["captions"]:
            changed = next((c["at"] for c in p["captions"] if c not in other["captions"]), None)
        start = min(max(0.0, (changed or 0)-0.6), max(0, duration-1))
        choices.append({"label": label, "file": filename, "start": start, "end": min(duration, start+5), "at": start})
    state["pending"] = {"revision": state["revision"], "intent": "version", "choices": choices,
                        "base_file": state["native_file"]}
    return result(state, "candidates", "1번은 현재 편집본, 2번은 직전 편집본입니다. 어느 쪽을 쓸지 골라 주세요.",
                  candidates=choices)


def _boundary(directory, state, intent, at, follow, *, original=None):
    base_file = original if original is not None else state["native_file"]
    base = native.read_project(_revision_file(directory, original)) if original else state["project"]
    total = edits.duration(base)
    if intent == "preview":
        return result(state, "seek", f"{edits.time_text(at)} 위치로 이동합니다.", position=at)
    at = edits.seam_edge(base, at)
    op = {"keep_from": {"op": "keep_range", "start": at, "end": total},
          "keep_until": {"op": "keep_range", "start": 0, "end": at},
          "split": {"op": "split", "at": at}}[intent]
    target = edits.apply(base, op, at)
    for extra in follow:
        track = next((m for m in target["music"] if m["id"] == extra["music"]), None)
        if not track or abs(track["at"] + track["duration"] - edits.duration(target)) > 0.05:
            return result(state, message="선택한 배경 음악이 편집본 끝까지 이어지지 않습니다. 음악 구간을 먼저 골라 주세요.")
        target = edits.apply(target, extra)
    if target == state["project"]:
        state["pending"] = None
        return result(state, message="이미 요청한 구간입니다.")
    commit(directory, state, target)
    if intent == "keep_from":
        state["last_scene_cut"] = {"revision": state["revision"], "base_file": base_file, "at": at, "after_ops": follow}
    point = edits.time_text(at)
    message = {"keep_from": f"{point}부터 남겼습니다.", "keep_until": f"{point}까지 남겼습니다.",
               "split": f"{point}에서 나눴습니다."}[intent]
    if follow:
        message += f" 끝에서 배경 음악만 {edits.time_text(follow[0]['fade_out'])} 동안 줄였습니다."
    return result(state, "changed", message, position=0 if intent == "keep_from" else at)


def _visual(directory, state, plan, position):
    state["pending"] = None
    choices, unique, message = scene_search.find(directory, state["project"], plan, position)
    if unique:
        reply = _boundary(directory, state, plan["intent"], choices[0]["at"], plan["after_ops"])
        reply["message"] = message + " " + reply["message"]
        return reply
    if not choices:
        return result(state, message=message)
    state["pending"] = {"choices": choices, "intent": plan["intent"], "revision": state["revision"],
                        "after_ops": plan["after_ops"]}
    return result(state, "candidates", message, candidates=choices)


def _choose(directory, state, index, mode, override=None, captions=None):
    pending = state.get("pending")
    if not pending or pending["revision"] != state["revision"]:
        raise ValueError("현재 편집 내용에서 후보를 다시 찾아 주세요.")
    choices = pending["choices"]
    if type(index) is not int or not 0 <= index < len(choices):
        raise ValueError(f"후보 1번부터 {len(choices)}번 중에서 골라 주세요.")
    item = choices[index]
    if pending["intent"] == "version":
        source = _revision_file(directory, item["file"])
        target = native.read_project(source)
        if mode == "preview":
            start, end = item["start"], item["end"]
            dest = directory / f"version-{source.stem}-{start:.3f}-{end:.3f}.mp4"
            if not dest.is_file():
                render.render(target, dest, start=start, end=end, preview=True)
            return result(state, "audition", f"{index+1}번 편집본을 재생합니다.", media=str(dest), start=start, end=end)
        if mode != "apply":
            raise ValueError("편집본을 미리 보거나 적용해 주세요.")
        if captions == "previous":
            confirmed = native.read_project(_revision_file(directory, pending["base_file"]))
            try:
                target = edit_context.retain_captions(confirmed, target)
            except edits.EditError as exc:
                return result(state, message=str(exc), candidates=choices, effect="candidates")
        if target != state["project"]:
            commit(directory, state, target, existing_file=None if captions == "previous" else source)
            effect = "changed"
        else:
            state["pending"] = None
            effect = "reply"
        return result(state, effect, f"{index+1}번 편집본을 선택했습니다." +
                      (" 후보를 보기 전의 자막을 유지했습니다." if captions == "previous" else ""), position=item["at"])
    if mode == "preview":
        response = _preview(directory, state, item["start"], item["end"])
        response.update(effect="audition", message=f"{index+1}번 후보를 재생합니다.")
        return response
    if mode != "apply":
        raise ValueError("후보를 미리 보거나 적용해 주세요.")
    intent = override if override in ("split", "keep_from", "keep_until") else pending["intent"]
    at = item["at"]
    if intent in ("split", "keep_from", "keep_until"):
        return _boundary(directory, state, intent, at, pending.get("after_ops", []))
    state["pending"] = None
    return result(state, "seek", f"{edits.time_text(at)} 위치로 이동합니다.", position=at)


def _history_step(state, action):
    redo = action == 'redo'
    stack = state.setdefault(action, [])
    if not stack:
        return result(state, message='다시 실행할 편집이 없습니다.' if redo else '되돌릴 편집이 없습니다.')
    other = 'undo' if redo else 'redo'
    current = [state['project'], state['native_file'], state['history']]
    state[other] = (state.get(other, []) + [current])[-64:]
    entry = stack.pop()
    state.update(project=entry[0], native_file=entry[1], history=entry[2] if len(entry) > 2 else [],
                 revision=state['revision'] + 1, pending=None)
    state.pop('pending_relinks', None)
    return result(state, 'changed', '편집을 다시 실행했습니다.' if redo else '직전 편집을 되돌렸습니다.')


def _edited(directory, state, target, message, operations=None):
    if target == state['project']:
        return result(state, message='현재 설정과 같습니다.')
    commit(directory, state, target)
    event = {'role': 'control', 'text': message}
    if operations:
        event['operations'] = [op['op'] for op in operations]
    state['history'] = (state['history'] + [event])[-40:]
    return result(state, 'changed', message)


def _checked_op(project, original):
    if not isinstance(original, dict):
        raise ValueError('편집 요청 형식을 확인해 주세요.')
    op = dict(original)
    op.pop('source_duration', None)  # Read the actual file before permitting a longer trim.
    name = op.get('op')
    if name in ('add_clip', 'add_music'):
        path = Path(op.get('path', ''))
        if not path.is_absolute():
            raise ValueError('추가할 파일의 전체 경로가 필요합니다.')
        op['path'] = str(path.resolve(strict=True))
        media = render.probe(path)
        if name == 'add_music' and not media['has_audio']:
            raise ValueError('선택한 파일에 음악으로 쓸 소리가 없습니다.')
        if name == 'add_clip' and op.get('kind') != media['kind']:
            raise ValueError('선택한 원본 종류와 요청한 장면 종류가 다릅니다.')
        if media['kind'] != 'image':
            op['source_duration'] = media['duration']
    if name in ('set_clip', 'set_music') and ('start' in op or 'duration' in op):
        music = name == 'set_music'
        item = edits._item(project['music' if music else 'clips'], op.get('music' if music else 'clip'),
                           '음악' if music else '장면')
        if item.get('kind') != 'image':
            op['source_duration'] = render.probe(item['path'])['duration']
    if name == 'set_effect' and op.get('path'):
        path = Path(op['path'])
        if not path.is_absolute():
            raise ValueError('선택한 오버레이 파일의 전체 경로가 필요합니다.')
        op['path'] = str(path.resolve(strict=True))
        if render.probe(op['path'])['kind'] not in ('image', 'video'):
            raise ValueError('오버레이에는 사진이나 영상 파일을 선택해 주세요.')
    return op


def _manual(directory, state, request, position):
    operations = request.get('operations')
    if not isinstance(operations, list) or not operations:
        raise ValueError('적용할 편집 요청을 한 개 이상 지정해 주세요.')
    target = state['project']
    for original in operations:
        target = edits.apply(target, _checked_op(target, original), position)
    labels = {'set_clip':'장면 설정', 'set_music':'음악 설정', 'fit_images':'사진 길이', 'set_canvas':'화면 설정',
              'set_title':'제목', 'set_effect':'효과', 'set_caption_style':'자막 스타일', 'transition':'장면 전환'}
    changes = list(dict.fromkeys(labels.get(op['op'], '타임라인') for op in operations))
    return _edited(directory, state, target, ', '.join(changes) + ' 변경을 적용했습니다.', operations)


def _validate_replacement(row, media, new_path):
    if row.get('kind') == 'overlay':
        if media['kind'] not in ('video', 'image'):
            raise ValueError('오버레이에는 사진 또는 영상이 필요합니다.')
    elif row.get('kind') in ('video', 'image'):
        if media['kind'] != row['kind']:
            raise ValueError('같은 종류의 사진이나 영상으로 연결해 주세요.')
    elif not media['has_audio']:
        raise ValueError('음악 트랙에 연결할 파일에는 소리가 필요합니다.')
    if row.get('kind') != 'overlay' and media['kind'] != 'image' and row['start'] + row['duration'] > media['duration'] + edits.EPSILON:
        raise ValueError(f'새 파일이 현재 사용하는 구간보다 짧습니다. {new_path.name}')


def _relink(directory, state, request):
    project = state['project']
    rows = _media_rows(project)
    requested = request.get('replacements')
    if requested is None:
        requested = {request.get('oldPath'): request.get('path')}
    if not isinstance(requested, dict) or not requested:
        raise ValueError('기존 원본과 새로 연결할 파일을 선택해 주세요.')
    replacements = dict(state.get('pending_relinks', {}))
    for old, new in requested.items():
        if not isinstance(old, str) or not isinstance(new, str) or not Path(new).is_absolute():
            raise ValueError('기존 원본과 새 파일의 전체 경로를 지정해 주세요.')
        matches = [row for row in rows if Path(row['path']) == Path(old)]
        if not matches:
            raise ValueError('프로젝트에서 해당 원본을 찾지 못했습니다.')
        new_path = Path(new).resolve(strict=True)
        media = render.probe(new_path)
        for row in matches:
            _validate_replacement(row, media, new_path)
            replacements[row['path']] = str(new_path)
    missing = list(dict.fromkeys(row['path'] for row in rows if row['path'] not in replacements and not Path(row['path']).is_file()))
    if missing:
        state['pending_relinks'] = replacements
        return result(state, message='다음 원본도 연결해 주세요. ' + ', '.join(Path(p).name for p in missing), missingMedia=missing)
    target = deepcopy(project)
    for item in _media_rows(target):
        if item['path'] not in replacements:
            continue
        new = Path(replacements[item['path']])
        media = render.probe(new)
        _validate_replacement(item, media, new)
        old_name = Path(item['path']).name
        item['path'] = str(new)
        if item.get('name') == old_name:
            item['name'] = new.name
        if item.get('kind') != 'overlay' and media['kind'] != 'image':
            item['source_duration'] = media['duration']
            if 'fit_duration' in item:
                item['fit_duration'] = min(item['fit_duration'], media['duration'] - item['start'])
    state.pop('pending_relinks', None)
    return _edited(directory, state, edits.validate(target), '프로젝트의 원본을 다시 연결했습니다.')


def _lyrics(directory, state, request, action):
    from church import lyrics
    project = state['project']
    if action == 'import_srt':
        filename = Path(request.get('path', ''))
        if filename.suffix.lower() != '.srt' or not filename.is_absolute():
            raise ValueError('가져올 SRT 자막 파일을 선택해 주세요.')
        rows = lyrics.import_srt(filename)
    else:
        tracks = project['music']
        if tracks:
            source = edits._item(tracks, request.get('music'), '음악')
        else:
            clips = [c for c in edits.timeline(project) if c['kind'] == 'video' and render.probe(c['path'])['has_audio']]
            source = edits._item(clips, request.get('selected') or request.get('clip'), '소리가 있는 장면')
        window = {'start': source['start'], 'end': source['start'] + source['duration'], 'cache_dir': directory}
        if action == 'auto_lyrics':
            found = lyrics.auto_lyrics(source['path'], **window)
        else:
            text = request.get('text')
            if not isinstance(text, str) or not text.strip():
                raise ValueError('부른 순서대로 가사 원문을 한 줄씩 넣어 주세요.')
            found = lyrics.align_lyrics(source['path'], text, **window)
        rows = []
        offset = source['at'] - source['start']
        for cue in found:
            start = max(source['at'], offset + cue['start'])
            end = min(source['at'] + source['duration'], offset + cue['end'])
            if end > start:
                rows.append({**cue, 'at': round(start, 9), 'end': round(end, 9)})
    if not rows:
        return result(state, message='추가할 가사를 찾지 못했습니다.')
    replace = request.get('replace', False)
    if not isinstance(replace, bool):
        raise ValueError('기존 자막 교체 여부를 확인해 주세요.')
    # A project may consist only of captions. A temporary empty caption list
    # must not invalidate an existing picture fade before the new rows arrive.
    base = {**project, 'captions': [], 'fade_in': 0.0, 'fade_out': 0.0} if replace else project
    existing = {(round(c['at'], 3), round(c['end'], 3), c['text']) for c in base['captions']}
    ops = []
    for cue in rows:
        key = (round(cue['at'], 3), round(cue['end'], 3), cue['text'])
        if key not in existing:
            existing.add(key)
            ops.append({'op': 'add_caption', **{k: cue[k] for k in ('at', 'end', 'text', 'needs_review', 'reason') if k in cue}})
    if not ops:
        return result(state, message='같은 자막이 이미 들어 있습니다.')
    target = edits.apply(base, ops)
    if replace:
        for field in ('fade_in', 'fade_out'):
            target[field] = min(project[field], edits.duration(target))
    review = sum(1 for op in ops if op.get('needs_review'))
    message = f'자막 {len(ops)}개를 {"교체" if replace else "추가"}했습니다.'
    if review:
        message += f' {review}개는 재생하면서 시간을 확인해 주세요.'
    return _edited(directory, state, target, message)


def _chat(directory, state, request, position):
    text = request.get("text", "")
    selected = request.get("selected")
    plan = chat.interpret(text, state["project"], position, selected, state["history"], state=state)
    action = plan.get("action")
    if plan["type"] == "edit":
        target = edits.apply(state["project"], plan["ops"], position)
        commit(directory, state, target)
        reply = result(state, "changed", plan["message"])
    elif action == "visual_scene":
        reply = _visual(directory, state, plan, position)
    elif action == "compare_versions":
        reply = _compare_versions(state)
    elif action == "adjust_scene_cut":
        last = state["last_scene_cut"]
        reply = _boundary(directory, state, "keep_from", last["at"]+plan["delta"], last["after_ops"], original=last["base_file"])
    elif action in ("auto_captions", "search_speech", "events"):
        if action == "auto_captions":
            plan["query"] = text
        reply = _analyze(directory, state, plan, position, selected)
    elif action == "choose_candidate":
        reply = _choose(directory, state, plan["index"] - 1, plan.get("mode", "apply"), plan.get("intent"), plan.get("captions"))
    elif action in ('undo', 'redo'):
        reply = _history_step(state, action)
    elif action == 'auto_lyrics' or action == 'align_lyrics' and plan.get('text'):
        reply = _lyrics(directory, state, {**plan, 'selected': selected}, action)
    elif action == "match_reference":
        from church import reference
        if not state.get("reference"):
            reply = result(state, "reference", "먼저 참고할 영상을 선택해 주세요.")
        else:
            target = reference.match_photos(state["project"], state["reference"])
            if target == state["project"]:
                reply = result(state, message="현재 사진 길이가 이미 참고 영상의 장면 길이와 같습니다.")
            else:
                commit(directory, state, target)
                reply = result(state, "changed", "사진 길이를 참고 영상의 장면 길이에 맞췄습니다.")
    elif action == "seek":
        reply = result(state, "seek", plan["message"], position=_inside(plan["at"], 0, edits.duration(state["project"])))
    elif action == "worship_add":
        shown, row = worship.add(worship.settings_folder(), plan["video"], plan["start"], plan["end"])
        reply = result(state, "worship", worship.added_message(row), worship=shown)
    else:
        extra = {k: plan[k] for k in ("srcStart", "srcEnd", "tab") if k in plan}
        reply = result(state, action or "reply", plan["message"], position=plan.get("at", position), **extra)
    state["history"] = (state["history"] + [{"role": "user", "text": text},
                        {"role": "assistant", "text": reply["message"]}])[-40:]
    return reply


def _update(directory, state, request, action, position):
    if action == 'edit':
        return _manual(directory, state, request, position)
    if action in ('relink', 'replace_media'):
        return _relink(directory, state, request)
    if action in ('import_srt', 'align_lyrics', 'auto_lyrics'):
        return _lyrics(directory, state, request, action)
    if action in ('undo', 'redo'):
        return _history_step(state, action)
    if action == 'new':
        revision = state['revision'] + 1
        state.clear()
        state.update(initial(), revision=revision)
        return result(state, 'changed', '새 프로젝트를 열었습니다.', position=0)
    if action == "import":
        return _import(directory, state, request, position)
    if action == "chat":
        return _chat(directory, state, request, position)
    if action == "choose":
        return _choose(directory, state, request.get("index"), request.get("mode"))
    if action == "reference":
        from church import reference
        stats = reference.analyze(request["path"])
        state["reference"] = stats
        return result(state, message=stats["message"])
    if action == "split":
        at = edits.seam_edge(state["project"], position)
        commit(directory, state, edits.apply(state["project"], {"op": "split", "at": at}, position))
        return result(state, "changed", f"{edits.time_text(at)}에서 장면을 나눴습니다.", position=at)
    if action == "open":
        path = _file(request, ".fcproj")
        fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
        project = edits.validate(native.read_project(path))
        commit(directory, state, project, reset=True, existing_file=path)
        state.pop("reference", None)
        if fingerprint != hashlib.sha256(path.read_bytes()).hexdigest():
            raise ValueError("프로젝트를 여는 동안 파일이 변경되었습니다. 다시 열어 주세요.")
        state.update(saved_path=str(path), saved_hash=fingerprint)
        missing = [item['path'] for item in _media_rows(project)
                   if not Path(item["path"]).is_file()]
        message = (f"다시 연결할 원본을 선택해 주세요. {', '.join(dict.fromkeys(Path(p).name for p in missing))}"
                   if missing else "프로젝트를 열었습니다.")
        return result(state, "changed", message, position=0, missingMedia=list(dict.fromkeys(missing)))
    if action == "save":
        path = _file(request, ".fcproj")
        if _is_source(state["project"], path):
            raise ValueError("원본과 다른 이름으로 저장해 주세요.")
        if state["native_file"]:
            raw = native.relocate_bytes(directory / state["native_file"], path)
        else:
            temp = directory / ("empty-" + uuid.uuid4().hex + ".fcproj")
            native.write_project(state["project"], temp, cache_dir=directory)
            raw = native.relocate_bytes(temp, path)
            temp.unlink(missing_ok=True)
        # Different editor windows can have different sessions for the same .fcproj.
        locks = Path(tempfile.gettempdir()) / "SeongdeungStudio-file-locks"
        locks.mkdir(exist_ok=True)
        lock_name = hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest() + ".lock"
        with write_lock(locks, lock_name):
            if path.exists():
                if state["saved_path"] and Path(state["saved_path"]) == path:
                    if hashlib.sha256(path.read_bytes()).hexdigest() != state["saved_hash"]:
                        raise ValueError("이 프로젝트 파일이 다른 곳에서 바뀌었습니다. ‘다른 이름으로 저장’을 이용해 주세요.")
                else:
                    native.read_project(path)  # Preserve unrelated native projects.
            atomic_write(path, raw)
        state.update(saved_path=str(path), saved_hash=hashlib.sha256(raw).hexdigest())
        return result(state, message=f"프로젝트를 저장했습니다. {path.name}")
    raise ValueError("지원하지 않는 편집 요청입니다.")


def handle(request):
    directory = Path(request.get("session", ""))
    if not directory.is_absolute() or not directory.is_dir():
        raise ValueError("작업 폴더를 열 수 없습니다.")
    action = request.get("action")
    if action == "state":
        return result(snapshot(directory))
    if action == "bundle":
        from church.project_bundle import write_bundle
        state = snapshot(directory)
        path = _file(request, ".zip")
        saved = directory / state["native_file"] if state.get("native_file") else None
        write_bundle(state["project"], path, native_file=saved)
        return result(state, message=f"원본과 프로젝트를 {path.name}에 저장했습니다. 압축을 풀고 프로젝트.fcproj를 여세요.")
    if action == "worship":
        message, shown = worship.handle(request)
        return result(snapshot(directory), "worship", message, worship=shown)
    if action == "preview" or (action == "choose" and request.get("mode") == "preview"):
        state = snapshot(directory)
        if action == "choose":
            return _choose(directory, state, request.get("index"), "preview")
        start = _number(request.get("position", 0))
        length = _inside(request.get("seconds", 12), 0.1, 30)
        return _preview(directory, state, start, start + length)
    if action == "export":
        state = snapshot(directory)
        output = _file(request, ".mp4")
        if _is_source(state["project"], output):
            raise ValueError("원본 영상을 보호하려면 다른 이름으로 내보내 주세요.")
        options = request.get("options")
        settings = render.export_settings(state["project"], options)
        length = settings["end"] - settings["start"]
        last_time = 0.0

        def progress(phase, seconds, total):
            nonlocal last_time
            last_time = max(last_time, seconds)
            pct = 100 if phase == "done" else min(99, int(100 * last_time / total))
            info = dict(phase=phase, rendered_seconds=round(last_time, 3), total_seconds=total,
                        percent=pct)
            try:
                atomic_write(directory / "export-progress.json", json.dumps(info).encode())
            except PermissionError:
                # A Windows reader may briefly hold this advisory status file open.
                pass

        with write_lock(directory, "export.lock"):
            progress("rendering", 0.0, length)
            try:
                render.render(state["project"], output, options=options, progress=progress)
            except Exception:
                progress("failed", last_time, length)
                raise
        size = output.stat().st_size
        actual = render.probe(output)["duration"]
        return result(state, message=f"MP4 영상을 저장했습니다. {output.name} ({edits.time_text(actual)})",
                      output_path=str(output), size_bytes=size, export_duration=actual,
                      export_ratio=settings["ratio"], export_resolution=settings["resolution"],
                      export_quality=settings["quality"])
    with write_lock(directory):
        state = snapshot(directory)
        expected = request.get('revision', request.get('expectedRevision'))
        if expected is not None and (type(expected) is not int or expected != state['revision']):
            raise ValueError('프로젝트가 이미 바뀌었습니다. 최신 상태를 확인한 뒤 편집해 주세요.')
        pos = _inside(request.get("position", 0), 0, edits.duration(state["project"]))
        reply = _update(directory, state, request, action, pos)
        persist(directory, state)
        return reply


def main():
    request = {}
    try:
        request = json.loads(sys.stdin.buffer.read().decode("utf-8-sig"))
        response = handle(request)
    except Exception as exc:
        log = traceback.format_exc()
        try:
            directory = Path(request.get("session", ""))
            if directory.is_absolute() and directory.is_dir():
                with (directory / "editor-errors.log").open("a", encoding="utf-8") as errors:
                    errors.write(log)
            else:
                print(log, file=sys.stderr)
        except (OSError, AttributeError, TypeError):
            print(log, file=sys.stderr)
        response = {"ok": False, "error": str(exc) or type(exc).__name__}
    sys.stdout.buffer.write(json.dumps(response, ensure_ascii=False, allow_nan=False).encode() + b"\n")


if __name__ == "__main__":
    main()
