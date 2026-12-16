BEGIN TRANSACTION;
CREATE TABLE evaluations (
    match_key     TEXT PRIMARY KEY,
    prediction_id INTEGER NOT NULL,
    metrics       TEXT NOT NULL,
    complete      INTEGER NOT NULL DEFAULT 0,
    evaluated_at  TEXT NOT NULL
);
CREATE TABLE matches (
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
    hg INTEGER, ag INTEGER,
    updated_at  TEXT
);
CREATE TABLE outcomes (
    match_key TEXT PRIMARY KEY,
    hg INTEGER, ag INTEGER,
    hc INTEGER, ac INTEGER,
    hk INTEGER, ak INTEGER,          -- tarjetas (amarillas + rojas)
    hr INTEGER, ar INTEGER,          -- rojas
    c_h REAL, c_d REAL, c_a REAL,    -- cuotas de cierre
    c_o25 REAL, c_u25 REAL,
    source TEXT,
    updated_at TEXT
);
CREATE TABLE predictions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    match_key     TEXT NOT NULL REFERENCES matches(match_key),
    created_at    TEXT NOT NULL,
    kickoff_utc   TEXT,
    model_version TEXT NOT NULL,
    referee_used  TEXT,
    payload       TEXT NOT NULL
);
CREATE TABLE team_games (
    fd_id INTEGER, team_id INTEGER, utc TEXT, comp TEXT,
    PRIMARY KEY (fd_id, team_id)
);
CREATE INDEX ix_pred_match ON predictions(match_key, created_at);
CREATE TRIGGER predictions_no_update BEFORE UPDATE ON predictions
BEGIN SELECT RAISE(ABORT, 'los pronosticos son inmutables'); END;
CREATE TRIGGER predictions_no_delete BEFORE DELETE ON predictions
BEGIN SELECT RAISE(ABORT, 'los pronosticos son inmutables'); END;
CREATE TRIGGER predictions_before_kickoff BEFORE INSERT ON predictions
WHEN NEW.kickoff_utc IS NOT NULL AND NEW.created_at >= NEW.kickoff_utc
BEGIN SELECT RAISE(ABORT, 'pronostico posterior al inicio'); END;
DELETE FROM "sqlite_sequence";
COMMIT;
