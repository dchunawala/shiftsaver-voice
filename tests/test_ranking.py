"""Pin down the ranking behaviour we want. If you change the weights and a test breaks,
decide whether the test or the weights are wrong — do not just delete the test."""
import copy

from app.ranking import rank_candidates
from tests.conftest import ANCHOR, CALLOFF_SHIFT, NOW


def rank(store, cfg, **kw):
    shift = store.shift_by_id(CALLOFF_SHIFT)
    return rank_candidates(shift, store.staff, store.shifts(), NOW, cfg,
                           pickups=kw.get("pickups", store.pickup_times()), anchor=ANCHOR)


def ids(cands):
    return [c.staff_id for c in cands]


def test_hard_constraints_exclude_the_right_people_for_the_right_reasons(store, cfg):
    _, excluded = rank(store, cfg)
    reasons = {e.staff_id: e.reason for e in excluded}
    assert set(reasons) == {"S001", "S004", "S005", "S006", "S007", "S008", "S012"}
    assert "called off" in reasons["S001"]
    assert "hard cap" in reasons["S004"]
    assert "Role is LPN" in reasons["S005"]
    assert "Dementia Care" in reasons["S006"]
    assert "Already working" in reasons["S007"]
    assert "unavailable" in reasons["S008"]
    assert "active" in reasons["S012"]


def test_ranking_is_deterministic(store, cfg):
    a, _ = rank(store, cfg)
    b, _ = rank(store, cfg)
    assert [c.model_dump() for c in a] == [c.model_dump() for c in b]


def test_tired_but_legal_worker_ranks_below_rested_colleagues(store, cfg):
    ranked, _ = rank(store, cfg)
    order = ids(ranked)
    assert "S002" in order                                   # 8h rest is legal...
    assert order.index("S002") > order.index("S009")         # ...but he should not be first
    assert order.index("S002") > order.index("S011")


def test_overtime_is_a_penalty_not_an_exclusion(store, cfg):
    ranked, _ = rank(store, cfg)
    aisha = next(c for c in ranked if c.staff_id == "S003")
    assert aisha.components["overtime"] < 1.0
    assert "OT" in aisha.reason
    assert ids(ranked).index("S003") > ids(ranked).index("S009")


def test_fairness_spreads_extra_shifts(store, cfg):
    with_history, _ = rank(store, cfg)
    pickups = store.pickup_times()
    pickups["S009"] = []                                     # pretend Emily never picked up extras
    without_history, _ = rank(store, cfg, pickups=pickups)
    before = next(c for c in with_history if c.staff_id == "S009").score
    after = next(c for c in without_history if c.staff_id == "S009").score
    assert after > before


def test_stricter_rest_rule_removes_the_tired_worker(store, cfg):
    strict = copy.deepcopy(cfg)
    strict["hard_constraints"]["min_rest_hours"] = 10
    ranked, excluded = rank(store, strict)
    assert "S002" not in ids(ranked)
    assert any(e.staff_id == "S002" and "rest" in e.reason for e in excluded)


def test_weights_live_in_config(store, cfg):
    no_skill = copy.deepcopy(cfg)
    no_skill["weights"]["skill"] = 0
    normal, _ = rank(store, cfg)
    changed, _ = rank(store, no_skill)
    assert ids(changed).index("S010") < ids(normal).index("S010")  # the new hire moves up


def test_every_candidate_has_a_reason(store, cfg):
    ranked, _ = rank(store, cfg)
    assert ranked and all(c.reason for c in ranked)
