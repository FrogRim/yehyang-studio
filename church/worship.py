"""YouTube ranges for a service, played by YouTube's own player and never downloaded."""

from __future__ import annotations

import json
import math
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from church import project as edits

LIST_FILE = "worship-videos.json"
MAX_ITEMS = 100
LONGEST = 24 * 3600
SHORTEST = 1
DEFAULT_TITLE = "유튜브 영상"
_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_ADDRESS = re.compile(r"(?:https?://)?(?:[a-z0-9-]+\.)*(?:youtube(?:-nocookie)?\.com|youtu\.be)"
                      r"/[A-Za-z0-9\-._~:/?#\[\]@!$&()*+,;=%]*", re.IGNORECASE)
_TO_END = re.compile(r"끝까지|마지막까지|끝날\s*때까지")
_ASK = ("유튜브 영상은 내려받지 않고, 정한 구간을 예배 때 유튜브 재생기로 틉니다. "
        "몇 분 몇 초부터 몇 분 몇 초까지 넣을까요? 예: “(주소) 10분부터 15분까지 예배 영상 목록에 넣어줘”")


def video_id(text):
    text = str(text or "").strip()
    if _ID.fullmatch(text):
        return text
    match = _ADDRESS.search(text)
    if not match:
        return None
    address = match.group()
    if not re.match(r"https?://", address, re.IGNORECASE):
        address = "https://" + address
    parts = urllib.parse.urlsplit(address)
    host = (parts.hostname or "").lower()
    path = [piece for piece in parts.path.split("/") if piece]
    found = ""
    if host == "youtu.be":
        found = path[0] if path else ""
    elif any(host == name or host.endswith("." + name) for name in ("youtube.com", "youtube-nocookie.com")):
        if path[:1] == ["watch"]:
            found = urllib.parse.parse_qs(parts.query).get("v", [""])[0]
        elif len(path) >= 2 and path[0] in ("shorts", "live", "embed", "v"):
            found = path[1]
    return found if _ID.fullmatch(found) else None


def range_problem(start, end):
    if not math.isfinite(start) or not 0 <= start <= LONGEST:
        return "시작 시간을 확인해 주세요."
    if end is not None:
        if not math.isfinite(end) or end > LONGEST:
            return "끝 시간을 확인해 주세요."
        if end - start < SHORTEST:
            return "끝나는 시간이 시작보다 1초 이상 뒤여야 합니다."
    return None


def request(text, get_times):
    """Read a chat sentence that holds a YouTube address; other sentences give None."""
    match = _ADDRESS.search(text)
    if not match:
        return None
    video = video_id(match.group())
    if not video:
        return {"type": "reply", "message": "유튜브 영상 하나의 주소를 넣어 주세요. 재생목록이나 채널 주소는 쓸 수 없습니다."}
    rest = text[:match.start()] + " " + text[match.end():]
    times = get_times(rest)
    if not times or len(times) == 1 and not _TO_END.search(rest):
        return {"type": "reply", "message": _ASK}
    start, end = times[0], (times[1] if len(times) > 1 else None)
    problem = range_problem(start, end)
    if problem:
        return {"type": "reply", "message": problem}
    return {"type": "action", "action": "worship_add", "video": video, "start": start, "end": end, "message": ""}


def settings_folder():
    folder = os.environ.get("CHURCH_SETTINGS", "").strip()
    if not folder:
        raise ValueError("설정 폴더를 찾지 못해 예배 영상 목록을 열 수 없습니다.")
    return Path(folder)


def lookup(video):
    query = urllib.parse.urlencode({"url": f"https://www.youtube.com/watch?v={video}", "format": "json"})
    try:
        with urllib.request.urlopen(f"https://www.youtube.com/oembed?{query}", timeout=6) as response:
            data = json.loads(response.read(256 * 1024).decode("utf-8"))
    except urllib.error.HTTPError as error:
        if error.code in (400, 404):
            return {"found": False}
        return {"title": "", "embeddable": False if error.code in (401, 403) else None}
    except (OSError, ValueError):
        return {"title": "", "embeddable": None}
    title = data.get("title") if isinstance(data, dict) else ""
    return {"title": title if isinstance(title, str) else "", "embeddable": True}


def _clean(title):
    return " ".join("".join(ch if ch.isprintable() else " " for ch in str(title or "")).split())[:100]


def _seconds(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("시간을 숫자로 넣어 주세요.")
    return float(value)


def _valid(item):
    return (isinstance(item, dict) and isinstance(item.get("id"), str) and _ID.fullmatch(str(item.get("video")))
            and isinstance(item.get("start"), (int, float)) and not isinstance(item.get("start"), bool)
            and (item.get("end") is None or isinstance(item.get("end"), (int, float)))
            and isinstance(item.get("title"), str) and item.get("embeddable") in (True, False, None))


def load(folder):
    path = Path(folder) / LIST_FILE
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as error:
        raise ValueError("예배 영상 목록 파일을 읽지 못했습니다.") from error
    items = data.get("items") if isinstance(data, dict) else None
    if not isinstance(items, list) or not all(_valid(item) for item in items):
        raise ValueError("예배 영상 목록 파일을 읽지 못했습니다.")
    return items


def save(folder, items):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    data = json.dumps({"schema": 1, "items": items}, ensure_ascii=False, allow_nan=False, indent=1).encode()
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False) as out:
        temporary = Path(out.name)
        out.write(data)
    try:
        os.replace(temporary, folder / LIST_FILE)
    finally:
        temporary.unlink(missing_ok=True)


def rows(items):
    shown = []
    for item in items:
        start, end = item["start"], item["end"]
        shown.append({
            **item, "title": item["title"] or DEFAULT_TITLE,
            "range": f"{edits.time_text(start)}부터 {'끝' if end is None else edits.time_text(end)}까지",
            "length": "" if end is None else edits.time_text(end - start),
            "watch": f"https://www.youtube.com/watch?v={item['video']}&t={int(start)}s",
        })
    return shown


def add(folder, url, start, end, title=""):
    video = video_id(url)
    if not video:
        raise ValueError("유튜브 영상 주소를 확인해 주세요.")
    start, end = _seconds(start), None if end is None else _seconds(end)
    problem = range_problem(start, end)
    if problem:
        raise ValueError(problem)
    items = load(folder)
    if len(items) >= MAX_ITEMS:
        raise ValueError(f"예배 영상은 {MAX_ITEMS}개까지 넣을 수 있습니다. 쓰지 않는 영상을 지워 주세요.")
    facts = lookup(video)
    if facts.get("found") is False:
        raise ValueError("유튜브에서 이 영상을 찾지 못했습니다. 주소를 확인해 주세요.")
    item = {"id": uuid.uuid4().hex, "video": video, "start": start, "end": end,
            "title": _clean(title) or _clean(facts.get("title")), "embeddable": facts.get("embeddable")}
    items.append(item)
    save(folder, items)
    shown = rows(items)
    return shown, shown[-1]


def _index(items, item_id):
    for index, item in enumerate(items):
        if item["id"] == item_id:
            return index
    raise ValueError("목록에서 그 영상을 찾지 못했습니다. 목록을 다시 열어 주세요.")


def remove(folder, item_id):
    items = load(folder)
    del items[_index(items, item_id)]
    save(folder, items)
    return rows(items)


def move(folder, item_id, step):
    if step not in (-1, 1):
        raise ValueError("한 칸씩만 옮길 수 있습니다.")
    items = load(folder)
    index = _index(items, item_id)
    target = min(max(index + step, 0), len(items) - 1)
    items.insert(target, items.pop(index))
    save(folder, items)
    return rows(items)


def added_message(row):
    message = f"예배 영상 목록에 넣었습니다. {row['title']}, {row['range']}. 위쪽 ‘예배 영상’ 버튼에서 재생합니다."
    if row["embeddable"] is False:
        message += " 이 영상은 올린 사람이 다른 곳에서 재생하지 못하게 막아 두었습니다. 누르면 유튜브 사이트에서 열리고, 끝나는 시간에 저절로 멈추지 않습니다."
    return message


def handle(request):
    folder = settings_folder()
    op = request.get("op")
    if op == "list":
        return "", rows(load(folder))
    if op == "add":
        shown, row = add(folder, request.get("url"), request.get("start"), request.get("end"),
                         request.get("title") or "")
        return added_message(row), shown
    if op == "remove":
        return "목록에서 지웠습니다.", remove(folder, request.get("id"))
    if op == "move":
        return "", move(folder, request.get("id"), request.get("step"))
    raise ValueError("지원하지 않는 예배 영상 요청입니다.")
