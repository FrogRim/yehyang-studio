"""Worship videos are YouTube ranges played by the official player, never downloaded."""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from church import chat, project, service, worship

VIDEO = "M7lc1UVf-VE"


def never_model(*args, **kwargs):
    raise AssertionError("A YouTube sentence must not reach the AI model.")


class VideoAddressTest(unittest.TestCase):
    def test_common_youtube_addresses_give_the_video_id(self):
        for address in (f"https://www.youtube.com/watch?v={VIDEO}",
                        f"https://youtube.com/watch?feature=share&v={VIDEO}&t=30s",
                        f"https://m.youtube.com/watch?v={VIDEO}",
                        f"https://youtu.be/{VIDEO}?si=abc123&t=10",
                        f"https://www.youtube.com/shorts/{VIDEO}",
                        f"https://www.youtube.com/live/{VIDEO}?si=x",
                        f"https://www.youtube.com/embed/{VIDEO}",
                        f"https://www.youtube-nocookie.com/embed/{VIDEO}",
                        f"youtu.be/{VIDEO}",
                        f"www.youtube.com/watch?v={VIDEO}"):
            with self.subTest(address=address):
                self.assertEqual(worship.video_id(address), VIDEO)

    def test_other_addresses_give_no_video(self):
        for address in ("https://www.youtube.com/playlist?list=PL123",
                        "https://www.youtube.com/watch?v=short",
                        f"https://example.com/watch?v={VIDEO}",
                        "https://www.youtube.com/@church"):
            with self.subTest(address=address):
                self.assertIsNone(worship.video_id(address))


class WorshipListTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        lookup = patch("church.worship.lookup", return_value={"title": "주일 찬양", "embeddable": True})
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)

    def test_added_range_is_saved_with_its_title_and_minute_labels(self):
        rows, row = worship.add(self.folder, f"https://youtu.be/{VIDEO}", 600, 930)
        self.assertEqual([r["id"] for r in rows], [row["id"]])
        self.assertEqual((row["video"], row["start"], row["end"], row["title"]), (VIDEO, 600, 930, "주일 찬양"))
        self.assertEqual(row["range"], "10분부터 15분 30초까지")
        self.assertEqual(row["length"], "5분 30초")
        self.assertEqual(row["watch"], f"https://www.youtube.com/watch?v={VIDEO}&t=600s")
        saved = json.loads((self.folder / worship.LIST_FILE).read_text(encoding="utf-8"))
        self.assertEqual(saved["items"][0]["video"], VIDEO)
        self.assertEqual(worship.rows(worship.load(self.folder)), rows)

    def test_a_typed_name_is_kept_and_a_range_to_the_end_has_no_end(self):
        rows, row = worship.add(self.folder, VIDEO, 75, None, title="  간증  ")
        self.assertEqual((row["title"], row["end"], row["range"], row["length"]), ("간증", None, "1분 15초부터 끝까지", ""))

    def test_blocked_videos_are_marked_so_they_open_on_youtube(self):
        self.lookup.return_value = {"title": "", "embeddable": False}
        rows, row = worship.add(self.folder, VIDEO, 0, 60)
        self.assertFalse(row["embeddable"])
        self.assertEqual(row["title"], "유튜브 영상")

    def test_a_video_youtube_cannot_find_is_refused(self):
        self.lookup.return_value = {"found": False}
        with self.assertRaises(ValueError):
            worship.add(self.folder, VIDEO, 0, 60)
        self.assertFalse((self.folder / worship.LIST_FILE).exists())

    def test_bad_ranges_and_addresses_are_refused_without_saving(self):
        for url, start, end in ((VIDEO, 30, 30), (VIDEO, 30, 20), (VIDEO, -1, 20), (VIDEO, 0, 0.5),
                                (VIDEO, float("nan"), 20), ("https://example.com/x", 0, 20)):
            with self.subTest(start=start, end=end, url=url), self.assertRaises(ValueError):
                worship.add(self.folder, url, start, end)
        self.assertFalse((self.folder / worship.LIST_FILE).exists())

    def test_items_are_removed_and_moved_by_id(self):
        ids = [worship.add(self.folder, VIDEO, at, at + 60)[1]["id"] for at in (0, 100, 200)]
        rows = worship.move(self.folder, ids[2], -1)
        self.assertEqual([r["id"] for r in rows], [ids[0], ids[2], ids[1]])
        rows = worship.move(self.folder, ids[0], -1)
        self.assertEqual([r["id"] for r in rows], [ids[0], ids[2], ids[1]])
        rows = worship.remove(self.folder, ids[2])
        self.assertEqual([r["id"] for r in rows], [ids[0], ids[1]])
        with self.assertRaises(ValueError):
            worship.remove(self.folder, "missing")


class WorshipChatTest(unittest.TestCase):
    def setUp(self):
        self.project = project.apply(project.empty_project(), [
            {"op": "add_clip", "path": "C:/t/설교.mp4", "kind": "video", "duration": 3000}])
        model = patch("church.chat._model_request", never_model)
        model.start()
        self.addCleanup(model.stop)

    def ask(self, text):
        return chat.interpret(text, self.project, 100)

    def test_a_youtube_address_with_a_range_goes_to_the_worship_list(self):
        for text in (f"https://youtu.be/{VIDEO} 10분 0초부터 15분 30초까지 예배 영상 목록에 넣어줘",
                     f"이 영상 https://www.youtube.com/watch?v={VIDEO}&t=5s 10분부터 15분 30초까지만 다운받아줘",
                     f"https://youtu.be/{VIDEO} 10:00부터 15:30까지 넣어줘"):
            with self.subTest(text=text):
                plan = self.ask(text)
                self.assertEqual((plan["action"], plan["video"], plan["start"], plan["end"]),
                                 ("worship_add", VIDEO, 600, 930), plan)

    def test_a_range_to_the_end_of_the_video_keeps_no_end(self):
        plan = self.ask(f"https://youtu.be/{VIDEO} 1시간 2분부터 끝까지 예배 목록에 넣어줘")
        self.assertEqual((plan["action"], plan["start"], plan["end"]), ("worship_add", 3720, None))

    def test_a_missing_or_wrong_range_is_asked_again_without_editing(self):
        for text in (f"https://youtu.be/{VIDEO} 다운받아줘", f"https://youtu.be/{VIDEO} 10분부터 넣어줘",
                     f"https://youtu.be/{VIDEO} 15분부터 10분까지 넣어줘",
                     "https://www.youtube.com/playlist?list=PL1 10분부터 15분까지 넣어줘"):
            with self.subTest(text=text):
                plan = self.ask(text)
                self.assertEqual(plan["type"], "reply", plan)

    def test_an_address_said_as_not_needed_is_not_added(self):
        self.assertEqual(self.ask(f"https://youtu.be/{VIDEO} 이건 넣을 필요 없어")["message"], "알겠습니다.")


class WorshipServiceTest(unittest.TestCase):
    def setUp(self):
        session, settings = tempfile.TemporaryDirectory(), tempfile.TemporaryDirectory()
        self.addCleanup(session.cleanup)
        self.addCleanup(settings.cleanup)
        self.session, self.settings = Path(session.name), Path(settings.name)
        env = patch.dict(os.environ, {"CHURCH_SETTINGS": str(self.settings), "FILMCRAFT_OLLAMA_MODEL": "off"})
        env.start()
        self.addCleanup(env.stop)
        lookup = patch("church.worship.lookup", return_value={"title": "간증", "embeddable": True})
        lookup.start()
        self.addCleanup(lookup.stop)

    def call(self, action, **fields):
        return service.handle({"session": str(self.session), "action": action, **fields})

    def test_chat_adds_to_the_list_without_changing_the_project(self):
        before = self.call("state")
        reply = self.call("chat", text=f"https://youtu.be/{VIDEO} 2분부터 3분까지 예배 영상 목록에 넣어줘", position=0)
        self.assertEqual(reply["effect"], "worship")
        self.assertEqual(reply["revision"], before["revision"])
        self.assertIn("예배 영상", reply["message"])
        self.assertIn("2분부터 3분까지", reply["message"])
        self.assertEqual([(r["start"], r["end"]) for r in reply["worship"]], [(120, 180)])

    def test_the_list_dialog_lists_adds_moves_and_removes(self):
        first = self.call("worship", op="add", url=VIDEO, start=0, end=60, title="")["worship"][0]["id"]
        rows = self.call("worship", op="add", url=VIDEO, start=60, end=120, title="둘째")["worship"]
        self.assertEqual([r["title"] for r in rows], ["간증", "둘째"])
        rows = self.call("worship", op="move", id=rows[1]["id"], step=-1)["worship"]
        self.assertEqual(rows[1]["id"], first)
        rows = self.call("worship", op="remove", id=first)["worship"]
        self.assertEqual([r["title"] for r in self.call("worship", op="list")["worship"]], ["둘째"])
        self.assertEqual(len(rows), 1)

    def test_a_missing_settings_folder_is_reported(self):
        with patch.dict(os.environ, {"CHURCH_SETTINGS": ""}), self.assertRaises(ValueError):
            self.call("worship", op="list")


if __name__ == "__main__":
    unittest.main()
