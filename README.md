# Conforma

**Supplier invoices checked on your own computer before their TVA goes into the G50.**

Every month an Algerian company deducts the TVA of its supplier invoices in the G50 return.
That TVA is only safe to deduct when the invoice is right: the supplier is identifiable (15-digit NIF,
NIS, RC), the supplier is one the company actually buys from, and HT + TVA = TTC at 19 % or 9 %.
Today an accountant re-types and checks each invoice by hand, and a wrong one is found months later
in a tax audit.

Conforma reads each invoice **on the company's own machine**, checks it against these rules and the
company's own vendor list and open purchase orders, approves the clean ones automatically and sends
the others to a person with the problem highlighted on the page.

**The number it moves: TVA held back before the G50.** The statistics page shows the TVA on invoices
that arrived with a NIF, RC, supplier or TVA problem, out of all TVA read. In the validation test
below, it held back **456 832 DA** of TVA, on all 4 problem invoices.

**Interface design (Figma):** [Conforma on Figma](https://www.figma.com/design/57VMzyyHMiyUTDShtJ2iuZ/conforma?node-id=0-1)

## How a document flows

The AI does one thing: it reads the page. Every decision after that is made by rules you can read.

| Step | What happens | AI |
|---|---|---|
| 1 Upload | File type checked from its bytes, size limit, SHA-256 fingerprint flags duplicates | no |
| 2 Pre-flight | Pages rendered; blurry scans rejected before any reading; PDF edit traces flagged; words and their positions taken from the PDF text layer, or by OCR (RapidOCR) on scans | OCR only |
| 3 Reading | **Qwen3-VL 2B** looks at the page and returns each field with the exact text it copied. That text is matched to the OCR word boxes, which gives the highlight on the page. A value that cannot be found on the page gets low confidence | **yes** |
| 4 Checks | NIF 15 digits, NIS, RC present, HT + TVA = TTC (±1 DA), TVA 19 % or 9 %, date not in the future, stamp present, supplier in the active vendor list (CSV), PO open and within its approved amount (Excel). Close matches that tie are never guessed: a person picks | no |
| 5 Routing | No errors: approved. Any error or low-confidence field: review. If a sum or format check fails, the model re-reads those fields once; the rules then decide again | re-read only |
| 6 Review and export | Split screen with the page; every edit re-checks in milliseconds; export stays locked while an error remains; JSON or CSV export; optional zero-retention deletion with signed receipts | no |

## Why AI, and why Qwen3-VL 2B

**Why AI at all.** Plain OCR returns words, not meaning: it cannot tell which of five amounts is the
TTC, which NIF belongs to the supplier and which to the client, or whether a stamp is on the page.
Text rules can do it, but only for a layout someone wrote patterns for. The validation test measures
this directly (next section): rules written for 5 known layouts against the same 10 documents, some
in layouts the rules have never seen.

**Why a vision-language model, not a cloud API.** Invoices carry supplier tax identifiers, prices
and bank details. Sending them to a foreign cloud service is a cross-border data transfer. The model
therefore runs in Ollama on the same machine, and the code refuses any non-local address or `:cloud`
model (`backend/app/ollama_adapter.py`).

**Why Qwen3-VL.**

* It reads documents: printed and scanned text, tables, and visual marks such as stamps, in French,
  English and Arabic (Qwen3-VL's OCR covers 32 languages).
* It returns strict JSON through Ollama's structured outputs, so every field comes back with the
  quote it was read from, which is what makes the on-page highlight and the confidence cap possible.
* Apache-2.0 licence: it can be used in a commercial product.
* The same family comes in 2B, 4B and 8B, so a client with a bigger GPU changes one line in `.env`.

**Why the 2B size.** It is the size this laptop can run: i5-1135G7, 23 GB RAM, a 2 GB MX350 GPU. The
model is 1.9 GB and needs about 65–100 s per page. On the Ollama version installed here (0.17.4) the
4B and 8B tags do not install at all.

**Why `qwen3-vl-2b-nothink`.** Ollama ships `qwen3-vl:2b` as a "thinking" build that writes a hidden
reasoning text before every answer and ignores `think=false`: about 410 s per invoice.
`scripts/ollama_nothink.sh` registers the same weights (no new download) with the plain instruct
template: same answers, about 6 times faster.

**What the test shows about it.** On the 10 test documents it read 97.2 % of all fields and 95.3 % on layouts it was never set up for. Its one wrong digit (a NIF on a photocopy, `…258690` read as `…256890`) could not be found on the page, so its confidence was capped at 50 % and the invoice went to a person anyway: the on-page check caught the AI's mistake. Its weak spot is handwritten signatures (it called 2 of 3 signed delivery notes unsigned), so signed delivery notes still go to a person. It is also slow on this laptop, about 104 s per document, so a live demo should use documents processed in advance.

## Validation test (AI results table)

10 synthetic, labelled documents in 3 queues: 4 digital invoices, 3 scanned invoices (one sharp scan,
two photocopies) and 3 delivery notes. 3 of the invoices and 1 delivery note use layouts the no-AI
rules were never written for (identifiers in the footer, a two-page invoice, a boxed delivery note).
Each document has at most one planted problem. Both readers go through the **same** rules, master data and routing.

| Measure | Rules only (no AI) | Conforma (Qwen3-VL 2B) |
|---|---|---|
| Field accuracy, all fields | 81.3 % (87/107) | **97.2 %** (104/107) |
| Fields on the 5 layouts the rules were written for | 95.3 % (61/64) | **98.4 %** (63/64) |
| Fields on new suppliers' layouts | 60.5 % (26/43) | **95.3 %** (41/43) |
| Visual checks (stamp, signature) | 61.5 % (8/13) | **84.6 %** (11/13) |
| Documents with every field right | 3/10 | **7/10** |
| Planted problems caught | 6/6 | 6/6 |
| Sent to a person when needed: recall | 100 % | 100 % |
| Sent to a person when needed: precision | 71.4 % | 62.5 % |
| Routing correct (approve / review) | 8/10 | 7/10 |
| Blocking false alarms | 9 | 6 |
| **TVA held back before the G50** | 456 832 DA (4/4 invoices) | 456 832 DA (4/4 invoices) |
| Values highlighted on the page | n/a | 91/94 |
| Median time per document | 0.1 s | 104 s |

What it shows:

* **The AI is needed for reading.** On layouts someone wrote patterns for, rules are almost as good
  (95 % against 98 %). On a new supplier's layout they drop to 60 % while the AI stays at 95 %. A
  company receives invoices from dozens of suppliers, each with its own layout; rules would need new
  patterns for every one.
* **Rules, not the AI, make the decisions, and nothing that needed a person was approved** by either
  reader (recall 100 %). Rules caught the problems partly by failing to read: they produced 9 blocking
  false alarms against 6.
* **Where the AI loses:** it routed 7 of 10 correctly against 8 for rules. Its 3 misses are all safe
  ones (sent to a person, never approved wrongly): two handwritten signatures read as missing, and a
  missing stamp answered with zero confidence. With 10 documents these numbers are indicative.

*Precision*: of the documents sent to a person, the share that really needed one. *Recall*: of the
documents that needed a person, the share that was sent.

Full report, document by document: [`eval_results/report.md`](eval_results/report.md).
All companies, identifiers and amounts are fictitious.

Reproduce (about 15 minutes, needs the app running):

```bash
python scripts/generate_eval_set.py        # 10 PDFs + answer key + vendor CSV + PO Excel in eval_data/
python scripts/baseline_rules_only.py      # no-AI reader, seconds
python scripts/evaluate_model.py           # Qwen3-VL through the real API and worker
```

## Quick start (Linux)

Needs Docker, Conda (Miniconda) and [Ollama](https://ollama.com/download).

```bash
bash scripts/setup_conda.sh     # once: Python 3.11 env "conforma", OCR models, npm packages, .env, the model (~1.9 GB)
conda activate conforma
./scripts/start.sh              # database, model check, API, worker, web app
```

Open http://localhost:3000. A queue with the Algerian invoice rule pack is created on first start.
To try it, `python scripts/generate_test_data.py` writes sample invoices plus a vendor CSV and a PO
Excel file into `sample_data/`. Stop everything with `./scripts/stop.sh`.

Tests: `cd backend && pytest` (75 tests, separate test database).

## Privacy and data

* Everything runs on the machine: PostgreSQL and Redis listen on 127.0.0.1 only; the model is reached
  on localhost only; there is no outbound call with document data.
* The vendor and PO tables are never put into a model prompt.
* Logs hold ids, statuses and timings only, never file contents, prompts or field values.
* Zero-retention queues: when a document is confirmed, its files are overwritten and deleted, its
  values are cleared from the database, and a signed deletion receipt (HMAC-SHA256) is kept in the
  audit log. A retention time (TTL) can purge documents automatically.
* All data in this repository is synthetic.

## Project layout

```
conforma/
├── docker-compose.yml          PostgreSQL 16 (pg_trgm) + Redis 7, localhost only
├── .env.example                settings (copied to .env by setup)
├── backend/app/
│   ├── ollama_adapter.py       the only place that talks to the model (local-only guard, JSON outputs)
│   ├── pipeline/               intake, preflight, extractor, rules_engine, master_data, router, export_purge
│   ├── routers/                queues, runs, datasets, stats
│   ├── presets.py              Algerian invoice and delivery note rule packs (data, editable per queue)
│   └── worker.py               Celery tasks and the retention sweep
├── backend/tests/              pytest
├── frontend/                   Next.js 15 web app
├── scripts/
│   ├── setup_conda.sh, start.sh, stop.sh, ensure_model.sh, ollama_nothink.sh
│   ├── generate_test_data.py   sample invoices + vendor CSV + PO Excel for trying the app
│   ├── generate_eval_set.py    the 10 labelled validation documents
│   ├── evaluate_model.py, baseline_rules_only.py, eval_common.py   the validation test
│   └── smoke_test.py           end-to-end check against the running app
└── eval_results/               validation report and raw results
```

## Built with

Python 3.11, FastAPI, Celery, Redis, PostgreSQL 16 + pg_trgm, SQLAlchemy, Pydantic, Ollama,
Qwen3-VL 2B (Apache-2.0), PyMuPDF, Docling + RapidOCR, OpenCV, pikepdf, rapidfuzz,
json-logic-qubit, pandas, openpyxl, reportlab, Next.js 15, React, TypeScript, Tailwind CSS,
lucide-react.

**AI tools used to build it:** Claude Code (Anthropic) was used as a coding assistant for the
backend, the scripts, the validation test and this README.
