"""Tareas del pipeline: actualizar datos, pronosticar, evaluar, backtest y web."""
from __future__ import annotations

import csv
import datetime as dt
import json
import logging
import math
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from . import cards_stage, champions, config, db, drift, espn_stats, odds, value, fdcouk, fdorg, fpl, highlightly, names, referees, othercomps
from .evaluation import (calibration_table, expected_score, fit_calibration, match_metrics, result_dict, summarize,
                         tune, walk_forward)
from .forecast import LeagueModels, fingerprint, load_params, prepare

log = logging.getLogger(__name__)
FINISHED = {"FINISHED", "AWARDED"}
DEAD = {"POSTPONED", "CANCELLED", "SUSPENDED"}


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _iso(t: dt.datetime) -> str:
    return t.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ datos

_HIST: dict[str, pd.DataFrame] = {}


def history(league: str, download: bool = True) -> pd.DataFrame:
    """Histórico de la liga con la clave de árbitro (CSV en Premier; designaciones guardadas en LaLiga)."""
    if league not in _HIST:
        h = fdcouk.load_history(league, download=download)
        if h.empty:
            raise RuntimeError(f"Sin histórico para {league}")
        _HIST[league] = h
    h = prepare(_HIST[league])
    h["ref_key"] = [names.referee_key(r, league) for r in h["referee"]]
    # xG de Highlightly (temporada actual); donde no hay, el modelo usa los tiros a puerta
    h["hxg"] = h["axg"] = float("nan")
    try:
        hf = highlightly.frame(league, set(h["home"]) | set(h["away"]))
    except Exception as e:  # noqa: BLE001
        log.warning("Highlightly ignorado: %s", e)
        hf = pd.DataFrame()
    if not hf.empty:
        hf = hf.dropna(subset=["hxg", "axg"]).drop_duplicates(["season", "home", "away"], keep="last")
        mm = h[["season", "home", "away"]].merge(hf[["season", "home", "away", "hxg", "axg"]],
                                                 on=["season", "home", "away"], how="left", suffixes=("", "_hl"))
        h["hxg"] = pd.to_numeric(mm["hxg"]).values
        h["axg"] = pd.to_numeric(mm["axg"]).values
    now = h["season"] == h["season"].max()
    log.info("xG %s: %d de %d partidos de esta temporada", league, int(h.loc[now, "hxg"].notna().sum()), int(now.sum()))
    if not config.LEAGUES[league].get("referee", True):
        h["ref_key"] = None
        return h
    with db.connect() as con:
        rows = con.execute("SELECT season, home, away, referee FROM matches WHERE league=? AND referee IS NOT NULL",
                           (league,)).fetchall()
    stored = {(r["season"], r["home"], r["away"]): names.referee_key(r["referee"], league) for r in rows}
    past = config.LEAGUES[league].get("past_referees", 0)
    if past:
        cur, known = config.season_start_year(dt.date.today()), set(h["home"]) | set(h["away"])
        for r in fdorg.past_referees(league, config.LEAGUES[league]["fdorg"], [cur - k for k in range(1, past + 1)]):
            k = (r["season"], names.canonical_team(r["home"], r["home_short"], known),
                 names.canonical_team(r["away"], r["away_short"], known))
            stored.setdefault(k, names.referee_key(r["referee"], league))
    if stored:
        keys = list(zip(h["season"], h["home"], h["away"]))
        h["ref_key"] = [rk if rk else stored.get(k) for rk, k in zip(h["ref_key"], keys)]
    _REF_CANON[league] = canon = referee_canon(league, list(h["ref_key"]) + list(stored.values()))
    if canon:
        h["ref_key"] = [canon.get(k, k) if k else k for k in h["ref_key"]]
    return h


_REF_CANON: dict[str, dict[str, str]] = {}


def referee_canon(league: str, keys) -> dict[str, str]:
    """En LaLiga un mismo árbitro llega con nombres distintos según la fuente ("Ricardo de Burgos" y
    "Ricardo De Burgos Bengoechea"); se unen para que su historial no quede partido. La Premier ya usa
    inicial + apellido."""
    return names.unify_referee_keys(keys) if league != "E0" else {}


def ref_key(name: str | None, league: str) -> str | None:
    k = names.referee_key(name, league)
    return _REF_CANON.get(league, {}).get(k, k) if k else k


def _load_referee_overrides() -> dict:
    p = config.OVERRIDES_DIR / "referees.csv"
    out = {}
    if p.exists():
        with p.open(encoding="utf-8") as f:
            for row in csv.DictReader(f):
                if row.get("home") and row.get("away") and row.get("referee"):
                    out[(row["home"].strip(), row["away"].strip())] = row["referee"].strip()
    return out


def update() -> dict:
    """Descarga datos y actualiza partidos, árbitros y resultados en SQLite."""
    status = {"fdorg": bool(config.FDORG_TOKEN), "fdorg_failed": [], "leagues": {}}
    now = _iso(_utcnow())
    ref_ovr = _load_referee_overrides()
    with db.connect() as con:
        for league, meta in config.LEAGUES.items():
            try:
                h = history(league)
            except Exception as e:  # noqa: BLE001
                # sin histórico no se puede tocar esta liga, pero las demás siguen
                log.exception("%s: sin histórico", league)
                status["leagues"][league] = {"error": str(e)[:200]}
                continue
            known = set(h["home"]) | set(h["away"])
            n_up = 0
            got_fdorg = False
            if config.FDORG_TOKEN:
                ms = fdorg.competition_matches(meta["fdorg"])
                got_fdorg = bool(ms)
                for m in ms:
                    if not m["utc"]:
                        continue
                    kick = dt.datetime.fromisoformat(m["utc"].replace("Z", "+00:00"))
                    season = config.season_start_year(kick.date())
                    home = names.canonical_team(m["home_name"], m["home_short"], known)
                    away = names.canonical_team(m["away_name"], m["away_short"], known)
                    _upsert_match(con, league, season, m["matchday"], m["utc"], home, away,
                                  m["home_id"], m["away_id"], m["status"], m["referee"], "football-data.org",
                                  m["hg"], m["ag"], now)
                    for tid in (m["home_id"], m["away_id"]):
                        con.execute("INSERT OR REPLACE INTO team_games(fd_id, team_id, utc, comp) VALUES (?,?,?,?)",
                                    (m["fd_id"], tid, m["utc"], league))
                    n_up += 1
            if not got_fdorg:
                if config.FDORG_TOKEN:
                    status["fdorg_failed"].append(league)
                n_up += _fixtures_fallback(con, league, now)
            # árbitros manuales (respaldo)
            for (hm, aw), ref in ref_ovr.items():
                con.execute("UPDATE matches SET referee=?, referee_source='manual', updated_at=? "
                            "WHERE league=? AND home=? AND away=? AND season=?",
                            (ref, now, league, hm, aw, config.season_start_year(dt.date.today())))
            n_abs = None
            if league == "E0":
                rows = fpl.fetch(known)
                if rows:
                    con.execute("DELETE FROM absences WHERE league=?", (league,))
                    for r in rows:
                        con.execute("INSERT OR REPLACE INTO absences(league, team, player, position, status, chance,"
                                    " news, share, source, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                    (league, r["team"], r["player"], r["position"], r["status"], r["chance"],
                                     r["news"], r["share"], "fpl", r["news_added"]))
                    n_abs = len(rows)
            try:
                provisional = espn_stats.fetch(con, league, known, _utcnow())
            except Exception as e:  # noqa: BLE001
                log.warning("ESPN %s: %s", league, e)
                provisional = {}
            n_out = _update_outcomes(con, league, h, now, provisional)
            teams = {r[0] for r in con.execute("SELECT home FROM matches WHERE league=? AND kickoff_utc > ?", (league, now))}
            status["leagues"][league] = {"unknown_teams": sorted(teams - known), "matches_upserted": n_up, "outcomes": n_out, "absences": n_abs,
                                         "espn_provisional": len(provisional),
                                         "history_rows": int(len(h)),
                                         "last_history_date": str(h["date"].max()),
                                         "source": "football-data.org" if got_fdorg else "football-data.co.uk/fixtures"}
        if all("error" in v for v in status["leagues"].values()):
            raise RuntimeError("Ninguna liga tiene histórico: no se puede actualizar")
        if config.FDORG_TOKEN:
            cl = []
            for comp in config.EUROPE_COMPS:
                ms = fdorg.competition_matches(comp)
                if comp in fdorg.FAILED:
                    status["fdorg_failed"].append(comp)
                if comp == "CL":
                    cl = ms
                for m in ms:
                    for tid in (m["home_id"], m["away_id"]):
                        if tid and m["utc"]:
                            con.execute("INSERT OR REPLACE INTO team_games(fd_id, team_id, utc, comp) VALUES (?,?,?,?)",
                                        (m["fd_id"], tid, m["utc"], comp))
            if cl:
                try:
                    status["CL"] = _update_champions(con, cl, now)
                except Exception as e:  # noqa: BLE001
                    log.exception("Champions: fallo al actualizar")
                    status["CL"] = {"error": str(e)[:200]}
        try:
            known_all = {r[0] for r in con.execute("SELECT home FROM matches UNION SELECT away FROM matches")}
            status["other_comps"] = othercomps.sync(con, known_all)
        except Exception as e:  # noqa: BLE001
            log.warning("Copas: %s", e)
        if config.VALUE_ENABLED:
            try:
                status["odds"] = odds.sync(con)
            except Exception as e:  # noqa: BLE001
                log.warning("Cuotas: %s", e)
        else:
            con.execute("DELETE FROM odds")
            con.execute("DELETE FROM value_picks")
        status["referees"] = referees.sync(con)
        log.info("árbitros designados: %s", status["referees"])
        try:
            status["highlightly"] = highlightly.sync(con)
        except Exception as e:  # noqa: BLE001
            log.warning("Highlightly falló: %s", e)
            status["highlightly"] = {"error": str(e)[:200]}
        log.info("highlightly: %s", status["highlightly"])
    status["unmapped_teams"] = sorted(names.UNMAPPED)
    return status


_DOM: dict[str, pd.DataFrame] = {}


def domestic_hists() -> dict[str, pd.DataFrame]:
    if not _DOM:
        base = {}
        for lg in config.LEAGUES:
            try:
                base[lg] = history(lg, download=False)
            except Exception as e:  # noqa: BLE001
                log.warning("%s: sin histórico para la Champions: %s", lg, e)
        _DOM.update(champions.domestic_histories(base))
    return _DOM


def _update_champions(con, cl: list[dict], now: str) -> dict:
    hists = domestic_hists()
    stamp = config.RAW_DIR / "team_index_v2.stamp"
    n_idx = con.execute("SELECT COUNT(*) FROM team_index").fetchone()[0]
    import time as _t
    if n_idx == 0 or not stamp.exists() or _t.time() - stamp.stat().st_mtime > 7 * 86400:
        champions.refresh_team_index(con, hists)
        stamp.parent.mkdir(parents=True, exist_ok=True)
        stamp.touch()
    n, n_out = 0, 0
    for m in cl:
        if not m["utc"] or not m["home_id"] or not m["away_id"]:
            continue
        _, home = champions.team_of(con, m["home_id"], m["home_name"], m["home_short"], hists)
        _, away = champions.team_of(con, m["away_id"], m["away_name"], m["away_short"], hists)
        kick = dt.datetime.fromisoformat(m["utc"].replace("Z", "+00:00"))
        season = config.season_start_year(kick.date())
        key = _upsert_match(con, "CL", season, m["matchday"], m["utc"], home, away, m["home_id"], m["away_id"],
                            m["status"], m["referee"], "football-data.org", m["hg"], m["ag"], now, m["stage"])
        con.execute("UPDATE matches SET stage=? WHERE match_key=? AND stage IS NOT ?", (m["stage"], key, m["stage"]))
        n += 1
        if m["status"] in FINISHED and m["hg"] is not None:
            row = con.execute("SELECT * FROM matches WHERE match_key=?", (key,)).fetchone()
            # Las estadísticas de un partido con prórroga cuentan 120 minutos: no sirven para comprobar el pronóstico
            st = {} if m.get("extra_time") else champions._hl_stats(row)
            res = {"hg": m["hg"], "ag": m["ag"], "hthg": m["ht_h"], "htag": m["ht_a"]}
            for k in ("hc", "ac", "hk", "ak", "hr", "ar", "hst", "ast", "hxg", "axg"):
                v = st.get(k)
                res[k] = (float(v) if k.endswith("xg") else int(v)) if v is not None else None
            if st.get("hs_tot") is not None:
                res["hs"], res["as_"] = int(st["hs_tot"]), int(st["as_tot"])
            res.update(NO_XG)
            src = "football-data.org+highlightly" if st else "football-data.org"
            cols = ["hg", "ag", "hc", "ac", "hk", "ak", "hr", "ar", "hs", "as_", "hst", "ast", "hthg", "htag",
                    "hxg", "axg"]
            old = con.execute("SELECT * FROM outcomes WHERE match_key=?", (key,)).fetchone()
            if old is not None and old["source"] == src and all(old[c] == res.get(c) for c in cols):
                continue
            con.execute(f"INSERT OR REPLACE INTO outcomes(match_key, {', '.join(cols)}, source, updated_at) "
                        f"VALUES (?, {', '.join('?' * len(cols))}, ?, ?)",
                        [key] + [res.get(c) for c in cols] + [src, now])
            n_out += 1
    unk = [r[0] for r in con.execute("SELECT DISTINCT t.fd_name FROM team_index t JOIN team_games g ON "
                                     "g.team_id=t.fd_id WHERE g.comp='CL' AND t.div IS NULL").fetchall()]
    return {"matches": n, "outcomes": n_out, "teams_without_league_data": unk}


def _match_key(con, league, season, home, away, hid, aid, stage) -> str:
    """Clave del partido, sin duplicarlo si un equipo pasa a llamarse de otra forma.

    En las eliminatorias de la Champions puede repetirse un cruce de la liguilla con el mismo local: la fase
    va en la clave para no mezclar los dos partidos. Si el partido ya estaba con otro nombre de equipo, se
    conserva esa clave cuando tiene pronósticos (son inmutables) y, si no, se borra el duplicado."""
    key = db.match_key(league, season, home, away)
    if stage and stage != "LEAGUE_STAGE":
        key += f"-{stage}"
    if not hid or not aid:
        return key
    twins = con.execute("SELECT match_key, EXISTS(SELECT 1 FROM predictions p WHERE p.match_key=m.match_key) AS used "
                        "FROM matches m WHERE league=? AND season=? AND home_fd_id=? AND away_fd_id=? AND match_key!=? "
                        "AND COALESCE(stage, '')=?", (league, season, hid, aid, key, stage or "")).fetchall()
    for t in twins:
        if t["used"]:
            con.execute("UPDATE matches SET home=?, away=? WHERE match_key=?", (home, away, t["match_key"]))
            con.execute("DELETE FROM matches WHERE match_key=? AND NOT EXISTS "
                        "(SELECT 1 FROM predictions p WHERE p.match_key=matches.match_key)", (key,))
            key = t["match_key"]
        else:
            for table in ("matches", "outcomes", "evaluations", "prediction_checks"):
                con.execute(f"DELETE FROM {table} WHERE match_key=?", (t["match_key"],))
    return key


def _upsert_match(con, league, season, matchday, utc, home, away, hid, aid, status, referee, src, hg, ag, now,
                  stage=None) -> str:
    key = _match_key(con, league, season, home, away, hid, aid, stage)
    cur = con.execute("SELECT referee, referee_source FROM matches WHERE match_key=?", (key,)).fetchone()
    ref, ref_src = referee, (src if referee else None)
    if cur is not None and cur["referee_source"] == "manual" and not referee:
        ref, ref_src = cur["referee"], "manual"
    elif cur is not None and not referee:
        ref, ref_src = cur["referee"], cur["referee_source"]
    con.execute("""INSERT INTO matches(match_key, league, season, matchday, kickoff_utc, home, away,
                   home_fd_id, away_fd_id, status, referee, referee_source, hg, ag, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(match_key) DO UPDATE SET matchday=excluded.matchday,
                   kickoff_utc=excluded.kickoff_utc, home_fd_id=COALESCE(excluded.home_fd_id, home_fd_id),
                   away_fd_id=COALESCE(excluded.away_fd_id, away_fd_id), status=excluded.status,
                   referee=excluded.referee, referee_source=excluded.referee_source,
                   hg=COALESCE(excluded.hg, hg), ag=COALESCE(excluded.ag, ag), updated_at=excluded.updated_at
                   WHERE matches.matchday IS NOT excluded.matchday OR matches.kickoff_utc IS NOT excluded.kickoff_utc
                   OR matches.status IS NOT excluded.status OR matches.referee IS NOT excluded.referee
                   OR (excluded.hg IS NOT NULL AND matches.hg IS NOT excluded.hg)
                   OR (excluded.ag IS NOT NULL AND matches.ag IS NOT excluded.ag)
                   OR (excluded.home_fd_id IS NOT NULL AND matches.home_fd_id IS NOT excluded.home_fd_id)""",
                (key, league, season, matchday, utc, home, away, hid, aid, status, ref, ref_src, hg, ag, now))
    return key


def _fixtures_fallback(con, league, now) -> int:
    """Sin football-data.org (sin clave o caído): próximos partidos desde fixtures.csv.

    Los partidos que ya vinieron de football-data.org no se tocan, salvo para poner el árbitro si falta:
    fixtures.csv no trae jornada ni estado (un partido jugado volvería a "programado") y su árbitro puede ser
    el designado al principio y no el definitivo."""
    fx = fdcouk.load_fixtures()
    if fx.empty:
        return 0
    fx = fx[fx["league"] == league]
    n = 0
    for r in fx.itertuples(index=False):
        t = str(r.time) if isinstance(r.time, str) and ":" in str(r.time) else "15:00"
        local = dt.datetime.combine(r.date, dt.time.fromisoformat(t[:5]), ZoneInfo("Europe/London"))
        season = config.season_start_year(r.date)
        ref = r.referee if isinstance(r.referee, str) else None
        key = db.match_key(league, season, r.home, r.away)
        if con.execute("SELECT 1 FROM matches WHERE match_key=? AND home_fd_id IS NOT NULL", (key,)).fetchone():
            if ref:
                con.execute("UPDATE matches SET referee=?, referee_source='football-data.co.uk', updated_at=? "
                            "WHERE match_key=? AND referee IS NULL", (ref, now, key))
        else:
            _upsert_match(con, league, season, None, _iso(local), r.home, r.away, None, None, "SCHEDULED",
                          ref, "football-data.co.uk", None, None, now)
        n += 1
    return n


# El xG por partido (Highlightly) no se guarda en la base que se publica en GitHub: el modelo lo lee
# de la caché local de cada fuente (data/raw, no publicada) en cada ejecución, así que no lo necesita aquí.
NO_XG = {"hxg": None, "axg": None}


def _update_outcomes(con, league, h, now, provisional: dict | None = None) -> int:
    """football-data.co.uk manda. Mientras no publica, marcador de football-data.org y, si los hay,
    córners/tarjetas/remates/descanso provisionales de ESPN (se sustituyen al llegar el CSV)."""
    n = 0
    provisional = provisional or {}
    idx = {(r.season, r.home, r.away): r for r in h.itertuples(index=False)}
    rows = con.execute("SELECT * FROM matches WHERE league=? AND kickoff_utc < ?", (league, now)).fetchall()
    for m in rows:
        r = idx.get((m["season"], m["home"], m["away"]))
        if r is not None:
            res = result_dict(r)
            src = "football-data.co.uk"
            # Premier: el árbitro real del CSV completa el histórico propio
            if league == "E0" and isinstance(r.referee, str) and not m["referee"]:
                con.execute("UPDATE matches SET referee=?, referee_source=? WHERE match_key=?",
                            (r.referee, src, m["match_key"]))
        elif m["hg"] is not None and m["status"] in FINISHED:
            res = {"hg": m["hg"], "ag": m["ag"]}
            src = "football-data.org"
            st = provisional.get(m["match_key"])
            if st:
                res.update({k: v for k, v in st.items() if v is not None})
                src = "football-data.org+espn"
        else:
            continue
        res = {**res, **NO_XG}
        cols = ["hg", "ag", "hc", "ac", "hk", "ak", "hr", "ar", "hs", "as_", "hst", "ast", "hthg", "htag",
                "hxg", "axg", "c_h", "c_d", "c_a", "c_o25", "c_u25"]
        old = con.execute("SELECT * FROM outcomes WHERE match_key=?", (m["match_key"],)).fetchone()
        if old is not None and old["source"] == src and all(old[c] == res.get(c) for c in cols):
            continue
        con.execute(f"INSERT OR REPLACE INTO outcomes(match_key, {', '.join(cols)}, source, updated_at) "
                    f"VALUES (?, {', '.join('?' * len(cols))}, ?, ?)",
                    [m["match_key"]] + [res.get(c) for c in cols] + [src, now])
        n += 1
    return n


# ------------------------------------------------------------------ pronósticos

def load_calibration() -> dict:
    if config.CALIBRATION_PATH.exists():
        return json.loads(config.CALIBRATION_PATH.read_text())
    return {}


def _context(con, m, h: pd.DataFrame, kick: dt.datetime) -> dict:
    ctx = {"derby": frozenset((m["home"], m["away"])) in config.DERBIES}
    for side, tid, team in (("home", m["home_fd_id"], m["home"]), ("away", m["away_fd_id"], m["away"])):
        last, euro_near, last_comp = None, False, None
        rows = list(con.execute("SELECT utc, comp FROM team_games WHERE team_id=?", (tid,)).fetchall()) if tid else []
        rows += list(con.execute("SELECT utc, comp FROM other_games WHERE team=?", (team,)).fetchall())
        if rows:
            for r in rows:
                t = dt.datetime.fromisoformat(r["utc"].replace("Z", "+00:00"))
                delta = (t - kick).total_seconds() / 86400
                if delta < -0.25 and (last is None or t > last):
                    last, last_comp = t, r["comp"]
                if (r["comp"] in config.EUROPE_COMPS or r["comp"] in othercomps.EUROPEAN) and \
                        -4 <= delta <= 4 and abs(delta) > 0.25:
                    euro_near = True
        # Partidos de liga del histórico (por si no están en el calendario de football-data.org)
        past = h[(h["home"] == team) | (h["away"] == team)] if len(h) else h
        if len(past):
            past = past[pd.to_datetime(past["date"]) < pd.Timestamp(kick.date())]
        if len(past):
            t = dt.datetime.combine(pd.to_datetime(past["date"].max()).date(), dt.time(18), tzinfo=dt.timezone.utc)
            if last is None or t > last + dt.timedelta(hours=12):
                last, last_comp = t, "liga"
        ctx[f"rest_{side}"] = round((kick - last).total_seconds() / 86400) if last else None
        ctx[f"europe_{side}"] = euro_near
        ctx[f"last_comp_{side}"] = othercomps.COMPS.get(last_comp) or (
            "Champions" if last_comp == "CL" else ("liga" if last_comp else None))
    return ctx


# Penalización de ataque por día de descanso por debajo de 4. Era 0,02 (máximo 6 %) hasta la versión 1.3; el estudio de
# mejoras (3,5 temporadas, descansos con copas y Europa) mostró que no ayuda: con 3 días los equipos marcaron un 1-2 %
# MÁS de lo esperado. Se deja a 0 (los días de descanso se siguen mostrando).
FATIGUE_PER_DAY = 0.0


def fatigue(rest_days) -> float:
    """Factor de ataque según los días de descanso (1,0 = sin efecto)."""
    if rest_days is None or FATIGUE_PER_DAY <= 0:
        return 1.0
    return round(max(1 - 3 * FATIGUE_PER_DAY, 1 - FATIGUE_PER_DAY * max(0, 4 - rest_days)), 3)


def predict() -> dict:
    now = _utcnow()
    horizon = _iso(now + dt.timedelta(days=config.HORIZON_DAYS))
    calib_all, stage = load_calibration(), cards_stage.load()
    out = {}
    strength_models = {}
    with db.connect() as con:
        for league in config.LEAGUES:
            try:
                h = history(league, download=False)
                lm = LeagueModels(h, now.date())
            except Exception as e:  # noqa: BLE001
                log.exception("%s: sin pronósticos nuevos", league)
                out[league] = {"error": str(e)[:200]}
                continue
            strength_models[league] = (lm, h)
            ups = con.execute("SELECT * FROM matches WHERE league=? AND kickoff_utc > ? AND kickoff_utc <= ? "
                              "AND (status IS NULL OR status NOT IN ('FINISHED','AWARDED','POSTPONED','CANCELLED',"
                              "'SUSPENDED','IN_PLAY','PAUSED')) ORDER BY kickoff_utc",
                              (league, _iso(now), horizon)).fetchall()
            version = f"{config.MODEL_VERSION}+{now.date().isoformat()}"
            n_new = 0
            abs_rows = con.execute("SELECT * FROM absences WHERE league=?", (league,)).fetchall()
            by_team: dict[str, list[dict]] = {}
            for r in abs_rows:
                by_team.setdefault(r["team"], []).append(
                    {"player": r["player"], "position": r["position"], "status": r["status"], "chance": r["chance"],
                     "news": r["news"], "share": r["share"], "news_added": r["updated_at"]})
            for m in ups:
                # si la liga no lo tiene en cuenta, saber el árbitro no debe tocar el pronóstico
                ref = ref_key(m["referee"], league) if config.LEAGUES[league].get("referee", True) else None
                kick = dt.datetime.fromisoformat(m["kickoff_utc"].replace("Z", "+00:00"))
                ctx = _context(con, m, h, kick)
                ah, aa = by_team.get(m["home"], []), by_team.get(m["away"], [])
                fh = round(fpl.attack_factor(ah), 3) if abs_rows else 1.0
                fa = round(fpl.attack_factor(aa), 3) if abs_rows else 1.0
                th, ta = fatigue(ctx.get("rest_home")), fatigue(ctx.get("rest_away"))
                pay = lm.forecast(m["home"], m["away"], ref, calib_all.get(league), fh * th, fa * ta,
                                  date=kick.date(), stage=stage)
                if not config.LEAGUES[league].get("referee", True):
                    pay["confidence"]["cards_note"] = "En esta liga el árbitro no se tiene en cuenta"
                if abs_rows:
                    key = lambda r: -r["share"]
                    pay["absences"] = {"home": sorted(ah, key=key), "away": sorted(aa, key=key),
                                       "home_factor": fh, "away_factor": fa, "source": "Fantasy Premier League"}
                ctx["fatigue_home"], ctx["fatigue_away"] = th, ta
                pay["context"] = ctx
                pay["fingerprint"] = fingerprint(pay)
                pay["referee_name"] = m["referee"]
                pay["generated_at"] = _iso(now)
                pay["model_version"] = version
                n_new += db.add_prediction(con, m["match_key"], m["kickoff_utc"], version, m["referee"], pay)
                db.mark_checked(con, m["match_key"], m["kickoff_utc"])
            out[league] = {"upcoming": len(ups), "new_versions": n_new}
        ups = con.execute("SELECT m.*, th.div AS home_div, ta.div AS away_div FROM matches m "
                          "LEFT JOIN team_index th ON th.fd_id=m.home_fd_id "
                          "LEFT JOIN team_index ta ON ta.fd_id=m.away_fd_id "
                          "WHERE m.league='CL' AND m.kickoff_utc > ? AND m.kickoff_utc <= ? AND "
                          "(m.status IS NULL OR m.status IN ('SCHEDULED','TIMED')) ORDER BY m.kickoff_utc",
                          (_iso(now), horizon)).fetchall()
        if ups:
            cm = champions.ChampionsModel(domestic_hists(), now.date(), champions.cl_observed(con))
            for div, lm_ in cm.dom.items():
                if div not in strength_models and div in domestic_hists():
                    strength_models[div] = (lm_, domestic_hists()[div])
            all_dom = pd.concat([d[["date", "home", "away"]] for d in domestic_hists().values()], ignore_index=True)
            version = f"{config.MODEL_VERSION}+{now.date().isoformat()}"
            n_new = 0
            for m in ups:
                kick = dt.datetime.fromisoformat(m["kickoff_utc"].replace("Z", "+00:00"))
                ctx = _context(con, m, all_dom, kick)
                th, ta = fatigue(ctx.get("rest_home")), fatigue(ctx.get("rest_away"))
                ctx["fatigue_home"], ctx["fatigue_away"] = th, ta
                pay = cm.forecast(m["home_div"], m["home"], m["away_div"], m["away"],
                                  neutral=(m["stage"] == "FINAL"), referee=m["referee"], mult_h=th, mult_a=ta)
                pay["context"] = ctx
                pay["referee_name"] = m["referee"]
                pay["generated_at"] = _iso(now)
                pay["model_version"] = version
                pay["cl_levels"] = {k: round(v, 3) for k, v in cm.params["att"].items()}
                pay["fingerprint"] = fingerprint(pay)
                n_new += db.add_prediction(con, m["match_key"], m["kickoff_utc"], version, m["referee"], pay)
                db.mark_checked(con, m["match_key"], m["kickoff_utc"])
            out["CL"] = {"upcoming": len(ups), "new_versions": n_new, "fit_matches": cm.n_fit,
                         "calibration": cm.calib}
        if config.VALUE_ENABLED:
            out["value_picks"] = record_value_picks(con)
    out["strength_teams"] = write_strength(strength_models)
    return out


def _blends() -> dict:
    p = config.DATA_DIR / "backtest_summary.json"
    out = {}
    if p.exists():
        bt = json.loads(p.read_text())
        for lg, v in bt.get("leagues", {}).items():
            b = (v.get("value") or {}).get("blend") or {}
            out[lg] = {"1x2": b.get("1x2", 0.5), "totals": b.get("totals", 0.5)}
    out.setdefault("CL", out.get("E0", {"1x2": 0.5, "totals": 0.5}))
    return out


def match_value(con, m, pay: dict, blends: dict) -> list[dict]:
    # solo líneas .5 (sin devolución por empate, se liquidan sin ambigüedad)
    offers = [o for o in odds.offers_for(con, m["match_key"]) if o["line"] is None or o["line"] % 1 == 0.5]
    b = blends.get(m["league"], {"1x2": 0.5, "totals": 0.5})
    res = []
    for market in ("1x2", "totals"):
        res += value.evaluate(pay, [o for o in offers if o["market"] == market], b[market])
    return res


def record_value_picks(con) -> int:
    """Guarda las apuestas de valor de los próximos partidos (se actualizan hasta el inicio)."""
    now = db.now_utc()
    blends = _blends()
    n = 0
    ups = con.execute("SELECT * FROM matches WHERE kickoff_utc > ?", (now,)).fetchall()
    for m in ups:
        p = db.latest_prediction(con, m["match_key"])
        if p is None:
            continue
        vals = match_value(con, m, json.loads(p["payload"]), blends)
        con.execute("DELETE FROM value_picks WHERE match_key=? AND kickoff_utc > ?", (m["match_key"], now))
        for v in vals:
            if v["value"]:
                con.execute("INSERT OR REPLACE INTO value_picks VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (m["match_key"], v["market"], v["selection"], v["line"] if v["line"] is not None else -1,
                             v["best"], v["best_book"], round(v["p"], 4), round(v["p_model"], 4) if v.get("p_model") else None,
                             round(v["edge"], 4), round(v["vs_avg"], 4) if v.get("vs_avg") is not None else None,
                             m["kickoff_utc"], now))
                n += 1
    return n


# ------------------------------------------------------------------ nivel de los rivales

def strength_table(lm: LeagueModels, hist: pd.DataFrame, div: str, n_recent: int = 5) -> dict:
    """Posición de cada equipo según su fuerza (ataque menos defensa del modelo) y dificultad de sus últimos rivales."""
    p = lm.goals.params
    rating = {t: p["att"][t] - p["dfn"][t] for t in p["att"]}
    hist = hist.sort_values("date")
    last = pd.to_datetime(hist["date"]).max()
    season = hist[pd.to_datetime(hist["date"]) >= last - pd.Timedelta(days=150)]
    current = sorted({*season["home"], *season["away"]} & set(rating), key=lambda t: -rating[t])
    n = len(current)
    if n < 6:
        return {}
    rank = {t: i + 1 for i, t in enumerate(current)}

    def rank_of(t):
        if t in rank:
            return rank[t]
        if t in rating:   # ya no está en la liga: posición que tendría
            return 1 + sum(rating[c] > rating[t] for c in current)
        return None

    out = {}
    for t in current:
        g = hist[(hist["home"] == t) | (hist["away"] == t)].tail(n_recent)
        recent = []
        for r in g.itertuples():
            home = r.home == t
            opp = r.away if home else r.home
            gf, ga = (r.hg, r.ag) if home else (r.ag, r.hg)
            res = None if pd.isna(gf) else ("G" if gf > ga else "E" if gf == ga else "P")
            recent.append({"date": str(r.date)[:10], "opp": opp, "home": bool(home), "opp_rank": rank_of(opp),
                           "score": None if res is None else f"{int(gf)}-{int(ga)}", "res": res})
        rs = [x["opp_rank"] for x in recent if x["opp_rank"]]
        diff = None
        if rs:
            frac = (sum(rs) / len(rs) - 1) / (n - 1)
            diff = "alta" if frac < 0.35 else "baja" if frac > 0.65 else "media"
        out[t] = {"div": div, "rank": rank[t], "n": n, "rating": round(rating[t], 3), "recent": recent,
                  "avg_opp_rank": round(sum(rs) / len(rs), 1) if rs else None, "difficulty": diff}
    return out


def write_strength(models: dict[str, tuple[LeagueModels, pd.DataFrame]]) -> int:
    teams = {}
    for div, (lm, h) in models.items():
        try:
            teams.update(strength_table(lm, h, div))
        except Exception as e:  # noqa: BLE001
            log.warning("Nivel de equipos %s: %s", div, e)
    config.SITE_DATA_DIR.mkdir(parents=True, exist_ok=True)
    _dump("strength.json", {"generated_at": _iso(_utcnow()), "teams": teams})
    return len(teams)


# ------------------------------------------------------------------ evaluación

def evaluate() -> dict:
    now = _iso(_utcnow())
    n = 0
    with db.connect() as con:
        # Un resultado decidido en los despachos no dice nada del pronóstico
        con.execute("DELETE FROM evaluations WHERE match_key IN (SELECT match_key FROM matches WHERE status='AWARDED')")
        rows = con.execute("SELECT m.match_key, m.kickoff_utc, o.* FROM matches m JOIN outcomes o "
                           "USING(match_key) WHERE m.kickoff_utc < ? AND m.status IS NOT 'AWARDED'", (now,)).fetchall()
        for r in rows:
            p = db.latest_prediction(con, r["match_key"], before=r["kickoff_utc"])
            if p is None:
                continue
            res = {k: r[k] for k in r.keys()}
            met = match_metrics(json.loads(p["payload"]), res)
            complete = int(r["source"] == "football-data.co.uk")
            old = con.execute("SELECT prediction_id, metrics, complete FROM evaluations WHERE match_key=?",
                              (r["match_key"],)).fetchone()
            if old is not None and old["prediction_id"] == p["id"] and old["complete"] == complete \
                    and json.loads(old["metrics"]) == json.loads(json.dumps(met)):
                continue
            con.execute("INSERT OR REPLACE INTO evaluations(match_key, prediction_id, metrics, complete, evaluated_at)"
                        " VALUES (?,?,?,?,?)", (r["match_key"], p["id"], json.dumps(met), complete, now))
            n += 1
    return {"evaluated": n}


def backtest(do_tune: bool = False, n_seasons: int = 3) -> dict:
    """Backtest semanal sin mirar el futuro; recalibra y guarda resumen."""
    today = dt.date.today()
    cur = config.season_start_year(today)
    seasons = list(range(cur - n_seasons, cur + 1))
    hists = {lg: history(lg, download=True) for lg in config.LEAGUES}
    params_file = json.loads(config.PARAMS_PATH.read_text()) if config.PARAMS_PATH.exists() else {}
    if do_tune:
        t = tune(hists, [cur - 2, cur - 1], load_params())
        params_file = t
        config.PARAMS_PATH.write_text(json.dumps(t, indent=1))
    params = load_params()
    summary = {"seasons": seasons, "params": params, "generated_at": _iso(_utcnow()), "leagues": {}}
    calib_out = {}
    # una temporada más, solo para que la primera del backtest tenga coeficientes de tarjetas de partidos anteriores
    recs_all = {lg: walk_forward(h, [seasons[0] - 1, *seasons], params) for lg, h in hists.items()}
    stage = adjust_cards(recs_all, seasons)
    if stage:
        config.CARDS_STAGE_PATH.write_text(json.dumps(stage, indent=1))
    with db.connect() as con:
        for lg, h in hists.items():
            recs = [(r, pay) for r, pay in recs_all[lg] if int(r.season) in seasons]
            rows, records = [], []
            for r, pay in recs:
                res = result_dict(r)
                rows.append(match_metrics(pay, res))
                records.append((pay, res))
            calib_out[lg] = fit_calibration(records)
            val = None
            if config.VALUE_ENABLED:
                # Valor: apuestas que el modelo habría marcado con la mejor cuota disponible antes del partido
                blend = value.fit_blend(records)
                vb = []
                for pay, res in records:
                    offers = value.offers_from_row(res)
                    for o in value.evaluate(pay, [x for x in offers if x["market"] == "1x2"], blend["1x2"]) + \
                            value.evaluate(pay, [x for x in offers if x["market"] == "totals"], blend["totals"]):
                        if o["value"]:
                            w = value.won(o["market"], o["selection"], o["line"], res)
                            if w is not None:
                                vb.append({**o, "won": w})
                buckets = {"5-10%": (0.05, 0.10), "10-20%": (0.10, 0.20), "20%+": (0.20, 99)}
                raw_vb = []
                for pay, res in records:
                    for o in value.evaluate(pay, value.offers_from_row(res)):
                        if o["value"]:
                            w = value.won(o["market"], o["selection"], o["line"], res)
                            if w is not None:
                                raw_vb.append({**o, "won": w})
                val = {"blend": blend, "model_only": value.settle(raw_vb), "all": value.settle(vb),
                       "by_edge": {k: value.settle([b for b in vb if lo <= b["edge"] < hi]) for k, (lo, hi) in buckets.items()},
                       "by_market": {m: value.settle([b for b in vb if b["market"] == m]) for m in ("1x2", "totals")}}
            by_season = {}
            for s in seasons:
                sel = [m for (r, _), m in zip(recs, rows) if int(r.season) == s]
                by_season[config.season_label(s)] = summarize(sel)
            p_o = [pay["goals"]["over_2.5"] for pay, _ in records]
            y_o = [int(res["hg"] + res["ag"] > 2.5) for _, res in records]
            p_h = [pay["goals"]["p_home"] for pay, _ in records]
            y_h = [int(res["hg"] > res["ag"]) for _, res in records]
            cal = {"home_win": calibration_table(p_h, y_h), "over_2.5": calibration_table(p_o, y_o)}
            ck = [(pay["cards"]["over_4.5"], int(res["hk"] + res["ak"] > 4.5)) for pay, res in records
                  if "cards" in pay and res.get("hk") is not None]
            cc = [(pay["corners"]["over_9.5"], int(res["hc"] + res["ac"] > 9.5)) for pay, res in records
                  if "corners" in pay and res.get("hc") is not None]
            if ck:
                cal["cards_over_4.5"] = calibration_table(*zip(*ck))
            if cc:
                cal["corners_over_9.5"] = calibration_table(*zip(*cc))
            markets = drift.market_stats([drift.all_picks(pay, res) for pay, res in records])
            summary["leagues"][lg] = {"overall": summarize(rows), "markets": markets, "by_season": by_season, "calibration": cal,
                                      "calibration_params": calib_out[lg], "value": val}
    config.CALIBRATION_PATH.write_text(json.dumps(calib_out, indent=1))
    (config.DATA_DIR / "backtest_summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    _append_backtest_history(summary)
    return {lg: v["overall"].get("n") for lg, v in summary["leagues"].items()}


def adjust_cards(recs_all: dict, seasons: list[int]) -> dict | None:
    """Ajusta las tarjetas de cada temporada con coeficientes de las anteriores. Devuelve los de todas, para la app."""
    rows = [(int(r.season), lg, pay["cards"], float(r.hk + r.ak)) for lg, recs in recs_all.items() for r, pay in recs
            if "cards" in pay and not (pd.isna(r.hk) or pd.isna(r.ak))]
    fits = {s: cards_stage.fit([x[1:] for x in rows if x[0] < s]) for s in seasons}
    final = cards_stage.fit([x[1:] for x in rows])
    for lg, recs in recs_all.items():
        for r, pay in recs:
            if "cards" in pay:
                cards_stage.apply(pay["cards"], lg, fits.get(int(r.season)))
    return final


# Vara de medir fija: siempre las mismas métricas, para comparar jornadas, versiones y backtests.
YARDSTICK = ("n", "hit_1x2", "logloss_1x2", "mkt_logloss_1x2", "rps", "mkt_rps", "brier_o25", "mkt_brier_o25",
             "hit_o25", "hit_btts", "corners_mae", "cards_mae", "sot_mae", "shots_mae", "fh_mae")


def yardstick(s: dict) -> dict:
    return {k: s.get(k) for k in YARDSTICK if s.get(k) is not None}


def _append_backtest_history(summary: dict) -> None:
    """Cada backtest deja una foto fija con la versión del modelo y sus parámetros."""
    p = config.BACKTEST_HISTORY_PATH
    hist = json.loads(p.read_text()) if p.exists() else []
    hist.append({"date": summary["generated_at"], "model_version": config.MODEL_VERSION,
                 "params": summary["params"], "seasons": summary["seasons"],
                 "leagues": {lg: _round_tree(yardstick(v["overall"])) for lg, v in summary["leagues"].items()}})
    p.write_text(json.dumps(hist, indent=1, ensure_ascii=False))


def _first_version(con, key: str, final_id: int) -> dict:
    """Primera versión guardada y número de versiones, para ver cómo cambió el pronóstico hasta el inicio."""
    rows = con.execute("SELECT id, created_at, model_version, payload FROM predictions WHERE match_key=? "
                       "AND id <= ? ORDER BY created_at, id", (key, final_id)).fetchall()
    if len(rows) < 2:
        return {"n_versions": len(rows)}
    first = json.loads(rows[0]["payload"])
    return {"n_versions": len(rows), "first": {"at": rows[0]["created_at"], "model_version": rows[0]["model_version"],
                                               "prediction": _round_tree(_slim(first))}}


def _slim_full(pay: dict) -> dict:
    """Lo que necesita el informe: todas las líneas de todos los mercados y la media esperada de cada equipo."""
    out = {"goals": {k: v for k, v in pay["goals"].items() if k != "top_scores"}}
    for k in ("corners", "cards", "first_half", "shots", "sot", "saves"):
        if k in pay:
            out[k] = {kk: v for kk, v in pay[k].items() if kk.startswith(("mean", "over_"))}
    if "red" in pay:
        out["red"] = pay["red"]
    return out


def _slim(pay: dict) -> dict:
    g = pay["goals"]
    out = {"goals": {k: g[k] for k in ("p_home", "p_draw", "p_away", "over_1.5", "over_2.5", "over_3.5", "btts",
                                       "xg_home", "xg_away") if k in g}}
    for k in ("corners", "cards", "first_half", "shots", "sot", "saves"):
        if k in pay:
            out[k] = {kk: pay[k][kk] for kk in ("mean", "over_9.5", "over_4.5", "over_0.5", "over_1.5")
                      if kk in pay[k]}
    if "red" in pay:
        out["red"] = pay["red"]
    return out


# ------------------------------------------------------------------ web

def _r(x, n=3):
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    return round(float(x), n)


# Partidos jugados que se publican: los más recientes, con todo; los anteriores, solo con lo que usa el informe.
HISTORY_FULL, HISTORY_MAX = 300, 1500


# Si la última revisión antes del inicio fue hace más de esto, el pronóstico final se marca como "revisado lejos
# del pitido" (pudo perderse el árbitro, bajas de última hora...).
LATE_CHECK_MIN = 120


def build_site(status: dict | None = None) -> None:
    config.SITE_DATA_DIR.mkdir(parents=True, exist_ok=True)
    now = _utcnow()
    with db.connect() as con:
        ups = con.execute("SELECT * FROM matches WHERE kickoff_utc > ? AND kickoff_utc <= ? "
                          "AND (status IS NULL OR status NOT IN ('FINISHED','AWARDED','POSTPONED','CANCELLED')) "
                          "ORDER BY kickoff_utc",
                          (_iso(now - dt.timedelta(hours=3)), _iso(now + dt.timedelta(days=config.HORIZON_DAYS)))
                          ).fetchall()
        upcoming, value_day = [], []
        blends = _blends()
        for m in ups:
            p = db.latest_prediction(con, m["match_key"])
            if p is None:
                continue
            pay = json.loads(p["payload"])
            n_versions = con.execute("SELECT COUNT(*) FROM predictions WHERE match_key=?", (m["match_key"],)).fetchone()[0]
            chk = con.execute("SELECT last_checked_utc FROM prediction_checks WHERE match_key=?",
                              (m["match_key"],)).fetchone()
            upcoming.append({"checked_at": chk[0] if chk else None,"key": m["match_key"], "league": m["league"], "kickoff": m["kickoff_utc"],
                             "matchday": m["matchday"], "home": m["home"], "away": m["away"],
                             "referee": m["referee"], "versions": n_versions,
                             "frozen_at": p["created_at"], "prediction": _round_tree(pay),
                             "odds": _round_tree([_odds_out(v) for v in match_value(con, m, pay, blends)])
                             if config.VALUE_ENABLED else []})
            for v in upcoming[-1]["odds"]:
                if v["value"]:
                    value_day.append({"key": m["match_key"], "league": m["league"], "kickoff": m["kickoff_utc"],
                                      "home": m["home"], "away": m["away"], **v})
        value_day.sort(key=lambda v: -v["edge"])
        picks = con.execute("SELECT v.*, o.hg, o.ag, m.league FROM value_picks v JOIN outcomes o USING(match_key) "
                            "JOIN matches m USING(match_key) WHERE v.kickoff_utc < ?", (_iso(now),)).fetchall()
        live_value = {}
        for r in picks:
            w = value.won(r["market"], r["selection"], None if r["line"] == -1 else r["line"],
                          {"hg": r["hg"], "ag": r["ag"]})
            if w is None:
                continue
            for lg in (r["league"], "ALL"):
                live_value.setdefault(lg, []).append({"won": w, "best": r["price"]})
        live_value = {lg: value.settle(b) for lg, b in live_value.items()}
        hist_rows = con.execute(
            "SELECT e.*, m.league, m.kickoff_utc, m.home, m.away, m.referee, m.matchday, m.stage, m.season, p.payload, "
            "p.created_at AS pred_at, p.model_version, c.last_checked_utc AS checked_at, "
            "o.hg, o.ag, o.hc, o.ac, o.hk, o.ak, o.hr, o.ar, o.hs, o.as_, o.hst, o.ast, o.hthg, o.htag, "
            "o.source AS out_source "
            "FROM evaluations e "
            "JOIN matches m USING(match_key) JOIN predictions p ON p.id=e.prediction_id "
            "JOIN outcomes o USING(match_key) LEFT JOIN prediction_checks c USING(match_key) "
            "ORDER BY m.kickoff_utc DESC").fetchall()
        history_out, per_league, per_round, per_version = [], {}, {}, {}
        drift_entries = []
        checks = {"n": 0, "near": 0, "late": 0, "unknown": 0}
        for r in hist_rows:
            met = json.loads(r["metrics"])
            chk_min = db.minutes_before(r["kickoff_utc"], r["checked_at"])
            checks["n"] += 1
            if chk_min is None:
                checks["unknown"] += 1
            elif chk_min <= LATE_CHECK_MIN:
                checks["near"] += 1
            else:
                checks["late"] += 1
            pay = json.loads(r["payload"])
            drift_entries.append((r["league"], drift.picks(pay, dict(r))))
            per_league.setdefault(r["league"], []).append(met)
            # En las eliminatorias de la Champions la jornada vuelve a empezar en 1: se agrupa por ronda
            knockout = r["stage"] and r["stage"] != "LEAGUE_STAGE"
            rnd = r["stage"] if knockout else r["matchday"] if r["matchday"] is not None else "?"
            rd = per_round.setdefault((r["league"], r["season"], rnd), {"from": r["kickoff_utc"], "rows": []})
            rd["rows"].append(met)
            rd["from"] = min(rd["from"], r["kickoff_utc"])
            ver = (r["model_version"] or "?").split("+")[0]
            per_version.setdefault(ver, []).append(met)
            if len(history_out) < HISTORY_MAX:
                history_out.append({
                    "key": r["match_key"], "league": r["league"], "kickoff": r["kickoff_utc"],
                    "home": r["home"], "away": r["away"], "referee": r["referee"], "predicted_at": r["pred_at"],
                    "checked_at": r["checked_at"], "checked_min_before": chk_min,
                    "frozen_min_before": db.minutes_before(r["kickoff_utc"], r["pred_at"]),
                    "late_check": chk_min is not None and chk_min > LATE_CHECK_MIN,
                    "model_version": r["model_version"], "matchday": r["matchday"],
                    "result": {k: r[k] for k in ("hg", "ag", "hc", "ac", "hk", "ak", "hr", "ar", "hs", "as_", "hst",
                                                  "ast", "hthg", "htag")},
                    "provisional": (r["out_source"] or "") != "football-data.co.uk",
                    "prediction": _round_tree(_slim_full(pay) | {"top_score": pay["goals"]["top_scores"][0]["score"],
                                                             "top_scores": pay["goals"]["top_scores"],
                                                             "expected_score": expected_score(pay["goals"]),
                                                             "confidence": pay.get("confidence", {}).get("level")}),
                    "metrics": _round_tree(met)})
                if len(history_out) <= HISTORY_FULL:
                    history_out[-1].update(_first_version(con, r["match_key"], r["prediction_id"]))
                else:
                    history_out[-1] = {k: v for k, v in history_out[-1].items() if k in (
                        "key", "league", "kickoff", "home", "away", "matchday", "result", "provisional",
                        "prediction")} | {"compact": True, "metrics": {"hit_score": met.get("hit_score")}}
        live = {lg: summarize(v) for lg, v in per_league.items()}
        live["ALL"] = summarize([m for v in per_league.values() for m in v])
        rounds = [{"league": lg, "round": rnd, "from": v["from"], **yardstick(summarize(v["rows"]))}
                  for (lg, _, rnd), v in per_round.items()]
        rounds.sort(key=lambda x: x["from"], reverse=True)
        versions = {v: yardstick(summarize(rows)) for v, rows in per_version.items()}
        n_preds = con.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]
    bt = {}
    p = config.DATA_DIR / "backtest_summary.json"
    if p.exists():
        bt = json.loads(p.read_text())
    leagues = {k: {"name": v["name"] + (" (beta)" if v.get("beta") else ""), "flag": v["flag"]}
               for k, v in {**config.LEAGUES, **config.CUPS}.items()}
    _dump("upcoming.json", {"generated_at": _iso(now), "leagues": leagues, "matches": upcoming,
                            **({"value": value_day, "value_rules": {"min_edge": value.MIN_EDGE, "min_prob": value.MIN_PROB,
                                                                    "max_price": value.MAX_PRICE}} if config.VALUE_ENABLED else {})})
    _dump("history.json", {"generated_at": _iso(now), "leagues": leagues, "matches": history_out})
    _dump("metrics.json", {"generated_at": _iso(now), "leagues": leagues, "live": _round_tree(live),
                           "backtest": _round_tree(bt), "predictions_stored": n_preds,
                           "rounds": _round_tree(rounds), "versions": _round_tree(versions),
                           "drift": _round_tree(drift.summarize(drift_entries)),
                           "checks": {**checks, "late_after_min": LATE_CHECK_MIN},
                           "model_version": config.MODEL_VERSION,
                           "changelog": json.loads(config.CHANGELOG_PATH.read_text()) if config.CHANGELOG_PATH.exists() else [],
                           "backtest_history": json.loads(config.BACKTEST_HISTORY_PATH.read_text())
                           if config.BACKTEST_HISTORY_PATH.exists() else [],
                           **({"live_value": _round_tree(live_value)} if config.VALUE_ENABLED else {})})
    st_path = config.SITE_DATA_DIR / "status.json"
    st = json.loads(st_path.read_text()) if st_path.exists() else {}
    st.update({"last_run": _iso(now), "model_version": config.MODEL_VERSION,
               "fdorg_key": bool(config.FDORG_TOKEN)})
    if status:
        status["referee_fails"] = referee_fails(status, st.get("update") or {})
        status["fdorg_fails"] = fdorg_fails(status, st.get("update") or {})
        st["update"] = status
    with db.connect() as con:
        st["alerts"] = alerts(con, now, st.get("update") or {})
    _dump("status.json", st)


# Cuánto antes del inicio debería estar ya el árbitro: la RFEF publica las designaciones el jueves o el
# viernes. En la Premier suele llegar un día antes (Highlightly) y, si no, ~1 h antes (premierleague.com), así que
# solo se avisa en la última pasada. En la Serie A suele llegar uno o dos días antes, pero alguno puede tardar más.
REF_ALERT_MIN = {"SP1": 24 * 60, "E0": 30, "I1": 30}
# football-data.co.uk publica las estadísticas 2-5 días después del partido: pasados estos días, faltan de verdad.
STATS_LATE_DAYS = 7
# GitHub avisa a partir de 50 MB por archivo y no admite más de 100. Los pronósticos antiguos se archivan solos
# (db.dump), así que llegar aquí significa que algo de eso no va bien o que hay muchas más ligas.
SIZE_ALERT_MB = 50
# Pasadas seguidas sin poder leer los árbitros de una liga para avisar: un fallo suelto se arregla solo en
# la siguiente, y si falta el árbitro de un partido inminente ya avisa REF_ALERT_MIN.
REF_FAILS_ALERT = 2


def referee_fails(upd: dict, prev: dict) -> dict[str, int]:
    """Pasadas seguidas con error al leer los árbitros, por liga (prev: estado de la pasada anterior)."""
    before = prev.get("referee_fails") or {}
    return {lg: before.get(lg, 0) + 1 for lg, v in (upd.get("referees") or {}).items()
            if isinstance(v, str) and v.startswith("error")}


# Igual con football-data.org: sus caídas suelen durar un minuto y, mientras, siguen los datos de la pasada anterior.
FDORG_FAILS_ALERT = 2


def fdorg_fails(upd: dict, prev: dict) -> dict[str, int]:
    """Pasadas seguidas sin respuesta de football-data.org, por competición."""
    before = prev.get("fdorg_fails") or {}
    return {lg: before.get(lg, 0) + 1 for lg in upd.get("fdorg_failed") or []}


def late_stats(con, league: str, now: dt.datetime) -> list[str]:
    """Fechas de los partidos jugados hace más de STATS_LATE_DAYS que siguen sin estadísticas de
    football-data.co.uk (las provisionales de ESPN no cuentan). Se mira partido a partido y no la fecha del
    último dato: en un parón no hay nada que publicar. Un partido con la fecha pasada y sin resultado también
    cuenta, por si lo que falla es el calendario."""
    rows = con.execute("SELECT m.kickoff_utc FROM matches m LEFT JOIN outcomes o USING(match_key) WHERE m.league=? "
                       "AND m.kickoff_utc < ? AND (m.status IS NULL OR m.status NOT IN "
                       "('AWARDED','POSTPONED','CANCELLED','SUSPENDED')) "
                       "AND (o.source IS NOT 'football-data.co.uk' OR o.hc IS NULL) ORDER BY m.kickoff_utc",
                       (league, _iso(now - dt.timedelta(days=STATS_LATE_DAYS)))).fetchall()
    return [r["kickoff_utc"] for r in rows]


def alerts(con, now: dt.datetime, upd: dict) -> list[dict]:
    """Avisos para la web: árbitros que deberían estar y no están, y fuentes que han fallado."""
    out = []
    names_ = {k: v["name"] for k, v in config.LEAGUES.items()}
    for lg, mins in REF_ALERT_MIN.items():
        rows = con.execute("SELECT home, away, kickoff_utc FROM matches WHERE league=? AND referee IS NULL "
                           "AND kickoff_utc > ? AND kickoff_utc <= ? AND (status IS NULL OR status IN "
                           "('SCHEDULED','TIMED')) ORDER BY kickoff_utc",
                           (lg, _iso(now), _iso(now + dt.timedelta(minutes=mins)))).fetchall()
        for r in rows:
            out.append({"level": "warn", "kind": "referee", "league": lg, "kickoff": r["kickoff_utc"],
                        "text": f"Falta el árbitro del {r['home']} - {r['away']} ({names_[lg]})."})
    src = {"SP1": "la RFEF", "E0": "premierleague.com"}
    for lg, fails in (upd.get("referee_fails") or {}).items():
        if fails >= REF_FAILS_ALERT:
            out.append({"level": "error", "kind": "source", "league": lg,
                        "text": f"No se pudieron leer los árbitros de {names_.get(lg, lg)} desde {src.get(lg, lg)}."})
    for lg, fails in (upd.get("fdorg_fails") or {}).items():
        if fails >= FDORG_FAILS_ALERT:
            name = {**names_, **{k: v["name"] for k, v in config.CUPS.items()}}.get(lg, lg)
            out.append({"level": "error", "kind": "source", "league": lg,
                        "text": f"football-data.org lleva {fails} actualizaciones sin responder para {name}: el "
                                "calendario y los resultados pueden no estar al día."})
    for lg, v in (upd.get("leagues") or {}).items():
        if v.get("error"):
            out.append({"level": "error", "kind": "source", "league": lg,
                        "text": f"No se pudo actualizar {names_.get(lg, lg)}: se muestran los últimos pronósticos guardados."})
            continue
        if v.get("unknown_teams"):
            out.append({"level": "warn", "kind": "source", "league": lg,
                        "text": f"Sin histórico en {names_.get(lg, lg)} para {', '.join(v['unknown_teams'])}: sus "
                                "pronósticos usan valores medios."})
        if lg == "E0" and "absences" in v and v["absences"] is None:
            out.append({"level": "warn", "kind": "source", "league": lg,
                        "text": "No se pudieron leer las bajas de la Premier: se usan las últimas conocidas."})
        late = late_stats(con, lg, now)
        if late:
            n, day = len(late), dt.date.fromisoformat(late[0][:10])
            what = "de un partido ya jugado" if n == 1 else f"de {n} partidos ya jugados"
            out.append({"level": "warn", "kind": "source", "league": lg,
                        "text": f"{names_.get(lg, lg)}: faltan las estadísticas (córners, tarjetas, remates) {what} "
                                f"en football-data.co.uk{'' if n == 1 else ', el más antiguo'} del {day:%d/%m}."})
    for key, label in (("highlightly", "Highlightly"), ("CL", "la Champions")):
        v = upd.get(key)
        if isinstance(v, dict) and v.get("error"):
            out.append({"level": "warn", "kind": "source", "text": f"Falló la actualización de {label}."})
    folder = config.DB_DUMP_PATH.parent
    files = [config.DB_DUMP_PATH, *folder.glob(f"{db.ARCHIVE_DIRNAME}/*"), *config.SITE_DATA_DIR.glob("*.json")]
    for f in files:
        size = f.stat().st_size / 1e6 if f.exists() else 0
        if size > SIZE_ALERT_MB:
            out.append({"level": "warn", "kind": "size", "text": f"El archivo de datos {f.name} ocupa {size:.0f} MB y "
                                                                 "GitHub no admite más de 100: hay que reducirlo."})
    return out


def _odds_out(v: dict) -> dict:
    keep = ("market", "selection", "line", "label", "best", "best_book", "avg", "pinnacle", "n_books", "source",
            "taken_at", "p", "p_model", "p_market", "fair", "edge", "vs_avg", "value")
    return {k: v.get(k) for k in keep}


def _round_tree(x):
    if isinstance(x, dict):
        return {k: _round_tree(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_round_tree(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return _r(x, 4)
    if isinstance(x, np.integer):
        return int(x)
    return x


def _dump(name: str, obj) -> None:
    (config.SITE_DATA_DIR / name).write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
