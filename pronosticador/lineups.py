"""Alineaciones de ESPN (sin clave, sin gastar consultas de Highlightly).

Para cada partido: titulares y suplentes de cada equipo con su demarcación y sus cifras del partido (goles,
asistencias, remates a puerta). Con los partidos anteriores de un equipo se calcula cuánto pesa cada jugador y, con
la alineación de un partido, cuánto ataque y cuánta defensa habitual falta ese día.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time

import requests

from . import config, names

log = logging.getLogger(__name__)
BASE = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/{what}"
SLUGS = {"SP1": "esp.1", "E0": "eng.1", "D1": "ger.1", "I1": "ita.1",
         "F1": "fra.1", "P1": "por.1"}
DIR = config.RAW_DIR / "espn_lineups"
HEADERS = {"User-Agent": "Mozilla/5.0 (pronosticador personal)"}
DEF_POS = ("G", "CD", "LB", "RB", "CB", "SW", "LWB", "RWB", "D")


def _get(slug: str, what: str, **params) -> dict | None:
    for i in range(3):
        try:
            r = requests.get(BASE.format(slug=slug, what=what), params=params, headers=HEADERS, timeout=30)
            if r.status_code == 400:
                return None
            r.raise_for_status()
            return r.json()
        except Exception as e:  # noqa: BLE001
            if i == 2:
                log.warning("ESPN %s %s: %s", what, params, e)
                return None
            time.sleep(2 * (i + 1))
    return None


def parse_rosters(d: dict) -> dict | None:
    """{'home': [...], 'away': [...]} con titulares; None si aún no hay alineación."""
    comp = ((d.get("header") or {}).get("competitions") or [{}])[0]
    side_of = {str((c.get("team") or {}).get("id")): c.get("homeAway") for c in comp.get("competitors", [])}
    out = {}
    for t in d.get("rosters") or []:
        side = t.get("homeAway") or side_of.get(str((t.get("team") or {}).get("id")))
        players = []
        for p in t.get("roster") or []:
            s = {x.get("name"): x.get("value") for x in p.get("stats") or []}
            a = p.get("athlete") or {}
            players.append({"id": str(a.get("id")), "name": a.get("displayName"), "starter": bool(p.get("starter")),
                            "pos": ((p.get("position") or {}).get("abbreviation") or ""),
                            "g": s.get("totalGoals") or 0, "a": s.get("goalAssists") or 0,
                            "sot": s.get("shotsOnTarget") or 0})
        if side in ("home", "away") and sum(p["starter"] for p in players) >= 10:
            out[side] = players
    return out if len(out) == 2 else None


def is_def(pos: str) -> bool:
    pos = (pos or "").upper()
    return pos == "G" or any(pos.startswith(x) for x in ("CD", "CB", "LB", "RB", "SW", "LWB", "RWB")) or pos == "D"


def scoreboard(slug: str, start: dt.date, end: dt.date) -> list[dict]:
    out, d = [], start
    while d <= end:
        e = min(d + dt.timedelta(days=6), end)
        data = _get(slug, "scoreboard", dates=f"{d:%Y%m%d}-{e:%Y%m%d}")
        days = [data] if data is not None else [_get(slug, "scoreboard", dates=f"{(d + dt.timedelta(k)):%Y%m%d}")
                                               for k in range((e - d).days + 1)]
        for dd in days:
            for ev in (dd or {}).get("events", []):
                comp = (ev.get("competitions") or [{}])[0]
                teams = {}
                for c in comp.get("competitors", []):
                    t = c.get("team") or {}
                    teams[c.get("homeAway")] = (t.get("displayName") or t.get("name"), t.get("shortDisplayName"))
                if "home" in teams and "away" in teams:
                    out.append({"id": ev["id"], "utc": ev.get("date"), "home": teams["home"], "away": teams["away"],
                                "done": bool(((ev.get("status") or {}).get("type") or {}).get("completed"))})
        d = e + dt.timedelta(days=1)
        time.sleep(0.3)
    seen, uniq = set(), []
    for ev in out:
        if ev["id"] not in seen:
            seen.add(ev["id"])
            uniq.append(ev)
    return uniq


def lineup(slug: str, eid: str, final: bool = True) -> dict | None:
    """Alineación de un partido. Las de partidos terminados se guardan en caché."""
    p = DIR / f"{slug}_{eid}.json"
    if final and p.exists():
        return json.loads(p.read_text())
    d = _get(slug, "summary", event=eid)
    time.sleep(0.25)
    if not d:
        return None
    lu = parse_rosters(d)
    if lu and final:
        DIR.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(lu))
    return lu


def history(league: str, start: dt.date, end: dt.date, known: set[str]) -> list[dict]:
    """Partidos terminados con alineación: [{date, home, away, lineup}] con nombres canónicos."""
    slug = SLUGS[league]
    out = []
    evs = [e for e in scoreboard(slug, start, end) if e["done"]]
    log.info("ESPN %s: %d partidos terminados entre %s y %s", league, len(evs), start, end)
    for i, ev in enumerate(evs):
        h, a = names.match_known(*ev["home"], known), names.match_known(*ev["away"], known)
        if not h or not a:
            continue
        lu = lineup(slug, ev["id"])
        if lu:
            out.append({"date": ev["utc"][:10], "home": h, "away": a, "lineup": lu})
        if i % 200 == 0:
            log.info("ESPN %s: %d/%d", league, i, len(evs))
    return out


# ------------------------------------------------------------------ peso de cada jugador

class TeamMemory:
    """Partidos anteriores de cada equipo (solo el pasado) para medir a sus jugadores."""

    def __init__(self, n_rate: int = 10, n_contrib: int = 25):
        self.games: dict[str, list[list[dict]]] = {}
        self.n_rate, self.n_contrib = n_rate, n_contrib

    def add(self, team: str, players: list[dict]) -> None:
        self.games.setdefault(team, []).append(players)

    def features(self, team: str, players: list[dict]) -> dict | None:
        g = self.games.get(team, [])
        if len(g) < 5:
            return None
        recent, longer = g[-self.n_rate:], g[-self.n_contrib:]
        starts: dict[str, float] = {}
        pos: dict[str, str] = {}
        for game in recent:
            for p in game:
                if p["starter"]:
                    starts[p["id"]] = starts.get(p["id"], 0) + 1
                    pos[p["id"]] = p["pos"]
        rate = {k: v / len(recent) for k, v in starts.items()}
        contrib: dict[str, float] = {}
        for game in longer:
            for p in game:
                contrib[p["id"]] = contrib.get(p["id"], 0) + p["g"] + p["a"] + 0.3 * p["sot"]
        tot = sum(contrib.values()) or 1.0
        share = {k: v / tot for k, v in contrib.items()}
        starting = {p["id"] for p in players if p["starter"]}
        # ataque habitual que no sale de titular hoy (0 = lo de siempre; positivo = falta gente importante)
        x_att = sum(share.get(k, 0) * (rate.get(k, 0) - (1 if k in starting else 0)) for k in set(rate) | starting)
        # defensa: fracción de defensas y portero habituales que no son titulares
        regs = [k for k, r in rate.items() if r >= 0.5 and is_def(pos.get(k, ""))]
        x_def = (sum(rate[k] for k in regs if k not in starting) / max(len(regs), 1)) if regs else 0.0
        gk = [k for k, r in rate.items() if pos.get(k) == "G"]
        main_gk = max(gk, key=lambda k: rate[k]) if gk else None
        x_gk = rate[main_gk] if main_gk and main_gk not in starting else 0.0
        return {"x_att": x_att, "x_def": x_def, "x_gk": x_gk}
