"""Audits a document (e.g. a privacy policy) against a curated list of GDPR/HIPAA
compliance checkpoints, or, with --pipl, against China's PIPL. For each checkpoint, it retrieves the relevant rule(s)
from our Chroma database and asks Claude to judge whether the document
adequately addresses that obligation, citing the exact rule it relied on.

With --verify, each finding is then checked by a second, independent Claude
call whose only job is to try to poke holes in the first finding - catching
citations that don't say what was claimed, or statuses the document text
doesn't actually support."""

import sys
from pathlib import Path

from anthropic import Anthropic

from ask import MODEL, load_api_key
from search import get_collection, query_rulebooks

DEFAULT_DOCUMENT = "data/documents_to_check/github_privacy_policy.md"
# Generous cap - Haiku's 200K-token context comfortably fits any of our sample
# documents in full (even the largest, ~123K chars). This only kicks in as a
# safety net for unusually huge future documents, not to shrink normal ones -
# truncating real content risks reporting a false "Gap" just because the
# relevant part of the document got cut off before Claude saw it.
MAX_EXCERPT_CHARS = 150000
RULES_PER_CHECKPOINT = 3
MAX_TOKENS = 300

# Which rulebooks a checkpoint searches when it doesn't name its own "laws".
# Keeps the original GDPR/HIPAA audit unchanged now that PIPL is also in the
# database - otherwise a GitHub policy could get judged against Chinese law.
DEFAULT_LAWS = ["GDPR", "HIPAA"]

# The curated list of compliance obligations to check for. Each has a short
# "query" used to retrieve matching rules from Chroma - add more entries here
# to extend what the audit covers.
CHECKPOINTS = [
    {
        "id": "lawful_basis",
        "name": "Lawful basis / consent for processing",
        "query": "lawful basis for processing personal data, consent requirements",
    },
    {
        "id": "right_to_access",
        "name": "Right to access personal data",
        "query": "individual's right to access their personal data or medical records",
    },
    {
        "id": "right_to_erasure",
        "name": "Right to erasure / deletion",
        "query": "right to erasure, right to be forgotten, deleting personal data",
    },
    {
        "id": "data_portability",
        "name": "Right to data portability",
        "query": "right to data portability, receiving personal data in a portable format",
    },
    {
        "id": "right_to_object",
        "name": "Right to object / opt out of marketing",
        "query": "right to object to processing, opting out of direct marketing",
    },
    {
        "id": "data_retention",
        "name": "Data retention limits",
        "query": "limiting storage of personal data, data retention periods",
    },
    {
        "id": "breach_notification",
        "name": "Data breach notification",
        "query": "notifying individuals or authorities of a personal data breach",
    },
    {
        "id": "security_safeguards",
        "name": "Security safeguards",
        "query": "technical and organizational security measures to protect personal data",
    },
    {
        "id": "international_transfers",
        "name": "International data transfers",
        "query": "transferring personal data to other countries, cross-border data transfers",
    },
    {
        "id": "transparency_notice",
        "name": "Transparency / notice of privacy practices",
        "query": "informing individuals about how their personal data is collected and used",
    },
]

# Checkpoints for China's Personal Information Protection Law, used with --pipl.
# Each searches ONLY the PIPL rulebook ("laws": ["PIPL"]). They follow the
# provisions that differ most from GDPR (see the PIPL notes): cross-border
# transfers, data localisation, separate consent, sensitive data, minors,
# deceased users and automated decisions.
PIPL_CHECKPOINTS = [
    {
        "id": "pipl_cross_border_conditions",
        "name": "PIPL: conditions for sending data outside China",
        "query": "conditions for providing personal information outside China: security assessment, certification, standard contract",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_cross_border_consent",
        "name": "PIPL: notice and separate consent for cross-border transfers",
        "query": "inform individuals of the overseas recipient and obtain separate consent before providing personal information abroad",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_localisation",
        "name": "PIPL: storing personal information inside China",
        "query": "critical information infrastructure operators and large handlers must store personal information within China",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_third_party_sharing",
        "name": "PIPL: sharing data with other companies",
        "query": "providing personal information to another handler: notify recipient name, purpose and data types, obtain separate consent",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_sensitive_data",
        "name": "PIPL: sensitive personal information",
        "query": "sensitive personal information such as biometrics, medical health, financial accounts, location; separate consent",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_minors",
        "name": "PIPL: children under 14",
        "query": "personal information of minors under the age of 14, consent of parents or guardians",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_deceased",
        "name": "PIPL: data of deceased users",
        "query": "close relatives exercising rights over the personal information of a deceased person",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_lawful_basis",
        "name": "PIPL: legal grounds for processing",
        "query": "legal grounds for handling personal information: consent, contract, legal duties, emergencies",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_automated_decisions",
        "name": "PIPL: automated decisions and personalised pricing",
        "query": "automated decision-making transparency, unreasonable price differences, refusing personalised marketing",
        "laws": ["PIPL"],
    },
    {
        "id": "pipl_individual_rights",
        "name": "PIPL: access, correction and deletion rights",
        "query": "individuals' rights to access, copy, correct and delete their personal information",
        "laws": ["PIPL"],
    },
]

SYSTEM_PROMPT = """You are a compliance auditor checking whether a document (e.g. a privacy policy) \
adequately addresses one specific GDPR/HIPAA/PIPL obligation.

Rules you must follow:
- Base your judgment ONLY on the provided document text and the provided rule excerpts. Do not use \
outside knowledge of GDPR/HIPAA/PIPL beyond what is given to you.
- Do not invent gaps or compliance that isn't supported by the document text. If the document simply \
doesn't mention something, that IS a gap - but don't assume detail that isn't written.
- If this checkpoint doesn't apply to this document (e.g. a HIPAA obligation for a document that is \
clearly not about health data), answer "Not Applicable" rather than treating it as a gap.
- Respond in EXACTLY this format and nothing else:

STATUS: <Addressed | Partially Addressed | Gap | Not Applicable>
CITATION: <the exact rule citation this judgment relies on, e.g. "Art. 17 GDPR", "§ 164.524" or "Art. 38 PIPL">
EXPLANATION: <one or two plain-language sentences explaining your judgment>"""


def split_into_sections(text: str) -> list[str]:
    """Split a markdown document into sections at each heading line."""
    sections = []
    current: list[str] = []
    for line in text.splitlines():
        if line.startswith("#") and current:
            sections.append("\n".join(current).strip())
            current = [line]
        else:
            current.append(line)
    if current:
        sections.append("\n".join(current).strip())
    return [s for s in sections if s]


def build_document_excerpt(sections: list[str], max_chars: int = MAX_EXCERPT_CHARS) -> str:
    """Join sections up to a character cap, so very long documents don't blow up cost/latency."""
    excerpt = ""
    for section in sections:
        if len(excerpt) + len(section) > max_chars:
            break
        excerpt = f"{excerpt}\n\n{section}" if excerpt else section
    return excerpt.strip()


def retrieve_rules(collection, checkpoint: dict, top_k: int = RULES_PER_CHECKPOINT, rerank: bool = False) -> list[dict]:
    """Find the rule chunks most relevant to one checkpoint.

    Delegates to search.py's shared query_rulebooks() so audit.py benefits
    from the same Voyage AI re-ranking as search.py and the retrieval eval -
    set rerank=True to fetch a wider candidate pool and re-score it instead
    of taking Chroma's raw top-k.
    """
    laws = checkpoint.get("laws", DEFAULT_LAWS)
    return query_rulebooks(collection, checkpoint["query"], top_k=top_k, rerank=rerank, laws=laws)


def build_checkpoint_prompt(checkpoint: dict, rule_chunks: list[dict], document_excerpt: str) -> str:
    rules_block = "\n\n".join(f"[{c['law']} - {c['citation']}]\n{c['text']}" for c in rule_chunks)
    return (
        f"Compliance checkpoint: {checkpoint['name']}\n\n"
        f"Relevant rule excerpts:\n\n{rules_block}\n\n"
        f"Document text to audit:\n\n{document_excerpt}"
    )


def parse_checkpoint_response(text: str) -> dict:
    """Pull the STATUS/CITATION/EXPLANATION lines out of Claude's reply."""
    status, citation, explanation = "Unparsed", "", text.strip()
    for line in text.splitlines():
        if line.startswith("STATUS:"):
            status = line.split(":", 1)[1].strip()
        elif line.startswith("CITATION:"):
            citation = line.split(":", 1)[1].strip()
        elif line.startswith("EXPLANATION:"):
            explanation = line.split(":", 1)[1].strip()
    return {"status": status, "citation": citation, "explanation": explanation}


def audit_checkpoint(client: Anthropic, checkpoint: dict, rule_chunks: list[dict], document_excerpt: str) -> dict:
    """Ask Claude to judge the document against one checkpoint, given the already-retrieved rules."""
    prompt = build_checkpoint_prompt(checkpoint, rule_chunks, document_excerpt)
    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )
    answer_text = next(block.text for block in response.content if block.type == "text")
    result = parse_checkpoint_response(answer_text)
    result["checkpoint"] = checkpoint["name"]
    return result


VERIFY_SYSTEM_PROMPT = """You are an independent compliance reviewer double-checking someone else's \
finding for accuracy. Your job is to catch mistakes, not to rubber-stamp the original conclusion.

You will be given a compliance checkpoint, the rule excerpt(s) the original finding relied on, the \
document text that was audited, and the original finding (its status, cited rule, and explanation).

Independently re-examine the rule excerpts and the document text yourself, as if you were making the \
finding fresh - do not simply assume the original finding is right. Then compare your own conclusion \
to the original finding.

Mark the finding UNSUPPORTED if either is true:
- The cited rule excerpt does not actually say what the explanation claims it says.
- The document text does not actually support the stated status (e.g. the finding says "Addressed" but \
the document doesn't really cover it, or says "Gap" but the document does address it elsewhere in the \
text you were given).

Mark it QUESTIONABLE if the overall conclusion is roughly right but something is off - an imprecise or \
partially wrong citation, an overstated or understated explanation, or reasoning not fully grounded in \
the text you were given.

Otherwise mark it VERIFIED.

Respond in EXACTLY this format and nothing else:

VERDICT: <Verified | Questionable | Unsupported>
CONFIDENCE: <High | Medium | Low>
REASON: <one or two plain-language sentences explaining your verdict>"""


def build_verification_prompt(checkpoint: dict, finding: dict, rule_chunks: list[dict], document_excerpt: str) -> str:
    rules_block = "\n\n".join(f"[{c['law']} - {c['citation']}]\n{c['text']}" for c in rule_chunks)
    return (
        f"Compliance checkpoint: {checkpoint['name']}\n\n"
        f"Relevant rule excerpts:\n\n{rules_block}\n\n"
        f"Document text that was audited:\n\n{document_excerpt}\n\n"
        f"Original finding to check:\n"
        f"STATUS: {finding['status']}\n"
        f"CITATION: {finding['citation']}\n"
        f"EXPLANATION: {finding['explanation']}"
    )


def parse_verification_response(text: str) -> dict:
    """Pull the VERDICT/CONFIDENCE/REASON lines out of Claude's reply."""
    verdict, confidence, reason = "Unparsed", "", text.strip()
    for line in text.splitlines():
        if line.startswith("VERDICT:"):
            verdict = line.split(":", 1)[1].strip()
        elif line.startswith("CONFIDENCE:"):
            confidence = line.split(":", 1)[1].strip()
        elif line.startswith("REASON:"):
            reason = line.split(":", 1)[1].strip()
    return {"verdict": verdict, "confidence": confidence, "reason": reason}


# Verdicts that mean a human should take a second look before trusting the finding.
FLAGGED_VERDICTS = {"Questionable", "Unsupported"}


def verify_finding(client: Anthropic, checkpoint: dict, finding: dict, rule_chunks: list[dict], document_excerpt: str) -> dict:
    """Run a second, independent Claude call whose only job is to try to poke holes in `finding`."""
    prompt = build_verification_prompt(checkpoint, finding, rule_chunks, document_excerpt)
    response = client.messages.create(
        model=MODEL,
        max_tokens=MAX_TOKENS,
        system=VERIFY_SYSTEM_PROMPT,
        messages=[{"role": "user", "content": prompt}],
    )
    answer_text = next(block.text for block in response.content if block.type == "text")
    return parse_verification_response(answer_text)


def _audit_checkpoints(checkpoints, document_excerpt, collection, client, verify, rerank):
    """Shared per-checkpoint work: for each checkpoint, retrieve_rules() ->
    audit_checkpoint() -> (if verify) verify_finding(), yielding each finding
    the moment it's ready.

    This is the ONE place the audit loop is written. run_audit() collects
    everything this yields into a list before returning (unchanged batch
    behavior); run_audit_stream() yields straight through so a caller can
    react to each finding as it completes. Neither duplicates this logic.
    """
    for checkpoint in checkpoints:
        rule_chunks = retrieve_rules(collection, checkpoint, rerank=rerank)
        result = audit_checkpoint(client, checkpoint, rule_chunks, document_excerpt)

        if verify:
            verification = verify_finding(client, checkpoint, result, rule_chunks, document_excerpt)
            result["verification"] = verification
            result["flagged"] = verification["verdict"] in FLAGGED_VERDICTS
        else:
            result["flagged"] = False

        yield result


def _prepare_audit(document_path: str, collection, client):
    """Shared setup for run_audit() and run_audit_stream(): read/split the
    document and resolve a collection/client (building fresh ones - the
    original behavior - only if the caller didn't supply their own)."""
    text = Path(document_path).read_text(encoding="utf-8")
    sections = split_into_sections(text)
    document_excerpt = build_document_excerpt(sections)

    if collection is None:
        collection = get_collection()
    if client is None:
        client = Anthropic(api_key=load_api_key())

    return document_excerpt, collection, client


def run_audit(document_path: str, verify: bool = True, rerank: bool = False, collection=None, client=None,
              checkpoints: list[dict] | None = None) -> dict:
    """Run the complete audit workflow and return structured results (prints nothing).

    For each checkpoint: retrieve_rules() -> audit_checkpoint() -> (if verify)
    verify_finding() - the exact same functions and call order main() has always
    used, just gathered into one importable call instead of a script. This is
    what a future API layer (or any other caller) should import and use.

    `collection` and `client` are optional so a long-lived caller (e.g. a web
    server) can build them once at startup and pass them in on every call,
    instead of reconnecting to Chroma and re-authenticating with Anthropic
    per request. Leave both as None (the default) to get the original
    behavior - build a fresh collection/client for this call.
    """
    document_excerpt, collection, client = _prepare_audit(document_path, collection, client)
    checkpoints = checkpoints or CHECKPOINTS  # default: the original GDPR/HIPAA list
    findings = list(_audit_checkpoints(checkpoints, document_excerpt, collection, client, verify, rerank))
    return {"document": document_path, "findings": findings}


def run_audit_stream(document_path: str, verify: bool = True, rerank: bool = True, collection=None, client=None):
    """Generator version of run_audit(): the exact same per-checkpoint flow
    (via the shared _audit_checkpoints() helper - no audit logic is
    duplicated or altered), but YIELDS each finding as soon as that
    checkpoint is done instead of collecting them all and returning once at
    the end. Meant for a streaming caller (e.g. an SSE API endpoint) that
    wants to show findings arriving one at a time.

    `collection` and `client` work exactly as in run_audit() - pass in
    resources built once at startup to avoid rebuilding them per call.
    """
    document_excerpt, collection, client = _prepare_audit(document_path, collection, client)
    yield from _audit_checkpoints(CHECKPOINTS, document_excerpt, collection, client, verify, rerank)


# Ordered so the most actionable findings (gaps) appear first in the report.
STATUS_ORDER = ["Gap", "Partially Addressed", "Addressed", "Not Applicable"]


def build_report(document_path: str, results: list[dict], verified: bool = False) -> str:
    """Format all checkpoint results into one readable report, grouped by status.

    When `verified` is True, each result also carries a "verification" dict, and
    a summary section calling out anything flagged for human review is added
    at the top so those findings aren't buried in the full list.
    """
    lines = ["# Compliance Audit Report", "", f"Document: {document_path}", ""]

    if verified:
        flagged = [r for r in results if r["verification"]["verdict"] in FLAGGED_VERDICTS]
        lines.append(f"## Needs Human Review ({len(flagged)})")
        lines.append("")
        if flagged:
            for r in flagged:
                v = r["verification"]
                lines.append(f"- **{r['checkpoint']}** — original status: {r['status']}, "
                              f"verifier says: {v['verdict']} (confidence: {v['confidence']}) — {v['reason']}")
        else:
            lines.append("None - the verifier agreed with every finding below.")
        lines.append("")

    for status in STATUS_ORDER:
        matching = [r for r in results if r["status"] == status]
        if not matching:
            continue
        lines.append(f"## {status} ({len(matching)})")
        lines.append("")
        for r in matching:
            lines.append(f"### {r['checkpoint']}")
            lines.append(f"- Citation: {r['citation']}")
            lines.append(f"- Explanation: {r['explanation']}")
            if verified:
                v = r["verification"]
                flag = " [NEEDS HUMAN REVIEW]" if v["verdict"] in FLAGGED_VERDICTS else ""
                lines.append(f"- Verification: {v['verdict']} (confidence: {v['confidence']}){flag} — {v['reason']}")
            lines.append("")
    return "\n".join(lines)


def save_report(document_path: str, report_text: str, suffix: str = "") -> Path:
    """Save the report to reports/. `suffix` (e.g. "_pipl") keeps a PIPL audit
    from overwriting the GDPR/HIPAA report for the same document."""
    reports_dir = Path("reports")
    reports_dir.mkdir(exist_ok=True)
    out_path = reports_dir / f"{Path(document_path).stem}{suffix}_audit.md"
    out_path.write_text(report_text, encoding="utf-8")
    return out_path


def parse_args(argv: list[str]) -> tuple[str, bool, bool, bool]:
    """Pull out the --verify, --rerank and --pipl flags; whatever's left (if anything) is the document path."""
    verify = "--verify" in argv
    rerank = "--rerank" in argv
    pipl = "--pipl" in argv
    positional = [a for a in argv if a not in ("--verify", "--rerank", "--pipl")]
    doc_path = positional[0] if positional else DEFAULT_DOCUMENT
    return doc_path, verify, rerank, pipl


def main():
    doc_path, verify, rerank, pipl = parse_args(sys.argv[1:])
    checkpoints = PIPL_CHECKPOINTS if pipl else CHECKPOINTS

    # Re-derive the section/character counts for this status line only - cheap,
    # pure text processing (no API calls), so it can't drift from what
    # run_audit() computes internally from the same file.
    print(f"Step 1/4: Reading and splitting {doc_path}...")
    text = Path(doc_path).read_text(encoding="utf-8")
    sections = split_into_sections(text)
    document_excerpt = build_document_excerpt(sections)
    print(f"  Document has {len(sections)} sections; using {len(document_excerpt)} characters for judgment.")

    print("\nStep 2/4: Loading local embedding model and connecting to Chroma...")
    print("\nStep 3/4: Loading Anthropic client...")

    verify_note = " (with independent verification)" if verify else ""
    rerank_note = " (using re-ranked retrieval)" if rerank else ""
    law_note = " against China's PIPL" if pipl else ""
    print(f"\nStep 4/4: Checking {len(checkpoints)} compliance checkpoints{law_note}{verify_note}{rerank_note}...")

    audit_result = run_audit(doc_path, verify=verify, rerank=rerank, checkpoints=checkpoints)
    results = audit_result["findings"]

    for i, result in enumerate(results, start=1):
        print(f"  [{i}/{len(checkpoints)}] {result['checkpoint']}...")
        print(f"      -> {result['status']}")
        if verify:
            verification = result["verification"]
            flag = " [NEEDS HUMAN REVIEW]" if result["flagged"] else ""
            print(f"      -> verifier: {verification['verdict']}{flag}")

    print()
    report_text = build_report(doc_path, results, verified=verify)
    print(report_text)

    report_path = save_report(doc_path, report_text, suffix="_pipl" if pipl else "")
    print(f"\nFull report also saved to: {report_path}")


if __name__ == "__main__":
    main()
