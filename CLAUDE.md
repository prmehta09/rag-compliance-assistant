# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project overview

This is a final-year engineering project: an agentic RAG (Retrieval-Augmented Generation) assistant
that checks documents for GDPR/HIPAA compliance gaps. For each gap it finds, it shows the exact
cited rule/clause it relied on, and it runs a self-verification step afterward to catch and reduce
hallucinated citations before showing results to the user.

Tech stack: Python.

The full pipeline is in place end to end: reading the rulebooks into a searchable vector database
(`src/ingest.py`), retrieval (`src/search.py`), question-answering with citations (`src/ask.py`),
document auditing against a curated checkpoint list (`src/audit.py`), and an independent
self-verification pass on top of the audit findings (`src/audit.py --verify`). Update the sections
below as more of the project takes shape (e.g. a richer report format, a UI, more checkpoints).

## Working rules

- **Always run the test suite before declaring a task done.** If no tests exist yet for the code
  you touched, say so explicitly instead of claiming the task is verified.
- **Never commit secrets.** API keys, tokens, and credentials (e.g. for the LLM provider or vector
  store) must only ever live in a local `.env` file or equivalent, which must stay out of git
  (add it to `.gitignore`). Never hardcode them in source files, notebooks, or commit messages.
- **Keep functions small and well-commented.** Favor short, single-purpose functions. Since this is
  a learning project, add brief comments explaining non-obvious steps — especially around the
  retrieval, citation-matching, and self-verification logic, which is easy to get lost in later.
- **Explain what you're doing in simple, beginner-friendly terms as you go.** The user is building
  this as a learning project, so narrate reasoning in plain language (e.g. what a step accomplishes
  and why) rather than assuming familiarity with RAG/agentic jargon.

## Commands

Set up the virtual environment and install dependencies (only needed once, or after
`requirements.txt` changes):

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Run the ingestion pipeline (reads `data/rulebooks/gdpr/` and `data/rulebooks/hipaa/`, chunks
them, embeds them via Voyage AI's hosted embedding API (`voyage-3.5-lite`), and stores them in
`./chroma_db`):

```
venv\Scripts\python.exe src\ingest.py
```

Re-running `ingest.py` is safe — it deletes and rebuilds the collection each time instead of
duplicating chunks.

Search the rulebooks from the command line (prints the top 5 matching chunks with citation,
law, a text snippet, and a similarity score):

```
venv\Scripts\python.exe src\search.py "What are the rules about deleting someone's personal data?"
```

Or run it with no argument and it will prompt you to type a question. Add `--rerank` to re-score
a larger candidate pool with Voyage AI's hosted re-ranker before picking the final top 5 - slower
per question (a network call), but noticeably better at telling apart rules that use similar
vocabulary (see `src/search.py`'s module docstring). Requires `VOYAGE_API_KEY` in `.env`:

```
venv\Scripts\python.exe src\search.py "What are the rules about deleting someone's personal data?" --rerank
```

Ask a question and get an answer generated from the retrieved rules, with citations (requires
`ANTHROPIC_API_KEY` and `VOYAGE_API_KEY` set in a local `.env` file — see `.env.example`):

```
venv\Scripts\python.exe src\ask.py "Can a patient get a copy of their medical records?"
```

Or run it with no argument and it will prompt you to type a question.

Audit a document against a curated list of GDPR/HIPAA compliance checkpoints, printing a grouped
report and saving a copy to `reports/<document-name>_audit.md` (also requires `ANTHROPIC_API_KEY`):

```
venv\Scripts\python.exe src\audit.py data\documents_to_check\github_privacy_policy.md
```

Or run it with no argument and it defaults to auditing the GitHub sample privacy policy.

Add `--verify` to also run each finding through a second, independent Claude call that tries to
poke holes in it (catches over-stated findings, wrong citations, or claims the document/rules
don't actually support). Doubles the number of API calls. Findings flagged Questionable or
Unsupported are called out under "Needs Human Review" at the top of the report:

```
venv\Scripts\python.exe src\audit.py data\documents_to_check\github_privacy_policy.md --verify
```

Add `--pipl` to audit against China's PIPL instead (uses `PIPL_CHECKPOINTS` in `src/audit.py`,
which search only the PIPL rulebook; the report is saved as `<document>_pipl_audit.md`). Run
`scripts\fetch_pipl.py` and `src\ingest.py` first. The normal checkpoints search only GDPR and
HIPAA (`DEFAULT_LAWS`), so adding PIPL to the database doesn't change GDPR/HIPAA audits.
`query_rulebooks(..., laws=[...])` in `src/search.py` is what limits a search to some laws.

Add `--rerank` too to have `audit.py` retrieve rules using the cross-encoder re-ranked retrieval
(recommended - it's the retrieval mode we proved is more accurate):

```
venv\Scripts\python.exe src\audit.py data\documents_to_check\github_privacy_policy.md --verify --rerank
```

Evaluate retrieval quality against a hand-curated gold standard set of questions (pure retrieval,
no Claude calls - embedding/re-ranking go through Voyage AI, free at this project's scale). Runs
BOTH baseline and re-ranked retrieval and
prints a side-by-side comparison - overall Hit Rate @5 and MRR for each, plus a per-question
breakdown showing which questions were fixed, improved, worsened, or unaffected by re-ranking:

```
venv\Scripts\python.exe eval\eval_retrieval.py
```

Add `--law PIPL` (or `GDPR`/`HIPAA`) to score only that law's questions. Retrieval still searches
the whole database, so a PIPL question that pulls up a GDPR article counts as a miss.

Evaluate the self-verification feature across all 4 sample documents at once (makes real Claude
API calls - documents x checkpoints x 2 calls each; see the cost estimate printed before running
it, or ask Claude Code for a fresh one). Always uses re-ranked retrieval. Prints and saves an
aggregate report: overall Verified/Questionable/Unsupported counts, what fraction of findings got
flagged for human review, a best-effort breakdown of *why* (e.g. citation not grounded in the
retrieved evidence vs. an overstated explanation), and the same breakdown per document:

```
venv\Scripts\python.exe eval\eval_verification.py
```

Launch the web app (a friendly page for picking a sample document and either viewing its saved
audit report for free, or running a brand-new live audit with our best setup):

```
venv\Scripts\streamlit.exe run app.py
```

This opens the app in your browser (usually at `http://localhost:8501`). "View saved report" mode
is instant and free; "Run live audit" makes real Claude API calls and shows a cost estimate before
you click the button.

No test suite exists yet.

## Architecture

- `data/rulebooks/gdpr/` and `data/rulebooks/hipaa/` — the source legal text, one file per
  article (GDPR) or section (HIPAA). See each folder's `README.md` for where the text came from.
- `src/voyage_client.py` — thin wrapper around Voyage AI's REST API (called directly with
  `requests`, not the official `voyageai` SDK - that SDK pulls in `langchain-core`/`langsmith`/
  `tokenizers` as transitive dependencies, measured at ~400MB extra RAM just to import, which
  would defeat the point of moving off local models). Exposes `embed_texts()` and `rerank()`,
  both used by `ingest.py` and `search.py` below. Requires `VOYAGE_API_KEY` in `.env`. Retries
  automatically on HTTP 429 (rate limit) with backoff - unverified/no-payment-method Voyage
  accounts are throttled to 3 requests/min and 10K tokens/min, so hitting one is expected, not
  a bug; only non-429 errors propagate immediately.
- `src/ingest.py` — turns those files into a searchable vector database:
  1. Reads every rule file and strips off the header lines (title/citation/source), keeping just
     the legal text.
  2. Splits that text into overlapping chunks (~800 characters, ~150 character overlap) so long
     articles/sections are still searchable in reasonably small pieces.
  3. Embeds each chunk via Voyage AI's hosted embedding API (`voyage-3.5-lite`, `input_type=
     "document"`) - see `src/voyage_client.py`. This used to run a local `sentence-transformers`
     model instead; that moved to a hosted API specifically so the deployed process doesn't need
     `torch` in memory (a local embedding model + cross-encoder together measured well over
     Render's free-tier 512MB RAM limit).
  4. Stores the chunks, their embeddings, and metadata (`law`, `citation`, `source_file`,
     `chunk_index`) in a local Chroma database at `./chroma_db`, configured for cosine distance
     (`hnsw:space: "cosine"`) so similarity scoring is exact regardless of whether Voyage's
     vectors happen to be unit-length, so a later retrieval step can look up the best-matching
     rule and cite exactly where it came from.
- `data/rulebooks/pipl/` — China's PIPL, one file per article (`art_NN.md`), from Stanford
  DigiChina's unofficial English translation. Not committed (no reuse licence); created locally
  by `scripts/fetch_pipl.py`, which downloads the page (or reads a saved copy with `--html`) and
  splits it into articles. `ingest.py` skips any rulebook folder that doesn't exist yet.
- `./chroma_db/` — the persisted vector database. Ignored by git (regenerable by re-running
  `ingest.py`); don't hand-edit it. **Switching embedding models requires a full re-ingest** -
  vectors from different models aren't comparable, even at the same dimension.
- `src/search.py` — a manual test tool for the retrieval step: embeds a typed question via Voyage
  AI (`input_type="query"` - asymmetric from `ingest.py`'s `"document"` on purpose, matching how
  Voyage's models are trained), queries Chroma for the top 5 matching chunks, and prints each
  one's citation, law, a text snippet, and a similarity score (`1 - cosine distance`, exact given
  the cosine-space collection above). Also exposes `get_collection()` and `query_rulebooks()`,
  reused by `ask.py`, `audit.py`, and `eval/eval_retrieval.py` so every part of the project
  searches the rulebooks the same way. `query_rulebooks(..., rerank=True)` adds an optional second
  stage: instead of taking Chroma's top 5 directly, it fetches a larger pool
  (`CANDIDATE_POOL_SIZE`, 20) and re-scores each candidate via Voyage AI's hosted re-ranker
  (`rerank-2.5-lite`) before keeping the best 5. A re-ranker reads the question and a candidate
  chunk *together* and outputs one relevance score for that pair, which is slower than embedding
  search (a network call, vs. scoring each chunk independently) but much better at distinguishing
  rules with overlapping vocabulary - e.g. HIPAA's administrative/physical/technical safeguards
  sections, which our baseline eval showed getting confused for one another. Off by default; no
  behavior changes unless `--rerank` (CLI) or `rerank=True` (code) is passed.
- `src/ask.py` — the first full retrieval-plus-generation loop (the "R" and "G" of RAG): retrieves
  the top 5 matching rule chunks via `search.py`, then sends the question and those chunks to
  Claude (`claude-haiku-4-5`, loaded from `ANTHROPIC_API_KEY` in `.env` via `python-dotenv`) with a
  system prompt that restricts it to answering only from the provided rules, in plain language,
  citing the exact rule for every claim, and saying so if the rules don't contain the answer.
  Prints the answer plus the list of source citations it was given. `ask.py` itself has no
  self-verification step (that lives in `audit.py`, described below).
- `src/audit.py` — the core "audit a document" feature. For each entry in its `CHECKPOINTS` list
  (a curated, easily-extendable set of GDPR/HIPAA obligations - right to access, erasure, breach
  notification, security safeguards, etc.), it retrieves the matching rule chunks via
  `search.py`, then asks Claude to judge whether the document text addresses that obligation,
  responding in a fixed `STATUS:`/`CITATION:`/`EXPLANATION:` format that gets parsed and grouped
  into a report (Gaps shown first, since they're the most actionable). Sends the whole document
  per checkpoint (not just a keyword-matched excerpt) so judgments aren't skewed by truncation.
  Reuses `MODEL`/`load_api_key()` from `ask.py` and `get_collection()`/`query_rulebooks()` from
  `search.py` - pass `--rerank` (CLI) or `rerank=True` (to `retrieve_rules()`) to use the more
  accurate cross-encoder retrieval instead of plain embedding search.
  With `--verify`, each finding is passed - along with the same rule chunks and document text
  used to make it, but NOT the original reasoning process - to a second Claude call
  (`verify_finding()`) whose system prompt explicitly tells it to re-derive its own judgment
  independently rather than assume the first finding is correct, and to mark it Unsupported if the
  cited rule doesn't say what was claimed or the document doesn't support the stated status, or
  Questionable if something's imprecise or overstated. Verdicts are shown alongside each finding,
  and anything Questionable/Unsupported is surfaced in a "Needs Human Review" summary at the top of
  the report — this is the project's self-verification step, aimed at catching hallucinated or
  overstated findings before a human trusts them.
- `reports/` — audit reports saved by `audit.py`. Ignored by git (regenerable by re-running the
  audit); don't hand-edit it.
- `eval/gold_retrieval.json` — a hand-curated (not AI-generated) set of ~19 test questions spanning
  both GDPR and HIPAA, each with the rule citation(s) that a good retrieval system should surface.
  This is ground truth used to measure retrieval quality, not something to "fix" if scores are low -
  low scores mean the retrieval system needs improving, not the gold set.
- `eval/eval_retrieval.py` — runs each gold-set question through `search.py`'s `query_rulebooks()`
  in both modes (plain embedding retrieval, and with `--rerank`-style cross-encoder re-ranking),
  checks whether the expected citation comes back in each, and prints a side-by-side Hit Rate @5 /
  MRR comparison plus a per-question table tagging each result FIXED BY RERANK / IMPROVED RANK /
  WORSE RANK / BROKEN BY RERANK / SAME / STILL MISS. No Claude API calls - it only tests the
  Voyage embedding + re-ranking + Chroma retrieval step, not generation.
- `eval/eval_verification.py` — runs the full verified audit (`audit_checkpoint()` +
  `verify_finding()` from `audit.py`, both reused directly) across every document in
  `data/documents_to_check/`, always with `rerank=True` retrieval. Collects every finding's
  verdict across all documents and checkpoints, then reports: overall counts of
  Verified/Questionable/Unsupported and what fraction got flagged for human review; a best-effort
  keyword-based categorization of *why* flagged findings were flagged (`categorize_flag_reason()`
  buckets each into "citation not grounded in retrieved evidence" vs. "overstated/imprecise
  explanation" vs. "other" - this is a simple heuristic, not a precise classifier); and the same
  breakdown per document. Prints the summary and saves it to
  `reports/verification_eval_summary.md`. Makes real Claude API calls (unlike the other `eval/`
  script) - see the Commands section above for the cost estimate before running it.
- `app.py` — the Streamlit web UI. Two modes, chosen with a radio button: "View saved report"
  parses a previously-saved Markdown report from `reports/` back into structured data
  (`parse_audit_report()`) and displays it for free/instantly - no models loaded, no API calls;
  "Run live audit" reuses `audit.py`'s own functions directly (`retrieve_rules(..., rerank=True)`,
  `audit_checkpoint`, `verify_finding`, `build_report`, `save_report`) behind a button, so it's the
  exact same audit logic as the CLI, just driven from a click instead of `sys.argv`, and it always
  uses our best setup (re-ranked retrieval + verification). Results are cached in
  `st.session_state` (so they survive Streamlit's automatic reruns on every interaction) and the
  embedding model / Chroma connection / Anthropic client are wrapped in `@st.cache_resource` so
  they're loaded once per session, not on every rerun. Findings are shown as color-coded cards
  (🔴 Gap / 🟡 Partially Addressed / 🟢 Addressed / ⚪ Not Applicable) with a separate
  ✅/⚠️/❌ verification badge, a summary metrics row, and a "Needs Human Review" section
  highlighting anything the verifier flagged.
