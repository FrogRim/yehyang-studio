"""A pastor's Korean requests should reach the same operations as manual edits."""

import os
import unittest
from unittest.mock import patch

from church import chat, project


def fixture():
    return project.apply(project.empty_project(), [
        {"op": "add_clip", "path": "C:/예배/인사.mp4", "kind": "video", "duration": 10},
        {"op": "add_clip", "path": "C:/예배/찬송.mp4", "kind": "video", "duration": 8},
        {"op": "add_clip", "path": "C:/예배/단체사진.jpg", "kind": "image", "duration": 5},
        {"op": "add_music", "path": "C:/예배/반주.wav", "duration": 16, "at": 0, "volume": 0.6},
        {"op": "add_caption", "at": 1, "end": 4, "text": "반갑습니다"},
    ])


def worship():
    return project.apply(project.empty_project(), [
        {"op": "add_clip", "path": "C:/test/opening.mp4", "kind": "video", "duration": 60},
        {"op": "add_clip", "path": "C:/test/sermon.mp4", "kind": "video", "duration": 2400},
        {"op": "add_clip", "path": "C:/test/photo.jpg", "kind": "image", "duration": 5},
        {"op": "add_music", "path": "C:/test/hymn.mp3", "duration": 180, "at": 0},
        {"op": "add_caption", "at": 0, "end": 3, "text": "환영합니다"},
        {"op": "add_caption", "at": 2460, "end": 2465, "text": "감사합니다"},
    ])


class KoreanChatTest(unittest.TestCase):
    def setUp(self):
        self.project = fixture()
        env = patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": "off"})
        env.start()
        self.addCleanup(env.stop)

    def ask(self, text, pos=2, **kwargs):
        return chat.interpret(text, self.project, pos, **kwargs)

    def edited(self, text, pos=2, **kwargs):
        answer = self.ask(text, pos, **kwargs)
        self.assertEqual(answer["type"], "edit", answer)
        # Validate against the actual editing engine, not just the shape of the parser output.
        return project.apply(self.project, answer["ops"], pos)

    def test_trim_keep_split(self):
        self.assertEqual(self.edited("앞 2초를 좀 빼 줘")["clips"][0]["start"], 2)
        self.assertEqual(self.edited("처음 두 초만 지워줘")["clips"][0]["start"], 2)
        self.assertEqual(project.duration(self.edited("3~8초만 남겨 주세요")), 5)
        self.assertEqual(project.duration(self.edited("00:03부터 00:10까지 남겨줘")), 7)
        self.assertEqual(self.edited("지금 위치에서 나눠 주세요", 4)["clips"][0]["duration"], 4)
        self.assertEqual(self.edited("8초에서 잘라줘")["clips"][0]["duration"], 8)
        self.assertEqual(project.duration(self.edited("마지막 두 초 빼줘")), 21)

    def test_cut_said_in_minutes_and_seconds_is_answered_in_minutes_and_seconds(self):
        sermon = project.apply(project.empty_project(), [
            {"op": "add_clip", "path": "C:/예배/설교.mp4", "kind": "video", "duration": 3000}])
        answer = chat.interpret("33분 20초부터 35분까지 잘라줘", sermon, 0)
        self.assertEqual(answer["ops"], [{"op": "delete_range", "start": 2000, "end": 2100}])
        self.assertEqual(answer["message"], "33분 20초부터 35분까지의 구간을 뺐습니다.")
        self.assertEqual(chat.interpret("1분 30초에서 나눠줘", sermon, 0)["message"], "1분 30초에서 장면을 나눴습니다.")

    def test_cut_end_inside_a_dissolve_is_reported_where_the_cut_was_made(self):
        dissolved = project.apply(self.project, {"op": "transition", "left": 1, "duration": 1})
        answer = chat.interpret("3초부터 9.7초까지 잘라줘", dissolved, 0)
        self.assertEqual(answer["ops"], [{"op": "delete_range", "start": 3, "end": 10}])
        self.assertEqual(answer["message"], "3초부터 10초까지의 구간을 뺐습니다.")

    def test_delete_middle_preserves_original(self):
        before = self.project["clips"][0]["duration"]
        edited = self.edited("3초부터 5초까지 잘라내 줘")
        self.assertEqual([s["start"] for s in edited["clips"][:2]], [0, 5])
        self.assertEqual(self.project["clips"][0]["duration"], before)

    def test_order_and_music_selection(self):
        self.assertEqual(self.edited("세 번째 장면을 맨 앞으로 옮겨줘")["clips"][0]["name"], "단체사진.jpg")
        self.assertEqual(self.edited("1번 장면을 3번 장면 뒤에 붙여줘")["clips"][-1]["name"], "인사.mp4")
        self.assertEqual(self.edited("두 번째 장면을 첫 번째 장면 앞에 붙여줘")["clips"][0]["name"], "찬송.mp4")
        self.assertEqual(self.ask("15초에 찬양을 깔아줘")["at"], 15)
        self.assertEqual(self.ask("예배 영상과 사진을 추가해 줘")["action"], "import")

    def test_a_photo_or_video_said_with_a_time_goes_in_at_that_time(self):
        for text, at in (("0분 12초에 사진이나 영상 넣어줘", 12), ("15초에 사진 추가해줘", 15), ("1분 5초에 영상 넣어줘", 65)):
            with self.subTest(text=text):
                answer = self.ask(text, pos=2)
                self.assertEqual((answer["action"], answer.get("at")), ("import", at), answer)
        self.assertNotIn("at", self.ask("사진 넣어줘", pos=2))

    def test_help_examples_are_understood_without_the_ai(self):
        for example in chat._quotes(chat._HELP):
            with self.subTest(example=example):
                self.edited(example)
        self.assertEqual(self.edited("두 번째 장면을 맨 앞으로")["clips"][0]["name"], "찬송.mp4")
        self.assertEqual(self.edited("첫 번째 장면을 맨 뒤로")["clips"][-1]["name"], "인사.mp4")
        self.assertEqual(self.ask("두 번째 장면 맨 앞 3초 잘라줘")["ops"], [{"op": "delete_range", "start": 10, "end": 13}])
        self.assertEqual(self.ask("두 번째 장면을 맨 앞으로 가줘")["action"], "seek")

    def test_everyday_words_for_cutting_undoing_exporting_and_dropping_music(self):
        sermon = project.apply(project.empty_project(), [
            {"op": "add_clip", "path": "C:/예배/설교.mp4", "kind": "video", "duration": 3000}])
        for text, ops in {"17분 5초부터 17분 50초까지는 컷 편집해 줘": [{"op": "delete_range", "start": 1025, "end": 1070}],
                          "13분에서 14분 사이는 제외해 줘": [{"op": "delete_range", "start": 780, "end": 840}]}.items():
            with self.subTest(text=text):
                self.assertEqual(chat.interpret(text, sermon, 0)["ops"], ops)
        self.assertEqual(chat.interpret("13분에서 14분 사이는 제외하고 나머지는 지워줘", sermon, 0)["ops"],
                         [{"op": "keep_range", "start": 780, "end": 840}])
        self.assertEqual(self.ask("아까 그거 취소해줘")["action"], "undo")
        self.assertNotEqual(self.ask("아까 넣은 자막 취소해줘").get("action"), "undo")
        self.assertEqual(self.ask("다 됐으니 파일로 뽑아줘")["action"], "export")
        self.assertEqual(self.ask("자막을 파일로 뽑아줘")["action"], "auto_captions")
        self.assertEqual(self.edited("음악은 이번엔 필요 없어")["music"], [])

    def test_everything_but_a_range_follows_the_verb_said_about_the_rest(self):
        for text, ops in {"13분부터 14분까지 제외한 나머지 지워줘": [{"op": "keep_range", "start": 780, "end": 840}],
                          "5분부터 6분까지 말고는 다 필요 없어": [{"op": "keep_range", "start": 300, "end": 360}],
                          "13분에서 14분 사이는 제외하고 나머지는 남겨줘": [{"op": "delete_range", "start": 780, "end": 840}]}.items():
            with self.subTest(text=text):
                self.assertEqual(chat.interpret(text, worship(), 1500)["ops"], ops)

    def test_two_cuts_in_one_sentence_use_the_times_as_spoken(self):
        service = worship()
        for text, sermon in {"앞에 1분은 버리고 39분부터 끝까지도 버려": [(0, 2280)],
                             "3분부터 4분까지 지우고 10분부터 11분까지 지워줘": [(0, 120), (180, 360), (600, 1800)]}.items():
            with self.subTest(text=text):
                edited = project.apply(service, chat.interpret(text, service, 1500)["ops"], 1500)
                self.assertEqual([(c["start"], c["duration"]) for c in edited["clips"] if c["name"] == "sermon.mp4"], sermon)

    def test_minutes_joined_by_hago_and_the_first_minute_not_used_are_cut(self):
        for text, ops in {"20분하고 30초부터 22분까지 지워줘": [{"op": "delete_range", "start": 1230, "end": 1320}],
                          "24분 하고 10초부터 25분 하고 20초까지 지워 줘": [{"op": "delete_range", "start": 1450, "end": 1520}],
                          "처음 시작하고 1분 동안은 안 쓸 거야": [{"op": "delete_range", "start": 0, "end": 60}]}.items():
            with self.subTest(text=text):
                self.assertEqual(chat.interpret(text, worship(), 1500)["ops"], ops)

    def test_ending_in_black_fades_the_picture_out(self):
        self.assertEqual(chat.interpret("영상 맨 끝 2초는 까맣게 끝나게", worship(), 1500)["ops"],
                         [{"op": "video_fade", "fade_out": 2}])

    def test_caption_swapped_with_galda_and_the_last_caption_removed(self):
        service = worship()
        self.assertEqual(chat.interpret("첫 자막 글씨를 '주님을 찬양합니다'로 갈아줘", service, 1500)["ops"],
                         [{"op": "edit_caption", "caption": 1, "text": "주님을 찬양합니다"}])
        self.assertEqual(chat.interpret("마지막에 나오는 자막은 지워 버려", service, 1500)["ops"],
                         [{"op": "remove_caption", "caption": 2}])

    def test_no_need_to_add_music_changes_nothing(self):
        self.assertEqual(chat.interpret("음악을 넣을 필요 없어", worship(), 1500), {"type": "reply", "message": "알겠습니다."})

    def test_wanting_to_cut_a_range_is_one_request(self):
        for text, ops in {"13분부터 14분까지 지우고 싶어": [{"op": "delete_range", "start": 780, "end": 840}],
                          "앞 1분은 버리고 싶어": [{"op": "delete_range", "start": 0, "end": 60}]}.items():
            with self.subTest(text=text):
                self.assertEqual(chat.interpret(text, worship(), 1500).get("ops"), ops)

    def test_more_seconds_from_the_same_side_are_cut_from_what_is_left(self):
        for text in ("앞 3초 자르고 앞 2초 더 잘라줘", "앞 3초 지우고 앞 2초 더 지워줘"):
            with self.subTest(text=text):
                answer = chat.interpret(text, worship(), 1500)
                opening = project.apply(worship(), answer.get("ops", []), 1500)["clips"][0]
                self.assertEqual((opening["start"], opening["duration"]), (5, 55), answer)

    def test_no_need_to_use_or_include_a_part_is_passed_on_not_declined(self):
        with patch("church.chat._model_request", return_value={"type": "reply", "message": "AI"}) as model:
            for text in ("처음 1분은 사용할 필요 없어", "이 부분은 포함할 필요 없어"):
                with self.subTest(text=text):
                    self.assertEqual(chat.interpret(text, worship(), 1500)["message"], "AI")
        self.assertEqual(model.call_count, 2)
        self.assertEqual(chat.interpret("자막을 삭제할 필요 없어", worship(), 1500), {"type": "reply", "message": "알겠습니다."})

    def test_sound_and_screen(self):
        cases = {
            "배경음악 볼륨을 25%로 낮춰줘": 0.25,
            "음악 소리를 반으로 줄여 줘": 0.3,
            "반주를 10% 더 낮춰줘": 0.54,
            "음악을 조금만 작게 해 줘": 0.5,
            "배경음악 음소거해 줘": 0.0,
        }
        for phrase, expected in cases.items():
            with self.subTest(phrase=phrase):
                self.assertAlmostEqual(self.edited(phrase)["music"][0]["volume"], expected)
        self.assertEqual(self.edited("두 번째 영상의 원본 소리는 40%로 줄여줘")["clips"][1]["volume"], 0.4)
        self.assertEqual(self.edited("마지막 2초 동안 음악이 서서히 작아지게 해줘")["music"][0]["fade_out"], 2)
        self.assertEqual(self.edited("화면 처음 1초는 서서히 밝아지게 해줘")["fade_in"], 1)
        both = self.edited("영상 앞뒤에 1초씩 페이드 넣어줘")
        self.assertEqual((both["fade_in"], both["fade_out"]), (1, 1))
        self.assertEqual(self.edited("선택한 장면에 2초 페이드아웃", selected="clip2")["clips"][1]["fade_out"], 2)
        self.assertEqual(self.edited("장면 사이마다 1초 디졸브")["transitions"][1]["duration"], 1)

    def test_subtitle_preserves_literal_text(self):
        edited = self.edited('1초부터 3초까지 “자막을 지워, 음악은 10%로 줄여” 자막 넣어줘')
        self.assertIn({"at": 1, "end": 3, "text": "자막을 지워, 음악은 10%로 줄여"}, edited["captions"])
        changed = self.edited("“반갑습니다” 자막을 “함께 예배드립시다”로 고쳐줘")
        self.assertEqual(changed["captions"][0]["text"], "함께 예배드립시다")
        self.assertEqual(self.ask("영상에서 말한 대로 자동 자막 만들어줘")["action"], "auto_captions")
        self.assertEqual(self.ask("자막을 영상에서 뽑아줄래?")["action"], "auto_captions")
        natural = self.edited("1초부터 3초까지 함께 기도합시다 라고 자막 달아줘")
        self.assertIn({"at": 1, "end": 3, "text": "함께 기도합시다"}, natural["captions"])

    def test_search_returns_intent_without_edit(self):
        answer = self.ask("“같이 기도합시다”라고 말한 부분부터 시작해 줘")
        self.assertEqual((answer["action"], answer["query"], answer["intent"]),
                         ("search_speech", "같이 기도합시다", "keep_from"))
        answer = self.ask("다 같이 웃을 때부터 시작하게 해줘")
        self.assertEqual((answer["action"], answer["intent"]), ("events", "keep_from"))
        self.assertEqual(self.ask("이 말부터 남겨줘")["type"], "reply")
        self.assertEqual(self.ask("“환영합니다”부터 “아멘”까지 남겨 줘")["type"], "reply")
        self.assertEqual(self.ask("두 번째 후보에서 나눠 줘")["index"], 2)
        self.assertEqual(self.ask("장면이 바뀌는 순간을 찾아줘")["action"], "events")

    def test_followup_uses_previous_user_edit(self):
        history = [{"role": "user", "text": "배경음악을 50%로 줄여줘"}, {"role": "assistant", "text": "음량을 바꿨어요."}]
        self.assertEqual(self.edited("아니 30%로", history=history)["music"][0]["volume"], 0.3)
        history = [{"role": "user", "content": "1번 자막을 “안녕하세요”로 수정해줘"}]
        self.assertEqual(self.edited("“환영해요”로 바꿔줘", history=history)["captions"][0]["text"], "환영해요")

    def test_compound_is_atomic_and_respects_quoted_comma(self):
        edited = self.edited("앞 2초를 자르고 음악 소리를 20%로 줄여줘")
        self.assertEqual(edited["clips"][0]["start"], 2)
        self.assertEqual(edited["music"][0]["volume"], 0.2)
        self.assertEqual(self.ask("앞 2초를 자르고 이상한 명령을 실행해")["type"], "reply")
        self.assertEqual(self.project["clips"][0]["start"], 0)
        both = self.edited("장면을 분할한 후 첫 번째 장면의 음량을 낮춰줘")
        self.assertEqual((len(both["clips"]), both["clips"][0]["volume"]), (4, 0.9))
        both = self.edited("음악을 20%로 줄이고 마지막 2초간 페이드아웃")
        self.assertEqual((both["music"][0]["volume"], both["music"][0]["fade_out"]), (0.2, 2))
        self.assertEqual(both["fade_out"], 0)

    def test_scoped_source_trim_keeps_other_scenes(self):
        state = self.edited("2번 영상은 1초부터 5초까지만 쓰자")
        self.assertEqual([c["duration"] for c in state["clips"]], [10, 4, 5])
        self.assertEqual([c["start"] for c in state["clips"]], [0, 1, 0])
        state = self.edited("두 번째 장면의 앞을 2초 잘라 내")
        self.assertEqual([c["start"] for c in state["clips"]], [0, 2, 0])
        self.assertEqual(self.ask("2번 장면의 5초부터 30초까지 남겨줘")["type"], "reply")

    def test_remove_only_sound_keeps_the_selected_scene(self):
        for phrase in ("첫 번째 장면에서 소리만 빼줘", "1번 영상의 소리를 없애줘", "첫 장면 원본 오디오만 지워 줘"):
            with self.subTest(phrase=phrase):
                edited = self.edited(phrase)
                self.assertEqual([c['id'] for c in edited['clips']], [c['id'] for c in self.project['clips']])
                self.assertEqual(edited['clips'][0]['volume'], 0)
                self.assertEqual(edited['music'], self.project['music'])
        self.assertEqual(self.ask("첫 장면 2초부터 4초까지만 소리를 없애줘")['type'], 'reply')
        self.assertEqual(self.ask("첫 장면에서 바람 소리만 지워줘")['type'], 'reply')

    def test_music_range_never_changes_other_tracks_or_erases_the_whole_song(self):
        for phrase in ("음악 앞 2초만 빼줘", "음악 2초부터 4초까지 잘라줘", "음악 중간 부분만 없애줘",
                       "음악 앞부분만 음소거해 줘", "찬양의 뒷부분을 잘라내자"):
            with self.subTest(phrase=phrase):
                self.assertEqual(self.ask(phrase)['type'], 'reply')
        self.assertEqual(self.edited("배경음악을 빼 줘")['music'], [])
        self.assertEqual(self.edited("2번 영상의 소리만 꺼줘")['clips'][1]['volume'], 0)

    def test_relative_scene_scope_never_defaults_to_whole_project(self):
        for phrase in ("9번 장면 앞 2초만 빼줘", "0번 영상의 마지막 2초를 지워줘"):
            self.assertEqual(self.ask(phrase)['type'], 'reply')
        edited = self.edited('마지막 장면에서 앞 2초만 남겨줘')
        self.assertEqual([r['duration'] for r in edited['clips']], [10, 8, 2])
        self.assertEqual(edited['clips'][2]['start'], 0)
        edited = self.edited('2번 장면 2초에서 나눠줘')
        self.assertEqual([r['duration'] for r in edited['clips']], [10, 2, 6, 5])
        edited = self.edited('2번 장면 타임라인 기준 12초에서 나눠줘')
        self.assertEqual([r['duration'] for r in edited['clips']], [10, 2, 6, 5])
        self.project = self.edited('1번과 2번 장면 사이에 1초 디졸브')
        self.assertEqual(self.ask('2번 장면 앞 1초만 빼줘')['type'], 'reply')

    def test_opinions_negation_and_conditional_edits_do_not_mutate(self):
        for phrase in ("처음 2초만 빼면 어때?", "첫 장면 삭제는 안 할게", "음악이 20%면 너무 작을까?",
                       "첫 장면을 삭제하지 않을 거야", "처음 3초는 안 자를래", "첫 장면을 지우는 게 나을까?"):
            with self.subTest(phrase=phrase):
                self.assertEqual(self.ask(phrase)['type'], 'reply')
        self.assertEqual(self.edited('첫 장면 소리를 꺼 줄래?')['clips'][0]['volume'], 0)
        self.assertAlmostEqual(self.edited('음악을 20% 줄여줘')['music'][0]['volume'], .48)
        self.assertEqual(self.edited('음악을 20%로 줄여줘')['music'][0]['volume'], .2)

    def test_removing_at_a_spoken_boundary_and_auditioning_a_candidate(self):
        for phrase, intent, boundary in (
            ('“아멘”부터 끝까지 빼줘', 'keep_until', 'start'), ('처음부터 “아멘”까지 빼줘', 'keep_from', 'end'),
            ('“아멘”까지 남겨', 'keep_until', 'end'), ('“아멘”부터 남겨줘', 'keep_from', 'start'),
            ('“아멘”부터 들려줘', 'preview', 'start'),
        ):
            with self.subTest(phrase=phrase):
                answer = self.ask(phrase)
                self.assertEqual((answer.get('action'), answer.get('intent'), answer.get('boundary')),
                                 ('search_speech', intent, boundary))
        self.assertEqual(self.ask('2번 후보 미리보기')['mode'], 'preview')
        self.assertEqual(self.ask('두 번째 후보 재생해 줘')['mode'], 'preview')
        self.assertEqual(self.ask('두 번째 후보 선택해 줘')['mode'], 'apply')
        self.assertEqual(self.ask('2번만 들어보자', history=[{'role':'assistant','text':'후보 2곳을 찾았습니다.'}])['mode'], 'preview')

    def test_application_actions_and_clarification(self):
        for text, action in {"프로젝트 저장해 줘": "save", "저장한 프로젝트 열어줘": "open",
                             "영상 파일로 저장": "export", "방금 편집 되돌려 줘": "undo",
                             "00:09로 이동": "seek"}.items():
            with self.subTest(text=text):
                self.assertEqual(self.ask(text)["action"], action)
        self.assertEqual(self.ask("멋있게 알아서")["type"], "reply")
        self.assertEqual(self.ask("마지막 300초를 자르자")["type"], "reply")
        self.assertEqual(self.ask("자르지 마")["type"], "reply")
        self.assertEqual(self.ask("내보내지 말고 저장해줘")["action"], "save")
        self.assertEqual(self.ask("영상으로 저장해줘")["action"], "export")
        self.assertEqual(self.ask("끝으로 이동")["at"], 23)
        self.assertEqual(self.ask("두 번째 장면으로 이동")["at"], 10)
        self.assertEqual(self.ask("음악 음량은 어떻게 줄여?")["type"], "reply")
        self.assertEqual(self.edited("첫 장면은 자르지 말고 음악을 20%로 줄여줘")["music"][0]["volume"], 0.2)

    @patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": "qwen3:8b"})
    @patch("church.chat._local_json")
    def test_llm_rephrase_goes_through_same_parser(self, request):
        request.side_effect = [
            {"models": [{"name": "qwen3:8b", "details": {"format": "gguf"}}]},
            {"message": {"content": '{"canonical":"앞 2초 빼줘","question":""}'}},
        ]
        self.assertEqual(self.edited("첫 2초는 필요 없겠네")["clips"][0]["start"], 2)
        self.assertEqual([call.args[1] for call in request.call_args_list], ["/api/tags", "/api/chat"])
        sent = request.call_args_list[1].args[2]["messages"][1]["content"]
        self.assertNotIn("C:/", sent)

    @patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": ""})
    @patch("church.chat._local_json")
    def test_default_reuses_only_one_already_running_model(self, request):
        models = {"models": [{"name": "active:local"}]}
        request.side_effect = [
            models, models, {"message": {"content": '{"canonical":"앞 2초 빼줘","question":""}'}},
        ]
        self.assertEqual(self.edited("첫 2초는 필요 없겠네")["clips"][0]["start"], 2)
        self.assertEqual([call.args[1] for call in request.call_args_list], ["/api/ps", "/api/tags", "/api/chat"])

    @patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": "local:8b"})
    @patch("church.chat._local_json")
    def test_llm_cannot_invent_cut_points_or_caption_content(self, request):
        tags = {"models": [{"name": "local:8b"}]}
        request.side_effect = [tags, {"message": {"content": '{"canonical":"앞 10초 빼줘"}'}},
                               tags, {"message": {"content": '{"canonical":"자막을 새 단어로 바꿔줘"}'}}]
        self.assertEqual(self.ask("첫 2초는 필요 없겠네")["type"], "reply")
        self.assertEqual(self.ask("영상 자꾸 낯설어 보여")["type"], "reply")

    @patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": "local:8b"})
    @patch("church.chat._local_json")
    def test_model_cannot_turn_a_general_observation_into_a_deletion(self, request):
        request.side_effect = [
            {"models": [{"name": "local:8b"}]},
            {"message": {"content": '{"canonical":"이 장면을 빼줘"}'}},
        ]
        self.assertEqual(self.ask('영상이 자꾸 낯설어 보여')['type'], 'reply')

    @patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": "local:8b"})
    @patch("church.chat._local_json")
    def test_model_cannot_turn_a_removal_into_keeping_only_that_range(self, request):
        sermon = project.apply(project.empty_project(), [
            {"op": "add_clip", "path": "C:/예배/설교.mp4", "kind": "video", "duration": 3000}])
        tags = {"models": [{"name": "local:8b"}]}
        request.side_effect = [
            tags, {"message": {"content": '{"canonical":"15분 10초부터 16분 40초까지만 남겨줘","question":""}'}},
            tags, {"message": {"content": '{"canonical":"1분부터 41분까지만 남겨줘","question":""}'}},
        ]
        self.assertEqual(chat.interpret("15분 10초에서 16분 40초까지는 필요 없는 부분이야", sermon, 0)["type"], "reply")
        answer = chat.interpret("설교인 1분부터 41분까지 말고 나머지는 필요 없어", sermon, 0)
        kept = project.apply(sermon, answer["ops"], 0)["clips"]
        self.assertEqual([(c["start"], c["duration"]) for c in kept], [(60, 2400)], answer)

    @patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": "remote:latest"})
    @patch("church.chat._local_json")
    def test_cloud_alias_never_receives_request(self, request):
        request.return_value = {"models": [{"name": "remote:latest", "remote_host": "cloud.example"}]}
        self.assertEqual(self.ask("첫 2초는 필요 없겠네")["type"], "reply")
        request.assert_called_once_with("GET", "/api/tags")


if __name__ == "__main__":
    unittest.main()
