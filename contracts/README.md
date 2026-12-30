# Shared function contracts

[functions.json](functions.json) is the versioned JSON Schema contract for the existing Retell functions. It covers the five core functions, OTP verification, and retained Week 2 callback/cancel/swap functions. `x-functions` maps each name to its HTTP path, phase, argument schema and response schema. `$defs` also defines ranked candidates, exclusion reasons and the webhook call object.

## Using the contract

- Send `POST /functions/{name}` with `Content-Type: application/json` and Retell's signature when enabled.
- Set **Payload: args only OFF**. Send `{"name": "...", "call": {"call_id": "...", "from_number": "..."}, "args": {...}}`.
- Use the same `call_id` throughout one conversation. The path selects the function; the envelope name should match.
- Clients supply all schema-required arguments. Compatibility defaults in the backend can omit some fields, but missing DOB/PIN never verifies identity.
- HTTP 200 does not mean the action succeeded: inspect `verified`, `found`, `logged`, `booked`, `recorded`, `cancelled` or `swapped`. Speak `say` when present and follow `next_step` when provided.
- HTTP 400/401/404/422 are transport/validation errors, not successful actions. Do not retry bad credentials as a network error.
- Function/webhook authentication is the configured Retell signature check. Dashboard `/api/*` routes have no authentication; keep them private. Local HTTP has no TLS; live HTTPS is provided by the approved tunnel/reverse proxy.
- `log_call_off` returns before outbound dispatch. Read ranked results from `/api/state` or `/api/shifts/{shift_id}/candidates`; they are not part of its function response.
- `POST /webhooks/retell` acknowledges with 204. Event plus call ID is deduplicated. `call_ended` advances an open outbound offer; retried functions do not create duplicate call-offs or bookings.
- Dashboard refresh is three seconds; the five-second visibility goal still needs a measured live call, not just a timer setting.

Example (synthetic credentials):

```json
{"name":"verify_caller","call":{"call_id":"example-inbound","from_number":"+15550100001"},"args":{"employee_id":"1001","date_of_birth":"1981-02-11","pin":"2357"}}
```

## Contract changes and validation

Update this contract, corresponding [Retell definitions](../retell/functions/), backend models/handlers, and tests together. Preserve Week 2 functions rather than replacing them with Week 1-only stubs.

```sh
.venv/bin/python -m pytest tests/test_contracts.py tests/test_dashboard.py -q
```

Tests check Retell parameter drift, exercise every function's real handler, validate successful/idempotent flows and ranking output, and render real backend state in the dashboard. They use isolated synthetic data and a fake dialer; they are not live handset evidence.

Ethan still needs to lead the all-five-person contract review and obtain team approval. A file or passing test does not establish that meeting happened. Commit the agreed contract together with its dependent code and tests; do not silently include unrelated work.