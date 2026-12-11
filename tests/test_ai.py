"""Optional BYOK layer: no key = full report + one-line skip; a mocked
transport proves only sanitised findings ever leave, never HAR material."""
import io, json, os, sys, unittest, urllib.error
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tracking_doctor import cli
from tracking_doctor.ai import build_summary, config_from_env, explain_findings, sanitize_text
from tracking_doctor.models import Event, Finding

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = [str(ROOT / "examples/checkout.har"), str(ROOT / "examples/capi-events.json"),
            "--now", "2026-12-11T12:00:00Z", "--fail-on", "never"]
# Deliberately nasty findings: a raw URL with a query string, an email, a
# token, order ids — none of it may reach the transport.
NASTY = [
    Finding("pii-in-params", "error",
            "Parameter 'dl' appears to contain personal data: "
            "https://shop.example/thanks?email=person@example.com&token=SECRET123&sid=abc",
            "Remove it.", "ga4/browser:purchase#ord-9999"),
    Finding("dedupe-value-mismatch", "error",
            "meta Purchase#ord-9999: browser value 4999 != server value 4499. "
            "See https://shop.example/order/ord-9999?session=SECRET123 (token=SECRET123).",
            "Compute value once.", "meta/browser:Purchase#ord-9999"),
    Finding("duplicate-purchase", "error",
            "2 ga4 browser purchase events share transaction/event id 'ord-9999'.",
            "Fire purchase once per order.", "ga4/browser:purchase#ord-9999"),
]
EVENTS = [Event(platform="ga4", source="browser", name="purchase", event_id="ord-9999",
                params={"dl": "https://shop.example/thanks?token=SECRET123",
                        "cookie": "SECRET123"}, origin="private-export.har")]

def fake_transport(captured, reply="## Fix ticket\nDedupe the purchase."):
    def transport(url, headers, payload, timeout):
        captured.update(url=url, headers=headers, payload=payload)
        return {"choices": [{"message": {"content": reply}}]}
    return transport

class NoKey(unittest.TestCase):
    def test_no_key_is_one_line_skip_and_never_calls_out(self):
        def boom(*a): raise AssertionError("transport must not be called without a key")
        r = explain_findings(EVENTS, NASTY, environ={}, transport=boom)
        self.assertFalse(r.generated)
        self.assertNotIn("\n", r.text)
        self.assertIn("skipped", r.text)

    def test_cli_explain_without_key_still_prints_the_full_report(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), redirect_stdout(out):
            code = cli.main(EXAMPLES + ["--explain"])
        text = out.getvalue()
        self.assertEqual(code, 0)
        self.assertIn("Health score: 24/100", text)      # core report untouched
        self.assertIn("duplicate-purchase", text)
        self.assertIn("AI fix ticket skipped: no API key set", text)

    def test_cli_without_explain_never_touches_the_ai_layer(self):
        out = io.StringIO()
        with mock.patch.object(cli, "explain_findings",
                               side_effect=AssertionError("AI layer called uninvited")), \
             redirect_stdout(out):
            self.assertEqual(cli.main(EXAMPLES), 0)
        self.assertNotIn("AI fix ticket", out.getvalue())

    def test_cli_explain_json_stays_valid_json(self):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {}, clear=True), redirect_stdout(out):
            cli.main(EXAMPLES + ["--format", "json", "--explain"])
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["health_score"], 24)
        self.assertFalse(payload["ai_fix_ticket"]["generated"])

class Sanitising(unittest.TestCase):
    def test_summary_withholds_urls_queries_ids_and_secrets(self):
        blob = json.dumps(build_summary(EVENTS, NASTY))
        for leaked in ("SECRET123", "ord-9999", "person@example.com", "shop.example",
                       "https://", "private-export.har", "cookie", "?email", "sid=abc"):
            self.assertNotIn(leaked, blob)
        self.assertIn("pii-in-params", blob)             # the finding itself survives
        self.assertIn("'dl'", blob)                      # ... with the param name
        self.assertIn("4999", blob)                      # and the values a dev needs

    def test_sanitize_text(self):
        s = sanitize_text("mail a@b.co, see www.x.test/p?q=1, Purchase#ord-1, api_key=zzz")
        for leaked in ("a@b.co", "x.test", "q=1", "ord-1", "zzz"):
            self.assertNotIn(leaked, s)

class BringYourOwnKey(unittest.TestCase):
    def test_own_key_custom_endpoint_and_model_via_mocked_transport(self):
        captured = {}
        env = {"TRACKING_DOCTOR_LLM_API_KEY": "test-key-not-real",
               "TRACKING_DOCTOR_LLM_BASE_URL": "https://llm.example/v1/",
               "TRACKING_DOCTOR_LLM_MODEL": "some-model"}
        r = explain_findings(EVENTS, NASTY, environ=env, transport=fake_transport(captured))
        self.assertTrue(r.generated)
        self.assertIn("Fix ticket", r.text)
        self.assertEqual(captured["url"], "https://llm.example/v1/chat/completions")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-key-not-real")
        self.assertEqual(captured["payload"]["model"], "some-model")
        sent = json.dumps(captured["payload"])
        for leaked in ("SECRET123", "ord-9999", "shop.example", "person@example.com"):
            self.assertNotIn(leaked, sent)

    def test_openai_key_fallback_and_own_key_wins(self):
        self.assertEqual(config_from_env({"OPENAI_API_KEY": "fallback"}).api_key, "fallback")
        cfg = config_from_env({"OPENAI_API_KEY": "fallback",
                               "TRACKING_DOCTOR_LLM_API_KEY": "own"})
        self.assertEqual((cfg.api_key, cfg.base_url), ("own", "https://api.openai.com/v1"))
        self.assertIsNone(config_from_env({}))
        # A model or a remote base URL alone is not a key.
        self.assertIsNone(config_from_env({"TRACKING_DOCTOR_LLM_MODEL": "m"}))
        self.assertIsNone(config_from_env(
            {"TRACKING_DOCTOR_LLM_BASE_URL": "https://llm.example/v1"}))

    def test_local_ollama_needs_no_key_and_gets_no_key(self):
        captured = {}
        env = {"TRACKING_DOCTOR_LLM_BASE_URL": "http://localhost:11434/v1",
               "OPENAI_API_KEY": "should-not-be-sent-locally"}
        r = explain_findings(EVENTS, NASTY, environ=env, transport=fake_transport(captured))
        self.assertTrue(r.generated)
        self.assertEqual(captured["url"], "http://localhost:11434/v1/chat/completions")
        self.assertNotIn("Authorization", captured["headers"])
        self.assertEqual(captured["payload"]["model"], "llama3.1")

    def test_failed_call_is_a_one_line_skip_not_an_error(self):
        def down(*a): raise urllib.error.URLError("no route")
        r = explain_findings(EVENTS, NASTY, environ={"TRACKING_DOCTOR_LLM_API_KEY": "k"},
                             transport=down)
        self.assertFalse(r.generated)
        self.assertNotIn("\n", r.text)
        self.assertIn("complete without it", r.text)

if __name__ == "__main__":
    unittest.main()
