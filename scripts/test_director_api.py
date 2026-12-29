#!/usr/bin/env python3
"""Real HTTP on loopback only. Credentials, captions and responses are synthetic."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from threading import Thread
import time
from types import SimpleNamespace
from unittest.mock import patch
import unittest

if __package__:
    from . import director_api as api
else:
    import director_api as api

SECRET = "synthetic-key-TEST-ONLY"
DATA = {"captions":[{"text":"测试 $model 和 $(echo) 字符", "start":0, "end":1}]}
OUT = {"edits":[{"id":1}]}
CHAT = {"choices":[{"message":{"content":json.dumps(OUT)}}]}


class MockServer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.requests.append((dict(self.headers), json.loads(raw)))
        code, data = self.server.queue.pop(0) if self.server.queue else (400, {})
        if code == 0:
            time.sleep(.25)
            code = 200
        try:
            self.send_response(code)
            if code == 302:
                self.send_header("Location", "/must-not-follow")
            self.end_headers()
            self.wfile.write(data if isinstance(data, bytes) else json.dumps(data).encode())
        except OSError:
            pass


class TestDirectorAPI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), MockServer)
        cls.url = f"http://127.0.0.1:{cls.srv.server_port}/generate"
        Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.srv.requests, self.srv.queue = [], []
        self.cfg = dict(protocol="chat", url=self.url, model="local-test", key_env="TEST_KEY",
                        timeout=2, retries=0)
        env = patch.object(api, "os", SimpleNamespace(environ={"TEST_KEY":SECRET}))
        env.start()
        self.addCleanup(env.stop)

    def call(self, **overrides):
        return api.generate(dict(self.cfg, **overrides), "请输出剪辑方案。", DATA)

    def test_presets_no_secrets(self):
        class NoRead:
            def get(self, *args):
                raise AssertionError("仅检查配置时不能读取密钥")
        with patch.object(api, "os", SimpleNamespace(environ=NoRead())):
            for name in api.NAMES:
                config = api.load_config(name)
                self.assertEqual(config, api.load_config(str(api.PRESETS/(name+".json"))))
                self.assertEqual(api.doctor(config)["local"], name in ("local", "custom"))
            cfg = api.load_config("deepseek")
            self.assertEqual(cfg["model"], "deepseek-flash")
            self.assertEqual(cfg["url"], "https://api.deepseek.com/chat/completions")
            self.assertEqual(cfg["key_env"], "DEEPSEEK_API_KEY")
        self.assertEqual(self.srv.requests, [])

    def test_chat(self):
        self.srv.queue = [(200, CHAT)]
        cfg = api.load_config("deepseek-flash")
        cfg.update(url=self.url, key_env="TEST_KEY")
        self.assertEqual(api.generate(cfg, "剪辑", DATA), OUT)
        auth, body = self.srv.requests[0]
        self.assertEqual(auth["Authorization"], "Bearer "+SECRET)
        self.assertEqual(body["response_format"], {"type":"json_object"})
        self.assertEqual(json.loads(body["messages"][1]["content"]), DATA)
        self.assertNotIn(SECRET, str(body))

    def test_anthropic(self):
        self.srv.queue = [(200, {"content":[{"type":"thinking"}, {"type":"text","text":json.dumps(OUT)}]})]
        self.assertEqual(self.call(protocol="anthropic"), OUT)
        headers, body = self.srv.requests[0]
        self.assertEqual(headers["x-api-key"], SECRET)
        self.assertIn("anthropic-version", headers)
        self.assertEqual(body["messages"][0]["role"], "user")
        self.assertIn("system", body)

    def test_custom(self):
        cfg = api.load_config("custom")
        cfg.update(url=self.url, response_path=["items", 0, "plan"])
        self.srv.queue = [(200, {"items":[{"plan":OUT}]})]
        self.assertEqual(api.generate(cfg, "剪辑", DATA), OUT)
        headers, body = self.srv.requests[0]
        self.assertNotIn("Authorization", headers)
        self.assertEqual(body["input"], DATA)
        self.assertEqual(body["options"]["limit"], cfg["max_tokens"])

    def test_retries(self):
        for code, data in [(429, {}), (503, {}), (200, b"{"), (0, CHAT),
                           (200, {"choices":[{"message":{"content":"   "}}]})]:
            self.srv.queue = [(code, data), (200, CHAT)]
            with self.subTest(code=code):
                self.assertEqual(self.call(timeout=.1 if code == 0 else 2, retries=1), OUT)
                self.assertEqual(self.srv.queue, [])

    def test_no_redirect_no_key_leak(self):
        for status in (302, 401, 403):
            self.srv.queue = [(status, {"error":SECRET}), (200, CHAT)]
            with self.assertRaises(ValueError) as ex:
                self.call(retries=1)
            self.assertNotIn(SECRET, str(ex.exception))
            self.assertEqual(len(self.srv.queue), 1)
        for text in ("[]", "NaN", '{"a":1,"a":3}', SECRET):
            self.srv.queue = [(200, {"choices":[{"message":{"content":text}}]})]
            with self.assertRaises(ValueError) as ex:
                self.call()
            self.assertNotIn(SECRET, str(ex.exception))

    def test_rejected_before_request(self):
        for fields in (dict(timeout=-1), dict(key_env="MISSING"), dict(api_key=SECRET),
                       dict(url="http://example.org/"), dict(url=self.url+"?token=bad"),
                       dict(auth_header="Host"), dict(url="file:///tmp/test")):
            with self.assertRaises(ValueError):
                self.call(**fields)
        for data in ({"video":"clip.mp4"}, {"text":"data:audio/wav;base64,AA=="}, {"samples":b"test"},
                     {"text":"file:///tmp/private.mov"}, {"text":float("inf")}):
            with self.assertRaises(ValueError):
                api.generate(self.cfg, "片段", data)
        self.assertEqual(self.srv.requests, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
