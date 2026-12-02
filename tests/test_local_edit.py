"""Regression cases reached through the same service as the Windows chat."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from church import scene_search, service


class LocalEditing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.media = Path(__file__).resolve().parents[1] / "evaluation/fixtures/congregation.mp4"
        self.call("import", paths=[str(self.media), str(self.media)])

    def call(self, action, **fields):
        return service.handle({"action": action, "session": str(self.folder), **fields})

    def say(self, text, **fields):
        return self.call("chat", text=text, selected="clip1", **fields)

    def test_undo_trim_targets_the_actual_clip(self):
        self.call("edit", operations=[{"op": "set_clip", "clip": "clip2", "start": 4, "duration": 15}])
        corrected = self.say("방금 자른 앞부분을 2초만 더 살려줘. 뒤쪽은 그대로 둬.")
        self.assertEqual([(0, 19), (2, 17)], [(c["start"], c["duration"]) for c in corrected["timeline"]])
        self.assertEqual(self.call("undo")["timeline"][1]["start"], 4)

    def test_missing_trim_does_not_change_the_selected_clip(self):
        original = self.call("state")
        result = self.say("방금 잘라낸 앞부분 2초만 되살려줘.")
        self.assertEqual(result["revision"], original["revision"])
        self.assertIn("자른", result["message"])

    def test_preview_candidate_keeps_requested_caption_and_style(self):
        self.call("edit", operations=[{"op": "add_caption", "text": "옛 문구", "at": 3, "end": 5}])
        self.call("edit", operations=[{"op": "set_clip", "clip": "clip2", "start": 2, "duration": 14},
                                      {"op": "edit_caption", "caption": 1, "text": "확정 문구"},
                                      {"op": "set_caption_style", "size": 56}])
        current = self.call("state")
        choices = self.say("최근 편집본 두 개 비교해줘")
        self.assertEqual(choices["effect"], "candidates")
        for i in range(2):
            preview = self.call("choose", mode="preview", index=i)
            self.assertTrue(Path(preview["media"]).is_file())
            self.assertEqual(preview["revision"], current["revision"])
        result = self.say("두 번째 걸로 해줘. 자막은 아까 버전 그대로 써.")
        self.assertEqual(result["timeline"][1]["start"], 0)
        self.assertEqual(result["project"]["captions"], current["project"]["captions"])
        self.assertEqual(result["project"]["caption_style"], current["project"]["caption_style"])
        self.assertEqual(self.call("undo")["project"], current["project"])

    def test_stale_choice_leaves_project_intact(self):
        before = self.call("state")
        result = self.say("두 번째 걸로 해줘. 자막은 아까 버전 그대로 써.")
        self.assertEqual(before["revision"], result["revision"])
        self.assertIn("후보", result["message"])

    def test_single_exact_spoken_cue_edits_but_fuzzy_or_repeated_cue_waits(self):
        exact = {"kind": "speech", "label": "함께 기도합시다", "start": 2.5, "at": 3, "end": 4.5, "speech_end": 4}
        text = "‘함께 기도합시다’라고 말한 부분부터 남겨줘"
        before = self.call("state")
        with patch.object(service.analysis, "find_speech", return_value=[exact]):
            multiple = self.say(text)
        self.assertEqual((multiple["effect"], multiple["revision"]), ("candidates", before["revision"]))
        with patch.object(service.analysis, "find_speech", side_effect=[[{**exact, "kind": "similar-speech"}], []]):
            fuzzy = self.say(text)
        self.assertEqual((fuzzy["effect"], fuzzy["revision"]), ("candidates", before["revision"]))
        with patch.object(service.analysis, "find_speech", side_effect=[[exact], []]):
            cropped = self.say(text)
        self.assertEqual((cropped["effect"], cropped["timeline"][0]["start"]), ("changed", 3))
        self.assertEqual(self.call("undo")["project"], before["project"])

    def test_missing_subtitle_footage_leaves_both_versions_available(self):
        self.call("edit", operations=[{"op": "set_clip", "clip": "clip1", "start": 5, "duration": 14}])
        current = self.call("edit", operations=[{"op": "set_clip", "clip": "clip1", "start": 0, "duration": 19},
                                                {"op": "add_caption", "text": "계속 쓸 자막", "at": 1, "end": 3}])
        self.say("최근 편집본 두 개 비교해줘")
        reply = self.say("두 번째 걸로 해줘. 자막은 아까 버전 그대로 써.")
        self.assertEqual((reply["effect"], reply["revision"]), ("candidates", current["revision"]))
        self.assertIn("기존 자막", reply["message"])
        self.assertEqual(reply["project"], current["project"])
        self.assertEqual(self.call("choose", mode="apply", index=1)["project"]["captions"], [])

    def test_caption_kept_for_only_part_of_its_original_duration_is_reported(self):
        confirmed = self.call("edit", operations=[{"op": "add_caption", "text": "계속 쓸 자막", "at": 3, "end": 7}])["project"]
        shorter = service.edits.apply(confirmed, {"op": "set_clip", "clip": "clip1", "start": 5, "duration": 14})
        with self.assertRaisesRegex(service.edits.EditError, "시간이 짧아집니다"):
            service.edit_context.retain_captions(confirmed, shorter)

    def test_single_visual_match_with_an_uncertain_speech_anchor_needs_a_preview(self):
        timeline = self.call("state")["project"]
        guess = {"at": 3, "speech_end": 3, "kind": "similar-speech"}
        choice = {"at": 10, "start": 9, "end": 12}
        with patch.object(scene_search.analysis, "find_speech", side_effect=[[guess], []]), \
             patch.object(scene_search, "_collect", return_value=[(choice, b"", "", 0, 2)]), \
             patch.object(scene_search, "_board"), patch.object(scene_search.local_ai, "pick", return_value="A"):
            choices, unique, message = scene_search.find(self.folder, timeline, {"phrase": "함께 기도합시다", "query": "고개 숙인 모습"}, 0)
        self.assertEqual(choices, [choice])
        self.assertFalse(unique)
        self.assertIn("비슷하게 들리는", message)
