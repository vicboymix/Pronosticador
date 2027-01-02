import datetime as dt
import json
import math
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


def test_history_uses_highlightly_xg(monkeypatch):
    import pandas as pd
    from pronosticador import fdcouk, highlightly, pipeline
    base = pd.DataFrame({"date": pd.to_datetime(["2025-09-01", "2026-09-01", "2026-09-08"]), "season": [2025, 2026, 2026],
                         "home": ["Betis"] * 3, "away": ["Ath Bilbao", "Ath Bilbao", "Celta"], "hg": 1, "ag": 0,
                         "hy": 1, "ay": 1, "hr": 0, "ar": 0, "hst": 4, "ast": 2, "referee": None})
    xg = pd.DataFrame({"season": [2026], "home": ["Betis"], "away": ["Ath Bilbao"], "hxg": [1.7], "axg": [0.4]})
    monkeypatch.setattr(pipeline, "_HIST", {})
    monkeypatch.setattr(fdcouk, "load_history", lambda *a, **k: base)
    for frame, want in ((xg, [None, 1.7, None]), (pd.DataFrame(), [None] * 3)):
        monkeypatch.setattr(highlightly, "frame", lambda *a, f=frame, **k: f)
        h = pipeline.history("D1")
        assert [None if pd.isna(v) else v for v in h["hxg"]] == want


def test_espn_parse_and_match():
    from pronosticador import names, othercomps
    data = {"events": [{"date": "2026-12-16T20:00Z", "competitions": [{"competitors": [
        {"homeAway": "home", "team": {"displayName": "CD Atlético Baleares", "shortDisplayName": "Baleares"}},
        {"homeAway": "away", "team": {"displayName": "Atlético Madrid", "shortDisplayName": "Atlético"}}]}]}]}
    ev = othercomps.parse(data)
    known = {"Ath Madrid", "Barcelona", "Betis"}
    assert names.match_known(*ev[0]["away"], known) == "Ath Madrid"
    assert names.match_known(*ev[0]["home"], known) is None


def test_fatigue():
    from pronosticador.pipeline import fatigue
    from pronosticador import pipeline
    assert fatigue(None) == 1.0 and fatigue(7) == 1.0 and fatigue(3) == 1.0   # desactivada desde la 1.4
    old = pipeline.FATIGUE_PER_DAY
    pipeline.FATIGUE_PER_DAY = 0.02
    try:
        assert fatigue(3) == 0.98 and fatigue(1) == 0.94
    finally:
        pipeline.FATIGUE_PER_DAY = old


def test_odds_api_parse_and_value(tmp_path, monkeypatch):
    import datetime as dt
    import json
    from pronosticador import db, odds, pipeline, value

    ko = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ev = [{"commence_time": ko, "home_team": "Real Madrid", "away_team": "Barcelona", "bookmakers": [
        {"title": "Pinnacle", "markets": [
            {"key": "h2h", "outcomes": [{"name": "Real Madrid", "price": 2.0}, {"name": "Barcelona", "price": 3.6},
                                        {"name": "Draw", "price": 3.9}]},
            {"key": "totals", "outcomes": [{"name": "Over", "point": 2.5, "price": 1.8},
                                           {"name": "Under", "point": 2.5, "price": 2.05}]}]},
        {"title": "Bet365", "markets": [
            {"key": "h2h", "outcomes": [{"name": "Real Madrid", "price": 2.3}, {"name": "Barcelona", "price": 3.3},
                                        {"name": "Draw", "price": 3.7}]}]}]}]

    class R:
        status_code = 200
        headers = {"x-requests-remaining": "490"}
        def raise_for_status(self): pass
        def json(self): return ev

    monkeypatch.setenv("ODDS_API_KEY", "x")
    monkeypatch.setattr(odds.requests, "get", lambda *a, **k: R())
    monkeypatch.setattr(odds, "STATE", tmp_path / "state.json")
    monkeypatch.setattr(odds, "PROVIDERS", [odds.TheOddsAPI()])
    got = odds.TheOddsAPI().fetch("SP1")
    home = [o for o in got[0]["offers"] if o["selection"] == "home"][0]
    assert home["best"] == 2.3 and home["best_book"] == "Bet365" and home["pinnacle"] == 2.0 and home["n_books"] == 2

    with db.connect(tmp_path / "t.sqlite") as con:
        key = "SP1-2026-Real Madrid-Barcelona"
        con.execute("INSERT INTO matches(match_key, league, season, kickoff_utc, home, away) VALUES (?,?,?,?,?,?)",
                    (key, "SP1", 2026, ko, "Real Madrid", "Barcelona"))
        pay = {"fingerprint": "a", "goals": {"p_home": 0.55, "p_draw": 0.25, "p_away": 0.20, "over_2.5": 0.5}}
        db.add_prediction(con, key, ko, "1", None, pay)
        st = odds.sync(con)
        assert "1 partidos" in st["SP1"]
        m = con.execute("SELECT * FROM matches").fetchone()
        vals = pipeline.match_value(con, m, pay, {"SP1": {"1x2": 1.0, "totals": 1.0}})
        h = [v for v in vals if v["selection"] == "home"][0]
        assert abs(h["edge"] - (0.55 * 2.3 - 1)) < 1e-9 and h["value"] and abs(h["vs_avg"] - (2.3 / 2.15 - 1)) < 1e-9
        # con mezcla total al mercado, la referencia es Pinnacle sin margen
        mk = value.market_probs(odds.offers_for(con, key))
        assert abs(sum(v for k, v in mk.items() if k[0] == "1x2") - 1) < 1e-9
        monkeypatch.setattr(pipeline, "_blends", lambda: {"SP1": {"1x2": 1.0, "totals": 1.0}})
        assert pipeline.record_value_picks(con) >= 1


def test_exchange_commission():
    from pronosticador import odds
    assert abs(odds.net_price(3.0, 0.05) - 2.9) < 1e-9


def test_strength_table(tmp_path):
    import pandas as pd
    from pronosticador import fdcouk, pipeline
    from pronosticador.forecast import LeagueModels, prepare
    from tests.synth import make
    make(tmp_path, "SP1", [2024, 2025])
    h = pd.concat([fdcouk.parse_csv(f, "SP1", int("20" + f.parent.name[:2])) for f in sorted(tmp_path.glob("*/SP1.csv"))])
    h = prepare(h.sort_values("date").reset_index(drop=True))
    lm = LeagueModels(h, pd.to_datetime(h["date"]).max().date() + pd.Timedelta(days=1))
    st = pipeline.strength_table(lm, h, "SP1")
    assert st and sorted(v["rank"] for v in st.values()) == list(range(1, len(st) + 1))
    t = next(iter(st.values()))
    assert len(t["recent"]) == 5 and t["difficulty"] in ("alta", "media", "baja")


def test_prediction_checks(tmp_path):
    p = tmp_path / "c.sqlite"
    future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect(p) as con:
        db.mark_checked(con, "k", future)
        db.mark_checked(con, "k", future)
        db.mark_checked(con, "k2", past)   # ya empezado: no se apunta
        rows = con.execute("SELECT * FROM prediction_checks").fetchall()
        assert len(rows) == 1 and rows[0]["n_checks"] == 2
        assert 58 <= db.minutes_before(future, rows[0]["last_checked_utc"]) <= 60


def test_rfef_designations_parse():
    from pronosticador import referees
    text = ("19-12-2026 Sevilla FC Real Racing Club de Santander 14:00\n"
            "Árbitro:César Soto 4º Árbitro:Jorge Tárraga\n"
            "A. Asistente 1: Carlos Álvarez VAR: Carlos Del Cerro\n"
            "19-12-2026 Club Atlético Osasuna Villarreal CF 18:30\n"
            "Árbitro:Manuel Jesús Orellana 4º Árbitro:Millán Bárcenas\n")
    got = referees.parse_rfef_text(text)
    assert got[0] == {"kickoff_utc": "2026-12-19T13:00:00Z", "teams": "Sevilla FC Real Racing Club de Santander",
                      "referee": "César Soto"}
    assert got[1]["referee"] == "Manuel Jesús Orellana" and got[1]["kickoff_utc"] == "2026-12-19T17:30:00Z"
    known = ["César Soto Grado"] * 3 + ["Manuel Orellana Cid"] * 7 + ["Manuel Jesus Orellana Cid"]
    assert referees.full_referee_name("César Soto", known) == "César Soto Grado"
    assert referees.full_referee_name("Manuel Jesús Orellana", known) == "Manuel Orellana Cid"
    assert referees.full_referee_name("Árbitro Nuevo", known) == "Árbitro Nuevo"


def test_unify_referee_keys():
    keys = ["Ricardo De Burgos", "Ricardo De Burgos Bengoechea", "Francisco Hernandez Maeso",
            "Francisco Jose Hernandez Maeso", "Jose Munuera Montero", "Jose Sanchez Martinez", "Cesar Soto Grado"]
    canon = names.unify_referee_keys(keys)
    assert canon == {"Ricardo De Burgos": "Ricardo De Burgos Bengoechea",
                     "Francisco Hernandez Maeso": "Francisco Jose Hernandez Maeso"}
    # ambiguo: "Jose Sanchez" encaja con dos árbitros distintos y no se toca
    assert "Jose Sanchez" not in names.unify_referee_keys(["Jose Sanchez", "Jose Sanchez Martinez",
                                                           "Jose Luis Sanchez Ruiz"])


def test_alerts(tmp_path):
    from pronosticador import pipeline
    now = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)
    iso = lambda t: t.strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect(tmp_path / "a.sqlite") as con:
        for key, lg, mins, ref in (("a", "SP1", 120, None), ("b", "SP1", 60 * 48, None), ("c", "E0", 20, None),
                                   ("d", "E0", 120, None), ("e", "SP1", 60, "X")):
            con.execute("INSERT INTO matches(match_key, league, season, kickoff_utc, home, away, status, referee) "
                        "VALUES (?,?,2026,?,?,?, 'TIMED', ?)", (key, lg, iso(now + dt.timedelta(minutes=mins)),
                                                                 key + "1", key + "2", ref))
        upd = {"fdorg": True, "referees": {"SP1": 0, "E0": "error: 403"}, "referee_fails": {"E0": 2},
               "fdorg_fails": {"E0": 2, "SP1": 1, "CL": 3}, "leagues": {"SP1": {"source": "football-data.org", "last_history_date": "2026-12-01"},
                           "E0": {"source": "football-data.co.uk/fixtures", "last_history_date": "2026-12-19"}}}
        al = pipeline.alerts(con, now, upd)
    refs = sorted(a["text"].split(" del ")[1].split(" (")[0] for a in al if a["kind"] == "referee")
    assert refs == ["a1 - a2", "c1 - c2"]
    srcs = " ".join(a["text"] for a in al if a["kind"] == "source")
    assert "premierleague.com" in srcs and "faltan las estadísticas" not in srcs   # sin partidos jugados no falta nada
    assert "2 actualizaciones sin responder para Premier League" in srcs
    assert "3 actualizaciones sin responder para Champions League" in srcs
    assert "sin responder para LaLiga" not in srcs


def test_late_stats_alert(tmp_path):
    from pronosticador import pipeline
    now = dt.datetime(2026, 12, 31, 2, 0, tzinfo=dt.timezone.utc)
    upd = {"leagues": {lg: {"last_history_date": "2026-12-20"} for lg in ("SP1", "D1", "I1", "E0")}}
    rows = [("D1", 11, "FINISHED", "football-data.co.uk", 5),        # parón: lo último jugado ya tiene datos
            ("SP1", 5, "FINISHED", "football-data.org+espn", 5),     # aún dentro del plazo normal
            ("SP1", 20, "POSTPONED", None, None), ("SP1", 20, "AWARDED", "football-data.org", None),
            ("I1", 11, "FINISHED", "football-data.org+espn", 5),     # solo provisionales de ESPN
            ("I1", 10, "FINISHED", "football-data.co.uk", None),     # llegó sin córners
            ("I1", 9, "FINISHED", "football-data.co.uk", 5),         # un dato posterior no tapa los que faltan
            ("E0", 8, "TIMED", None, None)]                          # calendario sin actualizar
    with db.connect(tmp_path / "s.sqlite") as con:
        for i, (lg, days, status, src, hc) in enumerate(rows):
            kick = (now - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
            con.execute("INSERT INTO matches(match_key, league, season, kickoff_utc, home, away, status) "
                        "VALUES (?,?,2026,?,?,?,?)", (str(i), lg, kick, f"h{i}", f"a{i}", status))
            if src:
                con.execute("INSERT INTO outcomes(match_key, hg, ag, hc, source) VALUES (?,1,0,?,?)", (str(i), hc, src))
        al = {a["league"]: a["text"] for a in pipeline.alerts(con, now, upd)}
    assert set(al) == {"I1", "E0"}
    assert "de 2 partidos ya jugados" in al["I1"] and "el más antiguo del 20/12" in al["I1"]
    assert "de un partido ya jugado" in al["E0"] and "del 23/12" in al["E0"]


def test_fdorg_retries(monkeypatch):
    import requests
    from pronosticador import config, fdorg

    def resp(code):
        r = requests.Response()
        r.status_code, r._content = code, b'{"matches": []}'
        return r
    waits, codes = [], [500, 500, 500, 200]
    monkeypatch.setattr(config, "FDORG_TOKEN", "x")
    monkeypatch.setattr(fdorg, "_wait_left", 100.0)
    monkeypatch.setattr(fdorg, "FAILED", set())
    monkeypatch.setattr(fdorg.time, "time", lambda: 1e9 + 100 * len(codes))   # sin la pausa entre peticiones
    monkeypatch.setattr(fdorg, "_last_call", 0.0)
    monkeypatch.setattr(fdorg.time, "sleep", waits.append)

    def get(*a, **k):
        fdorg._last_call = 0.0
        return resp(codes.pop(0))
    monkeypatch.setattr(fdorg.requests, "get", get)
    assert fdorg.competition_matches("PL") == [] and not fdorg.FAILED   # respondió, aunque sin partidos
    assert waits == [5, 15, 40]
    # con el tope de espera casi gastado (quedan 40 s) se rinde antes, y queda anotado
    waits.clear()
    codes[:] = [500] * 4
    fdorg.competition_matches("CL")
    assert waits == [5, 15] and fdorg.FAILED == {"CL"}
    # un 403 no se reintenta
    waits.clear()
    codes[:] = [403, 200]
    fdorg.competition_matches("PL")
    assert codes == [200] and waits == []


def test_fdorg_fails_alert_only_when_repeated(tmp_path):
    from pronosticador import pipeline
    now = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)
    prev, seen = {}, []
    with db.connect(tmp_path / "a.sqlite") as con:
        for failed in (["E0"], ["E0", "CL"], ["CL"], [], ["E0"]):
            upd = {"fdorg": True, "fdorg_failed": failed}
            upd["fdorg_fails"] = pipeline.fdorg_fails(upd, prev)
            seen.append([a["league"] for a in pipeline.alerts(con, now, upd)])
            prev = upd
    assert seen == [[], ["E0"], ["CL"], [], []]


def test_fixtures_fallback_keeps_fdorg_data(tmp_path, monkeypatch):
    import pandas as pd
    from pronosticador import pipeline
    now = "2026-12-28T09:45:00Z"
    fx = pd.DataFrame([{"league": "E0", "date": dt.date(2026, 12, d), "time": "15:00", "home": h, "away": a, "referee": r}
                       for d, h, a, r in ((26, "Ipswich", "Brentford", "C Pawson"), (29, "Hull", "Leeds", "M Oliver"),
                                          (29, "Everton", "Man City", "A Taylor"))])
    monkeypatch.setattr(pipeline.fdcouk, "load_fixtures", lambda: fx)
    with db.connect(tmp_path / "t.sqlite") as con:
        up = lambda h, a, st, ref, hg, ag, utc: pipeline._upsert_match(
            con, "E0", 2026, 17, utc, h, a, 1, 2, st, ref, "football-data.org", hg, ag, "2026-12-26T18:00:00Z")
        up("Ipswich", "Brentford", "FINISHED", "John Brooks", 0, 0, "2026-12-26T15:00:00Z")
        pipeline._upsert_match(con, "E0", 2026, 18, "2026-12-29T19:30:00Z", "Hull", "Leeds", 3, 4, "POSTPONED", None,
                               "football-data.org", None, None, "2026-12-26T18:00:00Z")
        for _ in range(2):
            assert pipeline._fixtures_fallback(con, "E0", now) == 3
        g = lambda h, a: tuple(con.execute("SELECT status, matchday, referee, kickoff_utc FROM matches WHERE match_key=?",
                                           (db.match_key("E0", 2026, h, a),)).fetchone())
        assert g("Ipswich", "Brentford") == ("FINISHED", 17, "John Brooks", "2026-12-26T15:00:00Z")
        assert g("Hull", "Leeds") == ("POSTPONED", 18, "M Oliver", "2026-12-29T19:30:00Z")
        assert g("Everton", "Man City") == ("SCHEDULED", None, "A Taylor", "2026-12-29T15:00:00Z")


def test_referee_fails_alert_only_when_repeated(tmp_path):
    from pronosticador import pipeline
    now = dt.datetime(2026, 12, 20, 12, 0, tzinfo=dt.timezone.utc)
    prev, seen = {}, []
    with db.connect(tmp_path / "a.sqlite") as con:
        for e0 in ("error: 401", "error: 401", 0, "error: 401"):
            upd = {"referees": {"SP1": 0, "E0": e0}}
            upd["referee_fails"] = pipeline.referee_fails(upd, prev)
            seen.append(len(pipeline.alerts(con, now, upd)))
            prev = upd
    assert seen == [0, 1, 0, 0]


def test_premier_retries(monkeypatch):
    import pytest
    import requests
    from pronosticador import referees

    def resp(code):
        r = requests.Response()
        r.status_code, r._content = code, b'{"content": [{"id": 1}]}'
        return r
    waits, codes = [], [502, 503, 200]
    monkeypatch.setattr(referees.time, "sleep", waits.append)
    monkeypatch.setattr(referees.requests, "get", lambda *a, **k: resp(codes.pop(0)))
    assert referees._pl_upcoming() == [{"id": 1}]
    assert waits == [5, 15]
    codes[:] = [503] * 4
    with pytest.raises(requests.HTTPError):
        referees._pl_upcoming()
    assert codes == []
    # un 401 es un rechazo a la máquina: no se insiste
    waits.clear()
    codes[:] = [401, 200]
    with pytest.raises(requests.HTTPError):
        referees._pl_upcoming()
    assert codes == [200] and waits == []


def test_previas_plan(monkeypatch):
    import importlib.util
    from pathlib import Path
    spec = importlib.util.spec_from_file_location("previas", Path(__file__).parent.parent / "scripts" / "previas.py")
    monkeypatch.setattr("sys.argv", ["previas.py", "40,15", "340"])
    pv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pv)
    now = dt.datetime(2026, 12, 20, 12, 30, tzinfo=dt.timezone.utc)
    end = now + dt.timedelta(minutes=340)
    k = lambda h, m: dt.datetime(2026, 12, 20, h, m, tzinfo=dt.timezone.utc)
    plan = pv.plan(now, end, [k(13, 0), k(14, 0), k(18, 15)])
    # el de las 13:00 ya va tarde para la de 40 min: se lanza ya y luego la de 15 min
    assert [t for t, _ in plan] == [now, k(12, 45), k(13, 20), k(13, 45), k(17, 35), k(18, 0)]
    # pasadas periódicas: nunca más de 3 h entre dos ejecuciones, y ninguna pegada a una previa
    ts = [t for t, _ in plan]
    assert pv.periodic(now, end, k(12, 0), ts) == [k(16, 45)]
    assert pv.periodic(now, end, k(7, 0), []) == [now, k(15, 30)]
    assert pv.periodic(now, end, k(7, 0), [k(12, 50)]) == [k(15, 50)]


def test_espn_provisional_stats():
    from pronosticador import espn_stats
    comp = {"status": {"type": {"completed": True}}, "competitors": [
        {"homeAway": "home", "team": {"id": "1"}, "linescores": [{"displayValue": "1"}, {"displayValue": "1"}]},
        {"homeAway": "away", "team": {"id": "2"}, "linescores": [{"displayValue": "0"}, {"displayValue": "2"}]}]}
    stats = lambda c, y, r: [{"name": "wonCorners", "displayValue": str(c)}, {"name": "yellowCards", "displayValue": str(y)},
                             {"name": "redCards", "displayValue": str(r)}, {"name": "totalShots", "displayValue": "10"},
                             {"name": "shotsOnTarget", "displayValue": "4"}]
    card = lambda kind, team, who: {"type": {"type": kind}, "team": {"id": team}, "participants": [{"athlete": {"id": who}}]}
    d = {"header": {"competitions": [comp]},
         "boxscore": {"teams": [{"team": {"id": "1"}, "statistics": stats(6, 1, 0)},
                                {"team": {"id": "2"}, "statistics": stats(3, 1, 1)}]},
         # el visitante ve una amarilla y otro jugador es expulsado por doble amarilla
         "keyEvents": [card("yellow-card", "1", "a"), card("yellow-card", "2", "b"), card("yellow-card", "2", "c"),
                       card("red-card", "2", "c")]}
    st = espn_stats.parse_summary(d)
    assert (st["hthg"], st["htag"], st["hc"], st["ac"], st["hst"]) == (1, 0, 6, 3, 4)
    assert (st["hk"], st["ak"], st["hr"], st["ar"]) == (1, 4, 0, 1)   # 3 amarillas + 1 roja, como football-data.co.uk
    comp["status"]["type"]["completed"] = False
    assert espn_stats.parse_summary(d) is None


def test_outcomes_prefer_fdcouk(tmp_path):
    import pandas as pd
    from pronosticador import pipeline
    now = "2026-12-21T00:00:00Z"
    with db.connect(tmp_path / "t.sqlite") as con:
        pipeline._upsert_match(con, "SP1", 2026, 17, "2026-12-20T15:00:00Z", "Getafe", "Levante", 1, 2, "FINISHED",
                               None, "football-data.org", 1, 0, now)
        key = db.match_key("SP1", 2026, "Getafe", "Levante")
        empty = pd.DataFrame(columns=["season", "home", "away"])
        pipeline._update_outcomes(con, "SP1", empty, now, {key: {"hc": 4, "ac": 2, "hthg": 0, "htag": 0}})
        o = con.execute("SELECT * FROM outcomes WHERE match_key=?", (key,)).fetchone()
        assert (o["source"], o["hg"], o["hc"]) == ("football-data.org+espn", 1, 4)
        csv = pd.DataFrame([{"season": 2026, "home": "Getafe", "away": "Levante", "hg": 1, "ag": 0, "hc": 5, "ac": 2,
                             "referee": None}])
        pipeline._update_outcomes(con, "SP1", csv, now, {key: {"hc": 4, "ac": 2}})
        o = con.execute("SELECT * FROM outcomes WHERE match_key=?", (key,)).fetchone()
        assert (o["source"], o["hc"]) == ("football-data.co.uk", 5)


def test_drift_flags_only_with_enough_data():
    from pronosticador import drift
    pay = {"goals": {"p_home": 0.6, "p_draw": 0.25, "p_away": 0.15, "over_2.5": 0.7, "btts": 0.4},
           "corners": {"over_9.5": 0.8}}
    won = {"hg": 2, "ag": 0, "hc": 3, "ac": 2}
    ps = drift.picks(pay, won)
    assert ("1X2", 0.6, 1) in ps and ("Ambos marcan", 0.6, 1) in ps
    assert ("Más/menos 2,5 goles", 0.7, 0) in ps and ("Más/menos 9,5 córners", 0.8, 0) in ps
    few = drift.summarize([("SP1", ps)] * 10)
    assert all(g["status"] == "pocos_datos" for g in few["leagues"]["SP1"]["markets"])
    many = drift.summarize([("SP1", ps)] * 60)
    st = {g["label"]: g["status"] for g in many["leagues"]["SP1"]["markets"]}
    assert st["Más/menos 9,5 córners"] == "acierta_menos" and st["1X2"] == "acierta_mas"
    assert {f["label"] for f in drift.flagged(many)} >= {"Más/menos 9,5 córners", "1X2"}


def test_web_version_consistent():
    """index.html (?v=), app.js (APP_VERSION) y version.json deben llevar la misma versión para que avise de actualizar."""
    import re
    from pathlib import Path
    docs = Path(__file__).resolve().parent.parent / "docs"
    html = (docs / "index.html").read_text()
    vs = set(re.findall(r"\?v=([0-9a-z]+)", html))
    app = re.search(r'APP_VERSION = "([0-9a-z]+)"', (docs / "app.js").read_text()).group(1)
    assert vs == {app} == {json.loads((docs / "version.json").read_text())["version"]}


def test_web_1x2_sums_100():
    """Los tres porcentajes que enseña la web suman siempre 100 y cada uno queda a un punto o menos del valor real."""
    import re
    import shutil
    import subprocess
    from pathlib import Path
    if not shutil.which("node"):
        pytest.skip("hace falta node")
    src = (Path(__file__).resolve().parent.parent / "docs" / "app.js").read_text()
    code = "\n".join(re.search(rx, src, re.M | re.S).group(0) for rx in (r"^const pct = .*?;$", r"^function pct1x2.*?^}$"))
    cases = [[0.135, 0.2253, 0.6397], [0.2845, 0.3015, 0.4139], [0.2634, 0.2634, 0.4732], [1, 0, 0], [1 / 3] * 3]
    cases += [[round(float(x), 4) for x in p] for p in np.random.default_rng(1).dirichlet([2, 2, 2], 5000)]
    code += """
      const cases = JSON.parse(require("fs").readFileSync(0, "utf8"));
      console.log(JSON.stringify(cases.map(([p_home, p_draw, p_away]) => pct1x2({ p_home, p_draw, p_away }))));"""
    run = subprocess.run(["node", "-e", code], input=json.dumps(cases), capture_output=True, text=True, check=True)
    for ps, shown in zip(cases, json.loads(run.stdout), strict=True):
        ns = [int(x.rstrip("%")) for x in shown]
        assert sum(ns) == 100, (ps, shown)
        assert all(abs(n - 100 * p) < 1.02 for n, p in zip(ns, ps)), (ps, shown)


def test_expected_score_follows_1x2_favourite():
    from pronosticador.evaluation import expected_score
    g = {"p_home": 0.52, "p_draw": 0.24, "p_away": 0.24,
         "top_scores": [{"score": "1-1", "p": 0.12}, {"score": "2-1", "p": 0.10}, {"score": "1-0", "p": 0.08}]}
    assert expected_score(g)["score"] == "2-1"
    g["p_draw"], g["p_home"] = 0.52, 0.24
    assert expected_score(g)["score"] == "1-1"
    m = match_metrics({"goals": {**g, "over_2.5": 0.5, "btts": 0.5}}, {"hg": 1, "ag": 1})
    assert m["hit_score"] == 1 and m["hit_score_pick"] == 1


def test_dump_does_not_publish_xg(tmp_path):
    p, d = tmp_path / "t.sqlite", tmp_path / "t.sql"
    with db.connect(p) as con:
        con.execute("INSERT INTO outcomes(match_key, hg, ag, hxg, axg, source) VALUES ('k', 1, 0, 1.7, 0.4, 'x')")
    db.dump(p, d)
    assert "1.7" not in d.read_text()
    with db.connect(p) as con:   # la base local no se toca
        assert con.execute("SELECT hxg FROM outcomes").fetchone()[0] == 1.7


def test_corners_use_shots():
    import numpy as np
    import pandas as pd
    from pronosticador.models import CountModel
    rng = np.random.default_rng(1)
    teams = list("ABCDEFGH")
    rows = [{"date": dt.date(2026, 1, 1) + dt.timedelta(days=i // 4), "home": h, "away": a, "hc": rng.poisson(5),
             "ac": rng.poisson(5), "hs": 25 if h == "A" else 10, "as_": 25 if a == "A" else 10}
            for i, (h, a) in enumerate([(h, a) for _ in range(3) for h in teams for a in teams if h != a])]
    d = pd.DataFrame(rows)
    ref = dt.date(2026, 6, 1)
    own = CountModel("hc", "ac").fit(d, ref)
    mix = CountModel("hc", "ac", aux=("hs", "as_"), w_own=0.6).fit(d, ref)
    assert mix.means("A", "B")[0] > own.means("A", "B")[0]          # quien más remata sube
    assert abs(mix.league_mean - own.league_mean) < 1e-9            # la media se mide con córners reales
    # sin la columna de apoyo, o con peso 1, es el modelo de siempre
    assert CountModel("hc", "ac", aux=("x", "y"), w_own=0.6).fit(d, ref).params == own.params


def test_referee_title_ignored():
    assert names.referee_key("Dr. Robin Braun", "D1") == names.referee_key("Robin Braun", "D1") == "Robin Braun"
    assert names.referee_key("Drazen Petrovic", "D1") == "Drazen Petrovic"


def test_italian_surname_to_full_name():
    from pronosticador.referees import referee_from_surname as f
    known = ["Juan Luca Sacchi", "Marco Di Bello", "Maria Caputi", "Fabio Maresca", "Luca Rossi", "Marco Rossi"]
    assert f("SACCHI J.L.", known) == f("SACCHI J. L.", known) == "Juan Luca Sacchi"
    assert f("DI BELLO", known) == "Marco Di Bello"
    assert f("MARESCA F.", known) == "Fabio Maresca"
    assert f("FERRIERI CAPUTI", known) == "Maria Caputi"
    assert f("ROSSI M.", known) == "Marco Rossi"
    assert f("ROSSI", known) == "Rossi"          # hay dos: no se elige
    assert f("MAZZONI", known) == "Mazzoni"


def test_highlightly_keeps_quota_for_referees(tmp_path, monkeypatch):
    from pronosticador import highlightly as hl
    monkeypatch.setattr(hl, "DIR", tmp_path / "hl")
    monkeypatch.setattr(hl, "key", lambda: "k")
    asked = []
    monkeypatch.setattr(hl, "_get", lambda path, b, **p: asked.append(p.get("leagueName")))

    class Noon(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 3, 1, 0, tzinfo=tz)
    monkeypatch.setattr(hl.dt, "datetime", Noon)
    with db.connect(tmp_path / "t.db") as con:
        for i, (h, k, st) in enumerate((("Roma", "2027-01-03T19:45:00Z", "TIMED"),
                                        ("Milan", "2026-12-20T19:45:00Z", "FINISHED"))):
            con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status) "
                        "VALUES (?,'I1',2026,?,'Lazio',?,?)", (str(i), h, k, st))
        b = hl.Budget()
        b.used_today = hl.DAILY_CAP - hl.RESERVE_PER_MATCH
        hl.sync(con, b)
        assert asked == []                              # el historial no toca lo reservado
        con.execute("UPDATE matches SET referee='X' WHERE match_key='0'")
        hl.sync(con, b)
        assert asked == ["Serie A"]


def test_italian_referee_from_highlightly(tmp_path, monkeypatch):
    from pronosticador import config, fdorg, highlightly as hl
    monkeypatch.setattr(hl, "DIR", tmp_path / "hl")
    monkeypatch.setattr(hl, "key", lambda: "k")
    monkeypatch.setattr(fdorg, "past_referees", lambda *a: [{"referee": "Antonio Rapuano"}])
    now = dt.datetime.now(dt.timezone.utc)
    iso = lambda h: (now + dt.timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    kick, ref, state, asked = iso(5), None, "Not started", []

    def get(path, budget, **p):
        asked.append(path)
        if path == "/matches":
            assert p["countryCode"] == "IT"
            return {"data": [{"id": 7, "homeTeam": {"name": "AS Roma"}, "awayTeam": {"name": "Lazio"}}]}
        return [{"id": 7, "date": kick, "state": {"description": state}, "homeTeam": {"id": 1, "name": "AS Roma"},
                 "awayTeam": {"id": 2, "name": "Lazio"}, "referee": {"name": ref}}]
    monkeypatch.setattr(hl, "_get", get)
    with db.connect(tmp_path / "t.db") as con:
        con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status) "
                    "VALUES ('x','I1',2026,'Roma','Lazio',?,'TIMED')", (kick,))
        read = lambda: con.execute("SELECT referee FROM matches").fetchone()[0]
        hl.sync(con)
        n = len(asked)
        assert read() is None and "/matches/7" in asked
        hl.sync(con)                                    # aún sin árbitro y recién preguntado: no se gasta cupo
        assert read() is None and len(asked) == n
        ref = "Rapuano, Andrea"
        p = hl._match_path(7)
        old = json.loads(p.read_text())
        p.write_text(json.dumps({**old, "fetched_at": iso(-3)}))
        hl.sync(con)
        assert read() == "Antonio Rapuano"              # el nombre del historial, aunque Highlightly ponga otro de pila
        # al terminar se vuelve a pedir, porque lo guardado era de antes del partido
        kick, state = iso(-4), "Finished"
        p.write_text(json.dumps({**old, "fetched_at": iso(-9)}))
        con.execute("UPDATE matches SET kickoff_utc=?, status='FINISHED'", (kick,))
        lists = list((tmp_path / "hl" / "lists").glob("*"))
        lists[0].rename(lists[0].with_name(f"I1_{kick[:10]}.json")) if lists else None
        hl.sync(con)
        assert json.loads(p.read_text())["state"] == "Finished"
        n = len(asked)
        hl.sync(con)
        assert len(asked) == n


def test_small_changes_do_not_save_new_version(tmp_path):
    future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    pay = lambda p, ab=0.9, ref=None: {"fingerprint": {"p_home": p, "corners": 9.96, "abs": [ab, 1.0], "referee": ref}}
    with db.connect(tmp_path / "t.sqlite") as con:
        add = lambda x: db.add_prediction(con, "k", future, "v", None, x)
        assert add(pay(0.4949))
        assert not add(pay(0.4951)) and not add(pay(0.4949, 0.905))   # antes el redondeo creaba otra versión
        assert add(pay(0.51)) and add(pay(0.51, 0.88)) and add(pay(0.51, 0.88, "X"))
        assert not add(pay(0.515, 0.88, "X")) and add(pay(0.521, 0.88, "X"))   # se compara con la última guardada


def test_champions_match_not_duplicated(tmp_path):
    from pronosticador import pipeline
    future = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=9)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def up(con, home, stage="LEAGUE_STAGE", hg=None, away="Barcelona", ids=(524, 81)):
        k = pipeline._upsert_match(con, "CL", 2026, 1, future, home, away, *ids, "TIMED", None, "x", hg, 0, "n", stage)
        con.execute("UPDATE matches SET stage=? WHERE match_key=?", (stage, k))
        return k
    n = lambda con: con.execute("SELECT COUNT(*) FROM matches").fetchone()[0]
    with db.connect(tmp_path / "t.sqlite") as con:
        up(con, "PSG")
        assert up(con, "Paris SG") == "CL-2026-Paris SG-Barcelona" and n(con) == 1
        # el mismo cruce en octavos es otro partido y no hereda el marcador de la liguilla
        up(con, "Paris SG", hg=3)
        k = up(con, "Paris SG", "LAST_16")
        assert n(con) == 2 and con.execute("SELECT hg FROM matches WHERE match_key=?", (k,)).fetchone()[0] is None
        # con pronóstico guardado se conserva la clave y solo cambia el nombre que se muestra
        db.add_prediction(con, k, future, "v", None, {"fingerprint": {"a": 1}})
        assert up(con, "Paris", "LAST_16") == k and n(con) == 2
        assert con.execute("SELECT home FROM matches WHERE match_key=?", (k,)).fetchone()[0] == "Paris"


def test_calibrated_line_keeps_order():
    from pronosticador.forecast import apply_calibration
    out = {"goals": {"p_home": .4, "p_draw": .3, "p_away": .3, "over_2.5": .5, "btts": .5},
           "corners": {"over_8.5": 0.60, "over_9.5": 0.75, "over_10.5": 0.70}}
    apply_calibration(out, {"corners_over_9.5": [0.16, 0.3]})
    c = out["corners"]
    assert c["over_8.5"] >= c["over_9.5"] >= c["over_10.5"] and c["over_9.5"] < 0.7


def test_one_league_failing_does_not_stop_the_rest(tmp_path, monkeypatch):
    from pronosticador import config, pipeline
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    monkeypatch.setattr(config, "SITE_DATA_DIR", tmp_path)

    def fail(*a, **k):
        raise RuntimeError("Sin histórico")
    monkeypatch.setattr(pipeline, "history", fail)
    monkeypatch.setattr(pipeline, "_DOM", {})
    out = pipeline.predict()
    assert all("error" in out[lg] for lg in config.LEAGUES)
    with pytest.raises(RuntimeError):   # si fallan todas, que se note
        pipeline.update()
    with db.connect() as con:
        al = pipeline.alerts(con, dt.datetime.now(dt.timezone.utc), {"leagues": {"D1": {"error": "x"}}})
    assert [a["kind"] for a in al] == ["source"] and "Bundesliga" in al[0]["text"]


def test_serie_a_referee_two_days_before_and_rechecked(tmp_path, monkeypatch):
    from pronosticador import fdorg, highlightly as hl
    monkeypatch.setattr(hl, "DIR", tmp_path / "hl")
    monkeypatch.setattr(hl, "key", lambda: "k")
    monkeypatch.setattr(fdorg, "past_referees", lambda *a: [{"referee": "Marco Guida"}, {"referee": "Fabio Maresca"}])
    clock = [dt.datetime(2027, 1, 1, 1, 0, tzinfo=dt.timezone.utc)]

    class Fake(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls.fromtimestamp(clock[0].timestamp(), tz)
    monkeypatch.setattr(hl.dt, "datetime", Fake)
    kick, ref, asked = "2027-01-02T19:45:00Z", "Guida, Marco", []

    def get(path, budget, **p):
        asked.append(path)
        if path == "/matches":
            return {"data": [{"id": 7, "homeTeam": {"name": "Monza"}, "awayTeam": {"name": "AC Milan"}}]}
        return [{"id": 7, "date": kick, "homeTeam": {"id": 1}, "awayTeam": {"id": 2}, "referee": {"name": ref}}]
    monkeypatch.setattr(hl, "_get", get)
    with db.connect(tmp_path / "t.db") as con:
        con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status) "
                    "VALUES ('x','I1',2026,'Monza','Milan',?,'TIMED')", (kick,))
        read = lambda: con.execute("SELECT referee FROM matches").fetchone()[0]
        hl.sync(con)
        assert read() == "Marco Guida"
        n, ref = len(asked), "Maresca, Fabio"
        clock[0] += dt.timedelta(hours=24)              # aún faltan más de 9 h: no se gasta cupo
        hl.sync(con)
        assert len(asked) == n and read() == "Marco Guida"
        clock[0] += dt.timedelta(hours=12)              # el mismo día se mira una vez más
        hl.sync(con)
        hl.sync(con)
        assert len(asked) == n + 1 and read() == "Fabio Maresca"
        ref = None                                      # si deja de darlo, no se borra
        hl._match_path(7).unlink()
        hl.sync(con)
        assert read() == "Fabio Maresca"


def test_history_leaves_quota_for_recheck_and_tomorrow(tmp_path, monkeypatch):
    from pronosticador import highlightly as hl
    monkeypatch.setattr(hl, "DIR", tmp_path / "hl")
    monkeypatch.setattr(hl, "key", lambda: "k")
    monkeypatch.setattr(hl, "_get", lambda *a, **k: None)

    class Dawn(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 2, 5, 0, tzinfo=tz)
    monkeypatch.setattr(hl.dt, "datetime", Dawn)
    with db.connect(tmp_path / "t.db") as con:
        for k, lg, h, when, r, src in (("a", "I1", "Monza", "2027-01-02T19:45:00Z", "Marco Guida", "highlightly"),
                                       ("b", "SP1", "Celta", "2027-01-03T13:00:00Z", None, None)):
            con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status, referee, "
                        "referee_source) VALUES (?,?,2026,?,'X',?,'TIMED',?,?)", (k, lg, h, when, r, src))
        b = hl.Budget()
        hl.sync(con, b)
        assert b.reserve == 1 + hl.RESERVE_EARLY


def test_english_referee_names():
    from pronosticador.referees import english_referee as f, same_english
    known = ["Chris Kavanagh", "Tony Harrington", "Lewis Smith", "Joshua Smith", "Andy Madley", "Adrian Gillett"]
    assert f("Kavanagh, Christopher", known) == "Chris Kavanagh"
    assert f("Harrington, Anthony", known) == "Tony Harrington"
    assert f("Madley, Andrew", known) == "Andy Madley"
    assert f("Smith, Josh", known) == "Joshua Smith"
    assert f("Gillett, Jarred", known) == "Jarred Gillett"      # otro Gillett: no se confunden
    assert f("Bell, James", known) == "James Bell"
    assert not same_english("Lewis Smith", "Joshua Smith")


def test_premier_referee_from_highlightly(tmp_path, monkeypatch):
    from pronosticador import highlightly as hl, referees
    monkeypatch.setattr(hl, "DIR", tmp_path / "hl")
    monkeypatch.setattr(hl, "key", lambda: "k")
    now = dt.datetime.now(dt.timezone.utc)
    kick = (now + dt.timedelta(hours=28)).strftime("%Y-%m-%dT%H:%M:%SZ")
    ref, asked = None, []

    def get(path, budget, **p):
        asked.append(path)
        budget.spend()
        if path == "/matches":
            return {"data": [{"id": 9, "homeTeam": {"name": "Everton"}, "awayTeam": {"name": "Fulham"}}]}
        return [{"id": 9, "date": kick, "homeTeam": {"id": 1}, "awayTeam": {"id": 2}, "referee": {"name": ref}}]
    monkeypatch.setattr(hl, "_get", get)
    with db.connect(tmp_path / "t.db") as con:
        for k, h, a, when, r, src in (("x", "Everton", "Fulham", kick, None, None),
                                      ("y", "Fulham", "Everton", "2026-08-20T19:00:00Z", "Chris Kavanagh", "football-data.org")):
            con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status, referee, "
                        "referee_source) VALUES (?,'E0',2026,?,?,?,'TIMED',?,?)", (k, h, a, when, r, src))
        read = lambda: con.execute("SELECT referee FROM matches WHERE match_key='x'").fetchone()[0]
        hl.sync(con)
        n = len(asked)
        assert read() is None and "/matches/9" in asked
        hl.sync(con)                                    # no se repite hasta pasadas 6 h
        assert len(asked) == n
        p = hl._match_path(9)
        ago = (now - dt.timedelta(hours=7)).isoformat()
        p.write_text(json.dumps({**json.loads(p.read_text()), "fetched_at": ago}))
        ref = "Kavanagh, Christopher"
        hl.sync(con)
        assert read() == "Chris Kavanagh"
        # la web de la Premier no lo cambia si es el mismo, y sí si han puesto a otro
        fx = [{"id": 5, "teams": [{"team": {"name": "Everton"}}, {"team": {"name": "Fulham"}}]}]
        monkeypatch.setattr(referees, "_pl_upcoming", lambda: fx)
        monkeypatch.setattr(referees, "_pl_referee", lambda i: "Christopher Kavanagh")
        referees.sync_premier(con, now)
        assert read() == "Chris Kavanagh"
        monkeypatch.setattr(referees, "_pl_referee", lambda i: "Michael Oliver")
        referees.sync_premier(con, now)
        assert read() == "Michael Oliver"


def test_premier_does_not_use_quota_kept_for_other_leagues(tmp_path, monkeypatch):
    from pronosticador import highlightly as hl
    monkeypatch.setattr(hl, "DIR", tmp_path / "hl")
    monkeypatch.setattr(hl, "key", lambda: "k")
    asked = []
    monkeypatch.setattr(hl, "_get", lambda path, b, **p: asked.append(p.get("leagueName")))

    class Night(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 3, 1, 0, tzinfo=tz)
    monkeypatch.setattr(hl.dt, "datetime", Night)
    with db.connect(tmp_path / "t.db") as con:
        for k, lg, h in (("a", "I1", "Roma"), ("b", "E0", "Everton")):
            con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status) "
                        "VALUES (?,?,2026,?,'Lazio','2027-01-03T19:45:00Z','TIMED')", (k, lg, h))
        b = hl.Budget()
        b.used_today = hl.DAILY_CAP - hl.RESERVE_PER_MATCH
        hl.sync(con, b)
        assert asked == []
        b.used_today = 0
        hl.sync(con, b)
        assert "Premier League" in asked


def _web_functions(names):
    """Trozos de docs/app.js para probarlos con node sin navegador."""
    import re
    from pathlib import Path
    src = (Path(__file__).resolve().parent.parent / "docs" / "app.js").read_text()
    return "\n".join(re.search(rf"^(function {n}\(.*?^}}$|const {n} = .*?;(?:\s*//[^\n]*)?$)", src, re.M | re.S).group(0) for n in names)


def test_report_covers_every_market_and_web_matches_python():
    """El informe evalúa todas las líneas que se pronostican, y la web y Python dan lo mismo en cada partido."""
    import shutil
    import subprocess
    from pronosticador import drift
    from pronosticador.forecast import CARD_LINES, CORNER_LINES, EXTRA
    from pronosticador.models import goal_markets
    from pronosticador.pipeline import _slim_full
    assert {k: v[1] for k, v in ((c[0], c) for c in drift.COUNTS)} == {
        **{k: v[2] for k, v in EXTRA.items()}, "corners": CORNER_LINES, "cards": CARD_LINES}
    rng, matches, py = np.random.default_rng(3), [], []
    for i in range(300):
        lh, la = rng.uniform(0.4, 2.8, 2)
        k = np.arange(9)
        fact = np.array([math.factorial(x) for x in k])
        m = np.outer(np.exp(-lh) * lh ** k / fact, np.exp(-la) * la ** k / fact)
        pay = {"goals": goal_markets(m / m.sum()), "red": {"p_any": float(rng.uniform(0, 0.7))}}
        for key, lines, _, _ in drift.COUNTS:
            ps = np.sort(rng.uniform(0, 1, len(lines)))[::-1]
            pay[key] = {"mean": 5.0, **{f"over_{x}": float(p) for x, p in zip(lines, ps)}}
        res = dict(zip(("hg", "ag", "hc", "ac", "hk", "ak", "hr", "ar", "hs", "as_", "hst", "ast", "hthg", "htag"),
                       map(int, rng.poisson([1.5, 1.2, 5, 4, 2, 2, .1, .1, 14, 12, 5, 4, .7, .5]))))
        if i % 10 == 0:   # sin estadísticas todavía
            res = {k: v if k in ("hg", "ag") else None for k, v in res.items()}
        ps = drift.all_picks(pay, res)
        assert len(ps) == (40 if i % 10 else 11)
        py.append(ps)
        matches.append({"key": f"SP1-2026-A{i}-B", "league": "SP1", "home": f"A{i}", "away": "B", "result": res,
                        "prediction": {**_slim_full(pay), "top_scores": pay["goals"]["top_scores"]}})
    if not shutil.which("node"):
        pytest.skip("hace falta node")
    code = _web_functions(["pct", "pct1x2", "expectedScore", "LINES", "NOT_PROV", "MAIN", "total2", "comma", "picksOf", "marketStats"]) + "\nconst STAT_KEYS = %s;" % json.dumps(list(drift.STAT_KEYS))
    code += """
      const ms = JSON.parse(require("fs").readFileSync(0, "utf8"));
      const next = picksOf({ ...ms[1], result: undefined });
      console.log(JSON.stringify({ stats: marketStats(ms), min: { 0.6: marketStats(ms, 0.6), 0.7: marketStats(ms, 0.7), 0.8: marketStats(ms, 0.8) },
        next: next.map((x) => [x.key, x.hit, x.real]), picks: ms.map((m) => picksOf(m).filter((x) => x.hit != null)
        .map((x) => [x.key, x.p, +x.hit, x.main])) }));"""
    web = json.loads(subprocess.run(["node", "-e", code], input=json.dumps(matches), capture_output=True, text=True, check=True).stdout)
    for a, b in zip(py, web["picks"], strict=True):
        assert [(x[0], x[2], x[0] in drift.WATCHED) for x in a] == [(x[0], x[2], x[3]) for x in b]
        assert all(abs(x[1] - y[1]) < 1e-9 for x, y in zip(a, b))
    stats = {r["label"]: r for r in drift.market_stats(py)}
    assert len(stats) == 40
    for r in web["stats"]:
        s = stats[r["label"]]
        assert (s["n"], s["hits"], s["base"]) == (r["n"], r["hits"], r["base"])
        assert s["only"] - s["only_base"] == s["hits"] - s["base"] == r["only"] - r["only_base"]
    # con seguridad mínima, igual en los dos sitios (salvo empates en cuál es la respuesta más habitual)
    for t in drift.MIN_PROBS:
        for r in web["min"][str(t)]:
            v = dict(zip(drift.STAT_KEYS, stats[r["label"]]["min"][str(t)]))
            assert (v["n"], v["hits"]) == (r["n"], r["hits"])
            assert v["base"] == r["base"] or 2 * stats[r["label"]]["base"] == stats[r["label"]]["n"] or "arcador" in r["label"] or "Resultado" in r["label"]
    # un partido por jugar da los mismos pronósticos, sin acierto y sin inventar resultado
    assert len(web["next"]) == 38 and all(hit is None and real == "pendiente" for _, hit, real in web["next"])


def test_market_stats_easy_market_has_no_advantage():
    """Acertar siempre lo más habitual no es mérito: ventaja cero aunque el acierto sea del 90 %."""
    from pronosticador import drift
    easy = [[("Más/menos 0,5 goles", 0.9, int(i % 10 > 0), i % 10 > 0)] for i in range(100)]
    r = drift.market_stats(easy)[0]
    assert (r["hits"], r["base"], r["only"], r["only_base"]) == (90, 90, 0, 0)
    good = [[("Ambos marcan", 0.8, 1, i % 2 == 0)] for i in range(100)]
    r = drift.market_stats(good)[0]
    assert (r["hits"], r["base"], r["only"], r["only_base"]) == (100, 50, 50, 0)


def test_web_rounds():
    """Las eliminatorias de la Champions y las temporadas no se mezclan con jornadas del mismo número."""
    import shutil
    import subprocess
    if not shutil.which("node"):
        pytest.skip("hace falta node")
    code = _web_functions(["STAGES", "roundOf", "roundsOf"]) + """
      const m = (key, league, matchday, kickoff) => ({ key, league, matchday, kickoff });
      const rs = roundsOf([m("CL-2026-A-PSV", "CL", 1, "2026-09-10"), m("CL-2026-A-B-LAST_16", "CL", 1, "2027-03-10"),
        m("CL-2026-B-A-LAST_16", "CL", 2, "2027-03-17"), m("E0-2026-A-B", "E0", 1, "2026-08-10"),
        m("E0-2027-A-B", "E0", 1, "2027-08-10"), m("E0-2026-C-D", "E0", 1, "2027-02-10"), m("E0-2026-E-F", "E0", 1, "2026-08-11"), m("CL-2026-A-B-FINAL", "CL", null, "2027-05-30")]);
      console.log(JSON.stringify(rs.map((r) => [r.id, r.name, r.ms.length])));"""
    out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
    assert out == [["E0|2027|1", "Jornada 1", 1], ["CL|2026|FINAL", "Final", 1], ["CL|2026|LAST_16", "Octavos", 2],
                   ["CL|2026|1", "Jornada 1", 1], ["E0|2026|1", "Jornada 1", 3]]


def test_extra_time_counts_90_minutes(monkeypatch):
    from pronosticador import fdorg
    base = {"utcDate": "2027-03-10T20:00:00Z", "status": "FINISHED"}
    reg = {**base, "score": {"duration": "REGULAR", "fullTime": {"home": 2, "away": 0}}}
    pens = {**base, "score": {"duration": "PENALTY_SHOOTOUT", "fullTime": {"home": 6, "away": 5},
                              "regularTime": {"home": 1, "away": 1}, "extraTime": {"home": 0, "away": 0}}}
    monkeypatch.setattr(fdorg, "_get", lambda *a, **k: {"matches": [reg, pens]})
    a, b = fdorg.competition_matches("CL")
    assert (a["hg"], a["ag"], a["extra_time"]) == (2, 0, False)
    assert (b["hg"], b["ag"], b["extra_time"]) == (1, 1, True)


def test_next_rounds_enter_alone(tmp_path, monkeypatch):
    """Resultado sin estadísticas, provisionales y oficiales; aplazado; y ganado en los despachos."""
    from pronosticador import config, pipeline
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "x.sqlite")
    monkeypatch.setattr(config, "SITE_DATA_DIR", tmp_path)
    g = goal_markets(np.outer([.3, .4, .3], [.5, .3, .2]))
    pay = {"goals": g, "sot": {"mean": 9.0, "mean_home": 5.0, "mean_away": 4.0, "over_8.5": 0.6}, "red": {"p_any": 0.1, "expected": 0.1}}
    now = dt.datetime.now(dt.timezone.utc)
    iso = lambda days: (now + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect() as con:
        for k, status, kick in (("SP1-2026-A-B", "FINISHED", -1), ("SP1-2026-C-D", "POSTPONED", -1), ("SP1-2026-E-F", "AWARDED", -1)):
            _, _, h, a = k.split("-")
            con.execute("INSERT INTO matches(match_key, league, season, matchday, kickoff_utc, home, away, status) VALUES (?,'SP1',2026,18,?,?,?,?)",
                        (k, iso(kick), h, a, status))
            con.execute("INSERT INTO predictions(match_key, created_at, kickoff_utc, model_version, payload) VALUES (?,?,?,'1',?)",
                        (k, iso(-2), iso(kick), json.dumps(pay)))
        for k in ("SP1-2026-A-B", "SP1-2026-E-F"):
            con.execute("INSERT INTO outcomes(match_key, hg, ag, source) VALUES (?, 3, 0, 'football-data.org')", (k,))

    def published():
        pipeline.evaluate()
        pipeline.build_site()
        return json.loads((tmp_path / "history.json").read_text())["matches"]
    (m,) = published()
    assert m["key"] == "SP1-2026-A-B" and m["result"]["hst"] is None and m["provisional"]
    for src, prov in (("football-data.org+espn", True), ("football-data.co.uk", False)):
        with db.connect() as con:
            con.execute("UPDATE outcomes SET hst=6, ast=4, source=? WHERE match_key='SP1-2026-A-B'", (src,))
        (m,) = published()
        assert (m["result"]["hst"], m["provisional"], m["prediction"]["sot"]["over_8.5"]) == (6, prov, 0.6)


def _archive_db(tmp_path):
    """Base con 30 pronósticos antiguos, 1 reciente y 1 de un partido por jugar (con textos difíciles)."""
    p, d = tmp_path / "a.sqlite", tmp_path / "a.sql"
    now = dt.datetime.now(dt.timezone.utc)
    iso = lambda days: (now + dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect(p) as con:
        for i, kick in enumerate([-20] * 30 + [-2, 3]):
            con.execute("INSERT INTO predictions(match_key, created_at, kickoff_utc, model_version, referee_used, payload)"
                        " VALUES (?,?,?,'1',?,?)", (f"k{i % 7}", iso(kick - 1), iso(kick), None if i % 2 else "Peñа O'Neil\u2028\n",
                                                    json.dumps({"i": i, "ñ": 0.12345}, ensure_ascii=False)))
    return p, d


def _preds(p):
    with db.connect(p) as con:
        return [tuple(r) for r in con.execute("SELECT * FROM predictions ORDER BY id")]


def test_archive_keeps_predictions_identical(tmp_path, monkeypatch):
    p, d = _archive_db(tmp_path)
    before = _preds(p)
    db.dump(p, d)
    assert not (tmp_path / "archivo").exists()          # aún no hay bastante para un archivo
    monkeypatch.setattr(db, "ARCHIVE_MIN_BYTES", 1)
    db.dump(p, d)
    (f,) = (tmp_path / "archivo").iterdir()
    raw = f.read_bytes()
    assert d.read_text().count('INSERT INTO "predictions"') == 2
    db.dump(p, d)                                       # repetir no crea ni cambia archivos
    p2 = tmp_path / "b.sqlite"
    db.restore(p2, d)
    assert _preds(p) == _preds(p2) == before
    text = d.read_text()
    db.dump(p2, d)
    assert d.read_text() == text and [x.read_bytes() for x in (tmp_path / "archivo").iterdir()] == [raw]
    with db.connect(p2) as con:                         # siguen siendo inmutables y los números no se reutilizan
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("DELETE FROM predictions WHERE id=1")
        assert db.add_prediction(con, "k0", None, "1", None, {"fingerprint": {"x": 1}})
        assert con.execute("SELECT MAX(id) FROM predictions").fetchone()[0] == 33
    later = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.dump(p2, d, now=later)                           # el segundo lote va a otro archivo
    assert len(list((tmp_path / "archivo").iterdir())) == 2 and f.read_bytes() == raw
    p3 = tmp_path / "c.sqlite"
    db.restore(p3, d)
    assert _preds(p3) == _preds(p2) and len(_preds(p3)) == 33


@pytest.mark.parametrize("damage", ["missing", "changed"])
def test_archive_damage_stops_without_losing(tmp_path, monkeypatch, damage):
    p, d = _archive_db(tmp_path)
    monkeypatch.setattr(db, "ARCHIVE_MIN_BYTES", 1)
    db.dump(p, d)
    (f,) = (tmp_path / "archivo").iterdir()
    f.unlink() if damage == "missing" else f.write_bytes(f.read_bytes()[:-1] + b"x")
    text, p2 = d.read_text(), tmp_path / "b.sqlite"
    with pytest.raises(db.ArchiveError):
        db.restore(p2, d)
    assert not p2.exists() and not list(tmp_path.glob("*.tmp"))     # no queda una base a medias
    with pytest.raises(db.ArchiveError):
        db.dump(p, d)
    assert d.read_text() == text                                    # ni se pisa el volcado


def test_archives_are_committed():
    """Si un workflow guardara el volcado sin los archivos, se perderían los pronósticos archivados."""
    from pronosticador import config
    adds = [x for f in (config.ROOT / ".github/workflows").glob("*.yml") for x in f.read_text().splitlines()
            if "git add" in x and "pronosticador.sql" in x]
    assert len(adds) == 2 and all("data/archivo" in x for x in adds)


def test_size_alert(tmp_path, monkeypatch):
    from pronosticador import config, pipeline
    monkeypatch.setattr(config, "DB_DUMP_PATH", tmp_path / "pronosticador.sql")
    monkeypatch.setattr(config, "SITE_DATA_DIR", tmp_path)
    config.DB_DUMP_PATH.write_text("x" * 2000)
    with db.connect(tmp_path / "t.sqlite") as con:
        size = lambda: [a["text"] for a in pipeline.alerts(con, dt.datetime.now(dt.timezone.utc), {}) if a["kind"] == "size"]
        assert size() == []
        monkeypatch.setattr(pipeline, "SIZE_ALERT_MB", 0.001)
        assert len(size()) == 1 and "pronosticador.sql" in size()[0]


def _cards_rows(n=1600):
    """Partidos inventados en los que los derbis tienen un 30 % más de tarjetas de lo que dice el modelo."""
    rng, rows = np.random.default_rng(3), []
    for i in range(n):
        base, m = float(rng.uniform(3, 6)), {"igualdad": 0.3, "derbi": float(i % 4 == 0), "fase": 0.5}
        rows.append(("SP1", {"base_mean": base, "match": m}, float(rng.poisson(base * (1.3 if m["derbi"] else 1)))))
    return rows


def test_cards_stage_learns_and_applies():
    from pronosticador import cards_stage
    from pronosticador.models import count_markets, nb_dist
    coef = cards_stage.fit(_cards_rows())
    assert abs(coef["derbi"] - math.log(1.3)) < 0.08
    def cards(derby):
        return {**count_markets(nb_dist(4.5, 50), (2.5, 4.5, 6.5)), "mean_home": 2.0, "mean_away": 2.5, "base_mean": 4.5,
                "match": {"igualdad": 0.3, "derbi": derby, "fase": 0.5}}
    normal, derby, other = cards(0.0), cards(1.0), cards(1.0)
    for c, lg in ((normal, "SP1"), (derby, "SP1"), (other, "F1")):
        cards_stage.apply(c, lg, coef)
    assert derby["mean"] > normal["mean"] * 1.2 and 1 > derby["over_2.5"] > derby["over_4.5"] > derby["over_6.5"] > 0
    assert abs(derby["mean_home"] + derby["mean_away"] - derby["mean"]) < 0.01
    assert other == cards(1.0)                          # liga sin coeficientes: no cambia nada
    assert cards_stage.fit(_cards_rows(100)) is None    # con pocos partidos no se ajusta


def test_only_shots_saves_and_cards_change(tmp_path):
    """La versión 1.6 no toca ni 1X2, ni goles, ni córners, ni remates a puerta, ni expulsiones."""
    import pandas as pd
    from pronosticador import cards_stage, fdcouk
    from pronosticador.forecast import LeagueModels, prepare
    from tests.synth import make
    make(tmp_path, "SP1", [2024, 2025])
    h = pd.concat([fdcouk.parse_csv(f, "SP1", int("20" + f.parent.name[:2])) for f in sorted(tmp_path.glob("*/SP1.csv"))])
    h = prepare(h.sort_values("date").reset_index(drop=True))
    day = pd.to_datetime(h["date"]).max().date() + dt.timedelta(days=1)
    a, b = sorted(set(h["home"]))[:2]
    old = LeagueModels(h, day, own_fit=False).forecast(a, b, date=day)
    new = LeagueModels(h, day).forecast(a, b, date=day, stage=cards_stage.fit(_cards_rows()))
    for k in ("goals", "corners", "sot", "red"):
        assert old[k] == new[k], k
    for k in ("shots", "saves", "cards"):
        assert old[k]["mean"] != new[k]["mean"], k


def test_backtest_cards_do_not_see_the_future(monkeypatch):
    from types import SimpleNamespace as NS
    from pronosticador import cards_stage, pipeline
    monkeypatch.setattr(cards_stage, "MIN_ROWS", 1)
    monkeypatch.setattr(cards_stage, "fit", lambda rows: {"max": max(y for *_, y in rows)} if rows else None)
    seen = {}
    monkeypatch.setattr(cards_stage, "apply", lambda c, lg, coef: seen.__setitem__(c["s"], coef and coef["max"]))
    recs = {"SP1": [(NS(season=s, hk=s, ak=0), {"cards": {"s": s}}) for s in (2022, 2023, 2024)]}
    assert pipeline.adjust_cards(recs, [2023, 2024]) == {"max": 2024.0}
    assert seen == {2022: None, 2023: 2022.0, 2024: 2023.0}


def test_french_and_portuguese_referees_only_use_what_is_left(tmp_path, monkeypatch):
    from pronosticador import fdorg, highlightly as hl
    monkeypatch.setattr(hl, "DIR", tmp_path / "hl")
    monkeypatch.setattr(hl, "key", lambda: "k")
    monkeypatch.setattr(fdorg, "past_referees", lambda *a: [])
    teams = {"Ligue 1": ("Lens", "Lille"), "Serie A": ("Roma", "Lazio"), "Primeira Liga": ("Porto", "Benfica")}
    asked = []

    def get(path, b, **p):
        if not b.ok():
            return None
        b.spend()
        asked.append(path)
        if path == "/matches":
            h, a = teams[p["leagueName"]]
            return {"data": [{"id": h, "homeTeam": {"name": h}, "awayTeam": {"name": a}}]}
        ref = None if path.endswith("Roma") else "Goncalves, Joao"
        return [{"id": 1, "homeTeam": {"id": 1, "name": "x"}, "awayTeam": {"id": 2, "name": "y"}, "referee": {"name": ref}}]
    monkeypatch.setattr(hl, "_get", get)

    class Morning(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2027, 1, 31, 9, 0, tzinfo=tz)
    monkeypatch.setattr(hl.dt, "datetime", Morning)
    with db.connect(tmp_path / "t.db") as con:
        for lg, (h, a), k in (("F1", teams["Ligue 1"], "2027-01-31T19:45:00Z"), ("I1", teams["Serie A"], "2027-01-31T17:00:00Z"),
                              ("P1", teams["Primeira Liga"], "2027-02-01T20:00:00Z")):
            con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status) "
                        "VALUES (?,?,2026,?,?,?,'TIMED')", (lg, lg, h, a, k))
        con.execute("INSERT INTO matches (match_key, league, season, home, away, referee, referee_source, status) "
                    "VALUES ('v','F1',2026,'Nice','Brest','João Gonçalves','football-data.org','FINISHED')")
        read = lambda: dict(con.execute("SELECT match_key, referee FROM matches WHERE match_key<>'v'").fetchall())
        b = hl.Budget()
        b.used_today = hl.DAILY_CAP - hl.RESERVE_PER_MATCH      # lo justo para el de la Serie A, que aún no ha salido
        hl.sync(con, b)
        assert "/matches/Roma" in asked and "/matches/Lens" not in asked
        asked.clear()
        hl.sync(con, _fresh(hl))
        assert read() == {"F1": "João Gonçalves", "I1": None, "P1": None}   # Portugal es mañana: aún no se pregunta


def _fresh(hl):
    b = hl.Budget()
    b.used_today = 0
    return b


@pytest.mark.parametrize("league,used", [("F1", False), ("P1", False), ("D1", False), ("I1", True)])
def test_shown_referee_does_not_reach_the_forecast(tmp_path, monkeypatch, league, used):
    from pronosticador import config, pipeline
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.sqlite")
    monkeypatch.setattr(config, "LEAGUES", {league: config.LEAGUES[league]})
    monkeypatch.setattr(pipeline, "history", lambda *a, **k: None)
    monkeypatch.setattr(pipeline, "_context", lambda *a: {})
    seen = []

    class Done(Exception):
        pass

    class Models:
        def __init__(self, *a):
            pass

        def forecast(self, home, away, ref, *a, **k):
            seen.append(ref)
            raise Done
    monkeypatch.setattr(pipeline, "LeagueModels", Models)
    soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=10)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.connect() as con:
        con.execute("INSERT INTO matches (match_key, league, season, home, away, kickoff_utc, status, referee) "
                    "VALUES ('m',?,2026,'A','B',?,'TIMED','Mario Rossi')", (league, soon))
    with pytest.raises(Done):
        pipeline.predict()
    assert (seen[0] is not None) == used
