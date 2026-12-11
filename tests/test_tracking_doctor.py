import json, sys, unittest
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from tracking_doctor.cli import main
from tracking_doctor.models import Event, parse_time
from tracking_doctor.parsers import parse_har, parse_json, load_files
from tracking_doctor.report import terminal, markdown, as_json
from tracking_doctor.rules import run_rules, health_score, redact

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 11, 12, tzinfo=timezone.utc)
def rules(events): return {f.rule for f in run_rules(events, now=NOW)}
def ev(**kw):
    d = dict(platform="meta", source="server", name="Purchase", event_id="o1",
             timestamp=NOW, value=10.0, currency="USD", transaction_id="o1", params={})
    return Event(**{**d, **kw})

class Parsers(unittest.TestCase):
    def test_har_extracts_ga4_and_meta_ignores_rest(self):
        events = load_files([ROOT/"examples/checkout.har"])
        self.assertEqual(len(events), 6)
        self.assertEqual({e.platform for e in events}, {"ga4","meta"})
        ga = [e for e in events if e.platform=="ga4" and e.name=="purchase"][0]
        self.assertEqual((ga.value, ga.currency, ga.event_id), (4999.0,"INR","ord-1001"))
    def test_har_batched_ga4_post(self):
        har={"log":{"entries":[{"startedDateTime":"2026-12-11T10:00:00Z","request":{
            "method":"POST","url":"https://www.google-analytics.com/g/collect?v=2&tid=G-X&cid=1&sid=2&gcs=G111",
            "postData":{"text":"en=page_view\nen=scroll"}}}]}}
        self.assertEqual([e.name for e in parse_har(har)], ["page_view","scroll"])
    def test_capi_drops_user_data_values(self):
        e = parse_json({"data":[{"event_name":"Purchase","event_time":1796983502,"event_id":"o1",
            "custom_data":{"value":5,"currency":"USD"},"user_data":{"em":["secret-hash"]}}]})[0]
        self.assertNotIn("secret-hash", json.dumps(e.params))
        self.assertEqual(e.params["_user_data_keys"], ["em"])
    def test_generic_schema_and_bad_schema(self):
        self.assertEqual(parse_json({"events":[{"platform":"ga4","name":"purchase","value":1}]})[0].name,"purchase")
        with self.assertRaises(ValueError): parse_json({"nope":1})
    def test_time_formats(self):
        self.assertEqual(parse_time("2026-12-11T12:00:00Z"), NOW)
        self.assertEqual(parse_time(NOW.timestamp()*1000), NOW)

class Rules(unittest.TestCase):
    def test_healthy_pair_scores_100(self):
        f = run_rules([ev(source="browser"), ev()], now=NOW)
        self.assertEqual({x.rule for x in f}, {"dedupe-matched"}); self.assertEqual(health_score(f),100)
    def test_missing_event_id_value_currency(self):
        self.assertTrue({"missing-event-id","missing-value","missing-currency"} <=
                        rules([ev(event_id=None, value=None, currency=None, transaction_id=None)]))
    def test_bad_currency_and_zero_value(self):
        self.assertTrue({"missing-value","missing-currency"} <= rules([ev(value=0, currency="Rs")]))
    def test_duplicate_purchase(self): self.assertIn("duplicate-purchase", rules([ev(),ev()]))
    def test_browser_only_server_only_mismatch(self):
        f = rules([ev(source="browser",event_id="a",transaction_id="a"),
                   ev(event_id="b",transaction_id="b"),
                   ev(source="browser",event_id="c",transaction_id="c",value=10),
                   ev(event_id="c",transaction_id="c",value=9,currency="EUR")])
        self.assertTrue({"dedupe-browser-only","dedupe-server-only","dedupe-value-mismatch"} <= f)
    def test_stale_and_future(self):
        from datetime import timedelta
        self.assertIn("stale-timestamp", rules([ev(timestamp=NOW-timedelta(days=8))]))
        self.assertIn("stale-timestamp", rules([ev(timestamp=NOW+timedelta(days=1))]))
    def test_ga4_ids_and_consent(self):
        e=Event(platform="ga4",source="browser",name="page_view",params={})
        self.assertTrue({"ga4-missing-ids","consent-signals-absent"} <= rules([e]))
    def test_typo_and_case(self):
        for name, want in (("purchse","purchase"),("Purchase","purchase")):
            f=[x for x in run_rules([Event(platform="ga4",source="server",name=name)],now=NOW) if x.rule=="event-name-typo"]
            self.assertTrue(f and want in f[0].message, (name,f))
        # a genuinely custom name is not nagged about
        self.assertNotIn("event-name-typo", rules([Event(platform="ga4",source="server",name="quiz_completed_step3")]))
    def test_pii_detected_and_redacted_everywhere(self):
        e=ev(params={"dl":"https://x.example/?email=priya.sharma@example.com","note":"call +91 98765-43210 now"})
        f=run_rules([e],now=NOW)
        self.assertIn("pii-in-params",{x.rule for x in f})
        for out in (terminal([e],f), markdown([e],f), as_json([e],f)):
            self.assertNotIn("priya.sharma", out); self.assertNotIn("98765", out)
        self.assertEqual(redact("a@b.com"), "[redacted-email]")
    def test_no_events_and_score_floor(self):
        self.assertIn("no-events", rules([]))
        self.assertEqual(health_score(run_rules([ev(event_id=None,value=None,currency=None,transaction_id=None)]*20,now=NOW)),0)
    def test_examples_planted_issues(self):
        events=load_files([ROOT/"examples/checkout.har", ROOT/"examples/capi-events.json"])
        f=run_rules(events,now=NOW)
        self.assertTrue({"dedupe-value-mismatch","duplicate-purchase","missing-currency","missing-event-id",
                         "pii-in-params","stale-timestamp","consent-signals-absent","event-name-typo",
                         "ga4-missing-ids","dedupe-server-only"} <= {x.rule for x in f})

class Cli(unittest.TestCase):
    def test_exit_codes(self):
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main([str(ROOT/"examples/checkout.har"),"--now","2026-12-11T12:00:00Z"]),1)
            self.assertEqual(main([str(ROOT/"examples/checkout.har"),"--fail-on","never"]),0)
            self.assertEqual(main([str(ROOT/"examples/events.json"),"--format","json","--now","2026-12-11T12:00:00Z"]),0)
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(main(["/no/such/file.har"]),2)

if __name__ == "__main__": unittest.main()
