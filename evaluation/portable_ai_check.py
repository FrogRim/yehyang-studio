"""Exercise the packaged Windows app's real JSON backend with only bundled dependencies."""

import argparse
from array import array
import hashlib
import json
import math
import os
import subprocess
import time
import uuid
from pathlib import Path


def verify_export_audio(ffmpeg, folder, call, project, duration):
    def samples(path):
        raw = subprocess.check_output([str(ffmpeg), "-v", "error", "-nostdin", "-i", str(path),
                                       "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"])
        result = array("f")
        result.frombytes(raw)
        return result

    def rms(values):
        return math.sqrt(sum(x*x for x in values) / len(values))

    mixed = samples(folder / "기도.mp4")
    controls = {}
    for track, key, rows in (("voice", "music", "music"), ("music", "clip", "clips")):
        call("edit", operations=[{"op": "set_" + key, key: project[rows][0]["id"], "volume": 0}])
        path = folder / (track + ".mp4")
        call("export", path=str(path), options={"resolution": 540})
        controls[track] = samples(path)
        assert call("undo")["project"] == project
    voice, music = controls["voice"], controls["music"]
    count = min(len(mixed), len(voice), len(music))
    isolated = [mixed[i] - music[i] for i in range(count)]
    energy = sum(x*x for x in isolated)
    voice_energy = sum(x*x for x in voice[:count])
    correlation = sum(x*y for x, y in zip(isolated, voice)) / math.sqrt(energy*voice_energy)
    end = round(duration * 16000)
    level = rms(music[end-40000:end-36000])
    final = rms(music[end-2000:end-400])
    result = {"voice_correlation": correlation, "music_rms_before_fade": level, "music_rms_at_end": final}
    (folder / "audio.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    assert correlation > 0.95 and level > 0 and final < level / 5, result
    print(f"PASS  Exported MP4 audio: voice correlation {correlation:.5f}, background RMS {level:.5f} to {final:.5f}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("app", type=Path)
    parser.add_argument("output", type=Path)
    opts = parser.parse_args()
    app = opts.app.resolve()
    folder = opts.output.resolve() / uuid.uuid4().hex
    folder.mkdir(parents=True)
    session = folder / "작업"
    session.mkdir()
    fixture = Path(__file__).resolve().parent / "fixtures/congregation.mp4"
    original_hash = hashlib.sha256(fixture.read_bytes()).hexdigest()
    bgm = folder / "반주.wav"
    ff = app / "vendor/ffmpeg/ffmpeg.exe"
    subprocess.run([str(ff), "-v", "error", "-f", "lavfi", "-i", "sine=frequency=997:duration=19",
                    "-ar", "48000", str(bgm)], check=True)
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "CHURCH_ROOT", "CHURCH_PYTHON")}
    env.update(PATH=str(Path(os.environ["WINDIR"]) / "System32"), FILMCRAFT_OLLAMA_MODEL="off")
    records = []

    def call(action, **fields):
        started = time.monotonic()
        data = {"session": str(session), "action": action, **fields}
        child = subprocess.run([str(app / "runtime/python.exe"), "-B", "-X", "utf8", str(app / "church/service.py")],
                               input=json.dumps(data, ensure_ascii=False).encode(), capture_output=True,
                               timeout=580, check=True, cwd=app, env=env)
        result = json.loads(child.stdout)
        row = {"request": data, "elapsed": round(time.monotonic()-started, 3), "result": result}
        records.append(row)
        (folder / "trace.json").write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
        print(action, fields.get("text", ""), result.get("effect"), result.get("message") or result.get("error"),
              row["elapsed"], flush=True)
        assert result["ok"], (result, child.stderr)
        return result

    call("import", paths=[str(fixture), str(fixture), str(bgm)])
    call("edit", operations=[{"op": "set_clip", "clip": "clip2", "start": 4, "duration": 15}])
    head = call("chat", selected="clip1", text="방금 자른 앞부분을 2초만 더 살려줘. 뒤쪽은 그대로 둬.")
    assert [(c["start"], c["duration"]) for c in head["timeline"]] == [(0, 19), (2, 17)]
    call("new")
    call("import", paths=[str(fixture), str(bgm)])
    base = call("edit", operations=[{"op": "add_caption", "at": 14, "end": 16, "text": "확정한 자막"}])["project"]
    prayer = call("chat", text="목사님이 ‘함께 기도합시다’라고 한 다음, 사람들이 다 같이 고개 숙이는 장면부터 남겨줘. 끝날 때 배경음만 2초 동안 서서히 꺼줘.")
    p = prayer["project"]
    assert prayer["effect"] == "changed" and abs(p["clips"][0]["start"]-10) <= 0.2
    assert p["music"][0]["fade_out"] == 2 and p["clips"][0]["fade_out"] == 0 and p["clips"][0]["volume"] == 1
    assert p["captions"][0]["text"] == "확정한 자막" and abs(p["captions"][0]["at"]-4) <= 0.2
    call("save", path=str(folder / "기도.fcproj"))
    saved = call("export", path=str(folder / "기도.mp4"), options={"resolution": 540})
    assert abs(saved["export_duration"]-9) < 0.25 and saved["size_bytes"] > 10000
    shifted = call("chat", text="2초 더 앞에서 시작해")["project"]
    assert abs(shifted["clips"][0]["start"]-8) <= 0.2 and shifted["music"][0]["fade_out"] == 2
    assert call("undo")["project"] == p
    assert call("undo")["project"] == base
    negative = call("chat", text="‘함께 기도합시다’ 하고 나서 모두가 박수 치는 장면부터 남겨. 마지막에 배경음만 2초 동안 서서히 꺼줘.")
    assert negative["project"] == base and negative["effect"] in ("reply", "candidates")
    if negative["effect"] == "candidates":
        audition = call("choose", index=0, mode="preview")
        assert audition["project"] == base and Path(audition["media"]).is_file()
    current = call("edit", operations=[{"op": "set_clip", "clip": "clip1", "start": 1, "duration": 18},
                                       {"op": "edit_caption", "caption": 1, "text": "아버지의 확정 자막"},
                                       {"op": "set_caption_style", "size": 67}])
    options = call("chat", text="최근 편집본 두 개 비교해줘")
    assert len(options["candidates"]) == 2
    for index in (0, 1):
        assert Path(call("choose", index=index, mode="preview")["media"]).stat().st_size > 0
    picked = call("chat", text="두 번째 걸로 해줘. 자막은 아까 버전 그대로 써.")["project"]
    assert picked["clips"] == base["clips"] and picked["captions"][0]["text"] == "아버지의 확정 자막"
    assert picked["captions"][0]["at"] == 14 and picked["caption_style"] == current["project"]["caption_style"]
    assert call("undo")["project"] == current["project"]
    assert call("open", path=str(folder / "기도.fcproj"))["project"] == p
    paraphrase = call("chat", text="백그라운드 뮤직을 35% 수준으로 맞춰 줘")
    assert paraphrase["project"]["music"][0]["volume"] == 0.35 and paraphrase["project"]["clips"] == p["clips"]
    assert call("undo")["project"] == p
    verify_export_audio(ff, folder, call, p, saved["export_duration"])
    assert hashlib.sha256(fixture.read_bytes()).hexdigest() == original_hash
    print("PASS  Bundled AI edits, absent action, captions, two previews, follow-up, undo, native reopen and MP4", flush=True)


if __name__ == "__main__":
    main()
