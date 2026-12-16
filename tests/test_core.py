import datetime as dt
import json
import sqlite3

import numpy as np
import pytest

from pronosticador import db, names
from pronosticador.evaluation import match_metrics, rps
from pronosticador.models import goal_markets


def test_score_matrix_markets_sum():
    m = np.full((11, 11), 1 / 121)
    g = goal_markets(m)
    assert abs(g["p_home"] + g["p_draw"] + g["p_away"] - 1) < 1e-9


def test_rps_perfect():
    assert rps(np.array([1.0, 0, 0]), 0) == 0


def test_names():
    assert names.canonical_team("Club Atlético de Madrid", "Atleti") == "Ath Madrid"
    assert names.canonical_team("Brighton & Hove Albion FC", "Brighton Hove") == "Brighton"
    assert names.canonical_team("Wolverhampton Wanderers FC", "Wolves") == "Wolves"
    assert names.referee_key("Michael Oliver", "E0") == "M Oliver"
    assert names.referee_key("M Oliver", "E0") == "M Oliver"


def test_predictions_immutable(tmp_path):
    p = tmp_path / "t.sqlite"
    future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect(p) as con:
        assert db.add_prediction(con, "k", future, "v", None, {"fingerprint": {"a": 1}})
        assert not db.add_prediction(con, "k", future, "v", None, {"fingerprint": {"a": 1}})
        assert not db.add_prediction(con, "k2", past, "v", None, {"fingerprint": {"a": 1}})
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("UPDATE predictions SET payload='{}'")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("DELETE FROM predictions")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO predictions(match_key, created_at, kickoff_utc, model_version, payload)"
                        " VALUES ('x', ?, ?, 'v', '{}')", (future, past))


def test_match_metrics():
    pred = {"goals": {"p_home": 0.5, "p_draw": 0.3, "p_away": 0.2, "over_2.5": 0.6, "btts": 0.5,
                      "top_scores": [{"score": "1-0", "p": 0.1}]}}
    m = match_metrics(pred, {"hg": 1, "ag": 0, "c_h": 2.0, "c_d": 3.4, "c_a": 4.0})
    assert m["hit_1x2"] == 1 and m["hit_score"] == 1 and "mkt_logloss_1x2" in m


def test_attack_factor():
    from pronosticador import fpl
    assert fpl.attack_factor([]) == 1.0
    f = fpl.attack_factor([{"chance": 0, "share": 0.3, "age_days": 2}])
    assert 0.8 < f < 0.85
    assert fpl.attack_factor([{"chance": 0, "share": 0.9, "age_days": 0}]) == fpl.FLOOR
