"""The brain: call-off logging, the outbound call loop, booking and escalation.

Everything Retell asks for during a live call (verify_caller, get_shift,
log_call_off, accept_shift, decline_shift) must answer in well under a second,
so these functions only read and write the local state file. Anything slow,
such as dialling the next person, runs after the response has been sent.
"""
import logging
from datetime import datetime
from typing import Callable, Optional

from . import verification as vf
from .models import Shift
from .ranking import rank_candidates
from .security import suspicious_phrases
from .store import Store, new_id

log = logging.getLogger("shiftsaver.service")

# Retell disconnection_reason -> our outcome label when nobody accepted or declined
NO_DECISION_OUTCOMES = {
    "voicemail_reached": "voicemail",
    "dial_no_answer": "no_answer",
    "dial_busy": "busy",
    "dial_failed": "dial_failed",
    "user_hangup": "hung_up",
    "inactivity": "no_answer",
}

Dialer = Callable[[str, str, dict, dict], str]  # (to_number, agent_id, variables, metadata) -> call_id


class ShiftService:
    def __init__(self, store: Store, ranking_cfg: dict, policy: dict, dialer: Dialer,
                 outbound_agent_id: str = "", supervisor_agent_id: str = "",
                 supervisor_phone: str = "", supervisor_name: str = "the supervisor",
                 clock: Optional[Callable[[], datetime]] = None,
                 sms: Optional[Callable[[str, str], str]] = None, callback_number: str = ""):
        self.store, self.cfg, self.policy, self.dial = store, ranking_cfg, policy, dialer
        self.outbound_agent_id, self.supervisor_agent_id = outbound_agent_id, supervisor_agent_id
        self.supervisor_phone, self.supervisor_name = supervisor_phone, supervisor_name
        self.clock = clock or (lambda: datetime.now(store.tz))
        self.sms = sms or (lambda to, body: "console")
        self.callback_number = callback_number or supervisor_phone

    # =================================================================== text messages
    def _text(self, to: str, body: str, kind: str) -> None:
        """Send a text and keep a copy in the outbox (the dashboard shows it in console mode)."""
        rec = {"at": self.clock().isoformat(), "to": to, "kind": kind, "body": body, "status": "sent"}
        try:
            rec["provider_id"] = self.sms(to, body)
        except Exception as exc:
            rec.update(status="failed", error=str(exc))
            log.error("SMS to %s failed: %s", to, exc)
        with self.store.transaction() as state:
            state.setdefault("sms_outbox", []).append(rec)
            state["sms_outbox"] = state["sms_outbox"][-200:]

    # =================================================================== inbound
    def _session(self, state: dict, call: dict) -> dict:
        cid = call.get("call_id", "unknown")
        if cid not in state["verifications"]:
            state["verifications"][cid] = vf.new_session(cid, call.get("from_number", ""))
        return state["verifications"][cid]

    def verify_caller(self, call: dict, employee_id: str, date_of_birth: str, pin: str = "") -> dict:
        now, outgoing = self.clock(), []
        with self.store.transaction() as state:
            s = self._session(state, call)
            outcome, info = vf.check_identity(s, state, self.store.staff, employee_id, date_of_birth, pin,
                                              self.policy, now, lambda to, code: outgoing.append((to, code)))
        for to, code in outgoing:  # texted after the state is saved; the code is never returned to the LLM
            self._text(to, f"Maple Grove staffing: your verification code is {code}. "
                           f"It expires in {self.policy['verification']['otp_ttl_minutes']} minutes. "
                           f"Never share it with anyone who calls you.", "verification_code")
        if outcome == "ok":
            return {"verified": True, "first_name": info,
                    "next_step": "Ask the caller to tell you the date and start time of the shift they cannot work. "
                                 "Do not suggest a shift yourself."}
        if outcome == "otp_sent":
            return {"verified": False, "code_sent": True, "first_name": info,
                    "say": "Thanks. For security, I've just texted a code to the phone number we have on file "
                           "for you. Please read me the code."}
        return self._verification_failure(call, outcome, info)

    def verify_code(self, call: dict, code: str) -> dict:
        with self.store.transaction() as state:
            s = self._session(state, call)
            outcome = vf.check_code(s, state, code, self.policy, self.clock())
        if outcome == "ok":
            return {"verified": True,
                    "next_step": "Ask the caller to tell you the date and start time of the shift they cannot work. "
                                 "Do not suggest a shift yourself."}
        if outcome == "expired":
            return {"verified": False, "say": "That code has expired. Please call back to try again."}
        return self._verification_failure(call, outcome, "")

    def _verification_failure(self, call: dict, outcome: str, info: str) -> dict:
        if outcome == "locked":
            self.escalate(f"Caller verification locked on call {call.get('call_id')} from "
                          f"{call.get('from_number')}" + (" (employee ID locked after repeated failures)"
                                                          if info == "employee" else ""),
                          call_id=call.get("call_id"))
            return {"verified": False, "locked": True,
                    "say": f"I'm sorry, I can't verify your identity on this call, so I can't record a call-off. "
                           f"I'm letting {self.supervisor_name} know right away and they will call you back "
                           f"on the number we have on file."}
        return {"verified": False, "locked": False,
                "say": "I couldn't verify those details. Could you repeat your employee ID, date of birth and PIN?"}

    def unlock_employee(self, employee_id: str) -> None:
        with self.store.transaction() as state:
            vf.unlock_employee(state, employee_id)

    def get_shift(self, call: dict, shift_date: str, start_time: str) -> dict:
        with self.store.transaction() as state:
            s = self._session(state, call)
            if s["status"] not in ("identity_ok", "verified"):
                return {"found": False, "say": "I need to verify your identity first."}
            ok, shift = vf.check_shift(s, self.store.shifts(state), shift_date, start_time, self.policy,
                                       state, self.clock())
            locked = s["status"] == "locked"
        if ok:
            return {"found": True, "shift_id": shift.id, "unit": shift.unit,
                    "date": f"{shift.start:%A, %B %d}", "start": f"{shift.start:%I:%M %p}",
                    "end": f"{shift.end:%I:%M %p}",
                    "next_step": "Read the shift back in one short sentence and ask them to confirm. "
                                 "If they confirm, ask briefly for a reason (optional) and call log_call_off."}
        if locked:
            self.escalate(f"Shift check failed twice on call {call.get('call_id')}", call_id=call.get("call_id"))
            return {"found": False, "locked": True,
                    "say": f"I can't match that to your schedule, so I'm passing this to {self.supervisor_name}, "
                           f"who will call you back shortly."}
        return {"found": False, "say": "I couldn't find that shift on your schedule. "
                                       "Could you tell me the date and start time again?"}

    def log_call_off(self, call: dict, reason: str) -> tuple[dict, Optional[str]]:
        """Returns (response for the agent, calloff_id to start dialling for)."""
        now = self.clock()
        with self.store.transaction() as state:
            s = self._session(state, call)
            if s["status"] != "verified":  # the LLM cannot talk its way past this line
                return {"logged": False, "say": "I can't log a call-off until your identity and shift are confirmed."}, None
            shift_id = s["shift_id"]
            existing = next((c for c in state["calloffs"].values() if c["shift_id"] == shift_id), None)
            if existing:  # idempotent: logging twice does nothing new
                return {"logged": True, "calloff_id": existing["id"],
                        "say": "That call-off is already recorded. We are finding cover now."}, None
            shift = self.store.shift_by_id(shift_id, state)
            ranked, excluded = rank_candidates(shift, self.store.staff, self.store.shifts(state), now, self.cfg,
                                               pickups=self.store.pickup_times(state), anchor=self.store.anchor)
            cid = new_id("co")
            state["calloffs"][cid] = {
                "id": cid, "shift_id": shift_id, "called_off_by": s["staff_id"], "reason": reason,
                "inbound_call_id": call.get("call_id"), "logged_at": now.isoformat(), "status": "open",
                "ranked": [c.model_dump() for c in ranked], "excluded": [e.model_dump() for e in excluded],
                "next_index": 0, "offer_call_ids": [], "dialing": False,
                "filled_by": None, "filled_at": None,
            }
            state["shift_overrides"][shift_id] = {"status": "open"}
            person = self.store.staff_by_id(s["staff_id"])
        if self.policy["verification"].get("confirm_by_sms"):
            self._text(person.phone, f"Maple Grove staffing: your {shift.unit} shift on {shift.start:%a %b %d} at "
                                     f"{shift.start:%I:%M %p} has been called off. If this wasn't you, call "
                                     f"{self.callback_number or 'the staffing office'} now.", "calloff_confirmation")
        return {"logged": True, "calloff_id": cid,
                "say": "Thank you. Your call-off is recorded and we're already finding cover. "
                       "You don't need to call anyone else. Feel better."}, cid

    # =================================================================== outbound
    def dispatch_next(self, calloff_id: str) -> Optional[str]:
        """Offer the shift to the next person on the list. One call at a time, never a blast."""
        now = self.clock()
        disp = self.policy["dispatch"]
        with self.store.transaction() as state:
            co = state["calloffs"].get(calloff_id)
            if not co or co["status"] != "open" or co["dialing"]:
                return None
            if any(state["offers"][c]["outcome"] == "pending" for c in co["offer_call_ids"]):
                return None  # someone is still on the phone with us
            shift = self.store.shift_by_id(co["shift_id"], state)
            minutes_left = (shift.start - now).total_seconds() / 60
            reason = None
            if co["next_index"] >= len(co["ranked"]):
                reason = "No eligible candidates left on the list"
            elif co["next_index"] >= disp["max_offers_per_calloff"]:
                reason = f"Reached the limit of {disp['max_offers_per_calloff']} offers"
            elif minutes_left < disp["escalate_minutes_before_shift"]:
                reason = f"Shift starts in {minutes_left:.0f} minutes and is still open"
            if reason:
                co["status"] = "escalated"
            else:
                cand = co["ranked"][co["next_index"]]
                co["next_index"] += 1
                co["dialing"] = True
        if reason:
            self.escalate(f"Shift {co['shift_id']} unfilled: {reason}", calloff_id=calloff_id)
            return None

        person = self.store.staff_by_id(cand["staff_id"])
        variables = {
            "first_name": person.first_name, "unit": shift.unit, "role": shift.role,
            "shift_day": f"{shift.start:%A, %B %d}", "start_time": f"{shift.start:%I:%M %p}".lstrip("0"),
            "end_time": f"{shift.end:%I:%M %p}".lstrip("0"), "community_name": "Maple Grove Senior Living",
        }
        try:
            call_id = self.dial(person.phone, self.outbound_agent_id, variables,
                                {"calloff_id": calloff_id, "staff_id": person.id})
            error = None
        except Exception as exc:  # blocked number, network error, bad config...
            call_id, error = new_id("failed"), str(exc)
            log.error("Dial failed for %s: %s", person.id, exc)
        with self.store.transaction() as state:
            co = state["calloffs"][calloff_id]
            co["dialing"] = False
            co["offer_call_ids"].append(call_id)
            state["offers"][call_id] = {
                "call_id": call_id, "calloff_id": calloff_id, "staff_id": person.id, "name": person.full_name,
                "rank": co["next_index"], "placed_at": now.isoformat(),
                "outcome": "dial_failed" if error else "pending", "detail": error or "",
            }
            state["calls"].setdefault(call_id, {"call_id": call_id, "direction": "outbound",
                                                "staff_id": person.id, "calloff_id": calloff_id})
        if error:
            return self.dispatch_next(calloff_id)  # move straight on to the next person
        return call_id

    def accept_shift(self, call: dict) -> dict:
        now = self.clock()
        call_id = call.get("call_id")
        with self.store.transaction() as state:
            offer = state["offers"].get(call_id)
            if not offer:
                return {"booked": False, "say": "I'm sorry, I can't find the shift offer for this call."}
            co = state["calloffs"][offer["calloff_id"]]
            if co["filled_by"] == offer["staff_id"]:  # idempotent repeat (e.g. a retried request)
                return {"booked": True, "say": "You're confirmed for the shift. Thank you!"}
            if co["status"] != "open":
                offer["outcome"] = "too_late"
                return {"booked": False, "say": "Thank you so much, but that shift has just been covered. "
                                                "We'll keep you in mind next time."}
            offer["outcome"] = "accepted"
            co.update(status="filled", filled_by=offer["staff_id"], filled_at=now.isoformat())
            state["shift_overrides"][co["shift_id"]] = {"assigned_staff_id": offer["staff_id"], "status": "filled"}
        shift = self.store.shift_by_id(co["shift_id"])
        return {"booked": True, "say": f"You're booked for {shift.unit}, {shift.start:%A} "
                                       f"{shift.start:%I:%M %p} to {shift.end:%I:%M %p}. Thank you!"}

    def decline_shift(self, call: dict, reason: str) -> dict:
        with self.store.transaction() as state:
            offer = state["offers"].get(call.get("call_id"))
            if offer and offer["outcome"] == "pending":
                offer.update(outcome="declined", detail=reason)
        # The next call is placed when Retell tells us this call has ended (see handle_webhook).
        return {"recorded": True, "say": "No problem at all, thanks for letting me know. Have a good day."}

    # =================================================================== webhooks
    def handle_webhook(self, event: str, call: dict) -> Optional[str]:
        """Returns a calloff_id if the outbound loop should move on to the next person."""
        call_id = call.get("call_id", "")
        key = f"{event}:{call_id}"
        advance = None
        with self.store.transaction() as state:
            if key in state["seen_events"]:
                return None  # Retell retries webhooks; process each one once
            state["seen_events"] = (state["seen_events"] + [key])[-2000:]
            rec = state["calls"].setdefault(call_id, {"call_id": call_id})
            rec.setdefault("direction", call.get("direction", "inbound"))
            rec.update({k: call[k] for k in ("from_number", "to_number", "call_status", "start_timestamp",
                                             "end_timestamp", "disconnection_reason", "transcript") if k in call})
            if event == "call_ended" and rec.get("direction") == "inbound":
                hits = suspicious_phrases(call.get("transcript", ""), self.policy.get("security", {})
                                          .get("suspicious_phrases", []))
                if hits:
                    session = state["verifications"].get(call_id, {})
                    state.setdefault("security_alerts", []).append({
                        "at": self.clock().isoformat(), "call_id": call_id, "from_number": call.get("from_number"),
                        "phrases": hits, "verification": session.get("status", "none"),
                        "staff_id": session.get("staff_id")})
            if event == "call_analyzed":
                analysis = call.get("call_analysis") or {}
                rec["summary"] = analysis.get("call_summary", "")
                rec["in_voicemail"] = analysis.get("in_voicemail")
            if event == "call_ended":
                offer = state["offers"].get(call_id)
                if offer:
                    if offer["outcome"] == "pending":
                        reason = call.get("disconnection_reason", "")
                        offer["outcome"] = NO_DECISION_OUTCOMES.get(reason, "no_decision")
                        offer["detail"] = reason
                    co = state["calloffs"][offer["calloff_id"]]
                    if co["status"] == "open":
                        advance = co["id"]
        return advance

    def advance(self, calloff_id: str) -> Optional[str]:
        """Manual 'move on' (dashboard button) if a webhook never arrived."""
        with self.store.transaction() as state:
            co = state["calloffs"].get(calloff_id)
            if not co:
                return None
            for cid in co["offer_call_ids"]:
                if state["offers"][cid]["outcome"] == "pending":
                    state["offers"][cid].update(outcome="no_decision", detail="advanced manually")
            co["dialing"] = False
        return self.dispatch_next(calloff_id)

    # =================================================================== escalation
    def escalate(self, reason: str, calloff_id: Optional[str] = None, call_id: Optional[str] = None) -> None:
        """Escalation is a requirement, not a fallback: record it and phone the supervisor."""
        rec = {"id": new_id("esc"), "at": self.clock().isoformat(), "reason": reason,
               "calloff_id": calloff_id, "call_id": call_id, "supervisor_call_id": None}
        if self.supervisor_agent_id and self.supervisor_phone:
            try:
                rec["supervisor_call_id"] = self.dial(self.supervisor_phone, self.supervisor_agent_id,
                                                      {"alert_message": reason}, {"escalation": rec["id"]})
            except Exception as exc:
                rec["error"] = str(exc)
        with self.store.transaction() as state:
            state["escalations"].append(rec)
        log.warning("ESCALATION: %s", reason)
