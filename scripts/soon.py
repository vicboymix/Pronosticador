"""¿Empieza algún partido en los próximos minutos? Solo usa la biblioteca estándar (va antes de instalar nada).

Imprime go=yes / go=no para GITHUB_OUTPUT. Sirve para lanzar una pasada extra justo antes de cada partido, de modo
que la última versión congelada del pronóstico sea lo más cercana posible al inicio."""
import datetime as dt
import sqlite3
import sys
from pathlib import Path

WINDOW_MIN = int(sys.argv[1]) if len(sys.argv) > 1 else 75
dump = Path(__file__).resolve().parent.parent / "data" / "pronosticador.sql"
con = sqlite3.connect(":memory:")
con.executescript(dump.read_text(encoding="utf-8"))
now = dt.datetime.now(dt.timezone.utc)
fmt = "%Y-%m-%dT%H:%M:%SZ"
rows = con.execute("SELECT league, home, away, kickoff_utc FROM matches WHERE kickoff_utc > ? AND kickoff_utc <= ? "
                   "AND (status IS NULL OR status IN ('SCHEDULED','TIMED'))",
                   (now.strftime(fmt), (now + dt.timedelta(minutes=WINDOW_MIN)).strftime(fmt))).fetchall()
for r in rows:
    print(f"{r[0]} {r[1]} - {r[2]} {r[3]}", file=sys.stderr)
print("go=yes" if rows else "go=no")
