import http.client
import http.server
import json
import os
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from church import chat, cloud_ai, project

REQUEST = "첫 2초는 필요 없겠네"
KEYS = {"openai": "sk-test-0123456789", "gemini": "AIzaTest0123456789"}


def completion(content):
    return {"choices": [{"message": {"role": "assistant", "content": json.dumps(content, ensure_ascii=False)}}]}


class FakeProvider(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((self.path, dict(self.headers), json.loads(body)))
        if self.server.silent:
            self.server.release.wait(10)
            return
        if self.server.drops:
            self.server.drops -= 1
            self.close_connection = True
            return
        status, reply = self.server.replies.pop(0) if self.server.replies else self.server.reply
        data = json.dumps(reply, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


class CloudChatTest(unittest.TestCase):
    def setUp(self):
        self.project = project.apply(project.empty_project(), [
            {"op": "add_clip", "path": "C:/예배/인사.mp4", "kind": "video", "duration": 10}])
        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), FakeProvider)
        server.daemon_threads = True
        server.requests, server.silent, server.release = [], False, threading.Event()
        server.replies, server.drops = [], 0
        server.reply = (200, completion({"canonical": "앞 2초 빼줘", "question": ""}))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.release.set)
        self.server, self.hosts, self.timeout = server, [], 5

        def connect(host):
            self.hosts.append(host)
            return http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=self.timeout)
        for patcher in (patch("church.cloud_ai._connect", connect),
                        patch("church.cloud_ai.RETRY_WAIT", 0),
                        patch("church.local_ai.installed", return_value=False),
                        patch.dict(os.environ, {"FILMCRAFT_OLLAMA_MODEL": "off"})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def use_key(self, provider="openai", key=None):
        self.key = key or KEYS[provider]
        patcher = patch("church.cloud_ai.stored", return_value=(provider, cloud_ai.PROVIDERS[provider]["model"], self.key))
        patcher.start()
        self.addCleanup(patcher.stop)

    def ask(self):
        return chat.interpret(REQUEST, self.project, 2)

    def assert_pc_fallback(self, answer, reason, requests=1):
        self.assertEqual(answer["type"], "reply", answer)
        self.assertIn(reason, answer["message"])
        self.assertIn("PC의 AI로 처리했습니다", answer["message"])
        self.assertNotIn(self.key, answer["message"])
        self.assertEqual(len(self.server.requests), requests)

    def test_provider_receives_only_the_system_text_and_the_summary(self):
        self.use_key()
        answer = self.ask()
        self.assertEqual(answer["type"], "edit", answer)
        self.assertEqual(project.apply(self.project, answer["ops"], 2)["clips"][0]["start"], 2)
        self.assertEqual(self.hosts, ["api.openai.com"])
        [(path, headers, body)] = self.server.requests
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(headers["Authorization"], "Bearer " + self.key)
        self.assertEqual(set(body), {"model", "messages", "response_format"})
        self.assertEqual(body["model"], "gpt-6-luna")
        system, user = body["messages"]
        self.assertEqual(system, {"role": "system", "content": chat._SYSTEM})
        self.assertEqual(json.loads(user["content"]), {"request": REQUEST, "position": 2, "clips": 1, "music": 0,
                                                       "captions": 0, "selected_clip": None, "history": []})
        self.assertEqual(body["response_format"]["json_schema"]["schema"], cloud_ai.SCHEMA)
        self.assertNotIn("C:/", json.dumps(body, ensure_ascii=False))

    def test_gemini_uses_its_fixed_host_path_and_model(self):
        self.use_key("gemini")
        self.assertEqual(self.ask()["type"], "edit")
        self.assertEqual(self.hosts, ["generativelanguage.googleapis.com"])
        [(path, _, body)] = self.server.requests
        self.assertEqual((path, body["model"]), ("/v1beta/openai/chat/completions", "gemini-3.5-flash-lite"))

    def test_rejected_key_falls_back_to_the_pc_and_asks_to_check_the_key(self):
        self.use_key()
        self.server.reply = (401, {"error": {"message": "Incorrect API key provided: " + self.key}})
        self.assert_pc_fallback(self.ask(), "키를 받아들이지 않았습니다")

    def test_a_key_of_the_other_company_is_never_sent(self):
        for provider, other in (("gemini", "openai"), ("openai", "gemini")):
            with self.subTest(provider=provider):
                self.use_key(provider, KEYS[other])
                answer = self.ask()
                self.assertIn("회사와 키가 맞지 않습니다", answer["message"])
                self.assertIn("PC의 AI로 처리했습니다", answer["message"])
                self.assertEqual((self.hosts, self.server.requests), ([], []))

    def test_a_busy_server_is_asked_once_more(self):
        self.use_key()
        self.server.replies = [(503, {"error": {"message": "The model is overloaded."}})]
        answer = self.ask()
        self.assertEqual(answer["type"], "edit", answer)
        self.assertNotIn("PC의 AI", answer["message"])
        self.assertEqual(len(self.server.requests), 2)

    def test_a_server_still_busy_after_one_more_try_falls_back_to_the_pc(self):
        self.use_key()
        self.server.reply = (503, {"error": {"message": "The model is overloaded."}})
        self.assert_pc_fallback(self.ask(), "(응답 503)", requests=2)

    def test_a_dropped_connection_is_tried_once_more(self):
        self.use_key()
        self.server.drops = 1
        answer = self.ask()
        self.assertEqual(answer["type"], "edit", answer)
        self.assertEqual(len(self.server.requests), 2)

    def test_gemini_key_refused_with_status_400_asks_to_check_the_key(self):
        self.use_key("gemini")
        self.server.reply = (400, [{"error": {"code": 400, "message": "Please pass a valid API key",
                                              "status": "INVALID_ARGUMENT"}}])
        self.assert_pc_fallback(self.ask(), "키를 받아들이지 않았습니다")

    def test_export_named_mp4_by_the_internet_ai_is_carried_out(self):
        self.use_key("gemini")
        self.server.reply = (200, completion({"canonical": "MP4로 내보내기", "question": ""}))
        answer = chat.interpret("유튜브에 올리게 동영상으로 뽑아줘", self.project, 2)
        self.assertEqual((answer["type"], answer.get("action")), ("action", "export"), answer)
        self.assertEqual(len(self.server.requests), 1)

    def test_no_network_falls_back_to_the_pc(self):
        self.use_key()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            closed = probe.getsockname()[1]
        with patch("church.cloud_ai._connect", lambda host: http.client.HTTPConnection("127.0.0.1", closed, timeout=5)):
            answer = self.ask()
        self.assertEqual(answer["type"], "reply")
        self.assertIn("인터넷 AI에 연결하지 못했습니다", answer["message"])
        self.assertIn("PC의 AI로 처리했습니다", answer["message"])

    def test_silent_provider_times_out_and_falls_back(self):
        self.use_key()
        self.server.silent, self.timeout = True, 0.5
        started = time.monotonic()
        answer = self.ask()
        self.assertLess(time.monotonic() - started, 5)
        self.assert_pc_fallback(answer, f"인터넷 AI가 {cloud_ai.TIMEOUT}초 안에 답하지 않았습니다")

    def test_without_the_editor_settings_folder_nothing_is_sent(self):
        with tempfile.TemporaryDirectory() as folder:
            stored = Path(folder) / "YehyangStudio"
            stored.mkdir()
            (stored / cloud_ai.KEY_FILE).write_bytes(b"protected")
            (stored / cloud_ai.CONFIG_FILE).write_text('{"provider": "openai"}', encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k != "CHURCH_SETTINGS"}
            env["APPDATA"] = folder
            with patch.dict(os.environ, env, clear=True):
                self.assertIsNone(cloud_ai.stored())
                self.assertEqual(self.ask()["type"], "reply")
        self.assertEqual((self.hosts, self.server.requests), ([], []))

    @unittest.skipUnless(os.name == "nt", "Windows DPAPI")
    def test_key_protected_by_dotnet_opens_only_for_this_user_and_its_company(self):
        with tempfile.TemporaryDirectory() as folder:
            target, config = Path(folder) / cloud_ai.KEY_FILE, Path(folder) / cloud_ai.CONFIG_FILE
            script = ("Add-Type -AssemblyName System.Security; "
                      "$entropy = [Text.Encoding]::UTF8.GetBytes($env:KEY_ENTROPY); "
                      "$data = [Text.Encoding]::UTF8.GetBytes('sk-dpapi-0123456789'); "
                      "$blob = [Security.Cryptography.ProtectedData]::Protect($data, $entropy, 'CurrentUser'); "
                      "[IO.File]::WriteAllBytes($env:KEY_TARGET, $blob)")
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script], check=True,
                           timeout=120, env={**os.environ, "KEY_TARGET": str(target),
                                             "KEY_ENTROPY": cloud_ai.ENTROPY + "gemini"})
            config.write_text('{"provider": "gemini"}', encoding="utf-8")
            self.assertNotIn(b"sk-dpapi", target.read_bytes())
            with patch.dict(os.environ, {"CHURCH_SETTINGS": folder}):
                self.assertEqual(cloud_ai.stored(), ("gemini", "gemini-3.5-flash-lite", "sk-dpapi-0123456789"))
                config.write_text('{"provider": "openai"}', encoding="utf-8")
                answer = self.ask()
                self.assertIn("키를 다시 저장", answer["message"])
                self.assertIn("PC의 AI로 처리했습니다", answer["message"])
                self.assertEqual((self.hosts, self.server.requests), ([], []))
                config.write_text('{"provider": "gemini"}', encoding="utf-8")
                target.write_bytes(b"not protected by this user")
                with self.assertRaisesRegex(cloud_ai.CloudError, "키를 다시 저장"):
                    cloud_ai.stored()

    def test_after_a_refused_key_the_pc_model_still_edits(self):
        self.use_key()
        self.server.reply = (401, {"error": {"message": "invalid key"}})
        with patch("church.local_ai.installed", return_value=True), \
             patch("church.local_ai.canonical", return_value={"canonical": "앞 2초 빼줘", "question": ""}):
            answer = self.ask()
        self.assertEqual(answer["type"], "edit", answer)
        self.assertEqual(project.apply(self.project, answer["ops"], 2)["clips"][0]["start"], 2)
        self.assertIn("키를 받아들이지 않았습니다", answer["message"])
        self.assertIn("PC의 AI로 처리했습니다", answer["message"])
        self.assertEqual(len(self.server.requests), 1)


if __name__ == "__main__":
    unittest.main()
