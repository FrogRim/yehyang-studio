"""Measure the voice and background music in the actual prayer-case MP4."""

import argparse
import array
import json
import math
import subprocess
from copy import deepcopy

from qwen_media import render
from qwen_score import RUN, native
from qwen_trial import WORK, save


def pcm(path):
    data = subprocess.run([render._tool("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path),
                           "-vn", "-ac", "1", "-ar", "16000", "-f", "f32le", "pipe:1"],
                          capture_output=True, check=True).stdout
    samples = array.array("f")
    samples.frombytes(data)
    return samples


def rms(samples):
    return math.sqrt(sum(x*x for x in samples) / len(samples))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--high-resolution", action="store_true")
    high = parser.parse_args().high_resolution
    prefix = "prayer-1024" if high else "prayer"
    group = RUN / "scored-1024" if high else RUN
    project = native.read_project(group / "projects" / "4B-prayer.fcproj")
    streams = {}
    for name, mute in (("mixed", None), ("voice", "music"), ("music", "clips")):
        p = deepcopy(project)
        for row in p.get(mute, []):
            row["volume"] = 0
        output = WORK / f"{prefix}-{name}.mp4"
        render.render(p, output, options={"resolution": 540, "quality": "standard"})
        streams[name] = pcm(output)
    n = min(map(len, streams.values()))
    voice = streams["voice"][:n]
    estimate = [x-y for x, y in zip(streams["mixed"][:n], streams["music"][:n])]
    similarity = sum(x*y for x, y in zip(estimate, voice)) / (n * rms(estimate) * rms(voice))
    music = streams["music"]
    end = round((19 - project["clips"][0]["start"]) * 16000)
    steady = rms(music[end-40000:end-36000])
    final = rms(music[end-2000:end-400])
    report = {"source_cut_s": project["clips"][0]["start"], "expected_cut_s": 10,
              "music_fade_out_s": project["music"][0]["fade_out"], "voice_fades": [
                  [c["fade_in"], c["fade_out"], c["volume"]] for c in project["clips"]],
              "voice_correlation": round(similarity, 5), "music_rms_before_fade": round(steady, 5),
              "music_rms_last_125_to_25_ms": round(final, 5), "duration_s": render.probe(WORK / f"{prefix}-mixed.mp4")["duration"]}
    print(json.dumps(report), flush=True)
    save(WORK / ("export-1024.json" if high else "export.json"), report)
    if similarity < 0.95 or steady <= 0 or final > steady / 5 or report["music_fade_out_s"] != 2:
        raise RuntimeError("Exported voice/background test failed")


if __name__ == "__main__":
    main()
