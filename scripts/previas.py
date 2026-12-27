"""Lanza pasadas del pipeline unos minutos antes de cada partido de las próximas horas.

GitHub retrasa o se salta las tareas programadas (la de cada 3 h llega a ejecutarse solo 3 o 4 veces al
día), así que este script se queda esperando dentro de un job y, a la hora justa, pide la ejecución del
workflow de pronósticos (workflow_dispatch). Hace dos pasadas por partido: a los 40 min (árbitro y datos
al día) y a los 15 min (la Premier solo publica el árbitro ~1 h antes y a veces llega tarde).

Entre partido y partido lanza también la pasada periódica si han pasado 3 h desde la última.

Al acabar su ventana se relanza a sí mismo, así que siempre hay un job esperando aunque la programación
de GitHub falle. La programación cada 3 h queda como respaldo: un job nuevo cancela al anterior, de modo
que nunca hay más de uno esperando. Solo usa la biblioteca estándar.

Uso: python scripts/previas.py [minutos_antes,...] [ventana_minutos]
Necesita GITHUB_TOKEN y GITHUB_REPOSITORY (los pone GitHub Actions). Con PREVIAS_DRY_RUN=1 solo imprime.
"""
import datetime as dt
import json
import os
import sqlite3
import sys
import time
import urllib.request
from pathlib import Path

LEADS_MIN = [int(x) for x in (sys.argv[1] if len(sys.argv) > 1 else "40,15").split(",")]
WINDOW_MIN = int(sys.argv[2]) if len(sys.argv) > 2 else 340
EVERY_MIN = 180             # pasada periódica: como mucho este tiempo entre dos ejecuciones
MERGE_MIN = 45              # si toca una previa dentro de este rato, la periódica sobra
MIN_MARGIN_MIN = 5          # una pasada que ya llega tarde solo se lanza si quedan al menos 5 min
PIPELINE = "pronosticos.yml"
SELF = "previas.yml"
FMT = "%Y-%m-%dT%H:%M:%SZ"
DRY = os.environ.get("PREVIAS_DRY_RUN") == "1"


def kickoffs(now: dt.datetime, until: dt.datetime) -> list[dt.datetime]:
    dump = Path(__file__).resolve().parent.parent / "data" / "pronosticador.sql"
    con = sqlite3.connect(":memory:")
    con.executescript(dump.read_text(encoding="utf-8"))
    rows = con.execute("SELECT DISTINCT kickoff_utc FROM matches WHERE kickoff_utc > ? AND kickoff_utc <= ? "
                       "AND (status IS NULL OR status IN ('SCHEDULED','TIMED')) ORDER BY kickoff_utc",
                       ((now + dt.timedelta(minutes=MIN_MARGIN_MIN)).strftime(FMT), until.strftime(FMT))).fetchall()
    return [dt.datetime.strptime(r[0], FMT).replace(tzinfo=dt.timezone.utc) for r in rows]


def plan(now: dt.datetime, end: dt.datetime, kicks: list[dt.datetime]) -> list[tuple[dt.datetime, dt.datetime]]:
    """[(cuándo lanzar, partido)] dentro de la ventana; las que ya tocaban se lanzan ya (una por partido)."""
    out, late = {}, set()
    for k in kicks:
        for lead in LEADS_MIN:
            t = k - dt.timedelta(minutes=lead)
            if t > end:
                continue
            if t <= now:
                if k in late:
                    continue
                late.add(k)
                t = now
            out.setdefault(t, k)
    return sorted(out.items())


def periodic(now: dt.datetime, end: dt.datetime, last: dt.datetime,
             launches: list[dt.datetime]) -> list[dt.datetime]:
    """Pasadas periódicas que faltan para no dejar más de EVERY_MIN entre dos ejecuciones."""
    every, merge = dt.timedelta(minutes=EVERY_MIN), dt.timedelta(minutes=MERGE_MIN)
    out = []
    for limit, is_launch in [(t - merge, True) for t in sorted(launches)] + [(end, False)]:
        while (t := max(now, last + every)) <= limit:
            out.append(t)
            last = t
        if is_launch:
            last = max(last, limit + merge)
    return out


def last_run(now: dt.datetime) -> dt.datetime:
    """Cuándo se pidió la última ejecución del pipeline (si no se sabe, ahora: la programación hace de respaldo)."""
    if DRY and "GITHUB_REPOSITORY" not in os.environ:
        return now
    url = (f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/{PIPELINE}/runs"
           "?per_page=1&branch=main")
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ.get('GITHUB_TOKEN', '')}",
                                               "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            runs = json.load(r)["workflow_runs"]
        return dt.datetime.strptime(runs[0]["created_at"], FMT).replace(tzinfo=dt.timezone.utc)
    except Exception as e:  # noqa: BLE001
        print(f"  no se pudo leer la última ejecución: {e}", flush=True)
        return now


def dispatch(workflow: str) -> None:
    if DRY:
        print(f"  (simulado) lanzaría {workflow}", flush=True)
        return
    url = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/{workflow}/dispatches"
    req = urllib.request.Request(url, method="POST", data=json.dumps({"ref": "main"}).encode(), headers={
        "Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                print(f"  {workflow} pedido (HTTP {r.status})", flush=True)
                return
        except Exception as e:  # noqa: BLE001
            print(f"  no se pudo pedir {workflow} (intento {attempt + 1}): {e}", flush=True)
            time.sleep(20)


def sleep_until(t: dt.datetime) -> None:
    wait = (t - dt.datetime.now(dt.timezone.utc)).total_seconds()
    if wait > 0 and not DRY:
        time.sleep(wait)


def main() -> None:
    now = dt.datetime.now(dt.timezone.utc)
    end = now + dt.timedelta(minutes=WINDOW_MIN)
    targets = plan(now, end, kickoffs(now, end + dt.timedelta(minutes=max(LEADS_MIN))))
    targets += [(t, None) for t in periodic(now, end, last_run(now), [t for t, _ in targets])]
    targets.sort(key=lambda x: x[0])
    label = lambda k: f"previa de los partidos de las {k:%H:%MZ}" if k else "pasada periódica"
    print(f"{len(targets)} pasadas hasta las {end:%H:%MZ}: {[f'{t:%H:%MZ} {label(k)}' for t, k in targets]}", flush=True)
    for t, k in targets:
        sleep_until(t)
        print(f"{dt.datetime.now(dt.timezone.utc):%H:%MZ} {label(k)}", flush=True)
        dispatch(PIPELINE)
    # relevo: al final de la ventana se lanza otro job igual, que lee el calendario ya actualizado
    sleep_until(end)
    print(f"{dt.datetime.now(dt.timezone.utc):%H:%MZ} fin de la ventana: se lanza el relevo", flush=True)
    dispatch(SELF)


if __name__ == "__main__":
    main()
