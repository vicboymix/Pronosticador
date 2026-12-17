"""Sonda: nombres de competiciones de copa en Highlightly (solo estructura)."""
import os
import sys

import requests

KEY = os.environ.get("HIGHLIGHTLY_KEY", "").strip()
if not KEY:
    sys.exit("sin clave")
B = "https://soccer.highlightly.net"
H = {"x-rapidapi-key": KEY}
for name in ("Copa del Rey", "FA Cup", "League Cup", "UEFA Europa League", "UEFA Europa Conference League"):
    d = requests.get(f"{B}/leagues", headers=H, params={"leagueName": name}, timeout=30).json()
    print("LIGA", name, "->", [(x["id"], x["name"], x["country"]["name"]) for x in d.get("data", [])][:6])
m = requests.get(f"{B}/matches", headers=H, params={"leagueName": "Copa del Rey", "season": 2026, "limit": 100},
                 timeout=30).json()
print("COPA PARTIDOS", m.get("pagination"), [(x["date"][:10], x["homeTeam"]["name"], x["awayTeam"]["name"])
                                             for x in m.get("data", [])][-5:])
