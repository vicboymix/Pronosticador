"""Highlightly (plan gratis, 100 peticiones/día): xG, árbitro y estadísticas por partido.

Uso personal y no comercial según sus términos. Las respuestas en bruto se guardan en
data/raw/highlightly (no se publican); solo se usan cifras derivadas.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import time

import pandas as pd
import requests

from . import config, fdorg, names, referees

log = logging.getLogger(__name__)
BASE = "https://soccer.highlightly.net"
LEAGUES = {"SP1": "La Liga", "E0": "Premier League", "D1": "Bundesliga", "I1": "Serie A", "F1": "Ligue 1",
           "P1": "Primeira Liga", "CL": "UEFA Champions League"}
# Hay varias "Serie A" (Brasil, Ecuador...) y "Ligue 1" (África): sin el país se mezclan
COUNTRY = {"I1": "IT", "F1": "FR", "P1": "PT"}
DAILY_CAP = 90           # deja margen sobre las 100 diarias
RESERVE_PER_MATCH = 7    # veces que se puede preguntar por el árbitro de un partido el mismo día
RESERVE_MAX = 60
RESERVE_EARLY = 3        # lo mismo en la Premier y en los partidos de la Serie A de mañana o pasado: se pregunta menos veces
RESERVE_SHOWN = 2        # Ligue 1 y Portugal: el árbitro solo se muestra, así que se pregunta poco y lo último
PER_RUN_CAP = 30         # se reparte entre las 8 ejecuciones del día
DIR = config.RAW_DIR / "highlightly"
STATS = {
    "Expected Goals": "xg", "Corners": "corners", "Yellow cards": "yellow", "Red cards": "red",
    "Shots on target": "sot", "Goalkeeper saves": "saves", "Fouls": "fouls", "Possession": "possession",
    "Shots off target": "soff", "Blocked shots": "sblk",
}


def key() -> str:
    return os.environ.get("HIGHLIGHTLY_KEY", "").strip()


class Budget:
    def __init__(self):
        self.path = DIR / "budget.json"
        today = dt.datetime.now(dt.timezone.utc).date().isoformat()
        data = json.loads(self.path.read_text()) if self.path.exists() else {}
        self.used_today = data.get(today, 0)
        self.today = today
        self.used_run = 0
        self.reserve = 0     # consultas de hoy guardadas para los árbitros que aún faltan

    def ok(self) -> bool:
        return self.used_today < DAILY_CAP - self.reserve and self.used_run < PER_RUN_CAP

    def spend(self):
        self.used_today += 1
        self.used_run += 1
        DIR.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({self.today: self.used_today}))


def _get(path: str, budget: Budget, **params):
    if not key() or not budget.ok():
        return None
    budget.spend()
    try:
        r = requests.get(BASE + path, headers={"x-rapidapi-key": key()}, params=params or None, timeout=30)
        if r.status_code == 429:
            log.warning("Highlightly: límite diario alcanzado")
            budget.used_today = DAILY_CAP
            return None
        r.raise_for_status()
        time.sleep(0.5)
        return r.json()
    except Exception as e:  # noqa: BLE001
        log.warning("Highlightly %s falló: %s", path, e)
        return None


def _list_path(comp: str, date: str):
    return DIR / "lists" / f"{comp}_{date}.json"


def _match_path(mid) -> "os.PathLike":
    return DIR / "matches" / f"{mid}.json"


def match_list(comp: str, date: str, budget: Budget, refresh: bool = False) -> list:
    p = _list_path(comp, date)
    if p.exists() and not refresh:
        return json.loads(p.read_text())
    d = dt.date.fromisoformat(date)
    data = _get("/matches", budget, leagueName=LEAGUES[comp], date=date, season=config.season_start_year(d),
                **({"countryCode": COUNTRY[comp]} if comp in COUNTRY else {}))
    if data is None:
        return json.loads(p.read_text()) if p.exists() else []
    items = [{"id": m["id"], "date": m.get("date"), "home": m["homeTeam"]["name"], "away": m["awayTeam"]["name"],
              "state": (m.get("state") or {}).get("description")} for m in data.get("data", [])]
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(items))
    return items


def match_detail(mid, budget: Budget, refresh: bool = False) -> dict | None:
    p = _match_path(mid)
    if p.exists() and not refresh:
        return json.loads(p.read_text())
    data = _get(f"/matches/{mid}", budget)
    if not data:
        return None
    m = data[0] if isinstance(data, list) else data
    stats = {}
    for side_name, side in (("home", m.get("homeTeam", {})), ("away", m.get("awayTeam", {}))):
        stats[side_name] = {}
    team_ids = {(m.get("homeTeam") or {}).get("id"): "home", (m.get("awayTeam") or {}).get("id"): "away"}
    for block in m.get("statistics") or []:
        side = team_ids.get((block.get("team") or {}).get("id"))
        if not side:
            continue
        for s in block.get("statistics") or []:
            k = STATS.get(s.get("displayName"))
            if k:
                stats[side][k] = s.get("value")
    out = {"id": m.get("id"), "date": m.get("date"), "state": (m.get("state") or {}).get("description"),
           "home": (m.get("homeTeam") or {}).get("name"), "away": (m.get("awayTeam") or {}).get("name"),
           "referee": (m.get("referee") or {}).get("name"), "stats": stats,
           "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat()}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out))
    return out


def _fetched(mid) -> str:
    p = _match_path(mid)
    return json.loads(p.read_text()).get("fetched_at", "") if p.exists() else ""


def _before(mid, kickoff: str) -> bool:
    """El detalle guardado se pidió antes del partido (para ver el árbitro): faltan las estadísticas."""
    at = _fetched(mid)
    return bool(at) and at[:19] < kickoff[:19]


def _ask_again(mid, kickoff: str, now: dt.datetime, lg: str = "I1") -> bool:
    """Mientras no salga el árbitro se pregunta cada 6 h hasta que faltan 9 y luego cada 2 h, para no gastar el cupo.

    En la Serie A, además, siempre en la última hora; en la Premier no, porque ya lo da premierleague.com. En la Ligue 1 y
    Portugal, cada 6 h siempre."""
    at = _fetched(mid)
    hours = 6 if kickoff > _utc(now, 9) or lg in ("F1", "P1") else 2
    return not at or at[:19] < _utc(now, -hours)[:19] or (lg == "I1" and kickoff < _utc(now, 1))


def _utc(now: dt.datetime, hours: float = 0) -> str:
    return (now + dt.timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _checked_today(mid, kickoff: str) -> bool:
    """¿Se ha vuelto a mirar el árbitro en las 9 h antes del partido?"""
    at = _fetched(mid)
    return bool(at) and at[:19] >= _utc(dt.datetime.strptime(kickoff[:19], "%Y-%m-%dT%H:%M:%S"), -9)[:19]


def _known_referees(con, lg: str, now: dt.datetime) -> list[str]:
    meta, cur = config.LEAGUES[lg], config.season_start_year(now.date())
    return [r[0] for r in con.execute("SELECT referee FROM matches WHERE league=? AND "
                                      "referee_source='football-data.org'", (lg,))] + \
        [r["referee"] for r in fdorg.past_referees(lg, meta["fdorg"],
                                                   [cur - k for k in range(1, meta.get("past_referees", 0) + 1)])]


def referee_name(raw: str | None) -> str | None:
    """'Soto Grado, Cesar' -> 'Cesar Soto Grado'."""
    if not raw:
        return None
    if "," in raw:
        last, first = [x.strip() for x in raw.split(",", 1)]
        return f"{first} {last}".strip()
    return raw.strip()


def sync(con, budget: Budget | None = None) -> dict:
    """Descarga lo pendiente respetando el límite: primero árbitros de próximos partidos (en LaLiga, de
    respaldo; en la Premier, porque premierleague.com los da muy tarde), luego partidos terminados de LaLiga y Premier (del más reciente
    hacia atrás en la temporada), Champions y, con lo que sobre, Bundesliga y Serie A."""
    if not key():
        return {"enabled": False}
    budget = budget or Budget()
    now = dt.datetime.now(dt.timezone.utc)
    stats = {"enabled": True, "referees": 0, "details": 0, "referee_not_listed": 0, "referee_not_yet": 0}

    def known_for(lg):
        rows = con.execute("SELECT DISTINCT home FROM matches WHERE league=?", (lg,)).fetchall()
        return {r[0] for r in rows}

    def find(comp, date, home, away, known, refresh=False):
        for it in match_list(comp, date, budget, refresh):
            h = names.canonical_team(it["home"], None, known, quiet=True)
            a = names.canonical_team(it["away"], None, known, quiet=True)
            if h == home and a == away:
                return it
        return None

    def reserve_today() -> int:
        """Consultas para los partidos de hoy de LaLiga y Serie A que aún no tienen árbitro."""
        n = con.execute("SELECT COUNT(*) FROM matches WHERE league IN ('SP1','I1') AND referee IS NULL "
                        "AND kickoff_utc > ? AND kickoff_utc <= ?",
                        (now.strftime("%Y-%m-%dT%H:%M:%SZ"), now.strftime("%Y-%m-%dT23:59:59Z"))).fetchone()[0]
        return RESERVE_PER_MATCH * n

    def reserve_early() -> int:
        """Lo mismo para los de la Premier, los de mañana o pasado, y volver a mirar los de hoy de la Serie A."""
        today = now.strftime("%Y-%m-%dT23:59:59Z")
        early = con.execute("SELECT COUNT(*) FROM matches WHERE referee IS NULL AND ((league='E0' AND kickoff_utc > ? AND "
                            "kickoff_utc < ?) OR (league='SP1' AND kickoff_utc > ? AND kickoff_utc < ?) OR "
                            "(league='I1' AND kickoff_utc > ? AND kickoff_utc < ?))",
                            (_utc(now), _utc(now, 36), today, _utc(now, 36), today, _utc(now, 48))).fetchone()[0]
        recheck = con.execute("SELECT COUNT(*) FROM matches WHERE league='I1' AND referee_source='highlightly' AND "
                              "kickoff_utc > ? AND kickoff_utc <= ?", (_utc(now), today)).fetchone()[0]
        return RESERVE_EARLY * early + recheck

    # 1) Árbitro designado: LaLiga y Premier en las próximas 36 h y Serie A en las próximas 48 h. En la Serie A se
    # vuelve a mirar una vez en las últimas 9 h, por si lo han cambiado (en la Premier lo hace premierleague.com).
    # Después va la Premier; ni ella ni los partidos lejanos de la Serie A tocan lo reservado para los de hoy.
    # Ligue 1 y Portugal, en las últimas 12 h y al final: solo usan lo que sobra de todo lo anterior.
    soon = con.execute("SELECT * FROM matches WHERE (referee IS NULL OR (league='I1' AND referee_source='highlightly' "
                       "AND kickoff_utc < ?)) AND kickoff_utc > ? AND kickoff_utc < "
                       "CASE WHEN league IN ('SP1','E0') THEN ? WHEN league='I1' THEN ? WHEN league IN ('F1','P1') THEN ? END "
                       "ORDER BY CASE league WHEN 'SP1' THEN 0 WHEN 'I1' THEN 1 WHEN 'E0' THEN 2 ELSE 3 END, kickoff_utc",
                       (_utc(now, 9), _utc(now), _utc(now, 36), _utc(now, 48), _utc(now, 12))).fetchall()
    for m in soon:
        lg, known = m["league"], known_for(m["league"])
        if lg == "E0" or (lg == "I1" and m["kickoff_utc"] > _utc(now, 9)):
            budget.reserve = min(RESERVE_MAX, reserve_today())
        elif lg in ("F1", "P1"):
            budget.reserve = min(RESERVE_MAX, reserve_today() + reserve_early())
        if not budget.ok():
            break
        it = find(lg, m["kickoff_utc"][:10], m["home"], m["away"], known)
        if m["referee"] and (not it or _checked_today(it["id"], m["kickoff_utc"])):
            continue
        if not it:  # la lista guardada puede ser vieja: se pide de nuevo una vez
            it = find(lg, m["kickoff_utc"][:10], m["home"], m["away"], known, refresh=True)
        if not it:
            log.info("Highlightly: %s - %s (%s) no aparece en su lista", m["home"], m["away"], m["kickoff_utc"])
            stats["referee_not_listed"] += 1
            continue
        if not m["referee"] and lg != "SP1" and not _ask_again(it["id"], m["kickoff_utc"], now, lg):
            continue
        d = match_detail(it["id"], budget, refresh=True)
        ref = referee_name(d.get("referee")) if d else None
        if ref and lg in ("I1", "F1", "P1"):
            ref = referees.italian_referee(d["referee"], _known_referees(con, lg, now))
        if ref and lg == "E0":
            ref = referees.english_referee(d["referee"], _known_referees(con, lg, now))
        if m["referee"]:      # ya se sabía: solo se corrige si han puesto a otro
            if ref and ref != m["referee"]:
                log.info("Highlightly: cambia el árbitro de %s - %s", m["home"], m["away"])
                con.execute("UPDATE matches SET referee=? WHERE match_key=?", (ref, m["match_key"]))
            continue
        if not ref:
            log.info("Highlightly: %s - %s aún sin árbitro", m["home"], m["away"])
            stats["referee_not_yet"] += 1
        if ref:
            con.execute("UPDATE matches SET referee=?, referee_source='highlightly' WHERE match_key=?",
                        (ref, m["match_key"]))
            stats["referees"] += 1

    # Lo que sigue es historial y puede esperar: se deja cupo para los partidos próximos que aún no tienen árbitro
    shown = con.execute("SELECT COUNT(*) FROM matches WHERE league IN ('F1','P1') AND referee IS NULL AND kickoff_utc > ? "
                        "AND kickoff_utc <= ?", (_utc(now), now.strftime("%Y-%m-%dT23:59:59Z"))).fetchone()[0]
    budget.reserve = min(RESERVE_MAX, reserve_today() + reserve_early() + RESERVE_SHOWN * shown)

    def finished(lg):
        """Partidos terminados sin detalle, de más reciente a más antiguo."""
        known = known_for(lg)
        done = con.execute("SELECT * FROM matches WHERE league=? AND kickoff_utc < ? AND status IN "
                           "('FINISHED','AWARDED') ORDER BY kickoff_utc DESC",
                           (lg, (now - dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"))).fetchall()
        for m in done:
            if not budget.ok():
                break
            date = m["kickoff_utc"][:10]
            lp = _list_path(lg, date)
            if lp.exists():
                it = find(lg, date, m["home"], m["away"], known)
                if it and _match_path(it["id"]).exists() and not _before(it["id"], m["kickoff_utc"]):
                    continue
            it = find(lg, date, m["home"], m["away"], known)
            if not it:
                continue
            d = match_detail(it["id"], budget, refresh=_before(it["id"], m["kickoff_utc"]))
            if d:
                stats["details"] += 1
                ref = referee_name(d.get("referee"))
                if lg != "E0" and ref and not m["referee"]:
                    con.execute("UPDATE matches SET referee=?, referee_source='highlightly' WHERE match_key=?",
                                (ref, m["match_key"]))

    # 2) LaLiga y Premier
    finished("SP1")
    finished("E0")

    # 3) Champions (para la fase siguiente): partidos jugados por fecha
    cl_dates = sorted({r[0][:10] for r in con.execute(
        "SELECT utc FROM team_games WHERE comp='CL' AND utc < ?",
        ((now - dt.timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ"),)).fetchall()}, reverse=True)
    for date in cl_dates:
        if not budget.ok():
            break
        for it in match_list("CL", date, budget):
            if not budget.ok():
                break
            if not _match_path(it["id"]).exists() and it.get("state") == "Finished":
                if match_detail(it["id"], budget):
                    stats["details"] += 1

    # 4) Bundesliga y Serie A
    finished("D1")
    finished("I1")

    # 5) Ligue 1 y Portugal, de una en una
    finished("F1")
    finished("P1")
    stats["requests_today"] = budget.used_today
    return stats


def frame(league: str, known: set[str]) -> pd.DataFrame:
    """xG y árbitro guardados, como tabla con nombres canónicos."""
    rows = []
    mdir = DIR / "matches"
    if not mdir.exists():
        return pd.DataFrame()
    want = LEAGUES[league]
    ids = set()
    for lp in (DIR / "lists").glob(f"{league}_*.json"):
        for it in json.loads(lp.read_text()):
            ids.add(it["id"])
    for mid in ids:
        p = _match_path(mid)
        if not p.exists():
            continue
        d = json.loads(p.read_text())
        if d.get("state") != "Finished" or not d.get("date"):
            continue
        date = dt.date.fromisoformat(d["date"][:10])
        xh = (d.get("stats") or {}).get("home", {}).get("xg")
        xa = (d.get("stats") or {}).get("away", {}).get("xg")
        rows.append({"season": config.season_start_year(date),
                     "home": names.canonical_team(d["home"], None, known, quiet=True),
                     "away": names.canonical_team(d["away"], None, known, quiet=True),
                     "hxg": float(xh) if xh is not None else None, "axg": float(xa) if xa is not None else None,
                     "referee": referee_name(d.get("referee")), "league_name": want})
    return pd.DataFrame(rows)
