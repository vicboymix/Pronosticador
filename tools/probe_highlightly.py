"""Sonda de Highlightly: comprueba la clave y muestra la ESTRUCTURA de las respuestas (sin datos en bruto)."""
import json
import os
import sys

import requests

KEY = os.environ.get("HIGHLIGHTLY_KEY", "").strip()
if not KEY:
    print("NO HAY SECRETO HIGHLIGHTLY_KEY")
    sys.exit(0)
H = {"x-rapidapi-key": KEY}


def shape(x, depth=0):
    if depth > 4:
        return "…"
    if isinstance(x, dict):
        return {k: shape(v, depth + 1) for k, v in list(x.items())[:40]}
    if isinstance(x, list):
        return [shape(x[0], depth + 1), f"len={len(x)}"] if x else []
    if isinstance(x, str):
        return f"str:{x[:30]}"
    return type(x).__name__ + ":" + str(x)[:12]


def get(base, path, **params):
    r = requests.get(base + path, headers=H, params=params, timeout=30)
    print(f"\n== {base}{path} {params} -> HTTP {r.status_code}, límite restante {r.headers.get('x-ratelimit-requests-remaining')}")
    try:
        d = r.json()
    except ValueError:
        print(r.text[:200])
        return None
    print(json.dumps(shape(d), ensure_ascii=False)[:2500])
    return d


for base in ("https://soccer.highlightly.net", "https://sports.highlightly.net/football"):
    d = get(base, "/leagues", leagueName="La Liga")
    if d is not None and not (isinstance(d, dict) and d.get("message")):
        BASE = base
        break
else:
    sys.exit(0)

get(BASE, "/leagues", leagueName="UEFA Champions League")
m = get(BASE, "/matches", leagueName="La Liga", date="2026-12-14", season=2026)
items = m.get("data", m) if isinstance(m, dict) else m
if isinstance(items, list) and items:
    mid = items[0].get("id")
    get(BASE, f"/matches/{mid}")
    get(BASE, f"/statistics/{mid}")
    get(BASE, f"/lineups/{mid}")
