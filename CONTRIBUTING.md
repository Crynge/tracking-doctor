# Contributing

- **Never attach a real HAR or server log** to an issue or PR. They contain
  cookies, tokens, and customer data. Reduce the bug to a synthetic fixture
  like `examples/` — invented ids, `example.com`, fake orders.
- New rule? It needs: severity justified in the docstring, a fix a marketer can
  act on, a test, and a README table row. Only assert platform behaviour you
  can point to in platform docs; label best-effort checks as best-effort.
- Stdlib only. `PYTHONPATH=src python3 -m unittest discover -s tests -v` green.
- Redaction is a feature with tests. If your change can print a raw param,
  prove in a test that email/phone patterns still cannot reach a report.
