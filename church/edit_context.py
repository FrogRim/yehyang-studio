"""Resolve Korean references against current, user-visible editor history."""

import re
from copy import deepcopy

from . import chat, local_ai, project


def _edge_change(state):
    if not state["undo"]:
        return None
    previous = state["undo"][-1][0]["clips"]
    now = state["project"]["clips"]
    if [c["id"] for c in previous] != [c["id"] for c in now]:
        return None
    changed = [(a, b) for a, b in zip(previous, now)
               if (a["start"], a["duration"]) != (b["start"], b["duration"])]
    if len(changed) != 1:
        return None
    a, b = changed[0]
    if a["path"] != b["path"] or a["kind"] != "video":
        return None
    left = b["start"] - a["start"]
    right = a["start"] + a["duration"] - b["start"] - b["duration"]
    if abs(right) < 1e-6 and left > 0:
        return b, "head"
    if abs(left) < 1e-6 and right > 0:
        return b, "tail"
    return None


def _edge(text, state, selected):
    relative_cut = state.get("last_scene_cut")
    past = re.search(r"방금|직전|아까|전에\s*자", text)
    shift = re.search(r"(?:조금|좀|초.{0,8})\s*(?:만\s*)?(?:더\s*)?(앞|뒤)(?:에서|부터|으로|로)", text)
    if relative_cut and relative_cut["revision"] == state["revision"] and shift and re.search(r"시작|남겨|잘라|옮겨", text):
        nums = chat._times(text)
        if len(nums) > 1:
            return chat._reply("시작점을 몇 초 옮길지 한 번만 알려 주세요.")
        return chat._action("adjust_scene_cut", "", delta=(nums[0] if nums else 1) * (-1 if shift[1] == "앞" else 1))
    extend = re.search(r"살려|살리|되살|복원|되돌려\s*붙|다시\s*(?:붙|넣|늘)|늘려|늘리|복구", text)
    short = re.search(r"잘라|자르|줄여|줄이|덜어", text)
    edge = re.search(r"(앞|뒷|뒤|시작|끝)(?:부분|쪽|머리|을|를|에서|만|\s)", text)
    explicit = re.search(r"선택(?:한|된|해\s*둔)", text)
    if not edge or not (past or explicit) or not (extend or short):
        return None
    if re.search(r"음악|반주|배경음|원본\s*소리|자막|전환|페이드|삭제|지워|내보내", text):
        return chat._reply("장면 길이와 함께 바꿀 다른 설정이 있네요. 먼저 바꿀 장면과 길이를 알려 주세요.")
    if not (past and extend or explicit and (extend or short)):
        return None
    edge = "head" if edge[1] in ("앞", "시작") else "tail"
    if explicit:
        index = chat._selected_index(selected, state["project"]["clips"])
        clip = state["project"]["clips"][index-1] if index else None
    else:
        last = _edge_change(state)
        clip = last[0] if last and last[1] == edge else None
    if not clip:
        return chat._reply("방금 자른 장면과 방향을 확인할 수 없습니다. 바꿀 장면을 선택해 주세요.")
    nums = chat._times(text)
    if len(nums) != 1 or nums[0] <= 0 or clip["kind"] != "video":
        return chat._reply("영상의 앞이나 뒤를 몇 초 바꿀지 알려 주세요.")
    delta = nums[0] if extend else -nums[0]
    start = clip["start"] - delta if edge == "head" else clip["start"]
    length = clip["duration"] + delta
    return chat._edit(f"{clip['name']}의 {'앞' if edge == 'head' else '뒤'}을 {project.time_text(nums[0])} "
                      + ("늘렸습니다." if extend else "줄였습니다."),
                      {"op": "set_clip", "clip": clip["id"], "start": start, "duration": length})


def _choice(text, state):
    if re.search(r"(?:버전|편집본|편집안|후보)", text) and re.search(r"비교|나란히", text):
        return chat._action("compare_versions", "")
    chosen = re.search(rf"({chat._ORD})\s*(?:걸|거|것|후보|편집본|버전|안으로)", text)
    if not chosen:
        return None
    if re.search(r"음악|배경음|페이드|전환|음량|볼륨|잘라|분할|옮겨|내보내", text):
        return chat._reply("후보와 함께 요청한 다른 변경이 있습니다. 먼저 어느 후보를 쓸지 알려 주세요.")
    if not state.get("pending"):
        return chat._reply("지금 고를 후보가 없습니다. ‘최근 편집본 두 개 비교해줘’라고 해 보세요.")
    version = None
    if "자막" in text:
        # Resolve the caption clause independently of references describing a preview.
        clause = re.split(r"[.!?,，]|해\s*줘|하고\s*", text)
        caption_clause = " ".join(c for c in clause if "자막" in c)
        if re.search(r"아까|이전|원래|기존|지금|기억|바꾸지|건드리지", caption_clause):
            version = "previous"
        elif re.search(r"(?:그|선택한|고른)\s*(?:후보|버전|편집본)|후보.{0,8}자막", caption_clause):
            version = "candidate"
        elif "그대로" in text:
            version = "previous"
        else:
            return chat._reply("자막은 후보를 보기 전 것으로 쓸까요, 고른 후보의 것으로 쓸까요?")
        if re.search(r"새로|추가|지워|삭제|자막.{0,10}넣어", text):
            return chat._reply("후보의 자막을 유지할지, 자막을 새로 바꿀지 알려 주세요.")
    index = chat._ordinals(chosen[1])[0]
    audition = re.search(r"미리|재생|보여|들려|확인만", text)
    return chat._action("choose_candidate", "", index=index, mode="preview" if audition else "apply",
                        captions=version)


def _visual(text, state):
    if not local_ai.installed() or not re.search(r"장면|모습|순간|때", text):
        return None
    if not re.search(r"찾|남겨|남기|시작|보여|잘라|부터\s*써|부터\s*쓰|까지만|재생", text):
        return None
    quotes = chat._quotes(text)
    source = text
    if quotes:
        if len(quotes) != 1:
            return None
        matched = list(chat._QUOTES.finditer(text))[0]
        tail = text[matched.end():]
        after = re.match(r".{0,30}?(?:한\s*다음|하고\s*나서|(?:끝난|말한|한)\s*(?:뒤|후)|끝나면|이후)[,\s]*", tail)
        if not after:
            return None
        source = tail[after.end():]
    scene = re.match(r"\s*([^.!?\n]{1,130}?)(?:하는\s*)?(?:장면|모습|순간|때)(?=부터|까지|에서|만|을|이|가|를|\s|$)", source)
    if not scene:
        return None
    cue = scene[1].strip(" ,‘’")
    if not cue or chat._ordinals(cue) or chat._times(cue) or re.fullmatch(r"(?:이|그|다음|첫|선택한|마지막|지금|현재|전체|모든)\s*", cue):
        return None
    rest = source[scene.end():]
    if re.search(r"말고|제외|빼고|아닌|않는|아니", cue + rest):
        return chat._reply("사용할 장면의 모습을 한 가지로 알려 주세요.")
    fade = None
    if re.search(chat._MUSIC, rest, re.IGNORECASE):
        seconds = chat._times(rest)
        effects = re.search(r"(?:" + chat._MUSIC + r")[^.!?,]{0,40}?(?:페이드\s*아웃|서서히.{0,14}(?:꺼|끄|줄|낮)|걸쳐.{0,12}줄)", rest, re.IGNORECASE)
        if not effects or re.search(r"목소리|말소리|음성|화면|그대로|유지", effects[0]) or len(seconds) != 1 or seconds[0] <= 0:
            return chat._reply("장면 끝에서 배경음을 몇 초 동안 줄일지 알려 주세요.")
        music = state["project"]["music"]
        index = chat._ref(rest, chat._MUSIC)
        if index is None and len(music) == 1:
            index = 1
        if not index or not 1 <= index <= len(music):
            return chat._reply("페이드를 적용할 배경 음악을 먼저 추가하거나 번호로 골라 주세요.")
        fade = {"op": "music_fade", "music": music[index-1]["id"], "fade_out": seconds[0]}
    if re.search(r"자막|전환|내보내|붙여|분할", rest):
        return chat._reply("이번 요청에서 함께 적용할 장면과 다른 편집을 구분하기 어렵습니다. 장면부터 골라 주세요.")
    if re.search(r"남겨|남기|시작|부터\s*써|부터\s*쓰", rest):
        intent = "keep_until" if "까지" in rest.split(".")[0] and "부터" not in rest.split(".")[0] else "keep_from"
    elif re.search(r"(?:부터|까지).{0,9}잘라", rest):
        return chat._reply("그 장면부터 끝까지 남길까요, 그 장면까지만 남길까요?")
    elif "잘라" in rest:
        intent = chat._intent(rest)
    else:
        intent = "preview"
    if fade and intent == "preview":
        return chat._reply("찾은 장면부터 남길지, 그 장면까지만 남길지 알려 주세요.")
    return chat._action("visual_scene", "", query=cue, phrase=quotes[0] if quotes else "",
                        intent=intent, after_ops=[fade] if fade else [])


def request(text, state, selected):
    masked = chat._mask(text)
    return _choice(masked, state) or _edge(masked, state, selected) or _visual(text, state)


def retain_captions(confirmed, target):
    merged = deepcopy(target)
    merged["captions"] = deepcopy(confirmed["captions"])
    if confirmed["clips"] != target["clips"]:
        previous = project.timeline(confirmed)
        captions = []
        for caption in confirmed["captions"]:
            merged["captions"] = [deepcopy(caption)]
            project._retime_captions(merged, previous)
            if not merged["captions"]:
                raise project.EditError("선택한 편집본에는 기존 자막이 나올 구간이 없습니다. 후보의 자막을 쓸지 알려 주세요.")
            visible = sum(c["end"] - c["at"] for c in merged["captions"])
            if visible + 0.001 < caption["end"] - caption["at"]:
                raise project.EditError("선택한 편집본에서는 기존 자막이 나오는 시간이 짧아집니다. 후보의 자막을 쓸지 알려 주세요.")
            captions.extend(merged["captions"])
        merged["captions"] = sorted(captions, key=lambda c: c["at"])
    if "caption_style" in confirmed:
        merged["caption_style"] = deepcopy(confirmed["caption_style"])
    else:
        merged.pop("caption_style", None)
    return project.validate(merged)
