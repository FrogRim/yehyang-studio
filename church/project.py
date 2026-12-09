"""Local, non-destructive timeline edits. All public time values are seconds."""

from __future__ import annotations

from copy import deepcopy
from math import isfinite
from pathlib import PurePosixPath, PureWindowsPath

from . import layers


EPSILON = 1e-8
FRAME = 1 / 30
TRANSITION_STYLES = ('fade', 'left', 'right', 'up', 'down', 'dot', 'mosaic', 'zoom')
CUT_MUSIC_FADE = 2.0


class EditError(ValueError):
    """A message that can be displayed in the editor's Korean chat."""


def empty_project():
    return {
        'version': 1, 'clips': [], 'music': [], 'captions': [],
        'fade_in': 0.0, 'fade_out': 0.0, 'transitions': [],
    }


def _number(value, label, *, positive=False, maximum=None):
    if type(value) not in (int, float):
        raise EditError(f'{label}에 유효한 숫자를 입력해 주세요.')
    try:
        finite = isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise EditError(f'{label}에 유효한 숫자를 입력해 주세요.')
    if value < 0 or (positive and value <= EPSILON):
        raise EditError(f'{label}은(는) {"0보다 커야" if positive else "0 이상이어야"} 합니다.')
    if maximum is not None and value > maximum + EPSILON:
        raise EditError(f'{label}은(는) {maximum:g} 이하여야 합니다.')
    return round(float(value), 9)


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise EditError(f'{label}을(를) 입력해 주세요.')
    return value


def _path(value):
    value = _text(value, '원본 파일 경로')
    if '\x00' in value or not (PureWindowsPath(value).is_absolute() or PurePosixPath(value).is_absolute()):
        raise EditError('원본 파일의 전체 경로가 필요합니다.')
    return value


def _new_id(items, prefix):
    used = {item['id'] for item in items}
    number = len(used) + 1
    while f'{prefix}{number}' in used:
        number += 1
    return f'{prefix}{number}'


def _index(value, length, label):
    if type(value) is not int or not 1 <= value <= length:
        raise EditError(f'{label} 번호는 1부터 {length}까지 선택해 주세요.' if length else f'{label}이 없습니다.')
    return value - 1


def _item(items, selector, label):
    if isinstance(selector, str):
        for item in items:
            if item['id'] == selector:
                return item
    if selector is None and len(items) == 1:
        return items[0]
    if selector is None and items:
        raise EditError(f'어느 {label}을(를) 편집할까요? 번호를 알려주세요.')
    return items[_index(selector, len(items), label)]


def timeline(project):
    """Return picture clips with their actual starts and ends, including overlaps."""
    transitions = {(t['left'], t['right']): t['duration'] for t in project['transitions']}
    rows = []
    for clip in project['clips']:
        at = rows[-1]['end'] if rows else 0.0
        if rows:
            at -= transitions.get((rows[-1]['id'], clip['id']), 0.0)
        rows.append({**deepcopy(clip), 'at': round(at, 9), 'end': round(at + clip['duration'], 9)})
    return rows


def picture_duration(project):
    return round(sum(c['duration'] for c in project['clips'])
                 - sum(t['duration'] for t in project['transitions']), 9)


def duration(project):
    ends = [picture_duration(project), layers.duration(project)]
    ends.extend(c['end'] for c in project['captions'])
    ends.extend(m['at'] + m['duration'] for m in project['music'])
    return round(max(ends), 9)


def time_text(seconds):
    hours, rest = divmod(round(seconds, 2), 3600)
    minutes, rest = divmod(rest, 60)
    rest = round(rest, 2)
    parts = [f'{int(hours)}시간'] if hours else []
    if minutes:
        parts.append(f'{int(minutes)}분')
    if rest or not parts:
        parts.append(f'{rest:g}초')
    return ' '.join(parts)


def seam_at(project, at):
    rows = timeline(project)
    return next((number for number, (left, right) in enumerate(zip(rows, rows[1:]), 1)
                 if right['at'] + EPSILON < at < left['end'] - EPSILON), None)


def seam_edge(project, at, clip=None):
    number = seam_at(project, at)
    if number is None:
        return at
    rows = timeline(project)
    edges = (rows[number]['at'], rows[number - 1]['end'])
    if clip is not None:
        row = _item(rows, clip, '장면')
        inside = [edge for edge in edges if row['at'] + EPSILON < edge < row['end'] - EPSILON]
        if len(inside) == 1:
            return inside[0]
    return edges[0] if at - edges[0] < edges[1] - at else edges[1]


def _validate_asset(asset, *, music):
    if not isinstance(asset, dict):
        raise EditError('원본 자료의 형식을 확인해 주세요.')
    _text(asset.get('id'), '자료 ID')
    _text(asset.get('name'), '자료 이름')
    _path(asset.get('path'))
    if music:
        _number(asset.get('at'), '음악 시작 위치')
    elif asset.get('kind') not in ('video', 'image'):
        raise EditError('장면은 영상 또는 사진이어야 합니다.')
    _number(asset.get('start'), '원본 시작 위치')
    length = _number(asset.get('duration'), '자료 길이', positive=True)
    if 'source_duration' in asset:
        available = _number(asset['source_duration'], '원본 재생 시간', positive=True)
        if asset.get('kind') != 'image' and asset['start'] + length > available + EPSILON:
            raise EditError('재생할 구간이 원본 파일 길이를 벗어났습니다.')
    if music and 'fit_duration' in asset:
        limit = _number(asset['fit_duration'], '원본 음악 길이', positive=True)
        if length > limit + EPSILON:
            raise EditError('편집한 음악이 원본보다 길 수 없습니다.')
        if 'source_duration' in asset and asset['start'] + limit > asset['source_duration'] + EPSILON:
            raise EditError('음악이 원본 파일의 마지막 시각을 벗어납니다.')
    _number(asset.get('volume', 1), '음량', maximum=1)
    for key in ('fade_in', 'fade_out'):
        _number(asset.get(key, 0), '페이드 길이', maximum=length)
    if 'envelope' in asset:
        env = asset['envelope']
        if not isinstance(env, dict):
            raise EditError('페이드 구간의 형식을 확인해 주세요.')
        span = _number(env.get('duration'), '원래 페이드 구간 길이', positive=True)
        offset = _number(env.get('offset'), '페이드 구간 시작 위치')
        if offset + length > span + EPSILON:
            raise EditError('편집 구간이 원래 페이드 구간을 벗어났습니다.')
        for key in ('fade_in', 'fade_out'):
            _number(env.get(key), '원래 페이드 길이', maximum=span)


def validate(project):
    """Validate without changing the caller's data. Return the supplied project."""
    if not isinstance(project, dict) or type(project.get('version')) is not int or project['version'] != 1:
        raise EditError('지원하지 않는 프로젝트 형식입니다.')
    for key in ('clips', 'music', 'captions', 'transitions'):
        if not isinstance(project.get(key), list):
            raise EditError(f'프로젝트의 {key} 목록을 읽을 수 없습니다.')
    for key in ('clips', 'music'):
        for asset in project[key]:
            _validate_asset(asset, music=key == 'music')
        ids = [item['id'] for item in project[key]]
        if len(ids) != len(set(ids)):
            raise EditError('같은 트랙에서 자료 ID가 중복되었습니다.')
    clips = project['clips']
    neighbors = {(a['id'], b['id']) for a, b in zip(clips, clips[1:])}
    seen = set()
    overlap = {c['id']: 0.0 for c in clips}
    for transition in project['transitions']:
        if not isinstance(transition, dict):
            raise EditError('장면 전환의 형식을 확인해 주세요.')
        pair = (transition.get('left'), transition.get('right'))
        if not all(isinstance(key, str) for key in pair) or pair not in neighbors or pair in seen:
            raise EditError('장면 전환은 서로 이웃한 두 장면 사이에 한 개만 둘 수 있습니다.')
        seen.add(pair)
        length = _number(transition.get('duration'), '장면 전환 길이', positive=True)
        if transition.get('style', 'fade') not in TRANSITION_STYLES:
            raise EditError('지원하는 장면 전환을 선택해 주세요.')
        for key in pair:
            overlap[key] += length
    if any(overlap[c['id']] > c['duration'] + EPSILON for c in clips):
        raise EditError('장면의 앞뒤 전환이 겹칩니다. 전환 시간을 줄여 주세요.')
    for caption in project['captions']:
        if not isinstance(caption, dict):
            raise EditError('자막 형식을 확인해 주세요.')
        start = _number(caption.get('at'), '자막 시작 위치')
        end = _number(caption.get('end'), '자막 끝 위치')
        if end - start <= EPSILON:
            raise EditError('자막 끝 위치는 시작 위치보다 뒤여야 합니다.')
        _text(caption.get('text'), '자막 문구')
        if 'scene_anchor' in caption:
            _text(caption['scene_anchor'], '자막의 장면 ID')
        if 'needs_review' in caption and not isinstance(caption['needs_review'], bool):
            raise EditError('가사 시간 확인 표시의 형식을 확인해 주세요.')
        if 'reason' in caption and not isinstance(caption['reason'], str):
            raise EditError('가사 시간 확인 안내의 형식을 확인해 주세요.')
    layers.validate(project)
    for key in ('fade_in', 'fade_out'):
        _number(project.get(key), '전체 화면 페이드 길이', maximum=duration(project))
    return project


def _asset(items, op, *, music):
    path = _path(op.get('path'))
    name = op.get('name') or PureWindowsPath(path).name
    kind = None if music else op.get('kind')
    length = op.get('duration', 5.0 if kind == 'image' else None)
    asset = {
        'id': op.get('id', _new_id(items, 'music' if music else 'clip')),
        'path': path, 'name': name,
        'start': _number(op.get('start', 0), '원본 시작 위치'),
        'duration': _number(length, '자료 길이', positive=True),
        'volume': _number(op.get('volume', 1), '음량', maximum=1),
        'fade_in': op.get('fade_in', 0.0), 'fade_out': op.get('fade_out', 0.0),
    }
    if not music:
        asset['kind'] = kind
    if 'source_duration' in op:
        asset['source_duration'] = _number(op['source_duration'], '원본 재생 시간', positive=True)
    if any(existing['id'] == asset['id'] for existing in items):
        raise EditError('같은 트랙에서 자료 ID가 중복되었습니다.')
    return asset


def _active_clip(project, position):
    rows = timeline(project)
    active = [c for c in rows if c['at'] <= position < c['end']]
    if len(active) != 1:
        raise EditError('편집할 장면 번호를 알려주세요.' if active else '타임라인에서 장면 안의 위치를 골라 주세요.')
    return active[0]['id']


def _slice(asset, offset, length, new_id):
    item = deepcopy(asset)
    item['id'] = new_id
    item['duration'] = round(length, 9)
    if asset.get('kind') != 'image':
        item['start'] = round(asset['start'] + offset, 9)
    if offset <= EPSILON and abs(length - asset['duration']) < EPSILON:
        return item
    item.pop('fit_duration', None)
    if 'envelope' in asset or asset.get('fade_in', 0) or asset.get('fade_out', 0):
        env = deepcopy(asset.get('envelope') or {
            'offset': 0.0, 'duration': asset['duration'],
            'fade_in': asset.get('fade_in', 0), 'fade_out': asset.get('fade_out', 0),
        })
        env['offset'] = round(env['offset'] + offset, 9)
        item['envelope'] = env
        item['fade_in'] = round(min(length, max(0.0, env['fade_in'] - env['offset'])), 9)
        item['fade_out'] = round(min(length, max(0.0, env['offset'] + length - env['duration'] + env['fade_out'])), 9)
    return item


def _split(project, op, position):
    selector = op.get('clip')
    at = seam_edge(project, _number(op.get('at', position), '분할 위치'), selector)
    rows = timeline(project)
    if selector is None:
        interior = [row for row in rows if row['at'] + EPSILON < at < row['end'] - EPSILON]
        if len(interior) != 1:
            raise EditError('분할할 장면의 시작과 끝 사이를 골라 주세요.')
        selector = interior[0]['id']
    row = _item(rows, selector, '장면')
    offset = at - row['at']
    if offset <= EPSILON or row['duration'] - offset <= EPSILON:
        raise EditError('분할할 장면의 시작과 끝 사이를 골라 주세요.')
    clips = project['clips']
    clip = _item(clips, row['id'], '장면')
    index = clips.index(clip)
    new_id = _new_id(clips, 'clip')
    clips[index:index + 1] = [
        _slice(clip, 0, offset, clip['id']),
        _slice(clip, offset, clip['duration'] - offset, new_id),
    ]
    for transition in project['transitions']:
        if transition['left'] == clip['id']:
            transition['left'] = new_id
    captions = []
    for caption in project['captions']:
        if caption.get('scene_anchor') != clip['id'] or caption['end'] <= at:
            captions.append(caption)
            continue
        if caption['at'] < at:
            captions.append({**caption, 'end': at})
        captions.append({**caption, 'at': max(at, caption['at']), 'scene_anchor': new_id})
    project['captions'] = sorted(captions, key=lambda item: item['at'])


def _ranges_with_offsets(ranges):
    at = 0.0
    for start, end in ranges:
        if end - start > EPSILON:
            yield start, end, at
            at += end - start


def _crop_aux(project, ranges, scene_ids=None, *, carry_music=False):
    layers.crop(project, ranges)
    ranges = list(_ranges_with_offsets(ranges))
    captions = []
    for original in project['captions']:
        fragments = []
        for index, (start, end, at) in enumerate(ranges):
            left, right = max(original['at'], start), min(original['end'], end)
            if right - left > EPSILON:
                left, right = round(at + left - start, 9), round(at + right - start, 9)
                fragment = {**original, 'at': left, 'end': right}
                if scene_ids is not None and 'scene_anchor' in original:
                    owner = scene_ids[index].get(original['scene_anchor'])
                    if owner is None:
                        continue
                    fragment['scene_anchor'] = owner
                if (fragments and abs(fragments[-1]['end'] - left) < EPSILON
                        and fragment.get('scene_anchor') == fragments[-1].get('scene_anchor')):
                    fragments[-1]['end'] = right
                else:
                    fragments.append(fragment)
        captions.extend(fragments)
    music = []
    original_music = project['music']
    for original in original_music:
        first = True
        for start, end, at in ranges:
            left = max(original['at'], start)
            right = min(original['at'] + original['duration'], end)
            if right - left <= EPSILON:
                continue
            if carry_music and 'fit_duration' in original:
                music.append({**original, 'at': round(at + left - start, 9)})
                break
            key = original['id'] if first else _new_id(original_music + music, 'music')
            piece = _slice(original, left - original['at'], right - left, key)
            piece['at'] = round(at + left - start, 9)
            music.append(piece)
            first = False
    project['captions'] = sorted(captions, key=lambda item: item['at'])
    project['music'] = music
    if carry_music:
        _end_music_with_picture(project, {item['id']: item['duration'] for item in original_music})


def _crop(project, op, *, keep):
    whole = duration(project)
    start = _number(op.get('start'), '편집 시작 위치', maximum=whole)
    end = _number(op.get('end'), '편집 끝 위치', maximum=whole)
    if end - start <= EPSILON:
        raise EditError('편집 끝 위치는 시작 위치보다 뒤여야 합니다.')
    start, end = seam_edge(project, start), seam_edge(project, end)
    if end - start <= EPSILON:
        raise EditError('고른 구간이 두 장면이 겹치는 부분 안에 있습니다. 구간을 더 넓게 골라 주세요.')
    ranges = [(start, end)] if keep else [(0.0, start), (end, whole)]
    rows = timeline(project)
    original_clips = project['clips']
    clips, transitions, used, scene_ids = [], [], set(), []
    for left_edge, right_edge, _ in _ranges_with_offsets(ranges):
        ids = {}
        for row, original in zip(rows, original_clips):
            left, right = max(row['at'], left_edge), min(row['end'], right_edge)
            if right - left <= EPSILON:
                continue
            key = original['id']
            if key in used:
                key = _new_id(original_clips + clips, 'clip')
            clips.append(_slice(original, left - row['at'], right - left, key))
            used.add(key)
            ids[original['id']] = key
        for source in project['transitions']:
            if source['left'] in ids and source['right'] in ids:
                transitions.append({**source, 'left': ids[source['left']], 'right': ids[source['right']]})
        scene_ids.append(ids)
    project['clips'] = clips
    project['transitions'] = transitions
    _crop_aux(project, ranges, scene_ids, carry_music=bool(rows))
    _fit_global_fades(project)


def _fit_global_fades(project):
    length = duration(project)
    for key in ('fade_in', 'fade_out'):
        project[key] = min(project[key], length)


def _prune_transitions(project):
    clips = project['clips']
    pairs = {(a['id'], b['id']) for a, b in zip(clips, clips[1:])}
    project['transitions'] = [t for t in project['transitions'] if (t['left'], t['right']) in pairs]


def _scene_windows(rows):
    if not rows:
        return {}
    boundaries = [0.0] + [(a['end'] + b['at']) / 2 for a, b in zip(rows, rows[1:])] + [rows[-1]['end']]
    return {row['id']: (row, left, right) for row, left, right in zip(rows, boundaries, boundaries[1:])}


def _retime_captions(project, before):
    """Move captions with their source scenes even when a dissolve hides which one spoke."""
    if not before or not project['captions']:
        return
    before_windows = _scene_windows(before)
    after = _scene_windows(timeline(project))
    old_end = before[-1]['end']
    new_end = picture_duration(project)
    shifted = []
    for caption in project['captions']:
        base = {key: value for key, value in caption.items() if key != 'scene_anchor'}
        windows = before_windows.values()
        owner = before_windows.get(caption.get('scene_anchor'))
        if owner and owner[0]['at'] <= caption['at'] + EPSILON and caption['end'] <= owner[0]['end'] + EPSILON:
            windows = [(owner[0], caption['at'], caption['end'])]
        pieces = []
        for row, left, right in windows:
            start, end = max(caption['at'], left), min(caption['end'], right)
            if end - start > EPSILON and row['id'] in after:
                new_row, new_left, new_right = after[row['id']]
                delta = new_row['at'] - row['at'] + row['start'] - new_row['start']
                start = max(new_row['at'], start + delta)
                end = min(new_row['end'], end + delta)
                if end - start <= EPSILON:
                    continue
                piece = {**base, 'at': round(start, 9), 'end': round(end, 9)}
                if piece['at'] < new_left - EPSILON or piece['end'] > new_right + EPSILON:
                    piece['scene_anchor'] = row['id']
                pieces.append(piece)
        if caption['end'] > old_end:
            delta = new_end - old_end
            pieces.append({**base, 'at': round(max(caption['at'], old_end) + delta, 9),
                           'end': round(caption['end'] + delta, 9)})
        merged = []
        for piece in sorted(pieces, key=lambda c: c['at']):
            if (merged and piece['at'] <= merged[-1]['end'] + EPSILON
                    and piece.get('scene_anchor') == merged[-1].get('scene_anchor')):
                merged[-1]['end'] = max(merged[-1]['end'], piece['end'])
            else:
                merged.append(piece)
        shifted.extend(merged)
    project['captions'] = sorted(shifted, key=lambda item: item['at'])


def _insertion(rows, at):
    for index, row in enumerate(rows):
        if at <= (rows[index - 1]['end'] if index else row['at']) + FRAME:
            while index and index + 1 < len(rows) and rows[index + 1]['at'] <= rows[index]['at'] + EPSILON:
                index += 1
            return index, None
        if at < (rows[index + 1]['at'] if index + 1 < len(rows) else row['end']) - FRAME:
            return index, at
    return len(rows), None


def insertion_point(project, at):
    rows = timeline(project)
    index, cut = _insertion(rows, at)
    if cut is not None:
        return index + 1, cut
    return index, rows[index - 1]['end'] if index else 0.0


def _overlap(project, clip):
    return sum(t['duration'] for t in project['transitions'] if clip['id'] in (t['left'], t['right']))


def _dissolve_neighbours(project, index, length):
    clips = project['clips']
    for left, right in ((index - 1, index), (index, index + 1)):
        if left < 0 or right == len(clips):
            continue
        pair = clips[left], clips[right]
        if all(_overlap(project, c) + length <= c['duration'] + EPSILON for c in pair):
            project['transitions'].append({'left': pair[0]['id'], 'right': pair[1]['id'], 'duration': length})


def _ripple(project, point, delta):
    for item in (*project['music'], *project.get('titles', []), *project.get('effects', [])):
        for key in ('at', 'end'):
            if key in item and item[key] > point + EPSILON:
                item[key] = round(item[key] + delta, 9)


def _add_clip(project, op):
    clips = project['clips']
    if 'at' in op:
        index, cut = _insertion(timeline(project), _number(op['at'], '넣을 위치'))
        if cut is not None:
            _split(project, {'at': cut, 'clip': clips[index]['id']}, cut)
            index += 1
    else:
        index = _index(op.get('index', len(clips) + 1), len(clips) + 1, '추가할 장면 위치')
    before = timeline(project) if index < len(clips) else None
    asset = _asset(clips, op, music=False)
    _validate_asset(asset, music=False)
    clips.insert(index, asset)
    _prune_transitions(project)
    if 'dissolve' in op:
        _dissolve_neighbours(project, index, _number(op['dissolve'], '디졸브 길이', positive=True))
    if before is not None:
        _retime_captions(project, before)
        if 'at' in op:
            _ripple(project, before[index]['at'], round(picture_duration(project) - before[-1]['end'], 9))
    _refit_music(project)
    _fit_global_fades(project)


def _remove_clip(project, op, position):
    whole = duration(project)
    clips = project['clips']
    selector = op.get('clip')
    if selector is None:
        selector = _active_clip(project, position)
    clip = _item(clips, selector, '장면')
    index = clips.index(clip)
    rows = timeline(project)
    # The play time shared with either neighbor survives removal of the clip.
    left = rows[index - 1]['end'] if index else 0.0
    right = rows[index + 1]['at'] if index + 1 < len(rows) else rows[index]['end']
    clips.pop(index)
    _prune_transitions(project)
    project['captions'] = [c for c in project['captions'] if c.get('scene_anchor') != clip['id']]
    if right - left > EPSILON:
        _crop_aux(project, [(0.0, left), (right, whole)], carry_music=True)
    _fit_global_fades(project)


def _move_clip(project, op, position):
    clips = project['clips']
    index = _index(op.get('to'), len(clips), '옮길 위치')
    selector = op.get('clip')
    if selector is None:
        selector = _active_clip(project, position)
    clip = _item(clips, selector, '장면')
    before = timeline(project)
    clips.remove(clip)
    clips.insert(index, clip)
    _prune_transitions(project)
    _retime_captions(project, before)
    _refit_music(project)
    _fit_global_fades(project)


def _add_music(project, op, position):
    music = project['music']
    item = _asset(music, op, music=True)
    item['at'] = _number(op.get('at', position), '음악 시작 위치')
    picture_end = picture_duration(project)
    fit = op.get('fit', True)
    if not isinstance(fit, bool):
        raise EditError('화면 길이에 음악 맞춤은 켜거나 끌 수 있습니다.')
    if fit and picture_end and item['at'] >= picture_end:
        item['at'] = _free_music_start(music, picture_end, item['name'])
    if fit:
        item['fit_duration'] = item['duration']
        if picture_end:
            item['duration'] = min(item['duration'], round(picture_end - item['at'], 9))
    _validate_asset(item, music=True)
    music.append(item)


def _free_music_start(music, picture_end, name):
    start = max((m['at'] + m['duration'] for m in music if m['at'] < picture_end), default=0)
    if start >= picture_end - EPSILON:
        raise EditError(f"'{name}': 영상 끝까지 이미 음악이 있어 넣을 자리가 없습니다. "
                        "음악을 시작할 곳으로 재생 위치를 옮겨 주세요.")
    return round(start, 9)


def _resize(item, op):
    old_start, old_duration = item['start'], item['duration']
    start = _number(op.get('start', old_start), '원본 시작 위치')
    if item.get('kind') == 'image' and start:
        raise EditError('사진의 원본 시작 위치는 0초입니다. 표시할 길이를 조절해 주세요.')
    length = _number(op.get('duration', old_start + old_duration - start), '재생 길이', positive=True)
    if item.get('kind') != 'image':
        limit = op.get('source_duration', item.get('source_duration', old_start + max(old_duration, item.get('fit_duration', 0))))
        limit = _number(limit, '원본 재생 시간', positive=True)
        if start + length > limit + EPSILON:
            raise EditError(f'원본 끝({time_text(limit)})을 넘을 수 없습니다.')
        item['source_duration'] = limit
    if start != old_start or length != old_duration:
        item.update(start=start, duration=length)
        item.pop('envelope', None)
        item.pop('fit_duration', None)
        for key in ('fade_in', 'fade_out'):
            item[key] = min(length, item.get(key, 0))


def _set_clip(project, op):
    if not any(key in op for key in ('start', 'duration', 'volume')):
        raise EditError('바꿀 장면 길이, 원본 시작 위치 또는 음량을 지정해 주세요.')
    item = _item(project['clips'], op.get('clip'), '장면')
    if 'volume' in op:
        item['volume'] = _number(op['volume'], '장면 음량', maximum=1)
    if 'start' in op or 'duration' in op:
        before = timeline(project)
        _resize(item, op)
        _retime_captions(project, before)
        _refit_music(project)
        _fit_global_fades(project)


def _set_music(project, op):
    if not any(key in op for key in ('at', 'start', 'duration', 'volume', 'fade_in', 'fade_out')):
        raise EditError('바꿀 음악 위치, 길이, 음량 또는 페이드를 지정해 주세요.')
    item = _item(project['music'], op.get('music'), '음악')
    if 'start' in op or 'duration' in op:
        _resize(item, op)
    if 'at' in op:
        at = _number(op['at'], '음악 시작 위치')
        if abs(item['at'] - at) > EPSILON:
            item['at'] = at
            item.pop('fit_duration', None)
    if 'volume' in op:
        item['volume'] = _number(op['volume'], '음악 음량', maximum=1)
    if set(op).intersection(('fade_in', 'fade_out')):
        _set_fades(item, op, item['duration'])
    _fit_global_fades(project)


def _fit_images(project, op):
    music = _item(project['music'], op.get('music'), '음악')
    photos = [c for c in project['clips'] if c['kind'] == 'image']
    if not photos:
        raise EditError('길이를 맞출 사진을 먼저 추가해 주세요.')
    target = music['at'] + music.get('fit_duration', music['duration'])
    total_overlap = sum(t['duration'] for t in project['transitions'])
    video_time = sum(c['duration'] for c in project['clips'] if c['kind'] == 'video')
    available = target - video_time + total_overlap
    overlap = {c['id']: 0.0 for c in photos}
    for transition in project['transitions']:
        for key in (transition['left'], transition['right']):
            if key in overlap:
                overlap[key] += transition['duration']
    minimum = {key: max(1/30, seconds) for key, seconds in overlap.items()}
    if available + EPSILON < sum(minimum.values()):
        raise EditError('영상과 전환이 음악보다 깁니다. 영상 또는 전환 길이를 먼저 줄여 주세요.')
    before = timeline(project)
    pending = sorted(photos, key=lambda c: -minimum[c['id']])
    for index, photo in enumerate(pending):
        length = max(minimum[photo['id']], available / (len(pending) - index))
        _resize(photo, {'duration': round(length, 9)})
        available -= photo['duration']
    _retime_captions(project, before)
    _refit_music(project)
    _fit_global_fades(project)


def _refit_music(project):
    picture_end = picture_duration(project)
    retained = []
    for item in project['music']:
        if 'fit_duration' in item and picture_end:
            length = min(item['fit_duration'], round(picture_end - item['at'], 9))
            if length <= EPSILON:
                continue
            item['duration'] = length
            for key in ('fade_in', 'fade_out'):
                item[key] = min(item.get(key, 0), length)
        retained.append(item)
    project['music'] = retained


def _end_music_with_picture(project, lengths):
    _refit_music(project)
    for item in project['music']:
        if ('fit_duration' in item and not item.get('fade_out')
                and item['duration'] < lengths[item['id']] - EPSILON):
            item['fade_out'] = min(CUT_MUSIC_FADE, item['duration'])


def _set_fades(target, op, length):
    changes = {key: _number(op[key], '페이드 길이', maximum=length) for key in ('fade_in', 'fade_out') if key in op}
    if not changes:
        raise EditError('페이드인 또는 페이드아웃 시간을 알려주세요.')
    target.update(changes)
    target.pop('envelope', None)


def _transition(project, op):
    clips = project['clips']
    left = _item(clips, op.get('left'), '앞 장면')
    next_index = clips.index(left) + 1
    if next_index >= len(clips):
        raise EditError('뒤에 이어지는 장면이 있어야 전환을 넣을 수 있습니다.')
    right = clips[next_index]
    if 'right' in op and _item(clips, op['right'], '뒤 장면')['id'] != right['id']:
        raise EditError('서로 이웃한 두 장면 사이에 전환을 넣어 주세요.')
    length = _number(op.get('duration'), '장면 전환 길이')
    before = timeline(project)
    previous = next((t for t in project['transitions'] if t['left'] == left['id']), {})
    style = op.get('style', previous.get('style', 'fade'))
    if style not in TRANSITION_STYLES:
        raise EditError('지원하는 장면 전환을 선택해 주세요.')
    project['transitions'] = [t for t in project['transitions'] if t['left'] != left['id']]
    if length:
        transition = {'left': left['id'], 'right': right['id'], 'duration': length}
        if style != 'fade' or 'style' in op or 'style' in previous:
            transition['style'] = style
        project['transitions'].append(transition)
    # Reject invalid overlaps before using their coordinates to place captions.
    costs = {c['id']: 0.0 for c in clips}
    for t in project['transitions']:
        costs[t['left']] += t['duration']
        costs[t['right']] += t['duration']
    if any(costs[c['id']] > c['duration'] + EPSILON for c in clips):
        raise EditError('장면이 전환 시간보다 짧습니다. 전환 시간을 줄여 주세요.')
    _retime_captions(project, before)
    _refit_music(project)
    _fit_global_fades(project)


def _caption(project, op, position):
    captions = project['captions']
    if op['op'] == 'add_caption':
        item = {}
        captions.append(item)
    else:
        if 'caption' in op:
            item = captions[_index(op['caption'], len(captions), '자막')]
        else:
            matches = [c for c in captions if c['at'] <= position < c['end']]
            if len(matches) != 1:
                raise EditError('편집할 자막 번호를 알려주세요.')
            item = matches[0]
        if op['op'] == 'remove_caption':
            captions.remove(item)
            return
    changed = {key: op[key] for key in ('at', 'end', 'text', 'needs_review', 'reason') if key in op}
    if not changed:
        raise EditError('바꿀 자막 문구나 시간을 알려주세요.')
    if 'at' in changed or 'end' in changed:
        item.pop('scene_anchor', None)
    item.update(changed)
    item['at'] = _number(item.get('at', position), '자막 시작 위치')
    item['end'] = _number(item.get('end'), '자막 끝 위치')
    _text(item.get('text'), '자막 문구')
    if item['end'] - item['at'] <= EPSILON:
        raise EditError('자막 끝 위치는 시작 위치보다 뒤여야 합니다.')
    if op['op'] == 'edit_caption' or len(captions) > 1 and captions[-2]['at'] > item['at']:
        captions.sort(key=lambda c: c['at'])


def _edit(project, op, position):
    name = op.get('op')
    if name == 'add_clip':
        _add_clip(project, op)
    elif name == 'set_clip':
        _set_clip(project, op)
    elif name == 'set_music':
        _set_music(project, op)
    elif name == 'fit_images':
        _fit_images(project, op)
    elif name == 'split':
        _split(project, op, position)
    elif name in ('keep_range', 'delete_range'):
        _crop(project, op, keep=name == 'keep_range')
    elif name == 'remove_clip':
        _remove_clip(project, op, position)
    elif name == 'move_clip':
        _move_clip(project, op, position)
    elif name == 'add_music':
        _add_music(project, op, position)
    elif name in ('music_volume', 'music_fade', 'remove_music'):
        item = _item(project['music'], op.get('music'), '음악')
        if name == 'remove_music':
            project['music'].remove(item)
            _fit_global_fades(project)
        elif name == 'music_volume':
            item['volume'] = _number(op.get('volume'), '음악 음량', maximum=1)
        else:
            _set_fades(item, op, item['duration'])
    elif name == 'video_fade':
        if 'clip' in op:
            item = _item(project['clips'], op['clip'], '장면')
            _set_fades(item, op, item['duration'])
        else:
            _set_fades(project, op, duration(project))
    elif name == 'clip_volume':
        selector = op.get('clip')
        item = _item(project['clips'], _active_clip(project, position) if selector is None else selector, '장면')
        if item['kind'] == 'image':
            raise EditError('사진에는 조절할 원본 소리가 없습니다.')
        item['volume'] = _number(op.get('volume'), '영상 소리', maximum=1)
    elif name == 'transition':
        _transition(project, op)
    elif name in ('add_caption', 'edit_caption', 'remove_caption'):
        _caption(project, op, position)
        if name != 'add_caption':
            _fit_global_fades(project)
    elif isinstance(name, str) and name in layers.OPERATIONS:
        layers.apply(project, op, position)
        layers.validate(project)
        _fit_global_fades(project)
    else:
        raise EditError('지원하지 않는 편집 요청입니다.')


def apply(project, ops, position=0):
    """Return an edited copy only if every operation in the batch succeeds."""
    validate(project)
    position = _number(position, '재생 위치')
    result = deepcopy(project)
    ops = [ops] if isinstance(ops, dict) else ops
    if not isinstance(ops, (list, tuple)):
        raise EditError('편집 요청 목록의 형식을 확인해 주세요.')
    for op in ops:
        if not isinstance(op, dict):
            raise EditError('편집 요청 형식을 확인해 주세요.')
        _edit(result, op, position)
    return validate(result)
