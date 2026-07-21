"""Additional evaluate() coverage for previously-untested branches."""

from datetime import UTC, datetime

import handler

NOW = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)


def cfg(**kw):
    base = {
        "min_replicas": 0,
        "max_replicas": 50,
        "targets": [],
        "scale_out_rules": [],
        "scale_in_rules": [],
        "scale_out_cooldown": 60,
        "scale_in_cooldown": 600,
    }
    base.update(kw)
    return base


def ev(config, values, errors, current, state):
    return handler.evaluate(config, values, errors, current, state, NOW)


# --- match="any" inside a real rule ----------------------------------------

def test_scale_out_rule_any_fires_on_one_condition():
    c = cfg(scale_out_rules=[{
        "name": "burst", "match": "any",
        "conditions": [
            {"source": "q", "op": ">", "value": 5000},
            {"source": "cpu", "op": ">", "value": 70},
        ],
        "change": 3,
    }])
    out = ev(c, {"q": 0, "cpu": 80}, {}, 2, {})
    assert out["action"] == "scale_out"
    assert out["new_desired"] == 5


# --- target consecutive_breaches_out > 1 -----------------------------------

def test_target_out_requires_multiple_breaches():
    c = cfg(targets=[{"name": "q", "source": "q", "per": 100, "consecutive_breaches_out": 2}])
    # tick 1: wants out but only 1 breach -> blocked
    t1 = ev(c, {"q": 550}, {}, 2, {})
    assert t1["action"] == "none"
    assert t1["new_state"]["breaches"]["q"]["out"] == 1
    # tick 2: 2nd consecutive breach -> eligible
    t2 = ev(c, {"q": 550}, {}, 2, {"breaches": {"q": {"out": 1}}})
    assert t2["action"] == "scale_out"
    assert t2["new_desired"] == 6


# --- scale-out step rule consecutive_breaches > 1 --------------------------

def test_scale_out_rule_requires_multiple_breaches():
    c = cfg(scale_out_rules=[{
        "name": "burst", "match": "all",
        "conditions": [{"source": "q", "op": ">", "value": 100}],
        "change": 5, "consecutive_breaches": 3,
    }])
    t1 = ev(c, {"q": 200}, {}, 2, {})
    assert t1["action"] == "none"
    t3 = ev(c, {"q": 200}, {}, 2, {"breaches": {"burst": {"out": 2}}})
    assert t3["action"] == "scale_out"
    assert t3["new_desired"] == 7


# --- scale-in rule exact path ----------------------------------------------

def test_scale_in_rule_exact_drains_to_zero():
    c = cfg(scale_in_rules=[{
        "name": "drain", "match": "all",
        "conditions": [{"source": "q", "op": "<=", "value": 0}],
        "exact": 0, "consecutive_breaches": 1,
    }])
    out = ev(c, {"q": 0}, {}, 5, {})
    assert out["action"] == "scale_in"
    assert out["new_desired"] == 0
    assert out["winning"] == ["drain"]


# --- per target scale-OUT from zero ----------------------------------------

def test_per_target_scales_out_from_zero():
    # 'per' targets, unlike target_avg, CAN lift a service off zero.
    c = cfg(targets=[{"name": "q", "source": "q", "per": 100}])
    out = ev(c, {"q": 550}, {}, 0, {})
    assert out["action"] == "scale_out"
    assert out["new_desired"] == 6


# --- direction switch resets the breach counter ----------------------------

def test_direction_switch_resets_counter():
    c = cfg(targets=[{"name": "q", "source": "q", "per": 100, "consecutive_breaches_in": 1}])
    # previously banked 5 out-breaches; now metric is low -> wants in
    out = ev(c, {"q": 50}, {}, 5, {"breaches": {"q": {"out": 5}}})
    assert out["new_state"]["breaches"]["q"]["out"] == 0  # out counter reset
    assert out["new_state"]["breaches"]["q"]["in"] == 1


# --- winning attribution on a max-wins tie ---------------------------------

def test_winning_lists_all_policies_at_the_tie():
    c = cfg(targets=[
        {"name": "q1", "source": "q1", "per": 100},   # 1000/100 = 10
        {"name": "q2", "source": "q2", "per": 50},     # 500/50  = 10
    ])
    out = ev(c, {"q1": 1000, "q2": 500}, {}, 2, {})
    assert out["action"] == "scale_out"
    assert out["new_desired"] == 10
    assert set(out["winning"]) == {"q1", "q2"}


# --- bounds enforcement below min, despite a source error ------------------

def test_below_min_corrected_despite_source_error():
    c = cfg(min_replicas=3, max_replicas=10,
            targets=[{"name": "q", "source": "q", "per": 100}])
    out = ev(c, {}, {"q": "boom"}, 1, {})
    # q is a target source, so its error suppresses scale-in — but below-min
    # bounds enforcement bypasses suppression and still corrects upward.
    assert out["scale_in_suppressed"] is True
    assert out["action"] == "scale_out"
    assert out["new_desired"] == 3
    assert "bounds" in out["reason"]


# --- scale-in suppression scoped to scale-in-relevant sources --------------

def test_scale_out_only_source_error_does_not_suppress_scale_in():
    c = cfg(
        targets=[{"name": "cpu", "source": "cpu", "target_avg": 70, "consecutive_breaches_in": 1}],
        scale_out_rules=[{
            "name": "burst", "match": "all",
            "conditions": [{"source": "q", "op": ">", "value": 100}],
            "change": 5,
        }],
    )
    # q (used only by a scale-out rule) errored; cpu healthy and wants scale-in
    out = ev(c, {"cpu": 35}, {"q": "boom"}, 4, {})
    assert out["scale_in_suppressed"] is False
    assert out["action"] == "scale_in"
    assert out["new_desired"] == 2  # ceil(4*35/70)
