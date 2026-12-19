"""Lanza una pasada del pipeline unos minutos antes de cada partido de las próximas horas.

GitHub retrasa o se salta las tareas programadas muy frecuentes (la de cada 15 minutos casi nunca
llegaba a tiempo), así que este script se queda esperando dentro de un job y, a la hora justa,
pide la ejecución del workflow de pronósticos (workflow_dispatch). Solo usa la biblioteca estándar.

Uso: python scripts/previas.py [minutos_antes] [horizonte_minutos]
Necesita GITHUB_TOKEN y GITHUB_REPOSITORY (los pone GitHub Actions).
"""
import datetime as dt
import json
import os
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

LEAD_MIN = int(sys.argv[1]) if len(sys.argv) > 1 else 40
HORIZON_MIN = int(sys.argv[2]) if len(sys.argv) > 2 else 340
WORKFLOW = "pronosticos.yml"
FMT = "%Y-%m-%dT%H:%M:%SZ"


def kickoffs(now: dt.datetime) -> list[dt.datetime]:
    dump = Path(__file__).resolve().parent.parent / "data" / "pronosticador.sql"
    con = sqlite3.connect(":memory:")
    con.executescript(dump.read_text(encoding="utf-8"))
    rows = con.execute("SELECT DISTINCT kickoff_utc FROM matches WHERE kickoff_utc > ? AND kickoff_utc <= ? "
                       "AND (status IS NULL OR status IN ('SCHEDULED','TIMED')) ORDER BY kickoff_utc",
                       ((now + dt.timedelta(minutes=10)).strftime(FMT),
                        (now + dt.timedelta(minutes=HORIZON_MIN + LEAD_MIN)).strftime(FMT))).fetchall()
    return [dt.datetime.strptime(r[0], FMT).replace(tzinfo=dt.timezone.utc) for r in rows]


def dispatch() -> None:
    url = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/{WORKFLOW}/dispatches"
    req = urllib.request.Request(url, method="POST", data=json.dumps({"ref": "main"}).encode(), headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print(f"  pasada pedida (HTTP {r.status})", flush=True)


def main() -> None:
    now = dt.datetime.now(dt.timezone.utc)
    targets = sorted({k - dt.timedelta(minutes=LEAD_MIN) for k in kickoffs(now)})
    print(f"{len(targets)} pasadas previas: {[t.strftime('%H:%MZ') for t in targets]}", flush=True)
    for t in targets:
        wait = (t - dt.datetime.now(dt.timezone.utc)).total_seconds()
        if wait > 0:
            time.sleep(wait)
        print(f"{dt.datetime.now(dt.timezone.utc):%H:%MZ} previa de los partidos de las "
              f"{(t + dt.timedelta(minutes=LEAD_MIN)):%H:%MZ}", flush=True)
        try:
            dispatch()
        except Exception as e:  # noqa: BLE001
            print(f"  no se pudo pedir la pasada: {e}", flush=True)


if __name__ == "__main__":
    main()
