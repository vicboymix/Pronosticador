"""Estadísticas provisionales de partidos terminados de LaLiga y Premier (ESPN, sin clave).

football-data.co.uk publica córners, tarjetas, remates y goles al descanso 2-5 días después
del partido. ESPN los tiene en cuanto acaba, así que se usan como provisionales para evaluar
antes. Cuando llega football-data.co.uk, sus cifras sustituyen a estas. El modelo se entrena
solo con football-data.co.uk: estas cifras no entran en el entrenamiento.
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
DIR = config.RAW_DIR / "espn"
HEADERS = {"User-Agent": "Mozilla/5.0 (pronosticador personal)"}
SOURCE = "espn"


def _get(slug: str, what: str, **params) -> dict:
    r = requests.get(BASE.format(slug=slug, what=what), params=params, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.json()


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def parse_summary(d: dict) -> dict | None:
    """Saca del resumen de ESPN las cifras con el mismo significado que en football-data.co.uk."""
    comp = ((d.get("header") or {}).get("competitions") or [{}])[0]
    if not ((comp.get("status") or {}).get("type") or {}).get("completed"):
        return None
    side_of = {}
    for c in comp.get("competitors", []):
        tid = (c.get("team") or {}).get("id") or c.get("id")
        side_of[str(tid)] = c.get("homeAway")
    out = {}
    for c in comp.get("competitors", []):
        side = "h" if c.get("homeAway") == "home" else "a"
        ls = c.get("linescores") or []
        if ls:
            out[f"ht{side}g"] = _int(ls[0].get("displayValue"))
    for t in (d.get("boxscore") or {}).get("teams", []):
        side = side_of.get(str((t.get("team") or {}).get("id")))
        if side not in ("home", "away"):
            continue
        s = {x.get("name"): x.get("displayValue") for x in t.get("statistics", [])}
        p = "h" if side == "home" else "a"
        y, rc = _int(s.get("yellowCards")), _int(s.get("redCards"))
        out[f"{p}c"] = _int(s.get("wonCorners"))
        out[f"{p}r"] = rc
        out[f"{p}k"] = y + (rc or 0) if y is not None else None   # como football-data.co.uk: amarillas + rojas
        out["hs" if p == "h" else "as_"] = _int(s.get("totalShots"))
        out[f"{p}st"] = _int(s.get("shotsOnTarget"))
    cards = _cards_from_events(d.get("keyEvents"), side_of)
    # se usa la lista de incidencias solo si no se queda corta frente al resumen
    if cards and all(out.get(k) is None or cards[k] >= out[k] for k in ("hk", "ak", "hr", "ar")):
        out.update(cards)
    return out if any(v is not None for v in out.values()) else None


def _cards_from_events(events, side_of: dict) -> dict | None:
    """Tarjetas contadas como football-data.co.uk: una expulsión por doble amarilla suma las dos
    amarillas y la roja. El resumen de ESPN no cuenta esas amarillas, la lista de incidencias sí deja verlas."""
    if not events:
        return None
    yellow, red, booked = {"h": 0, "a": 0}, {"h": 0, "a": 0}, set()
    for ev in events:
        kind = ((ev.get("type") or {}).get("type") or "").lower()
        if kind not in ("yellow-card", "red-card"):
            continue
        side = side_of.get(str((ev.get("team") or {}).get("id")))
        if side not in ("home", "away"):
            return None
        p = "h" if side == "home" else "a"
        who = tuple(sorted(str((x.get("athlete") or {}).get("id") or (x.get("athlete") or {}).get("displayName"))
                           for x in ev.get("participants") or []))
        if kind == "yellow-card":
            yellow[p] += 1
            booked.add((p, who))
        else:
            red[p] += 1
            if who and (p, who) in booked:   # segunda amarilla
                yellow[p] += 1
    return {"hk": yellow["h"] + red["h"], "ak": yellow["a"] + red["a"], "hr": red["h"], "ar": red["a"]}


def _scoreboard(slug: str, date: str) -> list[dict]:
    data = _get(slug, "scoreboard", dates=date.replace("-", ""))
    evs = []
    for ev in data.get("events", []):
        comp = (ev.get("competitions") or [{}])[0]
        teams = {}
        for c in comp.get("competitors", []):
            t = c.get("team") or {}
            teams[c.get("homeAway")] = (t.get("displayName") or t.get("name"), t.get("shortDisplayName"))
        done = ((ev.get("status") or {}).get("type") or {}).get("completed")
        if "home" in teams and "away" in teams:
            evs.append({"id": ev["id"], "home": teams["home"], "away": teams["away"], "done": bool(done)})
    return evs


def _summary(slug: str, eid: str) -> dict | None:
    p = DIR / f"{slug}_{eid}.json"
    if p.exists():
        return json.loads(p.read_text())
    st = parse_summary(_get(slug, "summary", event=eid))
    if st is not None:  # solo se guarda cuando el partido está cerrado
        DIR.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(st))
    return st


def fetch(con, league: str, known: set[str], now: dt.datetime, days: int = 10) -> dict[str, dict]:
    """Cifras provisionales por match_key para partidos terminados sin datos de football-data.co.uk."""
    slug = SLUGS.get(league)
    if not slug:
        return {}
    since = (now - dt.timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    until = (now - dt.timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = con.execute(
        "SELECT m.match_key, m.kickoff_utc, m.home, m.away FROM matches m LEFT JOIN outcomes o USING(match_key) "
        "WHERE m.league=? AND m.kickoff_utc >= ? AND m.kickoff_utc < ? "
        "AND (o.source IS NULL OR o.source != 'football-data.co.uk')", (league, since, until)).fetchall()
    out, boards = {}, {}
    for m in rows:
        # ESPN agrupa por fecha de EE. UU.: se mira el día del partido y el anterior
        kick = dt.datetime.fromisoformat(m["kickoff_utc"].replace("Z", "+00:00"))
        for day in {kick.date().isoformat(), (kick - dt.timedelta(hours=8)).date().isoformat()}:
            try:
                if day not in boards:
                    boards[day] = _scoreboard(slug, day)
                    time.sleep(0.5)
                ev = next((e for e in boards[day] if e["done"]
                           and names.match_known(*e["home"], known) == m["home"]
                           and names.match_known(*e["away"], known) == m["away"]), None)
                if ev is None:
                    continue
                st = _summary(slug, ev["id"])
                if st:
                    out[m["match_key"]] = st
                break
            except Exception as e:  # noqa: BLE001
                log.warning("ESPN %s %s-%s: %s", league, m["home"], m["away"], e)
                break
    return out
