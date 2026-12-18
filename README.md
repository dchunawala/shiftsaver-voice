# ShiftSaver Voice

An AI phone agent that takes caregiver call-offs and phones replacements until the shift is filled.
Retell AI is the mouth and ears. This Python code is the brain.

All data is synthetic. The only phones the system may dial are listed in `ALLOWED_DIAL_NUMBERS`.

## Quick start

```bash
python -m venv .venv
# macOS/Linux:  source .venv/bin/activate
# Windows:      .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env            # Windows: copy .env.example .env
python scripts/make_sample_data.py
pytest -q                        # 57 tests should pass
uvicorn app.main:app --reload --port 8000
```

In a second terminal: `python scripts/simulate.py inbound`, then `python scripts/simulate.py answer accept`.
In a third terminal: `streamlit run dashboard/app.py`.

## Layout

| Path | What it is |
|---|---|
| `app/main.py` | FastAPI routes: `/functions/{name}` (Retell custom functions), `/webhooks/retell`, `/api/*` for the dashboard |
| `app/service.py` | Call-off logging, the one-at-a-time outbound loop, booking, escalation |
| `app/ranking.py` | `rank_candidates()`: hard constraints, then weighted score. No LLM. |
| `app/verification.py` | Caller verification policy (PIN, one-time code, lockouts), enforced in code |
| `app/security.py`, `app/sms.py` | PIN hashing, one-time codes, transcript screening; text messages (console or Twilio) |
| `app/store.py` | JSON roster/schedule loader and the runtime state file |
| `app/retell_client.py` | Places outbound calls (with dry-run and allowlist), verifies signatures |
| `config/*.yaml` | Ranking weights and verification/dispatch policy |
| `data/*.json` | Synthetic roster and schedule (day offsets from today) |
| `retell/` | Agent prompts and custom-function definitions to paste into Retell |
| `dashboard/app.py` | Streamlit supervisor dashboard |
| `scripts/simulate.py` | Pretend to be Retell for testing without a phone |
| `scripts/testkit.py` | Test-session helper: preflight, reset, set phones, edit .env settings, show verification logs |
| `tests/` | pytest suite (ranking, verification, security, resilience, latency, flow) |
| `testing/live_test_log.csv` | Template for recording every live test call |

Reset the demo: stop the server and delete `data/state/`.
