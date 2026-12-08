# affiliatewise

A dashboard for Readwise's affiliate programme: who the affiliates are, what
deal each one is on, what we've paid them, what we owe this quarter — and the
machinery to invoice them and draft the payout emails.

It replaces a quarterly spreadsheet plus `~/affiliate-emails/`, a script that
generated invoices and emails from two CSVs.

## Stack

- **Flask** + **Flask-SQLAlchemy**, served by **gunicorn** on port 5000
- **SQLite**, stored in `data/` (mounted by contextone as a persistent volume)
- Deployed on **contextone** via `Dockerfile`, defined in `.contextone/infra/app.yml`

Locally the app runs on **5001** — on macOS the AirPlay Receiver answers 5000
with a 403.

```
./venv/bin/python app.py                        # http://localhost:5001
./venv/bin/python -m unittest discover -s tests # 81 tests, no network
```

## Layout

| path | purpose |
|---|---|
| `app.py` | Flask app, routes, DB wiring |
| `models.py` | SQLAlchemy models (`db` lives here) |
| `money.py` | parsing and formatting the sheet's money cells |
| `deals.py` | what each deal term means; balances, payability, W-9 rule |
| `importer.py` | the quarterly summary report -> affiliates + statements |
| `outreach.py` | Erin's three payout emails, rendered from the figures |
| `invoices.py` | invoice numbering and the fields an invoice prints |
| `auth.py` | the shared-password gate |
| `datasync.py` | token-guarded endpoint for uploading the database |
| `invoice_template.docx` | Erin's own invoice layout (placeholders only) |
| `tools/import_payouts.py` | payment details CSV -> `PayoutDetails` |
| `tools/generate_invoices.py` | invoice PDFs into `data/invoices/` (local only) |
| `tools/draft_emails.py` | renders the emails; Superhuman makes the drafts |
| `tools/push_data.py` | send the local database to the server |
| `templates/`, `static/` | Jinja templates and CSS |
| `tests/` | run with the venv python; no network, no credentials |
| `data/` | SQLite DB, invoices — gitignored, persistent in production |

## Real data, and why none of it is in this repo

**This repository has to be public to be deployable** (contextone's workspace
git fetch is unauthenticated), so no real affiliate data goes in it: no names,
no addresses, no revenue figures tied to a person. `data/` is gitignored,
the source CSVs live outside the repo, and tests use invented names with
`example.com` addresses and the published routing number 021000021.

That applies to fixtures, docstrings, comments, docs and commit messages
alike. Real names were written into docstrings once while this was being
built and were scrubbed before the first commit — refer to affiliates by id
or by what makes them interesting ("the netted pair"), never by name.

Currently loaded (locally only): **Q3 2026, as of Sep 30 2026** — 175
affiliates from the summary report, 32 with payment details from the payout
CSV, 3 flagged as raising their own invoices. Aggregates: $2,145,002 lifetime
revenue, $406,695 earned, $365,510 paid to date, $46,851 in positive balances.

## The quarterly spreadsheet, and the five things about it that look like bugs

`importer.py` is `plan()` then `apply()`, never one without the other; the CLI
dry-runs unless given `--apply`. Columns match on **aliases**, matching is on
**lowercased email**, a **blank cell never overwrites**, unresolvable rows are
**held with the row number the sheet itself shows**, and the whole file
commits in one transaction. Then:

1. **"Paid to Date" of `-` means nothing has been paid**, not "unknown". The
   sheet's own Total Owed column proves it row by row, and every row is
   checked against that column — a disagreement is reported, never corrected.
   This is the one column where a blank reads as zero. Everywhere else a
   blank stays `None` and shows as an em dash; totals skip it.
2. **A name ending in `*` marks a netting group**: two affiliates sharing one
   company, combined and paid once. Within the group, the row carrying a
   Total Owed figure is the one we pay and the rows showing a dash are netted
   into it. That is derived from the figures, not from the footnote's prose,
   and any other shape is held. One such pair exists in Q3 2026; its carrier
   is therefore the one row where our computed balance legitimately differs
   from the sheet's.
3. **Everything past "Total Paid All Time" is ignored.** Those trailing
   columns are the sheet's own prior-quarter reconciliation area, their
   headers don't line up with their values, and the email that appears there
   belongs to a different row. Reading them would silently mis-attribute data.
4. **Small total differences are rounding.** The sheet displays whole dollars
   but totals unrounded values, so our sum of its rounded rows drifts by a few
   dollars. The importer allows `3 x $0.50 x sqrt(rows)` before calling a
   difference real.
5. **A W-9/W-8 is needed when `paid to date + this payout` crosses $2,000**,
   not when past payouts alone do — the form has to be in hand before the
   money crosses the line. That rule reproduces the sheet's "Need W9/W8?"
   column on all 175 rows; testing payouts alone gets one row wrong.

### The $100 minimum, and the $102 that still doesn't reconcile

**`deals.MINIMUM_PAYOUT_CENTS` is $100** (Erin, 2026-12-08). A positive
balance below it is held and carries into the next quarter, the same way a
negative one does — held, not written off. Without it the quarter raises a
payment for every positive cent: 116 at Q3 2026, one of them for $4.

At Q3 2026 it leaves **23 payable affiliates, $41,335**, and holds 119
balances worth $5,516 (largest $99). The sheet's own "TOTAL TO BE PAID THIS
QUARTER" cell reads **$41,437** — still **$102** higher, and the importer
reports that as a ✗ on every run. Leave it reporting.

Three things were ruled out, so don't re-chase them:

- **Not a held row.** All 175 rows import; nothing is held on this sheet.
- **Not the netted pair.** The netted row's combined balance is negative on
  both readings, so it is outside "to be paid" either way. (The importer
  names the pair from the sheet at run time; it is not written down here.)
- **Not rounding.** Every other total on the sheet is a few dollars *lower*
  than the sum of its own rows ($2, $11, $3, $3). This one is $102 *higher* —
  the opposite direction, and an order of magnitude bigger.

No affiliate has a balance of $102, and the sheet has a clean gap between $99
and $120, so any threshold from $100 to $120 produces the same 23 rows. The
likeliest reading is that the cell is stale or hand-entered. If a later
quarter shows the same kind of small excess, start here.

## Data model

One `Affiliate` holds what doesn't change between quarters — who they are,
their deal, how they're paid. One `Statement` holds a quarter's figures, and
is never rewritten by a later quarter; that history is the audit trail.
Money is **integer cents** throughout. An unknown figure is `None` and stays
`None` — `sum_known` skips it rather than counting it as zero.

- `Quarter.to_be_paid_cents` counts **positive balances only, after netting**.
  An overpaid affiliate carries the negative forward rather than refunding,
  so this is legitimately larger than the net of all balances.
- `Affiliate.payable_cents` is `None` for a netted-away affiliate — they are
  paid on the other row, never directly. `blockers` says so in words.
- Adding a model: define it in `models.py`; `db.create_all()` picks up new
  tables on boot. There are no migrations — to change an existing column, add
  Alembic rather than editing the SQLite file by hand.

## Payment details

`PayoutDetails` is its own table, one row per affiliate, so adding it needed
no migration. `bank_details` is **free text** because that is how it arrives
and how the invoice prints it — an IBAN and SWIFT for one, account and
routing for another, a PayPal address for a third. Parsing it into columns
would lose what people actually sent.

**Full numbers are stored in plain text**, matching the decision already taken
for creatorwise: the database sits behind one shared password. So, always:

- Never put real payment details in the repo — tests, fixtures, docs, commits.
- Never log, export, print or email them. The dashboard shows
  `masked_bank_details` (every digit run of 5+ reduced to its last four); the
  full value appears only in the edit form and on a generated invoice.
  `tools/import_payouts.py` masks its preview for the same reason.
- **Claude never types an affiliate's bank numbers in.** Erin does, in the
  form, or by running `tools/import_payouts.py` over her own CSV.
- The form posts with a per-session CSRF token (`csrf_token()`).
- This is the one thing edited **on the live site** as well as on the Mac, so
  `push_data.py` reads `/api/data/payout-details` first and merges any row the
  server has more recently (`updated_at`). If it can't read them, it refuses
  to upload rather than risk losing an edit.

## Invoices

Numbers are **per affiliate**, not global — the payout sheet tracks a "Last
Invoice #" against each person, running from 1. `tools/generate_invoices.py`
fills Erin's own Word template with python-docx and converts it with
LibreOffice, so the invoices look exactly like the ones she has been sending.

- Output goes to `data/invoices/<quarter>/` — gitignored, and **never synced**:
  `push_data.py` sends the database only.
- `requirements-invoices.txt`, not `requirements.txt`. The web app never
  renders an invoice; this is local-only tooling.
- The template prints `${Total Owed}.00`, so the amount must be whole dollars.
  An amount with cents raises rather than printing the wrong number.
- `invoices.can_issue` gates it: a positive balance, details on file, no
  outstanding W-9/W-8, not netted away, and not a self-invoicer. Everyone
  else is reported with the reason, never skipped silently.
- **Nothing prints an invoice's contents**, in the terminal or in a log.

## The four affiliate emails

`outreach.py` holds Erin's wording, given verbatim on 2026-12-08, with the
figures parameterised. `Affiliate.email_kind` picks one of the first three:

| kind | when | the ask |
|---|---|---|
| `have_payment_details` | details on file | confirm the attached invoice |
| `need_payment_details` | no details | send bank details (6 lines, no bullets) |
| `generates_own_invoice` | they raise their own | send us an invoice for $X |

`outreach.thanks()` is the fourth: the reply once the details arrive, with
their invoice attached, CC `FINANCE_CC` — meghan@readwise.io,
**eric@undeferred.io** (not readwise.io) and readwise@bill.com. A PayPal
payee's copy says "processed for you **via PayPal** ASAP"; a bank payee's
says it unqualified. `PayoutDetails.is_paypal` decides, by searching the free
text case-insensitively — the Q3 file spells it `PAYPAL:`, `Paypal:` and
`PayPal:`, and one row is a paypal.me link rather than an address.

Subjects: `Readwise Q3 affiliate payout` for the quarterly three, except a
first-time payee needing details, who gets `Your first Readwise affiliate
payment`.

- A self-invoicer gets their email **whether or not** we hold their details —
  we're asking for a document, not confirming ours.
- The greeting differs: "hope everything is going well in your world :)" for
  everyone except a first-time payee being asked for details, who gets "this
  is Erin here at Readwise!".
- **"Your first Readwise affiliate payment" is only true for a first-timer.**
  Three of the ten who needed details at Q3 2026 had been paid before (one
  $1,579), because earlier quarters ran outside this tool. `_first_payment`
  splits them: template 3's ask, templates 1-2's framing, including the
  deduction sentence and the "$100 threshold" line left out. Don't collapse
  this back into one template.
- The deduction sentence appears **only** when they've been paid before; for
  a first-time payee the earnings figure already is the balance.
- **"for the first {X} years" in her template is a fill-in-by-hand
  placeholder**, not something to render literally — a lifetime deal has no
  number of years. `deals.phrase` reproduces what she actually sent: "for the
  lifetime of the user", "for the first year", "for the first two years". An
  unrecorded term **refuses to render** rather than writing a sentence with a
  hole in it, as does any missing figure.
- **No payment details ever go in an email body** — not in the quarterly
  three and not in the thank-you reply, which is the easiest place to leak
  them because it is sent the moment they arrive. Tests cover both.
- "happy holidays!" in the thank-you reply is Erin's wording and is seasonal;
  it will want changing in the new year.

Drafting is the same split creatorwise uses: `tools/draft_emails.py drafts`
emits JSON, and a Claude session with the Superhuman connector calls
`create_or_update_draft`. `draft_emails.py upload` POSTs an invoice's bytes
straight from disk, so they never pass through the model — then confirm with
`get_draft` that the attachment arrived. **Drafts, never sends.**

## More than one address

`Affiliate.email` is the single unique primary and what every import keys
on. Some affiliates also write from a second address, so the extras live in
`affiliate_emails` (`models.AffiliateEmail`) and `Affiliate.find_by_address`
reads both — the primary wins outright, and a secondary resolves only when
exactly one affiliate holds it. Two would be an ambiguity, and guessing
which to credit is how money reaches the wrong account.

`tools/affiliate_emails.py add --affiliate PRIMARY --address NEW` records
one (dry run unless `--apply`). An address already held by a different
affiliate is refused, not moved: that is a conflict for a person to settle.
`payment_replies.py record` takes any of an affiliate's addresses, which is
the point — the first second address arrived on an invoice sent from it.
Adding a third is a row, not a migration.

The profile page lists the extras under the primary.

## Two names on an invoice

**The name on someone's bank account is often not the name we call them**
(Erin, 2026-12-08) -- a legal form, a company, a different word order, all
capitals. 12 of the 36 affiliates with details on file have a payee that
differs from their display name. So `PayoutDetails` carries both:

- `billing_name` is the From panel: who the invoice is from, as a person
  reads it.
- `payee` is the **Pay To** line: the name the transfer is made out to. This
  is the one the bank has to recognise.

`payment_replies.record` sets `payee` from a reply or invoice **only when it
is empty**, so the account name is captured the moment the details arrive
and is never overwritten afterwards. That is deliberate: a later edit to the
display name must not move the name money is sent to.

`{Payee}` falls back to `billing_name`, then the record's name. **Don't rely
on the fallback.** It is right only while `billing_name` still holds the
account name, which is true when it came from an invoice and false the
moment somebody tidies it for display -- exactly the edit Erin asked for on
one invoice's From panel. Before changing a `billing_name`, check `payee` is
set; if it isn't, the Pay To line is about to change with it.

One Q3 invoice has no `payee` and so relies on the fallback today.

## Masking a preview

`payment_replies.mask` exists so a person can check what was captured
without the value being printed in full. It once masked only a contiguous
run of five or more digits, which is every US account number — and **the
first European invoice printed its IBAN in full**, because an IBAN is
written in groups of four. It now also masks digits that add up to eight or
more across groups separated by spaces or hyphens.

Six digits or fewer in groups stay readable on purpose: that is a sort code
or a quarter label, not an account. A SWIFT/BIC has too few digits to match,
which is right — it names a bank branch and Erin checks the details against
it.

Two things this does not make safe. **Never print an invoice's text past the
billing block**: reading one with `tools/pdf_text` and cutting on a line
starting `Readwise.io` failed where PDFKit merged that text with the
adjacent column, and the output ran into the bank details. And **never put a
real number in a test or a docstring** — the examples here are invented. A
guard stopped a real IBAN going into a test file in this public repo.

PDF extraction also brings noise: one invoice's SWIFT line arrived with a
closing bracket that had no opening one. Check the preview before `--apply`.

## How an invoice prints an address

Erin's layout (2026-12-08): the street, then the suite or apartment on a line
of its own if there is one, then city, state and ZIP together on the next
line, then the phone. `invoices.address_lines` does it, and the Word filler
already turns a newline into a line break, so `{Address}` just carries them.

**Only a US address is rearranged.** Of the 28 addresses on file, 18 are
already written on several lines and 13 are not US at all — Taiwan, the
Netherlands, Brazil, Ukraine, Hong Kong, the UK, Switzerland, Canada — and
none of those has a street / unit / city-state-ZIP shape to be rearranged
into. Anything unrecognised is returned exactly as stored. That is the same
rule the payment-details parser uses: recognise it or leave it alone, never
guess, because a mangled address goes on an invoice.

What makes a match unmistakable:

- The state must be in `US_STATES`. Without that check `Example Kong, 99077`
  and `Example-AL. 57035-320` both look like a state and a ZIP.
- The state may be followed by a comma but **never a full stop** — the stop
  after `AL.` is what marks it as a Brazilian state rather than Alabama.
- It is read **backwards from the state and ZIP**, because the city is the
  only part whose length can't be guessed from the left. A non-greedy match
  from the front turns `1 Example Blvd.  Springfield, IL 62701` into a
  street of `1`.
- The city is what follows the last comma, or a run of two or more spaces;
  with neither, the line is the city on its own, which is what makes
  `Springfield IL, 62701` on its own line come out as `Springfield, IL
  62701`.

**Punctuation at the end of a stored line is kept** (Erin, 2026-12-08). She
dictates a From panel and expects it printed as she wrote it, trailing comma
included. Commas are still rewritten *inside* a line the US rule rebuilds,
where they are separators being read rather than punctuation being printed —
so `Springfield IL, 62701` still becomes `Springfield, IL 62701`, and the
comma before a unit on the same line is still consumed. Five addresses on
file end a line with a comma.

A line too long for the column is broken at its commas (`_wrap_at_commas`,
Erin, 2026-12-08), packed greedily to `ADDRESS_WIDTH`. Two Taiwanese
addresses are stored on one line and used to wrap wherever the text ran
out — mid-township in one. At commas they come out as street, then district
and city, then country. This moves line breaks only: a test asserts every
comma-separated part keeps its place, and across the 28 addresses on file
the only word-level change is the ZIP+4 join. A line with no comma is left
whole, since any break would be invented.

The template writes some labels itself, so a blank value would leave the
label bare. `generate_invoices.DROP_LINE_IF_EMPTY` names the placeholders
whose whole paragraph is removed when there is no value -- today just
`{Phone}`, which four of the twelve Q3 invoices have none of (Erin,
2026-12-08). `{Address}` is deliberately not one: it shares its block with
the billing name, so dropping it would take the name with it.

**Never print an invoice's text past the billing block.** Checking the
address layout with `tools/pdf_text`, a cut on a line starting
`Readwise.io` failed on two invoices where PDFKit merged that text with the
adjacent column, and the output ran on into the bank details. Digits were
masked, but bank names and a BIC reached the transcript. Cut on the
`Description:` row or read only the lines you need, and never grep an
invoice for anything but a label's presence.

Two affiliates on file have **no address at all**, so their invoices print an
empty block. `can_issue` only requires a billing name and bank details.
Their Q3 drafts are held at Erin's word (2026-12-08) rather than sent with
an empty block; nothing is recorded against them, so a later run drafts
them again once an address arrives.

## Payment details by email

Affiliates reply to the payout email with their banking information.
`tools/payment_replies.py` turns one of those replies into their details,
their invoice and Erin's thank-you draft:

    awaiting   who has been emailed and still owes details (the worklist)
    record     one reply on stdin -> PayoutDetails (+ their invoice)
    thanks     the reply drafts, as JSON for the Superhuman connector

A Claude desktop scheduled task, `affiliatewise-payments` (09:00 daily,
prompt in `~/.claude/scheduled-tasks/affiliatewise-payments/`), finds the
replies in Superhuman, pipes each body in, and drafts the thank-you in the
affiliate's own thread with the invoice attached. **Drafts, never sends.**
Saved in Auto mode.

- **The banking block is stored verbatim, never parsed into columns.** The
  32 rows on file arrive in 29 shapes: "Account #", "Account Number",
  "Account:", IBAN and BIC, a UK sort code, a Hong Kong branch code, an
  intermediary bank, three spellings of PayPal and one paypal.me link.
  Splitting those into fields would eventually put a BIC where a routing
  number goes. The invoice prints the block as it came.
- **A reply with no recognisable banking block is held, not guessed at.**
  "Thanks, will send Monday" writes nothing. So does "I don't use PayPal" —
  the PayPal fallback needs an actual address or paypal.me link after it.
- PayPal often arrives mid-sentence rather than as a labelled block
  ("Easiest is PayPal: …"), so it has its own fallback. 8 of the 32 are
  PayPal.
- The quoted original is stripped first. Without that, our own ask — which
  lists "Bank Name", "Account #", "Routing #" as bare labels — would be read
  back as the answer. There is a test for exactly that.
- Processed message ids live in `data/payment-replies.json`, beside the
  database, so a reply is never recorded twice.
- `thanks` with no `--only` covers **only affiliates whose details arrived by
  reply**, not everyone who has details on file. Without that scope it drafts
  "thanks for sending!" to the eleven whose details came from the Q3
  spreadsheet and who have sent nothing.

Details also arrive two other ways, and both go through the same recorder:

- **Pasted into chat by Erin.** She supplies them, the tool stores them, and
  the masked preview is checked against her paste.
- **On an invoice PDF.** `tools/pdf_text.swift` (built to `tools/pdf_text`,
  PDFKit with Vision for a scanned page) writes the text to stdout so it can
  be piped straight in: the bank numbers go down a pipe into the database and
  only the masked preview is ever printed.

Three things that path taught us (2026-12-08), each now covered by a test:

- **`--not-a-reply` exists because an invoice says "From:".** That is exactly
  where a quoted original starts in an email, so `strip_quoted` cut the text
  above the bank block and the whole invoice parsed as nothing. The guard is
  load-bearing for email -- our own ask lists "Bank Name", "Account #" and
  "Routing #" as bare labels -- so it is switched off per source, never
  weakened.
- **The identity fields are looked for across the whole reply.** Erin's ask
  lists name, address and phone first, but one reply put the numbers at the
  top and those underneath. Reading them only above the block left
  `billing_name` blank, which is one field short of `is_complete` and so of
  an invoice.
- **An invoice is a PDF *and* a row.** `draft_emails.py` looks an invoice up
  in the database, not on disk. `_make_invoice` wrote only the file, so the
  PDF was orphaned: every affiliate whose details arrived by reply would have
  been held with "no invoice has been generated yet" while the file sat right
  there. It now takes a number, passes it into the document, writes the
  `Invoice` row and advances `last_invoice_number`, exactly as
  `generate_invoices.py` does.

An invoice's payee label ("Pay To:") is read as the billing name, because
that is what it is -- who the money goes to, which on a company's invoice is
the company rather than the affiliate's own name. An address in a layout we
have not seen before is left for Erin rather than guessed at from one sample.

**Erin chose on 2026-12-08 to have this job read replies through the
Superhuman MCP**, against the advice given at the time. That means account
numbers and IBANs pass through the model and into the run's transcript, and
the model retypes them into the `record` pipe — a transcription risk as well
as an exposure one. The mitigations, all of which matter:

- `record` prints a masked preview and the task's report carries it, so Erin
  can check the transcription against the original in her inbox.
- The affiliate is asked to confirm the details on the invoice before
  anything is paid, which is a second human check by the one person who
  knows the right answer.
- The task is forbidden to write any number into its report, a draft, a
  filename or any other tool call.

If that trade is ever revisited, the alternative is a script with its own
Gmail credentials fetching the bodies directly, which keeps the digits out of
the model entirely; it needs a Google Cloud OAuth client only Erin can make.

## Getting the data onto the server

`data/` is gitignored, so a deploy carries code and an empty volume.
`tools/push_data.py` copies the database through `datasync.py`, never through
GitHub. `SYNC_TOKEN` guards `/api/data/*` (503 when unset); `SYNC_URL` is the
site's address. The tool refuses to send the token over plain http except to
localhost — don't add a flag to skip that. A replacement database must pass
`integrity_check` and contain the affiliatewise tables, and is copied in with
SQLite's backup API so the other gunicorn worker's open handle stays valid.

Re-run it after anything changes local data.

## Deployed

Live at **https://affiliatewise.infra.contextone.dev** since 2026-12-08.

- contextone project `affiliatewise`, subdomain `affiliatewise`, **instance id
  456** — that id is what `contextone infra logs --id 456 --service app`
  wants.
- Repo: `erinmuur/affiliatewise`, **public** (gotcha 2 below). `data/` is
  gitignored, so a deploy carries code and an empty volume; the data goes up
  separately with `tools/push_data.py --apply`.
- Account-wide env vars: `AFFILIATEWISE_PASSWORD`,
  `AFFILIATEWISE_SECRET_KEY`, `AFFILIATEWISE_SYNC_TOKEN`. The sync token has
  to match the local `.env` — push_data.py authenticates with it.
- The subdomain has its own certificate (issued 2026-12-08, renews Mar 2027)
  and http redirects to https. If a certificate ever shows another app's name,
  check whether the platform is issuing at all before redeploying, and never
  `destroy` the instance to fix it.
- `contextone` needs a login first (`contextone login`, OAuth in the browser);
  without it `env` and `deploy` fail with "cannot read credentials.json".

Redeploy in place:

```
git push && contextone repo sync --project affiliatewise --ref main --commit $(git rev-parse HEAD)
contextone infra deploy --file .contextone/infra/app.yml --project affiliatewise --subdomain affiliatewise --ref main --commit $(git rev-parse HEAD)
./venv/bin/python tools/push_data.py --apply
```

## Deploy gotchas

Inherited from creatorwise, where each of these cost a day:

1. **Contextone clones from GitHub, not from your machine.** Always
   `git push` first, then sync the remote workspace to your commit:
   `contextone repo sync --project affiliatewise --ref main --commit $(git rev-parse HEAD)`
2. **This repo must stay PUBLIC to be deployable.** Contextone's workspace git
   fetch is unauthenticated; granting the GitHub App access is NOT the fix.
3. **Docker layer caching** can serve old code after a successful deploy. Bump
   `ARG BUILD_ID` in the `Dockerfile` to force a rebuild.
4. **Never destroy a deployed instance** to fix it — the SQLite volume and SSL
   certs are lost, and repeated recreates hit Let's Encrypt rate limits.
   Redeploy in place.
5. Deploy reports `status: degraded` / `unknown` even on a healthy instance.
   Check `/healthz` and the logs instead.
6. `contextone env` has **no `--project` flag** — variables are account-wide,
   which is why this app's are prefixed `AFFILIATEWISE_`.

## Design

The UI follows the **Bookwise** design system (Erin's call, 2026-12-08) —
`/readwise-frontend:design-system bookwise`. Read `bookwise/DESIGN.md` and
`bookwise/tokens.md` before changing anything visual.

- **Every colour is a semantic token**, declared once in `:root` at the top of
  `static/app.css` with a `prefers-color-scheme: dark` block beside it. No hex
  appears below that block — there's a grep for it in the file's header
  comment. Dark mode is mandatory, not a nicety: check both before calling any
  UI work done.
- **Shadow or border, never both.** Every Bookwise shadow tier carries its own
  1px ring, so panels here are flat with `component/panel/border`.
- **One accent per surface.** Orange is for links and the single primary
  action. Money is emphasised with weight, never colour — otherwise a table
  carries orange, emerald and yellow at once. Don't "improve" the owed column
  by making it green.
- **Only the web type ladder: 10, 11, 12, 14, 16, 20px.** Any other size is a
  violation. This is why the figure tiles top out at 20px — the web ladder has
  no display size, unlike the mobile one.
- Cards 20px radius, buttons and single-line inputs 48px pills, textareas
  20px. Plus Jakarta Sans, loaded from Google Fonts with a system fallback.
- **Never say "we" in UI copy.** This does *not* apply to the payout emails in
  `outreach.py` — those are Erin's words to affiliates, reproduced verbatim,
  and must not be rewritten to satisfy a UI rule.

Three places the system didn't cover, decided here and worth raising if it
grows: `feedback/warning` is defined as a colour against the page, not against
`feedback/warning-surface`, so a yellow-on-yellow badge is unreadable — the
blocker tags put the warning colour on the edge and keep `text/primary` for
the text. `component/button/neutral/subtle/text` gives `#7b7a79` for both
modes but refs `text/secondary`, whose dark value is `#878684`; the ref wins.
And monospace isn't in the Bookwise stack at all, so it's kept for literal
identifiers (`code`) only, never for prose.

## Conventions

- Keep `db` defined in `models.py` and import it into `app.py` — not the
  reverse, which creates a circular import.
- `DATABASE_URL` is unset locally (falls back to `data/affiliatewise.db`) and
  set to `sqlite:////app/data/affiliatewise.db` in production. Don't hardcode
  either path.
- Secrets never go in the repo. Add them as contextone env vars and reference
  them as `${ENV.KEY}` in the infra file.
- Validate infra changes with
  `contextone infra validate --file .contextone/infra/app.yml` before deploying.
- `expose`, `env` and `source_mounts` are siblings of `app:` in the infra
  YAML, not nested inside it.
