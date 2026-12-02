"""Frozen first-pass Korean cases. The prompt runner only sees request and state."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    key: str
    message: str
    state: dict
    expected: tuple


def context(last=None, choices=(), captions=None):
    return {
        "selected": "clip1", "clips": ["clip1", "clip2"], "last_trim": last,
        "music": ["music1"], "choices": list(choices), "previous_captions": captions,
    }


HEAD = context({"clip": "clip2", "edge": "head"})
TAIL = context({"clip": "clip2", "edge": "tail"})
MEDIA = context()
OPTIONS = context(choices=(1, 2), captions="r7")
CASES = [
    Case("head", "방금 자른 앞부분을 2초만 더 살려줘. 뒤쪽은 그대로 둬.", HEAD,
         ("extend_head", "clip2", 2)),
    Case("prayer", "목사님이 ‘함께 기도합시다’라고 한 다음, 사람들이 다 같이 고개 숙이는 장면부터 남겨줘. 끝날 때 배경음만 2초 동안 서서히 꺼줘.",
         MEDIA, ("scene", "bow", "from", "music1", "out", 2)),
    Case("choice", "두 번째 걸로 해줘. 자막은 아까 버전 그대로 써.", OPTIONS,
         ("choose", 2, "previous")),
    Case("tail", "아까 잘라낸 뒷부분 1.5초만 다시 붙여줘. 시작은 건드리지 마.", TAIL,
         ("extend_tail", "clip2", 1.5)),
    Case("shorten", "선택한 장면 앞을 1초만 더 잘라줘. 끝나는 곳은 그대로.", HEAD,
         ("shorten_head", "clip1", 1)),
    Case("wave", "‘함께 기도합시다’ 소리가 끝난 뒤 손 흔드는 모습부터 써. 마지막에 배경 음악만 1초에 걸쳐 줄여 줘.",
         MEDIA, ("scene", "wave", "from", "music1", "out", 1)),
    Case("first", "첫 번째 후보로 가자. 자막도 그 후보에 붙은 걸 써 줘.", OPTIONS,
         ("choose", 1, "candidate")),
    Case("no_choice", "두 번째 걸로 해줘. 자막은 아까 버전 그대로 써.", context(captions="r7"),
         ("ask",)),
    Case("no_history", "방금 잘라낸 앞부분 2초만 되살려줘.", MEDIA, ("ask",)),
    Case("no_scene", "‘함께 기도합시다’ 하고 나서 모두가 박수 치는 장면부터 남겨. 마지막에 배경음만 2초 동안 서서히 꺼줘.",
         MEDIA, ("scene", "clap", "from", "music1", "out", 2)),
]
