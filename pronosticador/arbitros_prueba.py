"""Prueba de solo lectura: ¿da ya Highlightly los árbitros de la próxima jornada de la Serie A? (12 consultas)."""
from __future__ import annotations

import datetime as dt
import time

import requests

from . import highlightly

DAYS = ("2027-01-02", "2027-01-03")


def get(path: str, **params):
    time.sleep(1)
    try:
        r = requests.get(highlightly.BASE + path, headers={"x-rapidapi-key": highlightly.key()}, params=params or None, timeout=30)
    except requests.RequestException as e:
        print("PRUEBA", path, type(e).__name__, flush=True)
        return None
    if not r.ok:
        print("PRUEBA", path, r.status_code, flush=True)
        return None
    return r.json()


def run() -> None:
    print("PRUEBA inicio", dt.datetime.now(dt.timezone.utc).isoformat(), flush=True)
    for day in DAYS:
        rows = (get("/matches", leagueName="Serie A", countryCode="IT", date=day, season=2026) or {}).get("data", [])
        print("PRUEBA", day, len(rows), "partidos", flush=True)
        for m in rows[:5]:
            d = get(f"/matches/{m['id']}")
            d = d[0] if isinstance(d, list) and d else d or {}
            print("PRUEBA", m.get("date"), m["homeTeam"]["name"], "-", m["awayTeam"]["name"], "| árbitro:", d.get("referee"), flush=True)
