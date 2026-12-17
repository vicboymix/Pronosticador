"""Partidos de copa y de otras competiciones (Copa del Rey, FA Cup, Copa de la Liga inglesa,
Supercopa, Europa League, Conference League) para calcular bien los días de descanso.

Fuente: el marcador público de ESPN (sin clave). Solo se guardan fecha, competición y equipo.
Si falla, el descanso se calcula con lo que haya.
"""
from __future__ import annotations

import datetime as dt
import logging
import time

import requests

from . import names

log = logging.getLogger(__name__)
URL = "https://site.api.espn.com/apis/site/v2/sports/soccer/{slug}/scoreboard"
COMPS = {
    "esp.copa_del_rey": "Copa del Rey",
    "esp.super_cup": "Supercopa de España",
    "eng.fa": "FA Cup",
    "eng.league_cup": "Copa de la Liga inglesa",
    "eng.charity": "Community Shield",
    "uefa.europa": "Europa League",
    "uefa.europa.conf": "Conference League",
}
EUROPEAN = {"uefa.europa", "uefa.europa.conf"}


def fetch(slug: str, start: dt.date, end: dt.date) -> list[dict] | None:
    try:
        r = requests.get(URL.format(slug=slug), params={"dates": f"{start:%Y%m%d}-{end:%Y%m%d}", "limit": 400},
                         headers={"User-Agent": "pronosticador-personal/1.0"}, timeout=30)
        r.raise_for_status()
        data = r.json()
    except Exception as e:  # noqa: BLE001
        log.warning("Calendario %s no disponible: %s", slug, e)
        return None
    return parse(data)


def parse(data: dict) -> list[dict]:
    out = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        teams = {}
        for c in comp.get("competitors", []):
            t = c.get("team") or {}
            teams[c.get("homeAway")] = (t.get("displayName") or t.get("name"), t.get("shortDisplayName"))
        if "home" in teams and "away" in teams and ev.get("date"):
            out.append({"utc": ev["date"], "home": teams["home"], "away": teams["away"]})
    return out


def sync(con, known: set[str]) -> dict:
    today = dt.date.today()
    start, end = today - dt.timedelta(days=21), today + dt.timedelta(days=16)
    stats = {}
    for slug, label in COMPS.items():
        evs = fetch(slug, start, end)
        if evs is None:
            stats[slug] = "error"
            continue
        n = 0
        for e in evs:
            utc = e["utc"].replace("Z", ":00Z") if len(e["utc"]) == 17 else e["utc"]
            for name, short in (e["home"], e["away"]):
                team = names.match_known(name, short, known)
                if team:
                    con.execute("INSERT OR IGNORE INTO other_games(team, utc, comp) VALUES (?,?,?)",
                                (team, utc, slug))
                    n += 1
        stats[slug] = n
        time.sleep(1)
    return stats
