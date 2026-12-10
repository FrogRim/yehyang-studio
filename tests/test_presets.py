"""Each chat shortcut sends a fixed sentence that the rules read without the AI."""

import json
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from church import chat, project

PRESETS = json.loads((Path(__file__).resolve().parents[1] / "desktop" / "presets.json").read_text(encoding="utf-8"))
FIELDS = {"start_min", "start_sec", "end_min", "end_sec", "at_min", "at_sec", "url"}


def compose(preset_id, **values):
    """The same filling the editor does: each field's text, or 0 when the box is empty."""
    text = next(p["text"] for p in PRESETS["presets"] if p["id"] == preset_id)
    return re.sub(r"\{(\w+)\}", lambda m: values.get(m.group(1), "").strip() or "0", text)


def never_model(*args, **kwargs):
    raise AssertionError("A shortcut sentence must not reach the AI model.")


class PresetTest(unittest.TestCase):
    def setUp(self):
        self.sermon = project.apply(project.empty_project(), [
            {"op": "add_clip", "path": "C:/t/설교.mp4", "kind": "video", "duration": 3000}])
        model = patch("church.chat._model_request", never_model)
        model.start()
        self.addCleanup(model.stop)

    def ask(self, text):
        return chat.interpret(text, self.sermon, 100)

    def test_every_shortcut_uses_only_known_number_and_address_boxes(self):
        self.assertEqual([p["id"] for p in PRESETS["presets"]], ["delete_range", "insert_media", "worship_video"])
        for preset in PRESETS["presets"]:
            self.assertLessEqual(set(re.findall(r"\{(\w+)\}", preset["text"])), FIELDS, preset)

    def test_the_range_shortcut_deletes_that_range(self):
        cases = ((dict(start_min="33", start_sec="20", end_min="35", end_sec=""), (2000, 2100)),
                 (dict(start_min="", start_sec="", end_min="0", end_sec="10"), (0, 10)),
                 (dict(start_min="2", start_sec="05", end_min="2", end_sec="59"), (125, 179)))
        for values, (start, end) in cases:
            with self.subTest(values=values):
                self.assertEqual(self.ask(compose("delete_range", **values))["ops"],
                                 [{"op": "delete_range", "start": start, "end": end}])

    def test_the_insert_shortcut_adds_at_the_typed_time(self):
        for values, at in ((dict(at_min="12", at_sec=""), 720), (dict(at_min="", at_sec=""), 0)):
            with self.subTest(values=values):
                plan = self.ask(compose("insert_media", **values))
                self.assertEqual((plan["action"], plan["at"]), ("import", at))

    def test_the_youtube_shortcut_adds_to_the_worship_list(self):
        plan = self.ask(compose("worship_video", url="https://youtu.be/M7lc1UVf-VE",
                                start_min="10", start_sec="", end_min="15", end_sec="30"))
        self.assertEqual((plan["action"], plan["video"], plan["start"], plan["end"]),
                         ("worship_add", "M7lc1UVf-VE", 600, 930))


if __name__ == "__main__":
    unittest.main()
