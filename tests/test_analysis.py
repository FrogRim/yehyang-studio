import base64
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from church import analysis


class SpeechSearchTests(unittest.TestCase):
    def test_cache_changes_with_source_window_and_engine_files(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            source, model, engine, decoder, library = [
                directory / name
                for name in (
                    "speech.wav",
                    "model.bin",
                    "whisper.exe",
                    "ffmpeg.exe",
                    "ggml.dll",
                )
            ]
            files = source, model, engine, decoder, library
            for item in files:
                item.write_bytes(b"first")
            cache = directory / "project"

            def window(path, start, end):
                return Path(path), float(start), float(end), {"audio": 0}

            with (
                patch.object(analysis, "_whisper", return_value=(engine, model)),
                patch.object(analysis, "_tool", return_value=str(decoder)),
                patch.object(analysis, "_source_window", side_effect=window),
                patch.object(analysis, "_transcript", return_value=[]) as recognize,
            ):
                analysis.transcribe(source, end=10, cache_dir=cache)
                analysis.find_speech(source, "다른 말", end=10, cache_dir=cache)
                self.assertEqual(recognize.call_count, 1)
                analysis.transcribe(source, start=1, end=10, cache_dir=cache)
                for count, item in enumerate(files, start=3):
                    item.write_bytes(b"updated content")
                    analysis.transcribe(source, end=10, cache_dir=cache)
                    self.assertEqual(recognize.call_count, count)

    def test_preview_and_spoken_phrase_stay_inside_submillisecond_trim_bounds(self):
        first, last = 1.00025, 2.99975
        start, end = analysis._seconds({"from": 0, "to": 10000}, first, last)
        self.assertEqual((start, end), (first, last))
        rows = [{"start": start, "end": end, "text": "반갑습니다"}]
        (hit,) = analysis.search_speech(rows, "반갑습니다")
        self.assertEqual((hit["start"], hit["end"]), (first, last))
        self.assertEqual((hit["at"], hit["speech_end"]), (first, last))

    def test_finds_a_phrase_across_two_captions_and_ignores_spacing(self):
        rows = [
            {"start": 1.0, "end": 2.0, "text": "여러분을 만나서"},
            {"start": 2.0, "end": 3.5, "text": "반갑습니다."},
            {"start": 10.0, "end": 11.0, "text": "다시 뵙겠습니다."},
        ]
        hits = analysis.search_speech(rows, "만나서반갑습니다")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["kind"], "speech")
        self.assertEqual(hits[0]["at"], 1)
        self.assertEqual(hits[0]["speech_end"], 3.5)
        self.assertEqual(analysis.search_speech(rows, "여호와"), [])
        similar = analysis.search_speech(rows, "반갑습니다 다시")[0]
        self.assertEqual(similar["kind"], "similar-speech")
        self.assertEqual(similar["speech_end"], 3.5)

    def test_different_occurrences_of_the_same_phrase_stay_separate(self):
        rows = [
            {"start": 1, "end": 3, "text": "반갑습니다"},
            {"start": 6, "end": 7, "text": "반갑습니다"},
        ]
        self.assertEqual(
            [point["at"] for point in analysis.search_speech(rows, "반갑습니다")],
            [1, 6],
        )
        self.assertEqual(len(analysis.search_speech(rows, "반갑습니다", limit=1)), 1)


class MediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.ffmpeg = analysis._tool("ffmpeg")
            analysis._tool("ffprobe")
        except analysis.AnalysisError as error:
            raise unittest.SkipTest(str(error)) from error
        cls.temp = tempfile.TemporaryDirectory(prefix="filmcraft-analysis-test-")
        cls.addClassCleanup(cls.temp.cleanup)
        cls.file = Path(cls.temp.name) / "교회 테스트 영상.mkv"
        subprocess.run(
            [
                cls.ffmpeg,
                "-v",
                "error",
                "-nostdin",
                "-f",
                "lavfi",
                "-i",
                "color=c=black:s=160x90:r=24:d=2",
                "-f",
                "lavfi",
                "-i",
                "color=c=white:s=160x90:r=24:d=2",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=640:duration=1.4",
                "-filter_complex",
                (
                    "[0:v][1:v]concat=n=2:v=1:a=0[v];"
                    "[2:a]adelay=1500:all=1,apad=whole_dur=4[a]"
                ),
                "-map",
                "[v]",
                "-map",
                "[a]",
                "-c:v",
                "ffv1",
                "-c:a",
                "pcm_s16le",
                "-t",
                "4",
                str(cls.file),
            ],
            check=True,
        )

    def test_scene_and_sound_candidates_use_actual_source_times(self):
        (scene,) = analysis.find_events(self.file, "화면이 바뀔 때", start=0.83, end=3)
        self.assertAlmostEqual(scene["at"], 2, delta=0.2)
        self.assertLessEqual(0.83, scene["start"])
        self.assertLessEqual(scene["end"], 3)
        self.assertEqual(scene["kind"], "scene")
        (sound,) = analysis.find_events(self.file, "다 같이 웃을 때")
        self.assertAlmostEqual(sound["at"], 1.5, delta=0.25)
        self.assertEqual(sound["kind"], "sound-rise")
        self.assertIn("웃음인지 들어", sound["label"])
        self.assertLess(sound["start"], sound["at"])
        self.assertGreater(sound["end"], sound["at"])

    def test_does_not_invent_events_on_a_constant_silent_scene(self):
        self.assertEqual(analysis.find_events(self.file, "박수", end=1.25), [])
        self.assertEqual(analysis.find_events(self.file, "화면 전환", end=1.25), [])
        points = analysis.find_events(self.file, "침묵이 끝나고 소리가 다시 시작")
        self.assertAlmostEqual(points[0]["at"], 1.5, delta=0.25)

    def test_invalid_request_returns_a_json_error_without_a_traceback(self):
        request = {
            "action": "events",
            "path": str(self.file),
            "query": "화면",
            "start": 5,
        }
        result = subprocess.run(
            [sys.executable, str(Path(analysis.__file__).resolve())],
            input=json.dumps(request).encode(),
            capture_output=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        message = json.loads(result.stdout)
        self.assertFalse(message["ok"])
        self.assertIn("분석 구간", message["error"])

    @unittest.skipUnless(os.name == "nt", "Windows Korean voice fixture")
    def test_korean_transcription_and_a_word_within_a_sentence(self):
        try:
            analysis._whisper()
        except analysis.AnalysisError as error:
            self.skipTest(str(error))
        wav = Path(self.temp.name) / "한국어 음성.wav"
        script = """
$ErrorActionPreference = 'Stop'
$voice = New-Object -ComObject SAPI.SpVoice
$token = New-Object -ComObject SAPI.SpObjectToken
$token.SetId('HKEY_LOCAL_MACHINE\\SOFTWARE\\Microsoft\\Speech\\Voices\\Tokens\\TTS_MS_KO-KR_HEAMI_11.0')
$voice.Voice = $token
$stream = New-Object -ComObject SAPI.SpFileStream
$stream.Open($env:FILMCRAFT_VOICE_FIXTURE, 3, $false)
try {
  $voice.AudioOutputStream = $stream
  $null = $voice.Speak('안녕하세요. 여러분을 만나서 반갑습니다. 오늘 우리는 함께 노래합니다.', 0)
} finally { $stream.Close() }
"""
        encoded_script = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        synthesis = subprocess.run(
            [
                "powershell.exe",
                "-NoLogo",
                "-NoProfile",
                "-EncodedCommand",
                encoded_script,
            ],
            env={**os.environ, "FILMCRAFT_VOICE_FIXTURE": str(wav)},
            capture_output=True,
            creationflags=analysis.NO_WINDOW,
            check=False,
        )
        if synthesis.returncode:
            self.skipTest("Microsoft Heami Korean TTS is unavailable on this PC.")
        # Each command runs in its own interpreter, as in the desktop application.
        # Instrument process creation so a fast cache hit cannot be mistaken for new inference.
        launcher = """
import runpy, sys
def trace(event, args):
    if event == "subprocess.Popen" and "whisper-cli.exe" in str(args[0] or args[1]).lower():
        print("whisper-cli started", file=sys.stderr)
sys.addaudithook(trace)
runpy.run_module("church.analysis", run_name="__main__")
"""
        cache = Path(self.temp.name) / "음성 분석"

        def ask(action, query=""):
            args = {
                "action": action,
                "query": query,
                "path": str(wav),
                "start": 1.0,
                "end": 7.2,
                "cache_dir": str(cache),
            }
            result = subprocess.run(
                [sys.executable, "-c", launcher],
                input=json.dumps(args).encode(),
                capture_output=True,
                check=False,
                cwd=analysis.ROOT,
            )
            self.assertEqual(
                result.returncode,
                0,
                (result.stdout + result.stderr).decode("utf-8", "replace"),
            )
            output = json.loads(result.stdout)
            self.assertTrue(output["ok"])
            return output["results"], result.stderr.count(b"whisper-cli started")

        captions, launches = ask("transcribe")
        self.assertEqual(launches, 1)
        self.assertIn(
            "여러분을만나서반갑습니다",
            "".join(analysis._key(row["text"]) for row in captions),
        )
        self.assertGreaterEqual(captions[0]["start"], 1)
        self.assertLessEqual(captions[-1]["end"], 7.2)
        (point,), launches = ask("speech", "만나서 반갑습니다")
        self.assertEqual(launches, 0)
        self.assertEqual(point["kind"], "speech")
        self.assertGreater(point["at"], captions[0]["start"])
        self.assertLess(point["at"], captions[0]["end"])
        self.assertGreater(point["speech_end"], point["at"])
        self.assertLess(point["speech_end"], point["end"])
        (second,), launches = ask("speech", "우리는 함께")
        self.assertEqual(launches, 0)
        self.assertGreater(second["at"], point["at"])
        records = list(cache.rglob("*.json"))
        self.assertEqual(len(records), 1)
        # Preserve a valid JSON document, but break its integrity.
        record = json.loads(records[0].read_text(encoding="utf-8"))
        record["rows"][0]["text"] = "손상 테스트"
        records[0].write_text(json.dumps(record), encoding="utf-8")
        repaired, launches = ask("transcribe")
        self.assertEqual(launches, 1)
        self.assertEqual(captions, repaired)
        self.assertEqual(analysis.transcribe(self.file, end=1.25), [])


if __name__ == "__main__":
    unittest.main()
