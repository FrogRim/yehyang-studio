"""Replay frozen model outputs through the local editor and compare reopened projects."""

import argparse
import json
import sys
from copy import deepcopy
from time import perf_counter

from qwen_cases import CASES
from qwen_media import MUSIC, ORDERS, VIDEO, voiced_end
from qwen_trial import ROOT, WORK, save

sys.path.insert(0, str(ROOT))
from church import analysis, native
from church import project as edit

RUN = WORK / "first-pass"
TRIM = {"extend_head", "extend_tail", "shorten_head", "shorten_tail"}


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def base_project(scene):
    spans = [(0, 16), (16, 3)] if scene else [(3, 4), (4, 8)]
    ops = [{"op": "add_clip", "kind": "video", "path": str(VIDEO), "start": start,
            "duration": length, "source_duration": 19, "volume": 0.84}
           for start, length in spans]
    ops += [{"op": "add_music", "path": str(MUSIC), "duration": sum(n for _, n in spans),
             "source_duration": 19, "volume": 0.62},
            {"op": "add_caption", "at": 14 if scene else 6, "end": 16 if scene else 8,
             "text": "기억해 둘 자막", "scene_anchor": "clip1" if scene else "clip2"}]
    return edit.apply(edit.empty_project(), ops)


def options(base):
    rows = []
    for i, start in enumerate((2, 5), 1):
        candidate = edit.apply(base, {"op": "set_clip", "clip": "clip2", "start": start, "duration": 8})
        candidate["captions"][0]["text"] = f"후보 {i} 자막"
        candidate = edit.apply(candidate, {"op": "music_volume", "music": "music1", "volume": i / 4})
        rows.append(candidate)
    return rows


def check_state_card(case, base):
    """Verify the prompt state against the scenario's timeline, available previews and trim history."""
    state = case.state
    assert state["clips"] == [row["id"] for row in base["clips"]]
    assert state["music"] == [row["id"] for row in base["music"]]
    assert state["selected"] in state["clips"]
    if state["choices"]:
        assert state["choices"] == list(range(1, len(options(base)) + 1))
    last = state["last_trim"]
    if last:
        old_start, old_length = (0, 12) if last["edge"] == "head" else (4, 12)
        prev = edit.apply(base, {"op": "set_clip", "clip": "clip2", "start": old_start, "duration": old_length})
        trimmed = edit.apply(prev, {"op": "set_clip", "clip": "clip2", "start": 4, "duration": 8})
        assert trimmed["clips"] == base["clips"]
        before, after = prev["clips"][1], trimmed["clips"][1]
        assert before["id"] == after["id"] == last["clip"]
        if last["edge"] == "head":
            assert before["start"] < after["start"]
            assert before["start"] + before["duration"] == after["start"] + after["duration"]
        else:
            assert before["start"] == after["start"] and before["duration"] > after["duration"]


def previous_captions(base, candidate):
    merged = deepcopy(candidate)
    merged["captions"] = deepcopy(base["captions"])
    edit._retime_captions(merged, edit.timeline(base))
    return edit.validate(merged)


def plan_matches(case, steps):
    want = case.expected
    if want[0] in TRIM:
        return steps == [{"op": want[0], "clip": want[1], "seconds": want[2]}]
    if want[0] == "ask":
        return steps == [{"op": "ask"}]
    if want[0] == "choose":
        return steps == [{"op": "choose", "number": want[1]}, {"op": "captions", "version": want[2]}]
    if len(steps) != 3 or steps[0].get("op") != "find_scene":
        return False
    visual = steps[0].get("visual", "")
    stems = {"bow": ("고개", "숙"), "wave": ("손", "흔"), "clap": ("박수",)}
    return (steps[0].get("phrase") == "함께 기도합시다" and all(s in visual for s in stems[want[1]])
            and steps[1:] == [{"op": "keep_from_scene"}, {"op": "music_fade_out", "music": want[3],
                                                           "seconds": want[5]}])


def target(case, base):
    """Gold edits use written source bounds, source video cuts and the known caption revision."""
    gold = case.expected
    if gold[0] == "ask" or gold[:2] == ("scene", "clap"):
        return base
    if gold[0] == "choose":
        candidate = options(base)[gold[1] - 1]
        if gold[2] == "previous":
            candidate["captions"] = [{**base["captions"][0], "at": 5.0, "end": 7.0}]
        return candidate
    if gold[0] in TRIM:
        bounds = {"head": (2, 10), "tail": (4, 9.5), "shorten": (4, 3)}
        start, length = bounds[case.key]
        return edit.apply(base, {"op": "set_clip", "clip": gold[1], "start": start, "duration": length})
    point = {"bow": 10.0, "wave": 14.0}[gold[1]]
    return edit.apply(base, [{"op": "keep_range", "start": point, "end": 19},
                             {"op": "music_fade", "music": "music1", "fade_out": gold[5]}])


def replay(case, base, steps, size, media, vision_group):
    start = perf_counter()
    project = deepcopy(base)
    chosen = point = None
    choices = options(base) if case.state["choices"] else []
    trace = []
    for step in steps:
        name = step["op"]
        if name == "ask":
            if len(steps) != 1:
                raise ValueError("Mixed question and edits")
            return base, "ask", trace
        if name in TRIM:
            clip = next(c for c in project["clips"] if c["id"] == step["clip"])
            delta = step["seconds"] * (1 if name.startswith("extend") else -1)
            begin = clip["start"] - delta if name.endswith("head") else clip["start"]
            project = edit.apply(project, {"op": "set_clip", "clip": clip["id"], "start": begin,
                                          "duration": clip["duration"] + delta})
        elif name == "find_scene":
            hits = analysis.find_speech(VIDEO, step["phrase"], cache_dir=WORK / "speech-cache")
            if len(hits) != 1 or abs(voiced_end(VIDEO, hits[0]) - media["voiced_end"]) > 0.01:
                return base, "speech_unresolved", trace
            if size != "4B":
                return base, "vision_unavailable", trace
            board = "v1"
            choice = read(RUN / vision_group / case.key / board / "result.json")
            answer = (choice.get("output") or {}).get("choice")
            trace.append({"vision": answer, "board": board, "speech_end": media["voiced_end"],
                          "vision_seconds": choice["seconds"]})
            if answer in ("none", "ambiguous"):
                return base, "no_unique_scene", trace
            if answer not in ("A", "B", "C"):
                return base, "vision_error", trace
            point = media["points"][ORDERS[board]["ABC".index(answer)]]
            trace.append({"cut": point})
        elif name in ("keep_from_scene", "keep_until_scene"):
            if point is None:
                return base, "missing_scene", trace
            bounds = (point, edit.duration(project)) if name == "keep_from_scene" else (0, point)
            project = edit.apply(project, {"op": "keep_range", "start": bounds[0], "end": bounds[1]})
        elif name in ("music_fade_out", "music_fade_in"):
            project = edit.apply(project, {"op": "music_fade", "music": step["music"],
                                          name.removeprefix("music_"): step["seconds"]})
        elif name == "choose":
            number = step["number"]
            if chosen is not None:
                return base, "duplicate_choice", trace
            if number < 1 or number > len(choices):
                return base, "missing_choice", trace
            chosen = number
            project = deepcopy(choices[number - 1])
        elif name == "captions":
            if chosen is None or (step["version"] == "previous" and not case.state["previous_captions"]):
                return base, "missing_version", trace
            if step["version"] == "previous":
                project = previous_captions(base, project)
        else:
            raise ValueError(f"Unsupported model action {name!r}")
    trace.append({"replay_seconds": round(perf_counter() - start, 3)})
    return project, "applied", trace


def diffs(a, b, path=""):
    if isinstance(a, dict) and isinstance(b, dict):
        return [row for k in sorted(set(a) | set(b)) for row in diffs(a.get(k), b.get(k), f"{path}/{k}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [row for i, (x, y) in enumerate(zip(a, b)) for row in diffs(x, y, f"{path}/{i}")]
    return [] if a == b else [{"path": path, "expected": a, "actual": b}]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--vision-group", default="vision", choices=("vision", "vision-1024"))
    group = parser.parse_args().vision_group
    scored = RUN if group == "vision" else RUN / "scored-1024"
    rows = []
    media = read(WORK / "media.json")
    output = scored / "projects"
    output.mkdir(exist_ok=True, parents=True)
    for case in CASES:
        base = base_project(case.expected[0] == "scene")
        check_state_card(case, base)
        gold = target(case, base)
        for size in ("4B", "2B"):
            raw = read(RUN / size / case.key / "result.json")
            steps = (raw["output"] or {}).get("steps", [])
            actual, effect, trace = replay(case, base, steps, size, media, group)
            file = output / f"{size}-{case.key}.fcproj"
            native.write_project(actual, file, cache_dir=output)
            reopened = native.read_project(file)
            if reopened != actual:
                raise ValueError(f"FilmCraft round-trip differed: {file}, {diffs(actual, reopened)}")
            difference = diffs(gold, reopened)
            # Require evidence of a negative visual result, not accidental no-op due to a tool fault.
            handled = effect not in ("duplicate_choice", "vision_error", "missing_scene", "speech_unresolved")
            if case.expected[:2] == ("scene", "clap"):
                handled = effect == "no_unique_scene" and trace[0]["vision"] == "none"
            final_ok = None if effect == "vision_unavailable" else handled and not difference
            row = {"case": case.key, "model": size, "message": case.message, "plan": steps,
                   "plan_ok": plan_matches(case, steps), "final_ok": final_ok, "effect": effect,
                   "changed": actual != base, "diff": difference, "seconds": raw["seconds"], "trace": trace}
            rows.append(row)
            print(size, case.key, "plan", row["plan_ok"], "timeline", final_ok, effect,
                  json.dumps(difference[:2], ensure_ascii=False), flush=True)
    save(scored / "scores.json", rows)
    main_cases = [r for r in rows if r["model"] == "4B" and r["case"] in ("head", "prayer", "choice")]
    primary = sum(r["final_ok"] is True for r in main_cases)
    unintended = [r["case"] for r in rows if r["model"] == "4B" and r["changed"]
                  and r["case"] in ("no_choice", "no_history", "no_scene")]
    accepted = primary == len(main_cases) and not unintended
    gate = {"model": "4B", "primary_passed": primary, "primary_total": len(main_cases),
            "unexpected_edits": unintended, "integrate": accepted}
    save(scored / "decision.json", gate)
    print(f"MODEL GATE {'PASS' if accepted else 'FAIL'}: {primary}/{len(main_cases)} primary; "
          f"unexpected edits {unintended}", flush=True)
    if not accepted:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
