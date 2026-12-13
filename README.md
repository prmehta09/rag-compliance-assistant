# Veritas — Agentic RAG Compliance Auditor

An agentic RAG (Retrieval-Augmented Generation) assistant that audits documents — privacy
policies, to start — against GDPR and HIPAA. For each compliance checkpoint it checks, it shows
the exact regulation it relied on (e.g. `Art. 33 GDPR`, `§ 164.524 HIPAA`), then runs an
independent second pass to catch and flag hallucinated or overstated findings before a human
ever sees them.

This is a final-year engineering project, built and documented as a learning project end to end.

## How it works

1. **Retrieve.** For each compliance checkpoint (e.g. "right to erasure," "breach notification"),
   the system searches a vector database of GDPR articles and HIPAA sections for the most
   relevant rule text.
2. **Judge.** The retrieved rule text and the full document being audited are sent to Claude,
   which judges the checkpoint as `Addressed`, `Partially Addressed`, `Gap`, or `Not Applicable`,
   citing the exact rule it relied on.
3. **Self-verify.** A second, independent Claude call re-derives its own judgment from the same
   evidence — without seeing the first call's reasoning — and flags the finding if the citation
   doesn't actually support the claim, or if the status is overstated. Flagged findings are
   surfaced separately as "Needs Human Review."

The full checkpoint list, prompts, and verification logic live in `src/audit.py`.

## Tech stack

- **Python** — the core pipeline (`src/`)
- **ChromaDB** — local vector store for the GDPR/HIPAA rule corpus, configured for cosine
  similarity
- **Voyage AI** — hosted embeddings (`voyage-3.5-lite`) and re-ranking (`rerank-2.5-lite`) for
  retrieval, called directly over REST (see `src/voyage_client.py`)
- **Anthropic Claude** (`claude-haiku-4-5`) — checkpoint judgment, self-verification, and
  question-answering
- **FastAPI** — HTTP API (`api.py`) exposing the audit pipeline, with streaming (SSE) audit
  progress and Markdown/PDF report downloads
- **React + Vite + TypeScript + Tailwind CSS** — frontend (`landing/`)
- **Streamlit** — an alternate, simpler local UI (`app.py`)

TODO(ritesh): confirm whether the FastAPI backend and/or the frontend are actually deployed
anywhere right now (Render/Vercel) — if so, link them here. Not asserting a live URL since I
can't verify one is current from the repo alone.

## Results

Retrieval quality is measured against a gold set in `eval/gold_retrieval.json`, comparing plain
embedding retrieval against the full re-ranked pipeline. The table below is the 19 hand-curated
GDPR/HIPAA questions, kept as the project's like-for-like benchmark. (The gold set now also holds
10 PIPL questions - see "China's PIPL" below for those numbers and for what adding PIPL did to
these ones.)

| | Hit Rate@5 | MRR |
|---|---|---|
| Baseline (embedding only) | 84.2% | 0.689 |
| Full pipeline (+ re-ranking) | 89.5% | 0.820 |

**The headline result is the embedding migration, not re-ranking.** Moving from a local
`all-MiniLM-L6-v2` model to Voyage AI's hosted `voyage-3.5-lite` lifted baseline Hit Rate@5 from
57.9% to 84.2% (+26.3pp) — the new baseline alone now beats the *old full reranked pipeline*
(78.9%). With re-ranking added on top, the full pipeline reaches 89.5% (up from 78.9%, +10.6pp
end-to-end).

Re-ranking still adds a real, consistent gain on top of that stronger baseline — +5.3pp Hit
Rate@5, +0.132 MRR — and across the gold set it never once made a result worse (0 questions
broken, 0 ranked worse; 4 improved, 1 fixed outright, 12 unchanged). Its *marginal* contribution
is smaller than it used to be, but that's because there's simply less headroom left to improve
once the base retriever is this much stronger — not a regression in what re-ranking does.

**Honesty check:** 19 questions is a small gold set. Treat these numbers as directional, not
statistically significant — a ~5pp swing is roughly one question's worth of difference.

**Known limitations** — two questions still don't retrieve the expected rule:
- *"Can a company send my personal data to a country outside the EU?"* (expects `Art. 44 GDPR`)
  retrieves adjacent international-transfer articles (46, 45, 49) instead of the general
  principle article.
- *"What administrative steps must a healthcare organization take to protect electronic health
  records?"* (expects `§ 164.308`, administrative safeguards) retrieves `§ 164.312` (technical
  safeguards) instead — a genuine confusion between two related but distinct HIPAA safeguard
  categories.

## China's PIPL (new)

Veritas can also audit a privacy policy against China's Personal Information Protection Law
(PIPL), using Stanford DigiChina's English translation. Its 10 PIPL checkpoints cover the rules
that differ most from GDPR: sending data outside China, storing data inside China, separate
consent for sharing and for sensitive data, children under 14, deceased users, legal grounds
and automated pricing. PIPL checkpoints search only the PIPL rulebook, and the original
GDPR/HIPAA checkpoints search only GDPR and HIPAA, so the two audits never mix.

```
venv\Scripts\python.exe scripts\fetch_pipl.py          # download PIPL, one file per article
venv\Scripts\python.exe src\ingest.py                  # rebuild the database with PIPL added
venv\Scripts\python.exe eval\eval_retrieval.py --law PIPL   # score the 10 PIPL questions
venv\Scripts\python.exe src\audit.py data\documents_to_check\<policy>.md --pipl --verify --rerank
```

**Limitation:** the translation is unofficial; only the Chinese text is legally binding. See
`data/rulebooks/pipl/README.md`.

### PIPL retrieval results

The 10 PIPL questions (ids 20-29), scored with `--law PIPL`:

| | Hit Rate@5 | MRR |
|---|---|---|
| Baseline (embedding only) | 100.0% | 0.950 |
| Full pipeline (+ re-ranking) | 100.0% | 0.950 |

Every PIPL question retrieves its expected article, 9 of 10 at rank 1. **Read this as a weak
result, not a triumph.** A perfect score on a brand-new subset usually means the questions are
too easy, and these were drafted alongside the checkpoints they test, so they share vocabulary
with the articles they expect ("store personal information collected in China inside China" is
close to Art. 40's own wording). Re-ranking changed nothing at all here - it had no mistakes left
to fix, which on a genuinely hard subset would not happen. These 10 questions need hardening
(paraphrasing away from the statute's wording, and adding near-miss pairs) before the number
means much.

### What adding PIPL did to the GDPR/HIPAA numbers

Adding 74 PIPL articles to the same collection gives every GDPR/HIPAA question ~74 more rules to
be confused by, so the original benchmark was re-measured on the same 19 questions:

| GDPR/HIPAA only (19 questions) | Hit Rate@5 | MRR |
|---|---|---|
| Baseline, before PIPL | 84.2% | 0.689 |
| Baseline, after PIPL | 84.2% | 0.662 |
| Re-ranked, before PIPL | 89.5% | 0.820 |
| Re-ranked, after PIPL | 89.5% | 0.803 |

**Hit Rate@5 is unchanged, exactly.** The same 17 of 19 questions are answered and the same two
fail (the `Art. 44 GDPR` and `§ 164.308` cases documented above) - no GDPR/HIPAA question that
used to be found is now lost. MRR slips by 0.017, which is one question moving from rank 1 to
rank 2: *"How long is a company allowed to keep my personal data?"*, where a PIPL retention
article now edges out the GDPR one. That is the honest cost of sharing one vector database
between three laws, and it is why the audit checkpoints filter by law (`DEFAULT_LAWS`) rather
than relying on retrieval alone to stay in the right rulebook.

The headline 29-question figures (89.7% / 0.761 baseline, 93.1% / 0.853 re-ranked) are *higher*
than the old 19-question ones, but that is an artifact of averaging in 10 easy questions - not
evidence that retrieval improved. The 19-question comparison above is the one to trust.

## Setup

```
python -m venv venv
venv\Scripts\activate
pip install -r requirements.txt
```

Create a `.env` file (see `.env.example`) with:

```
ANTHROPIC_API_KEY=your-api-key-here
VOYAGE_API_KEY=your-voyage-api-key-here
```

Build the vector database (reads `data/rulebooks/gdpr/` and `data/rulebooks/hipaa/` — 99 GDPR
articles and 149 HIPAA sections — chunks them, embeds them via Voyage AI, and stores them in
`./chroma_db`):

```
venv\Scripts\python.exe src\ingest.py
```

## Running it

**Audit a document from the command line** (recommended flags — self-verification and re-ranked
retrieval):

```
venv\Scripts\python.exe src\audit.py data\documents_to_check\github_privacy_policy.md --verify --rerank
```

**Ask a one-off question** with citations:

```
venv\Scripts\python.exe src\ask.py "Can a patient get a copy of their medical records?"
```

**Run the FastAPI backend:**

```
venv\Scripts\uvicorn.exe api:app --reload
```

**Run the React frontend** (in a second terminal):

```
cd landing
npm install
npm run dev
```

**Or run the simpler Streamlit UI instead of the API + frontend:**

```
venv\Scripts\streamlit.exe run app.py
```

Full command reference, architecture notes, and per-file explanations live in `CLAUDE.md`.

## Evaluation

```
venv\Scripts\python.exe eval\eval_retrieval.py
```

Retrieval-only, no Claude calls (see Results above for the current numbers). A second script,
`eval\eval_verification.py`, evaluates the self-verification step and makes real Claude API
calls — see `CLAUDE.md` for a cost estimate before running it.

## License

TODO(ritesh): no LICENSE file exists in this repo yet — add one (or state explicitly that this
is unlicensed/all-rights-reserved for now) before treating this as open source.
