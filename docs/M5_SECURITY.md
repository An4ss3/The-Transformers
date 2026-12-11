# M5 - Security and Adversarial Testing

Scope: a local, single-user prototype for synthetic data. Not a hardened production
service: no authentication, no multi-tenant isolation, no rate limiting beyond request size
and the Gemini attempt budget.

## Threat assumptions

- Claim files and attachments are untrusted (a claimant controls them).
- Model output is untrusted (it may be invalid, invented or manipulated by document text).
- The operator machine, `.env` and the Python environment are trusted.
- The workspace and API are reachable only from localhost.

## Measures

| Area | Measure | Code |
|---|---|---|
| Input | strict JSON (no duplicate keys, no NaN), typed contracts (ISO dates, non-negative amounts, domain enum) | `ingestion/normalizer.py`, `core/` |
| Files | containment in attachment roots; no URL fetch; size, page and pixel limits; SVG sanitizer without resource access | `ingestion/attachments.py`, `ingestion/images.py` |
| Uploads | plain names, allowed extensions, count and size limits, exclusive create, isolated temp folder deleted after use | `pipeline/uploads.py` |
| Model output | strict schemas; closed vocabularies; AI document values need a verbatim quote; invalid output produces no evidence | `agents/` |
| Provider | bounded retries; global attempt budget; explicit degraded state; never simulated substitution | `providers/`, `pipeline/coordinator.py` |
| Reasoning | BlindJudge reads only the frozen snapshot; TrustGate L1/L2/L3 on every decision | `decision/`, `trust/` |
| Publication | a decision is published only if decided, L3-validated and not hypothetical | `pipeline/models.py`, `pipeline/exports.py` |
| Secrets | `SecretStr`; output scans; repository key scan; artifacts refused if they contain local paths or the key | `core/config.py`, `scripts/m4_e2e.py`, `scripts/m5_benchmark.py` |
| UI | every dynamic text Markdown-escaped; HTML only for one static CSS block; per-session runs | `app/vc_workspace/style.py` |
| Network | Streamlit and API bound to 127.0.0.1; tests block non-loopback sockets | `.streamlit/config.toml`, `api/__main__.py` |

## Results

`results/m5/security-report.json`: 38 threats, 70 automated tests, **38/38 pass**. Areas:
input (12), AI extraction (7), reasoning integrity (10), application (9). The matrix lists
the exact test node IDs for every threat.

New M5 tests (`tests/m5/test_security_m5.py`): untrusted Markdown rendering, instructions in
document text, provider failures (unavailable, rate limit, schema invalid) without
simulated substitution, session isolation in the workspace.

## Problems found and corrected

- **Untrusted Markdown rendering (real defect).** Claim descriptions and evidence statements
  were rendered with `st.write`/`st.markdown`. A description containing
  `![x](https://host/img.png)` would have made the evaluator's browser fetch an external
  image (tracking), and links or Streamlit directives would render. Raw HTML was never
  rendered (Streamlit escapes it without `unsafe_allow_html`). Fix: `style.md()` escapes
  every dynamic string; regression test `test_untrusted_text_is_never_rendered_as_markdown`.
- **L3 route gap.** An automatic route on a contested C-02 exclusion passed L3; now rejected
  (`test_l3_rejects_automatic_contested_exclusion`).

## Residual risks

- Prompt injection: document text cannot change configuration or rules, and AI values need
  a supporting quote, but a manipulated image or document can still produce false evidence
  that is internally consistent. Not immune.
- Synthetic SVG drawings only were tested against the model; real photographs not tested.
- No authentication; anyone with access to the machine's localhost can use the API.
- In-memory runs; no audit log persistence or tamper-evident storage.
- Dependencies are pinned in `uv.lock` but not audited for vulnerabilities in M5.
