from __future__ import annotations
import argparse, json, sys
from . import __version__
from .ai import explain_findings
from .models import parse_time
from .parsers import load_files
from .report import FORMATS
from .rules import run_rules

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="tracking-doctor",
        description="Audit GA4/Meta tracking offline from HAR exports and event JSON.")
    ap.add_argument("inputs", nargs="+", help="HAR and/or JSON files (combine browser + server in one run)")
    ap.add_argument("--format", choices=sorted(FORMATS), default="terminal")
    ap.add_argument("-o", "--output", help="write the report here instead of stdout")
    ap.add_argument("--now", help="reference time for staleness checks (ISO 8601); defaults to now, handy for reproducible CI")
    ap.add_argument("--fail-on", choices=("error","warning","never"), default="error",
                    help="exit 1 when findings at/above this severity exist (default: error)")
    ap.add_argument("--explain", action="store_true",
                    help="optional, off by default: use your own LLM key (TRACKING_DOCTOR_LLM_API_KEY) or a "
                         "local Ollama server to draft a developer fix ticket from sanitised findings only "
                         "(never raw HAR data, URLs, or ids). No key configured = one-line skip; the core "
                         "audit is free, offline, and complete without it")
    ap.add_argument("--version", action="version", version=f"tracking-doctor {__version__}")
    a = ap.parse_args(argv)
    try:
        events = load_files(a.inputs)
    except (OSError, ValueError) as exc:
        print(f"tracking-doctor: {exc}", file=sys.stderr); return 2
    findings = run_rules(events, now=parse_time(a.now) if a.now else None)
    text = FORMATS[a.format](events, findings)
    if a.explain:
        result = explain_findings(events, findings)
        if a.format == "json":
            payload = json.loads(text)
            payload["ai_fix_ticket"] = {"generated": result.generated, "text": result.text}
            text = json.dumps(payload, indent=2) + "\n"
        elif result.generated:
            heading = "## Developer fix ticket (AI draft — verify before filing)" \
                if a.format == "markdown" else "Developer fix ticket (AI draft — verify before filing)"
            text += f"\n{heading}\n\n{result.text}\n"
        else:
            text += f"\n{result.text}\n"
    if a.output:
        open(a.output, "w", encoding="utf-8").write(text)
    else:
        sys.stdout.write(text)
    sevs = {f.severity for f in findings}
    if a.fail_on == "error" and "error" in sevs: return 1
    if a.fail_on == "warning" and sevs & {"error","warning"}: return 1
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
