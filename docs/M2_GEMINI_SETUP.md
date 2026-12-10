# M2 — Gemini setup (optional, free tier only)

VeriClaim runs fully offline without Gemini. Gemini is used only for AI-assisted document
reading (when deterministic parsing is insufficient) and for image observation.

## 1. Create a free-tier key

1. Open Google AI Studio (<https://aistudio.google.com>) with your own Google account.
2. Create an API key in a project **without billing**. The pricing page
   (<https://ai.google.dev/gemini-api/docs/pricing>) shows which models are free of charge.
   Paid-only models (for example `gemini-4-carbon` at the time of writing) must not be used.
3. Never paste the key into chat, code, issues or commits.

## 2. Local configuration

Create a local `.env` at the repository root. It is git-ignored; never commit it.

```dotenv
AI_PROVIDER=gemini
GEMINI_API_KEY=<your key>
GEMINI_MODEL=<model code available to your key>
AI_TIMEOUT_SECONDS=30
AI_MAX_RETRIES=1
```

## 3. Choosing the model

The model is **never hardcoded**. Pick a free-tier, multimodal model (text and image input)
that your key can use:

```powershell
uv run python scripts/m2_live_smoke.py --list-models --i-confirm-free-tier-and-synthetic-data
```

This lists the models supporting `generateContent` for your key. It sends no generation
request. Prefer the cheapest fast multimodal model marked "Free of charge" on the pricing
page. Model availability changes, so re-check the official pages before the demo.

## 4. Live smoke test (opt-in)

Vision only (1 request; with `AI_MAX_RETRIES=0`, exactly 1 outbound attempt):

```powershell
uv run python scripts/m2_live_smoke.py --i-confirm-free-tier-and-synthetic-data --only vision
```

`--only document` sends only the document request; the default (`both`) sends both.

Both requests:

Run it only after confirming the project is on the free tier, with no billing, and that
sending the synthetic test inputs is acceptable:

```powershell
uv run python scripts/m2_live_smoke.py --i-confirm-free-tier-and-synthetic-data
```

It sends one rasterized, label-free rendering of `data/sample-claim/damage-left-side.svg`
and one 3-line synthetic estimate text. Outbound attempts are capped at
`requests × (1 + AI_MAX_RETRIES)`. It prints
outcomes, latency, token counts and attempts used, then `LIVE GEMINI VERIFIED` or
`LIVE GEMINI NOT VERIFIED`. It is not part of `pytest`.

Full live extraction of the five official claims needs 6 image requests (3 for
CLM-DEMO-001, 1 each for CLM-SYN-001/002/003) and normally 0 document requests:

```powershell
uv run python scripts/m2_extract.py --mode live --confirm-free-tier-synthetic --max-attempts 12
```

`--max-attempts` is a hard cap on outbound HTTP attempts, retries included.

## 5. Privacy

* Only synthetic project data may be sent. Free-tier content may be used by Google to improve
  its products (see the pricing page). Never send real customer data.
* Only the single attachment being analysed is sent, plus fixed instructions. No credentials,
  file paths, other documents or repository content are sent.

## 6. Rate limits and quota protection

* Limits are per project (RPM, TPM, RPD; RPD resets at midnight Pacific time:
  <https://ai.google.dev/gemini-api/docs/rate-limits>).
* SDK retries are disabled. VeriClaim retries at most `AI_MAX_RETRIES` times, and only for
  timeouts, connection errors, HTTP 500/502/503/504 and per-minute 429s that carry a short
  `retryDelay` (≤ 30 s).
* Never retried: 401/403 (credentials or permissions), 404 (model unavailable), 400 (bad
  request), daily-quota 429s, invalid or blocked output.
* `BudgetedProvider` caps **outbound attempts, retries included**: before each call it
  reserves `1 + AI_MAX_RETRIES` attempts and refuses the call (never sent) if that could
  exceed the cap. Afterwards it charges only the attempts actually made.

## 7. Offline operation

* Without a key, `--mode live` prints `LIVE GEMINI NOT VERIFIED` and degrades. Form and
  document extraction still work, and images are reported as not observed.
* It never falls back to mock evidence.
* `--mode mock` exercises the AI code paths with generic simulated responses. All such
  evidence is labeled `[SIMULATED]`.
* No GPU is required.
