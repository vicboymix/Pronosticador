"""Sonda: nombres de competiciones de copa en Highlightly (solo estructura)."""
import os
import sys

import requests

KEY = os.environ.get("HIGHLIGHTLY_KEY", "").strip()
if not KEY:
    sys.exit("sin clave")
B = "https://soccer.highlightly.net"
H = {"x-rapidapi-key": KEY}
for params in ({"countryName": "England"}, {"countryName": "World", "limit": 100}):
    r = requests.get(f"{B}/leagues", headers=H, params=params, timeout=30)
    d = r.json() if r.ok else {}
    print("LIGAS", params, r.status_code, [(x["id"], x["name"]) for x in d.get("data", [])][:60])
r = requests.get(f"{B}/matches", headers=H, params={"leagueName": "Copa del Rey", "date": "2026-12-16", "season": 2026},
                 timeout=30)
d = r.json() if r.ok else {}
print("COPA", r.status_code, [(x["date"][:16], x["homeTeam"]["name"], x["awayTeam"]["name"]) for x in d.get("data", [])][:20])
