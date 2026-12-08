"""JSON 処理の堅牢化と API 呼び出し障壁の解消に関する回帰テスト。"""
import gzip
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
import zlib
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from _tmpstate import isolated_state  # noqa: E402  # type: ignore[import-not-found]

isolated_state("fa-json-api-")
from freeagent_bind import jsonutil as J  # noqa: E402
from freeagent_bind import server as S  # noqa: E402


class _FakeResp:
    def __init__(self, body: bytes, status: int = 200, headers: dict | None = None):
        self._body = body
        self.status = status
        self.headers = headers or {}
        self._pos = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            chunk = self._body[self._pos:]
            self._pos = len(self._body)
            return chunk
        chunk = self._body[self._pos:self._pos + n]
        self._pos += len(chunk)
        return chunk


class JsonHardeningTest(unittest.TestCase):
    def test_extract_object_trailing_comma_and_raw_newline(self):
        raw = '前置き\n```json\n{\n  "conclusion": "1行目\n2行目",\n  "items": [1, 2,],\n  "note": "a,}",\n}\n```'
        obj = J.extract_object(raw)
        self.assertEqual(obj["conclusion"], "1行目\n2行目")
        self.assertEqual(obj["items"], [1, 2])
        self.assertEqual(obj["note"], "a,}")

    def test_extract_object_prefers_expected_keys_over_noise(self):
        raw = '例: {"x": 1} を参照。\n```json\n{"conclusion": "本命", "confidence": 85}\n```'
        obj = J.extract_object(raw, expected_keys=("conclusion", "confidence"))
        self.assertEqual(obj, {"conclusion": "本命", "confidence": 85})

    def test_loads_safe_handles_bom_and_deep_nesting(self):
        self.assertEqual(J.loads_safe('\ufeff{"a": 1}'), {"a": 1})
        self.assertEqual(J.loads_safe(b'\xef\xbb\xbf{"a": 2}'), {"a": 2})
        self.assertEqual(J.loads_safe("[" * 50000 + "]" * 50000, "ng"), "ng")

    def test_dumps_circular_reference_raises_value_error_not_recursion(self):
        cyc: dict = {}
        cyc["self"] = cyc
        with self.assertRaises(ValueError):
            J.dumps(cyc)

    def test_load_json_reads_utf8_bom_file(self):
        tmp = tempfile.mkdtemp(prefix="fa-bom-")
        self.addCleanup(lambda: shutil.rmtree(tmp, ignore_errors=True))
        path = os.path.join(tmp, "bom.json")
        with open(path, "wb") as fh:
            fh.write(b'\xef\xbb\xbf{"ok": true}')
        self.assertEqual(S._load_json(path, {}), {"ok": True})

    def test_parse_debate_json_and_markdown_labels(self):
        res_json = S.parse_debate(
            '```json\n{"position": "A案", "strongest_objection": "コスト高", '
            '"response": "段階導入で緩和", "unresolved": "なし",}\n```'
        )
        self.assertEqual(res_json["position"], "A案")
        self.assertEqual(res_json["strongest_objection"], "コスト高")
        self.assertEqual(res_json["response"], "段階導入で緩和")
        self.assertEqual(res_json["unresolved"], "なし")

        res_md = S.parse_debate(
            "- **立場**: B案を支持\n"
            "- **最強の反論**: 移行負荷\n"
            "- **応答**: 互換層を用意\n"
            "- **未解決**: 移行期限\n"
        )
        self.assertEqual(res_md["position"], "B案を支持")
        self.assertEqual(res_md["strongest_objection"], "移行負荷")
        self.assertEqual(res_md["response"], "互換層を用意")
        self.assertEqual(res_md["unresolved"], "移行期限")

    def test_parsers_skip_leading_noise_json(self):
        txt = '参考: {"foo": "bar"}\n{"conclusion": "採用", "confidence": 90, "question": "なし"}'
        parsed = S.parse_labeled(txt)
        self.assertEqual(parsed["conclusion"], "採用")
        self.assertEqual(parsed["confidence"], 90)

        agent_txt = '補足 {"debug": true} 本体 {"tool": "lookup", "query": "python"}'
        self.assertEqual(S._parse_agent_reply(agent_txt), {"tool": "lookup", "query": "python"})


class ApiBarrierTest(unittest.TestCase):
    def test_provider_http_sends_user_agent_and_decodes_gzip_and_bom(self):
        captured = {}
        payload_bytes = gzip.compress(b'\xef\xbb\xbf{"choices":[{"message":{"content":"ok"}}]}')

        def fake_urlopen(req, timeout=None):
            captured["ua"] = req.get_header("User-agent")
            captured["custom"] = req.get_header("X-test")
            return _FakeResp(payload_bytes, headers={"Content-Encoding": "gzip"})

        specs = dict(S.PROVIDER_SPECS)
        specs["nous"] = dict(specs["nous"], headers={"X-Test": "1"})
        with mock.patch.object(S, "PROVIDER_SPECS", specs), \
                mock.patch.object(S, "_urlopen", fake_urlopen):
            data = S.provider_http("/models", provider="nous")
        self.assertEqual(captured["ua"], S.KB_USER_AGENT)
        self.assertEqual(captured["custom"], "1")
        self.assertEqual(data["choices"][0]["message"]["content"], "ok")

    def test_decode_http_body_deflate_and_raw_deflate(self):
        raw_zlib = zlib.compress(b'{"k":"v1"}')
        self.assertEqual(S._decode_http_body(raw_zlib, {"Content-Encoding": "deflate"}), '{"k":"v1"}')
        comp = zlib.compressobj(wbits=-zlib.MAX_WBITS)
        raw_deflate = comp.compress(b'{"k":"v2"}') + comp.flush()
        self.assertEqual(S._decode_http_body(raw_deflate, {"Content-Encoding": "deflate"}), '{"k":"v2"}')

    def test_call_once_decodes_gzip_http_error_and_input_output_usage(self):
        err_bytes = gzip.compress(b'{"error":"invalid api key"}')
        http_err = urllib.error.HTTPError(
            "https://example.test/v1/chat/completions", 403, "Forbidden",
            hdrs={"Content-Encoding": "gzip"}, fp=io.BytesIO(err_bytes),
        )
        with mock.patch.object(S, "provider_http", side_effect=http_err):
            with self.assertRaises(S.HttpStatusError) as ctx:
                S._call_once("nous", "m1", "hi", "", 64, None)
        self.assertIn("invalid api key", ctx.exception.body)
        self.assertTrue(S._is_auth_error(403, ctx.exception.body))

        resp = {"choices": [{"message": {"content": "hello"}, "finish_reason": "stop"}],
                "usage": {"input_tokens": 12, "output_tokens": 34}}
        with mock.patch.object(S, "provider_http", return_value=resp):
            out = S._call_once("nous", "m1", "hi", "", 64, None)
        self.assertEqual(out["tokens"], {"prompt": 12, "completion": 34})

    def test_extract_text_filters_thinking_parts_and_supports_legacy(self):
        data = {
            "choices": [{
                "message": {
                    "content": [
                        {"type": "thinking", "text": "内心の思考"},
                        {"type": "reasoning", "text": "推論過程"},
                        {"type": "output_text", "text": "回答A"},
                        {"type": "text", "text": {"value": "回答B"}},
                    ]
                }
            }]
        }
        self.assertEqual(S._extract_text(data), "回答A回答B")
        self.assertEqual(S._extract_text({"choices": [{"text": "legacy"}]}), "legacy")

    def test_call_model_skips_same_provider_after_402_in_same_call(self):
        called = []

        def fake_gated(provider, model, *args, **kwargs):
            called.append(f"{provider}/{model}")
            if provider == "openrouter":
                raise S.HttpStatusError(402, "insufficient credits")
            return ({"text": "fallback ok", "latency_s": 0.1, "finish_reason": "stop",
                     "truncated": False, "redactions": 0, "max_tokens": 64,
                     "tokens": {"prompt": 1, "completion": 1}}, 0.0)

        with mock.patch.object(S, "_candidates", return_value=["openrouter/m1", "openrouter/m2", "nous/m3"]), \
                mock.patch.object(S, "_gated_call_once", side_effect=fake_gated), \
                mock.patch.object(S, "provider_ready", return_value=True), \
                mock.patch.object(S, "cooling_refs", return_value={}), \
                mock.patch.object(S, "observe_call"):
            S.clear_provider_credit("openrouter")
            res = S._call_model_uncached("openrouter/m1", "hello", max_tokens=64)
            S.clear_provider_credit("openrouter")
        self.assertEqual(res.get("text"), "fallback ok")
        self.assertEqual(called, ["openrouter/m1", "nous/m3"])
        self.assertIn("openrouter/m2", res.get("skipped_cooling") or [])

    def test_kb_http_decodes_gzip_response(self):
        gz = gzip.compress(b'\xef\xbb\xbf{"ok": 1}')
        with mock.patch.object(S, "_urlopen", return_value=_FakeResp(gz, headers={"Content-Encoding": "gzip"})):
            data, err = S.kb_json("https://example.invalid/api")
        self.assertEqual(err, "")
        self.assertEqual(data, {"ok": 1})


if __name__ == "__main__":
    unittest.main()
