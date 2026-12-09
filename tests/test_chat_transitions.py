import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from church import chat, project, render


class ChatTransitionTest(unittest.TestCase):
    def setUp(self):
        self.doc = project.apply(project.empty_project(), [
            {"op": "add_clip", "kind": "image", "duration": 4, "path": f"C:/media/{i}.png"}
            for i in range(3)
        ])
        offline = patch.dict("os.environ", {"FILMCRAFT_OLLAMA_MODEL": "off"})
        offline.start()
        self.addCleanup(offline.stop)

    def edit(self, text, *, doc=None, history=None):
        state = doc or self.doc
        answer = chat.interpret(text, state, 1, history=history)
        self.assertEqual(answer["type"], "edit", (text, answer))
        return project.apply(state, answer["ops"], 1)

    def test_native_directions_and_the_edge_a_wipe_starts_from(self):
        for phrase, direction in {
            "왼쪽 와이프": "left", "오른쪽으로 닦기": "right",
            "위로 밀기": "up", "아래로 와이프": "down", "왼쪽에서 시작하는 와이프": "right",
            "오른쪽에서 왼쪽으로 와이프": "left", "도트 격자": "dot", "디졸브": "fade",
            "모자이크": "mosaic", "교차 줌": "zoom", "크로스 줌": "zoom",
        }.items():
            with self.subTest(phrase=phrase):
                output = self.edit(f"1번과 2번 장면 사이에 0.5초 {phrase} 전환")
                self.assertEqual(output["transitions"],
                                 [{"left": "clip1", "right": "clip2", "duration": 0.5, "style": direction}])

    def test_here_inside_a_dissolve_means_that_dissolve(self):
        state = self.edit("1번과 2번 장면 사이에 1초 디졸브")
        answer = chat.interpret("여기 바로 전환해줘", state, 3.5)
        self.assertEqual(answer["ops"], [{"op": "transition", "left": 1, "right": 2, "duration": 0.0}])

    def test_minute_long_dissolve_reply_uses_the_particle_for_minutes(self):
        doc = project.apply(project.empty_project(), [
            {"op": "add_clip", "kind": "image", "duration": 100, "path": f"C:/media/{i}.png"} for i in range(2)])
        answer = chat.interpret("1번과 2번 장면 사이에 1분 디졸브", doc, 1)
        self.assertEqual(answer["message"], "1번과 2번 장면 사이에 디졸브 1분을 적용했습니다.")

    def test_changing_existing_style_preserves_length_and_zero_is_a_cut(self):
        state = self.edit("2번과 3번 사이에 0.7초 디졸브 전환")
        state = self.edit("2번과 3번 사이 디졸브 대신 왼쪽 와이프로 바꿔줘", doc=state)
        self.assertEqual((state["transitions"][0]["style"], state["transitions"][0]["duration"]), ("left", 0.7))
        state = self.edit("2번과 3번 사이 왼쪽 와이프를 디졸브로 바꿔줘", doc=state)
        self.assertEqual((state["transitions"][0]["style"], state["transitions"][0]["duration"]), ("fade", 0.7))
        self.assertEqual(self.edit("2번과 3번 사이 전환 0초", doc=state)["transitions"], [])
        self.assertEqual(self.edit("2번과 3번 사이 0초 컷", doc=state)["transitions"], [])
        self.assertEqual(self.edit("2번과 3번 사이 바로 전환으로 바꿔줘", doc=state)["transitions"], [])

    def test_mosaic_or_zoom_transition_is_distinct_from_a_single_picture_edit(self):
        state = self.edit("1번과 2번 장면 사이 0.75초 모자이크 넣어줘")
        updated = self.edit("1번과 2번 사이 모자이크 전환을 교차 줌으로 바꿔줘", doc=state)
        self.assertEqual(updated["transitions"], [
            {"left": "clip1", "right": "clip2", "duration": 0.75, "style": "zoom"}
        ])
        for text in ("선택한 사진만 줌인해줘", "얼굴에 모자이크 넣어줘", "사진 자체를 두 배 확대해줘"):
            self.assertFalse(any(op["op"] == "transition" for op in chat.interpret(text, self.doc, 1).get("ops", [])), text)

    def test_duration_only_on_previously_edited_pair_and_all_pairs(self):
        first = "2번과 3번 장면 사이에 오른쪽 와이프로 바꿔줘"
        state = self.edit(first)
        changed = self.edit("0.4초로 줄여줘", doc=state, history=[{"role": "user", "text": first}])
        self.assertEqual(changed["transitions"], [{"left": "clip2", "right": "clip3", "duration": 0.4, "style": "right"}])
        question = "2번과 3번 사이에 와이프 넣어줘"
        answer = chat.interpret(question, state, 1)
        decided = self.edit("아래로요", doc=state, history=[{"role": "user", "text": question},
                            {"role": "assistant", "text": answer["message"]}])
        self.assertEqual((decided["transitions"][0]["left"], decided["transitions"][0]["style"]), ("clip2", "down"))
        all_edges = self.edit("모든 장면 사이에 0.25초 도트 격자 전환", doc=state)["transitions"]
        self.assertEqual([r["style"] for r in all_edges], ["dot", "dot"])
        for text in ("와이프 넣어줘", "왼쪽 또는 오른쪽 와이프", "1번과 3번 장면 사이 도트 전환",
                     "2초 하드 컷 전환", "왼쪽 와이프로 바꾸지 마", "디졸브면 어때?"):
            self.assertEqual(chat.interpret(text, self.doc, 1)["type"], "reply", text)

    def test_canvas_and_explicit_navigation(self):
        for text, expected in (("화면을 세로로 바꿔줘", "9:16"), ("세로 영상을 가로 화면으로 바꿔줘", "16:9"),
                               ("16:9에서 9:16으로 바꿔줘", "9:16"), ("가로 영상으로 바꿔줘", "16:9")):
            self.assertEqual(self.edit(text)["canvas"]["ratio"], expected, text)
        for text in ("가로나 세로로 바꿔줘", "2번 사진을 세로로 돌려줘", "세로 영상으로 바꾸지 마"):
            self.assertEqual(chat.interpret(text, self.doc, 1)["type"], "reply", text)
        for index, text in enumerate(("미디어 도구 열어줘", "가사 도구 열어줘", "제목 도구 열어줘",
                                       "효과 도구 열어줘", "전환 효과 도구 열어줘", "세로 구도 탭 보여줘")):
            action = chat.interpret(text, self.doc, 1)
            self.assertEqual((action["action"], action["tab"]), ("tools", index))
        self.assertEqual(chat.interpret("오버레이 파일 넣어줘", self.doc, 1)["tab"], 3)
        self.assertEqual(chat.interpret("시작 로고 추가해줘", self.doc, 1)["tab"], 0)
        self.assertEqual(chat.interpret("0초부터 2초까지만 남겨줘", self.doc, 1)["ops"][0]["op"], "keep_range")

    def test_spoken_ratio_is_used_by_real_preview_and_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            source = folder / "scene.ppm"
            source.write_bytes(b"P6\n4 4\n255\n" + b"\xff\x40\x20" * 16)
            doc = project.apply(project.empty_project(), {"op": "add_clip", "kind": "image",
                                "path": str(source), "duration": 0.5})
            vertical = self.edit("세로 화면으로 바꿔줘", doc=doc)
            for is_preview, expected in ((True, (360, 640)), (False, (540, 960))):
                output = folder / f"result-{is_preview}.mp4"
                render.render(vertical, output, preview=is_preview, options={"resolution": 540})
                info = render.probe(output)
                self.assertEqual((info["width"], info["height"]), expected)
            horizontal = self.edit("가로 화면으로 바꿔줘", doc=vertical)
            output = folder / "horizontal-preview.mp4"
            render.render(horizontal, output, preview=True)
            info = render.probe(output)
            self.assertEqual((info["width"], info["height"]), (640, 360))


if __name__ == "__main__":
    unittest.main()
