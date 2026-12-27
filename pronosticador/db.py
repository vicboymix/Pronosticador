"""Almacenamiento SQLite: partidos, pronósticos congelados, resultados y evaluación."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS matches (
    match_key   TEXT PRIMARY KEY,           -- liga-temporada-local-visitante
    league      TEXT NOT NULL,
    season      INTEGER NOT NULL,
    matchday    INTEGER,
    kickoff_utc TEXT,
    home        TEXT NOT NULL,
    away        TEXT NOT NULL,
    home_fd_id  INTEGER,
    away_fd_id  INTEGER,
    status      TEXT,
    referee     TEXT,
    referee_source TEXT,
    referee_credit TEXT,                    -- JSON {source, author, url} si la fuente pide que se la cite
    hg INTEGER, ag INTEGER,
    updated_at  TEXT
);
CREATE TABLE IF NOT EXISTS predictions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    match_key     TEXT NOT NULL REFERENCES matches(match_key),
    created_at    TEXT NOT NULL,
    kickoff_utc   TEXT,
    model_version TEXT NOT NULL,
    referee_used  TEXT,
    payload       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_pred_match ON predictions(match_key, created_at);
-- Impide modificar o borrar pronósticos: son inmutables
CREATE TRIGGER IF NOT EXISTS predictions_no_update BEFORE UPDATE ON predictions
BEGIN SELECT RAISE(ABORT, 'los pronosticos son inmutables'); END;
CREATE TRIGGER IF NOT EXISTS predictions_no_delete BEFORE DELETE ON predictions
BEGIN SELECT RAISE(ABORT, 'los pronosticos son inmutables'); END;
-- Impide guardar un pronóstico después del inicio del partido
CREATE TRIGGER IF NOT EXISTS predictions_before_kickoff BEFORE INSERT ON predictions
WHEN NEW.kickoff_utc IS NOT NULL AND NEW.created_at >= NEW.kickoff_utc
BEGIN SELECT RAISE(ABORT, 'pronostico posterior al inicio'); END;
CREATE TABLE IF NOT EXISTS outcomes (
    match_key TEXT PRIMARY KEY,
    hg INTEGER, ag INTEGER,
    hc INTEGER, ac INTEGER,
    hk INTEGER, ak INTEGER,          -- tarjetas (amarillas + rojas)
    hr INTEGER, ar INTEGER,          -- rojas
    hs INTEGER, as_ INTEGER,         -- remates
    hst INTEGER, ast INTEGER,        -- remates a puerta
    hthg INTEGER, htag INTEGER,      -- goles al descanso
    hxg REAL, axg REAL,              -- sin uso: el xG no se publica
    c_h REAL, c_d REAL, c_a REAL,    -- cuotas de cierre
    c_o25 REAL, c_u25 REAL,
    source TEXT,
    updated_at TEXT
);
CREATE TABLE IF NOT EXISTS evaluations (
    match_key     TEXT PRIMARY KEY,
    prediction_id INTEGER NOT NULL,
    metrics       TEXT NOT NULL,
    complete      INTEGER NOT NULL DEFAULT 0,
    evaluated_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS absences (
    league TEXT, team TEXT, player TEXT, position TEXT, status TEXT,
    chance INTEGER, news TEXT, share REAL, source TEXT, updated_at TEXT,  -- updated_at = fecha de la noticia
    PRIMARY KEY (league, team, player)
);
CREATE TABLE IF NOT EXISTS odds (
    match_key TEXT, market TEXT, selection TEXT, line REAL,
    best REAL, best_book TEXT, avg REAL, pinnacle REAL, n_books INTEGER, source TEXT, taken_at TEXT,
    PRIMARY KEY (match_key, market, selection, line)
);
-- Apuestas de valor marcadas antes del partido (la última versión antes del inicio es la que cuenta)
CREATE TABLE IF NOT EXISTS value_picks (
    match_key TEXT, market TEXT, selection TEXT, line REAL,
    price REAL, book TEXT, p REAL, p_model REAL, edge REAL, vs_avg REAL, kickoff_utc TEXT, created_at TEXT,
    PRIMARY KEY (match_key, market, selection, line)
);
CREATE TABLE IF NOT EXISTS other_games (
    team TEXT, utc TEXT, comp TEXT,
    PRIMARY KEY (team, utc, comp)
);
CREATE TABLE IF NOT EXISTS team_index (
    fd_id INTEGER PRIMARY KEY, div TEXT, canonical TEXT, fd_name TEXT
);
-- Última vez que el modelo revisó cada partido antes del inicio (aunque no cambiara nada y no se
-- guardara versión nueva): sirve para saber si la versión final se confirmó cerca del pitido.
CREATE TABLE IF NOT EXISTS prediction_checks (
    match_key TEXT PRIMARY KEY, kickoff_utc TEXT, last_checked_utc TEXT NOT NULL, n_checks INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS team_games (
    fd_id INTEGER, team_id INTEGER, utc TEXT, comp TEXT,
    PRIMARY KEY (fd_id, team_id)
);
"""


def now_utc() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@contextmanager
def connect(path=None):
    path = path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    _migrate(con)
    try:
        yield con
        con.commit()
    finally:
        con.close()


MIGRATIONS = {"outcomes": ["hs", "as_", "hst", "ast", "hthg", "htag", "hxg REAL", "axg REAL"],
              "matches": ["stage TEXT", "referee_credit TEXT"]}


def _migrate(con) -> None:
    for table, cols in MIGRATIONS.items():
        have = {r[1] for r in con.execute(f"PRAGMA table_info({table})")}
        for c in cols:
            name, _, typ = c.partition(" ")
            if name not in have:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {name} {typ or 'INTEGER'}")


def match_key(league: str, season: int, home: str, away: str) -> str:
    return f"{league}-{season}-{home}-{away}"


def latest_prediction(con, key: str, before: str | None = None):
    q = "SELECT * FROM predictions WHERE match_key=?"
    args = [key]
    if before:
        q += " AND created_at < ?"
        args.append(before)
    q += " ORDER BY created_at DESC, id DESC LIMIT 1"
    return con.execute(q, args).fetchone()


# Cambio mínimo para guardar otra versión de un pronóstico: 1 punto en las probabilidades y en el factor de bajas,
# 0,1 en las medias. Sin este margen, un valor pegado al redondeo generaba decenas de versiones casi iguales.
FINGERPRINT_TOL = {"p_home": 0.01, "p_draw": 0.01, "p_away": 0.01, "over_2.5": 0.01, "btts": 0.01, "abs": 0.01,
                   "corners": 0.1, "cards": 0.1, "shots": 0.1, "sot": 0.1, "saves": 0.1, "first_half": 0.1}


def same_forecast(old: dict | None, new: dict | None) -> bool:
    """¿La huella nueva es la misma que la guardada, salvo diferencias por debajo del margen?"""
    if not old or not new or old.keys() != new.keys():
        return old == new

    def close(a, b, tol):
        if isinstance(a, list) and isinstance(b, list):
            return len(a) == len(b) and all(close(x, y, tol) for x, y in zip(a, b))
        if tol and isinstance(a, (int, float)) and isinstance(b, (int, float)):
            return abs(a - b) < tol - 1e-9
        return a == b
    return all(close(old[k], new[k], FINGERPRINT_TOL.get(k)) for k in new)


def _short_floats(x):
    """Cinco decimales bastan; con todos, el volcado que se guarda en Git crece el doble de rápido."""
    if isinstance(x, dict):
        return {k: _short_floats(v) for k, v in x.items()}
    if isinstance(x, list):
        return [_short_floats(v) for v in x]
    return round(x, 5) if isinstance(x, float) else x


def add_prediction(con, key: str, kickoff: str | None, version: str, referee: str | None,
                   payload: dict) -> bool:
    """Añade una versión nueva solo si cambia algo y el partido no ha empezado."""
    now = now_utc()
    if kickoff and now >= kickoff:
        return False
    body = json.dumps(_short_floats(payload), sort_keys=True, ensure_ascii=False)
    last = latest_prediction(con, key)
    if last is not None:
        old = json.loads(last["payload"])
        # Solo se guarda una versión nueva si hay un cambio relevante
        if same_forecast(old.get("fingerprint"), payload.get("fingerprint")):
            return False
    con.execute("INSERT INTO predictions(match_key, created_at, kickoff_utc, model_version, referee_used, payload)"
                " VALUES (?,?,?,?,?,?)", (key, now, kickoff, version, referee, body))
    return True


def mark_checked(con, key: str, kickoff: str | None) -> None:
    """Apunta que el partido se ha revisado ahora (solo antes del inicio)."""
    now = now_utc()
    if kickoff and now >= kickoff:
        return
    con.execute("INSERT INTO prediction_checks(match_key, kickoff_utc, last_checked_utc, n_checks) VALUES (?,?,?,1) "
                "ON CONFLICT(match_key) DO UPDATE SET last_checked_utc=excluded.last_checked_utc, "
                "kickoff_utc=excluded.kickoff_utc, n_checks=n_checks+1", (key, kickoff, now))


def minutes_before(kickoff: str | None, at: str | None) -> int | None:
    if not kickoff or not at:
        return None
    k = dt.datetime.fromisoformat(kickoff.replace("Z", "+00:00"))
    a = dt.datetime.fromisoformat(at.replace("Z", "+00:00"))
    return int((k - a).total_seconds() // 60)


# La base de datos se versiona en Git como volcado SQL de texto (diffs legibles y pequeños);
# el fichero .sqlite se reconstruye al empezar y no se sube.
def restore(path=None, dump=None) -> None:
    path = path or config.DB_PATH
    dump = dump or config.DB_DUMP_PATH
    if path.exists() or not dump.exists():
        return
    con = sqlite3.connect(path)
    con.executescript(dump.read_text(encoding="utf-8"))
    con.commit()
    con.close()


def dump(path=None, dump_path=None) -> None:
    path = path or config.DB_PATH
    dump_path = dump_path or config.DB_DUMP_PATH
    if not path.exists():
        return
    con = sqlite3.connect(path)
    mem = sqlite3.connect(":memory:")
    con.backup(mem)
    con.close()
    # El xG por partido no se publica (condiciones de Highlightly); el modelo lo saca de la caché local
    mem.execute("UPDATE outcomes SET hxg=NULL, axg=NULL WHERE hxg IS NOT NULL OR axg IS NOT NULL")
    lines = list(mem.iterdump())
    mem.close()
    dump_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
