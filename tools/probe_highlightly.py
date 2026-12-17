"""Sonda de Highlightly: comprueba la clave y muestra nombres de campos (sin datos en bruto)."""
import os
import sys

import requests

KEY = os.environ.get("HIGHLIGHTLY_KEY", "").strip()
if not KEY:
    print("NO HAY SECRETO HIGHLIGHTLY_KEY")
    sys.exit(0)
B = "https://soccer.highlightly.net"
H = {"x-rapidapi-key": KEY}
st = requests.get(f"{B}/statistics/1336485221", headers=H, timeout=30).json()
print("ESTADISTICAS:", [s["displayName"] for s in st[0]["statistics"]])
m = requests.get(f"{B}/matches", headers=H, params={"leagueName": "La Liga", "date": "2026-12-19", "season": 2026},
                 timeout=30).json()
ids = [x["id"] for x in m.get("data", [])]
print("PARTIDOS 19/12:", len(ids))
if ids:
    d = requests.get(f"{B}/matches/{ids[0]}", headers=H, timeout=30).json()
    d = d[0] if isinstance(d, list) else d
    print("ARBITRO PREVIO:", d.get("referee"), "| estado:", d.get("state", {}).get("description"))
