"""Supervisor dashboard. Reads everything from the FastAPI backend.

Run:  streamlit run dashboard/app.py
"""
import os

import httpx
import pandas as pd
import streamlit as st

API = os.getenv("SHIFTSAVER_API", "http://127.0.0.1:8000")

st.set_page_config(page_title="ShiftSaver Voice", layout="wide")
st.title("ShiftSaver Voice — supervisor dashboard")


def get(path):
    try:
        return httpx.get(f"{API}{path}", timeout=5).json()
    except httpx.HTTPError:
        st.error(f"Cannot reach the backend at {API}. Is uvicorn running?")
        st.stop()


@st.fragment(run_every=3)  # refresh this part of the page every 3 seconds
def live():
    state = get("/api/state")
    staff = {s["id"]: s for s in get("/api/staff")}
    shifts = {s["id"]: s for s in get("/api/shifts")}
    name = lambda sid: f"{staff[sid]['first_name']} {staff[sid]['last_name']}" if sid in staff else "—"

    if state["escalations"]:
        for e in state["escalations"][-3:]:
            st.error(f"Escalated to supervisor: {e['reason']}  ({e['at'][:16]})")

    for a in state.get("security_alerts", [])[-3:]:
        st.warning(f"Security alert: call {a['call_id']} from {a['from_number']} said: "
                   f"{', '.join(a['phrases'])} (verification: {a['verification']})")
    for emp, lock in state.get("employee_locks", {}).items():
        c_a, c_b = st.columns([4, 1])
        c_a.error(f"Employee ID {emp} locked: {lock['reason']}")
        if c_b.button("Unlock", key=f"unlock_{emp}"):
            httpx.post(f"{API}/api/employees/{emp}/unlock", timeout=5)

    calloffs = list(state["calloffs"].values())
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Call-offs", len(calloffs))
    c2.metric("Filled", sum(c["status"] == "filled" for c in calloffs))
    c3.metric("Open", sum(c["status"] == "open" for c in calloffs))
    c4.metric("Outbound calls", len(state["offers"]))

    st.subheader("Call-offs")
    if not calloffs:
        st.info("No call-offs yet. Phone the agent, or run: python scripts/simulate.py inbound")
    for co in sorted(calloffs, key=lambda c: c["logged_at"], reverse=True):
        sh = shifts.get(co["shift_id"], {})
        with st.expander(f"{sh.get('unit')} · {sh.get('start', '')[:16].replace('T', ' ')} · "
                         f"called off by {name(co['called_off_by'])} · {co['status'].upper()}", expanded=True):
            if co["filled_by"]:
                st.success(f"Booked: {name(co['filled_by'])}")
            left, right = st.columns(2)
            left.markdown("**Ranked candidates**")
            left.dataframe(pd.DataFrame([{"#": i + 1, "Name": c["name"], "Score": c["score"], "Why": c["reason"]}
                                         for i, c in enumerate(co["ranked"])]), hide_index=True)
            right.markdown("**Excluded**")
            right.dataframe(pd.DataFrame(co["excluded"])[["name", "reason"]] if co["excluded"] else pd.DataFrame(),
                            hide_index=True)
            offers = [state["offers"][c] for c in co["offer_call_ids"]]
            st.markdown("**Outbound calls**")
            if offers:
                st.dataframe(pd.DataFrame(offers)[["rank", "name", "outcome", "detail", "placed_at", "call_id"]],
                             hide_index=True)
            if co["status"] == "open" and st.button("Move on to next candidate", key=f"adv_{co['id']}"):
                httpx.post(f"{API}/api/calloffs/{co['id']}/advance", timeout=10)

    if state.get("sms_outbox"):
        with st.expander(f"Text messages ({len(state['sms_outbox'])})"):
            st.dataframe(pd.DataFrame(state["sms_outbox"])[["at", "to", "kind", "status", "body"]].iloc[::-1],
                         hide_index=True)

    st.subheader("Call transcripts")
    for call in sorted(state["calls"].values(), key=lambda c: c.get("start_timestamp") or 0, reverse=True):
        label = f"{call.get('direction', '?')} · {name(call.get('staff_id', ''))} · {call['call_id']}"
        with st.expander(label):
            st.caption(f"Ended: {call.get('disconnection_reason', '—')}  ·  Voicemail: {call.get('in_voicemail')}")
            if call.get("summary"):
                st.write(call["summary"])
            st.text(call.get("transcript") or "(no transcript yet)")


live()

st.subheader("Roster")
roster = pd.DataFrame(get("/api/staff"))
unit = st.selectbox("Filter by unit", ["All"] + sorted({u for us in roster["units"] for u in us}))
if unit != "All":
    roster = roster[roster["units"].apply(lambda us: unit in us)]
st.dataframe(roster[["id", "first_name", "last_name", "role", "certifications", "units", "status", "notes"]],
             hide_index=True)
