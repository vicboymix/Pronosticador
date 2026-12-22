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


def test_understat_parse():
    from pronosticador import understat
    html = "<script>var datesData = JSON.parse('[{\\x22id\\x22:\\x221\\x22,\\x22isResult\\x22:true,\\x22h\\x22:{\\x22title\\x22:\\x22Athletic Club\\x22},\\x22a\\x22:{\\x22title\\x22:\\x22Real Betis\\x22},\\x22xG\\x22:{\\x22h\\x22:\\x221.5\\x22,\\x22a\\x22:\\x220.7\\x22},\\x22datetime\\x22:\\x222025-09-01 19:00:00\\x22}]');</script>"
    ev = understat.parse_html(html)
    df = understat.to_frame(ev, {"Ath Bilbao", "Betis"})
    assert df.iloc[0]["home"] == "Ath Bilbao" and df.iloc[0]["away"] == "Betis" and df.iloc[0]["hxg"] == 1.5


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
        upd = {"fdorg": True, "referees": {"SP1": 0, "E0": "error: 403"},
               "leagues": {"SP1": {"source": "football-data.org", "last_history_date": "2026-12-01"},
                           "E0": {"source": "football-data.co.uk/fixtures", "last_history_date": "2026-12-19"}}}
        al = pipeline.alerts(con, now, upd)
    refs = sorted(a["text"].split(" del ")[1].split(" (")[0] for a in al if a["kind"] == "referee")
    assert refs == ["a1 - a2", "c1 - c2"]
    srcs = " ".join(a["text"] for a in al if a["kind"] == "source")
    assert "premierleague.com" in srcs and "respaldo" in srcs and "19 días" in srcs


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


def _dfb_page():
    off = lambda sr: f"<div><a href='/p'>{sr} (SR)</a></div><div>Eduard Beitinger (SR-A. 1)</div><div>G. Perl (VA)</div>"
    match = lambda when, h, a, sr: (f"<div class='x'>{when} Uhr</div><div><img alt='logo'>{h}</div><div>- : -</div>"
                                    f"<div>{a}</div>{off(sr)}")
    return ("<html><head><title>Schiedsrichter-Ansetzungen</title></head><body><h2>Schiedsrichter-Ansetzungen</h2>"
            "<h3>Bundesliga <small>(Spieltag 14)</small></h3>"
            + match("Sonntag, 20.12.2026 15:30", "SC Freiburg", "VfB Stuttgart", "Sven Jablonski")
            + match("Sonntag, 20.12.2026 17:30", "1. FC Union Berlin", "TSG Hoffenheim", "Dr. Florian Exner")
            + "<h3>2. Bundesliga</h3><span>Spieltag 16</span>"
            + match("Sonntag, 20.12.2026 13:30", "1. FC Heidenheim", "Eintracht Braunschweig", "Konrad Oldhafer")
            + "<h3>Google Pixel Frauen-Bundesliga</h3><span>Spieltag 13</span>"
            + match("Sonntag, 20.12.2026 15:30", "SC Freiburg", "VfB Stuttgart", "Otra Persona") + "</body></html>")


def test_dfb_designations():
    from pronosticador import referees
    ds = referees.parse_dfb(_dfb_page())
    # solo la Bundesliga masculina: ni la segunda ni la femenina, que comparte nombres de club
    assert [d["referee"] for d in ds] == ["Sven Jablonski", "Dr. Florian Exner"]
    assert ds[0]["kickoff_utc"] == "2026-12-20T14:30:00Z" and "SC Freiburg" in ds[0]["texts"]
    # en los parones la página llega sin partidos
    assert referees.parse_dfb("<body><h2>Schiedsrichter-Ansetzungen</h2><div></div></body>") == []


def test_dfb_sync(tmp_path, monkeypatch):
    from pronosticador import referees

    class R:
        text = _dfb_page()
        def raise_for_status(self): pass

    monkeypatch.setattr(referees.requests, "get", lambda *a, **k: R())
    now = dt.datetime(2026, 12, 19, 12, tzinfo=dt.timezone.utc)
    with db.connect(tmp_path / "t.sqlite") as con:
        for i, (h, a, ko) in enumerate((("Freiburg", "Stuttgart", "2026-12-20T14:30:00Z"),
                                        ("Union Berlin", "Hoffenheim", "2026-12-20T16:30:00Z"),
                                        ("Stuttgart", "Union Berlin", "2027-01-09T14:30:00Z"),
                                        ("Hoffenheim", "Freiburg", "2027-01-09T14:30:00Z"))):
            con.execute("INSERT INTO matches(match_key, league, season, kickoff_utc, home, away) "
                        "VALUES (?, 'D1', 2026, ?, ?, ?)", (str(i), ko, h, a))
        assert referees.sync_dfb(con, now) == 2
        got = [r[0] for r in con.execute("SELECT referee FROM matches ORDER BY match_key")]
    assert got == ["Sven Jablonski", "Florian Exner", None, None]


def test_referee_title_ignored():
    assert names.referee_key("Dr. Robin Braun", "D1") == names.referee_key("Robin Braun", "D1") == "Robin Braun"
    assert names.referee_key("Drazen Petrovic", "D1") == "Drazen Petrovic"
