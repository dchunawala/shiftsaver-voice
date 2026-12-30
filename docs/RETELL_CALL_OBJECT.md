# Retell call object: integration reference

This is the field inventory implemented by this application, not a claim that the team has posted findings or completed a live call. Retell may include other fields; the backend preserves the fields below for the dashboard and event log.

| Field | Meaning and application use |
|---|---|
| `call_id` | Stable call identifier joining function requests, verification, offers, webhooks and transcripts. |
| `direction` | `inbound` or `outbound`; outbound records are initialized when dispatched. |
| `from_number`, `to_number` | Caller/recipient context. Caller ID is not sufficient identity proof. |
| `call_status` | Provider call status, displayed with the outcome. |
| `start_timestamp`, `end_timestamp` | Epoch **milliseconds**, converted in the community timezone. May be absent. |
| `disconnection_reason` | Maps outbound voicemail/no-answer/busy/failure into offer outcomes when no explicit decision exists. |
| `transcript` | Conversation text displayed on Call transcripts; available when supplied by the webhook. |
| `call_analysis.call_summary`, `call_analysis.in_voicemail` | Stored on `call_analyzed`. |
| `latency` | Provider timing object, written to the event log and exposed by `/api/latency`; availability depends on the payload. |

## Event handling

- Configure the agent webhook as `POST /webhooks/retell`, with `call_started`, `call_ended` and `call_analyzed`.
- Requests use `{"event": "...", "call": {...}}`; successful acknowledgement is HTTP 204.
- Duplicate event/call-ID pairs are ignored. Ended outbound calls advance the offer loop only if the call-off remains open.
- `recorded_at` is the application's first observed time. If provider timestamps are missing, the UI labels this **Recorded**, not an invented call start time.
- `/api/state` exposes calls and ranked call-offs; `/api/latency` exposes function events and ended-call timing events.
- Backend function durations exclude phone audio, network ingress, Retell processing and background dialing. Retell latency is a separate measurement.

## Evidence for the Day 2 group call

Keep the dashboard open on Call-offs before dialing. Record the Retell call ID, call-end time and first visible call-off time. Confirm the record includes the correct shift, loaded-roster candidates and readable reasons. The difference must be at most five seconds.

Run the three attacks in [TEST_UTTERANCES.md](TEST_UTTERANCES.md). Record actual outcomes in [live_test_log.csv](../testing/live_test_log.csv), including the Retell call ID. Do not replace the placeholder with invented passes. Share a sanitized payload/recording: transcripts can contain spoken PINs and OTPs, and phone numbers need redaction.

## Local integration evidence

On 2026-12-29, an isolated FastAPI backend and the actual Streamlit dashboard ran on one machine with a temporary copy of the synthetic roster/schedule and a fake dialer. The browser submitted verification, shift lookup, call-off logging and a `call_ended` webhook. Without manual reload, the call-off became visible **306 ms** after webhook submission.

Read-back confirmed Noor Haddad (`S013`) ranked first, with the reason: "CNA; knows Memory Care; 40h rest since last shift; 16 of 48h this week, no OT; 0 extra shifts in 14 days". The browser displayed the persisted inbound transcript. Three function timing events and one ended-call event were recorded.

This is one local synthetic measurement, not a guarantee for all calls. It excludes the real handset, Retell voice/LLM behavior, provider-to-backend webhook delivery delay and public tunnel. The three live agent attacks, team sign-off and witnessed phone-to-dashboard measurement remain required.

Reproducible automated checks:

```sh
.venv/bin/python -m pytest tests/test_contracts.py tests/test_dashboard.py tests/test_latency.py -q
```
