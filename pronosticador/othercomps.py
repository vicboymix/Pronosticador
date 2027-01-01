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
    "ger.dfb_pokal": "Copa de Alemania",
    "ger.super_cup": "Supercopa de Alemania",
    "ita.coppa_italia": "Copa de Italia",
    "ita.super_cup": "Supercopa de Italia",
    "fra.coupe_de_france": "Copa de Francia",
    "fra.super_cup": "Supercopa de Francia",
    "por.taca.portugal": "Copa de Portugal",
    "uefa.europa": "Europa League",
    "uefa.europa.conf": "Conference League",
}
EUROPEAN = {"uefa.europa", "uefa.europa.conf"}


def _get(slug: str, dates: str) -> dict | None:
    r = requests.get(URL.format(slug=slug), params={"dates": dates},
                     headers={"User-Agent": "Mozilla/5.0 (pronosticador personal)"}, timeout=30)
    if r.status_code == 400:
        return None
    r.raise_for_status()
    return r.json()


def fetch(slug: str, start: dt.date, end: dt.date) -> list[dict] | None:
    """Pide el calendario por tramos de una semana; si el tramo no se acepta, día a día."""
    out, ok = [], False
    d = start
    try:
        while d <= end:
            e = min(d + dt.timedelta(days=6), end)
            data = _get(slug, f"{d:%Y%m%d}-{e:%Y%m%d}")
            if data is None:
                for k in range((e - d).days + 1):
                    day = d + dt.timedelta(days=k)
                    dd = _get(slug, f"{day:%Y%m%d}")
                    if dd is not None:
                        ok = True
                        out += parse(dd)
            else:
                ok = True
                out += parse(data)
            d = e + dt.timedelta(days=1)
    except Exception as e:  # noqa: BLE001
        log.warning("Calendario %s no disponible: %s", slug, e)
        return out if ok else None
    if not ok:
        log.warning("Calendario %s: ninguna petición aceptada", slug)
        return None
    seen, uniq = set(), []
    for ev in out:
        k = (ev["utc"], ev["home"], ev["away"])
        if k not in seen:
            seen.add(k)
            uniq.append(ev)
    return uniq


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
