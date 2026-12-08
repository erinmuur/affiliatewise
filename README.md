# affiliatewise

Readwise's affiliate programme, as a dashboard: who our affiliates are, the
deal each is on, what they've been paid, and what we owe them this quarter.
It also stores their payment details, raises their invoices, and drafts the
quarterly payout emails.

```
python3 -m venv venv && ./venv/bin/pip install -r requirements.txt
cp .env.example .env            # then fill in a password and a secret key
./venv/bin/python app.py        # http://localhost:5001
```

Load a quarter, then the payment details:

```
./venv/bin/python importer.py "Q3 2026 - Summary_Report.csv" --apply
./venv/bin/python tools/import_payouts.py payout_details.csv --apply
```

Both dry-run unless given `--apply`.

Raise the invoices and render the emails:

```
./venv/bin/python tools/generate_invoices.py --apply
./venv/bin/python tools/draft_emails.py list
```

Tests:

```
./venv/bin/python -m unittest discover -s tests
```

No real affiliate data lives in this repository — it is public so that
contextone can deploy it. See `CLAUDE.md` for everything else, including the
five things about the source spreadsheet that look like bugs and aren't.
