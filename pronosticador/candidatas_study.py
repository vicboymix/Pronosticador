"""Estudio de mejoras que aún no se habían probado (solo lectura: no cambia nada ni publica pronósticos).

Semana a semana, sin mirar el futuro:

1. Conteos (córners, tarjetas, remates, remates a puerta, paradas, 1ª parte): memoria y encogimiento propios de
   cada mercado. Hoy todos heredan la memoria del modelo de goles y el encogimiento nunca se ha ajustado.
2. Conteos: segunda etapa que corrige la seguridad y añade datos del partido (igualdad, goles esperados, derbi, fase
   de la temporada).
3. 1X2, más de 2,5 y ambos marcan: combinar modelos de goles de memoria corta y larga con una puntuación Elo.
4. Recién ascendidos: usar también los partidos de Segunda.

Todo lo que se elige se elige con las dos temporadas antiguas; se juzga con las siguientes.
Uso: python -m pronosticador candidatas (con MEJORAS_PARTS=confirmar repasa solo los conteos que mejoran;
con MEJORAS_PARTS=antiguas, la prueba final con cinco temporadas que no se habían mirado, de 2017-18 a 2021-22).

Regla de la prueba final, fijada antes de lanzarla: un cambio entra en la app solo si en esas temporadas acierta más en
el conjunto de sus líneas (el intervalo del 95 % no toca el cero) y no acierta menos en la línea principal. Se aplica
a las cuatro ligas o a ninguna.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import os
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from scipy import optimize, special, stats

from . import config, fdcouk, models, names
from .evaluation import outcome_1x2
from .forecast import CARD_LINES, CARDS_W, CARDS_W_BY_LEAGUE, CORNER_LINES, CORNERS_W, EXTRA, load_params, prepare
from .mejoras_study import _test, _weeks
from .models import CountModel, GoalsModel, goal_markets

# mercado -> (local, visitante, líneas, línea principal, señal de apoyo)
MARKETS = {"corners": ("hc", "ac", CORNER_LINES, 9.5, ("hs", "as_")),
           "cards": ("hk", "ak", CARD_LINES, 4.5, ("hf", "af")),
           **{k: (*EXTRA[k], main, None) for k, main in
              (("shots", 24.5), ("sot", 8.5), ("saves", 5.5), ("first_half", 1.5))}}
OLD = os.environ.get("MEJORAS_PARTS") == "antiguas"
CONFIRM = os.environ.get("MEJORAS_PARTS") == "confirmar"
XIS = (0.0045, 0.007, 0.010, 0.015) if CONFIRM else (0.0015, 0.003, 0.0045, 0.007)
RIDGES = (6.0, 30.0, 60.0, 120.0) if CONFIRM else (2.0, 6.0, 15.0, 30.0)
NOW = (0.0045, 6.0)
NEW = (0.007, 30.0)
CONFIGS = (NOW, NEW) if OLD else tuple((x, r) for x in XIS for r in RIDGES)
SECOND = {"SP1": "SP2", "E0": "E1", "D1": "D2", "I1": "I2"}
GOAL_XIS = (0.0015, 0.0045, 0.009)
FEATURES = {"calibrar": (), "calibrar+partido": ("igualdad", "goles"),
            "calibrar+partido+derbi+fase": ("igualdad", "goles", "derbi", "fase")}


# ------------------------------------------------------------------ recogida semana a semana

def _count_model(lg, mk, xi, ridge):
    hc, ac, _, _, aux = MARKETS[mk]
    w = CORNERS_W if mk == "corners" else CARDS_W_BY_LEAGUE.get(lg, CARDS_W) if mk == "cards" else 1.0
    return CountModel(hc, ac, xi=xi, ridge=ridge, use_referee=mk == "cards", aux=aux, w_own=w)


def _elo(h: pd.DataFrame) -> np.ndarray:
    """Diferencia Elo (con ventaja de campo y margen de goles) antes de cada partido."""
    r, out, season = {}, [], None
    for m in h.itertuples(index=False):
        if m.season != season:      # cada verano se acerca a la media; el que llega empieza por debajo
            r = {t: 1500 + 0.8 * (v - 1500) for t, v in r.items()}
            season = m.season
        a, b = r.setdefault(m.home, 1420), r.setdefault(m.away, 1420)
        d = a + 60 - b
        out.append(d)
        s = 1.0 if m.hg > m.ag else 0.5 if m.hg == m.ag else 0.0
        k = 20 * (1 + abs(m.hg - m.ag)) ** 0.5
        delta = k * (s - 1 / (1 + 10 ** (-d / 400)))
        r[m.home], r[m.away] = a + delta, b - delta
    return np.array(out)


def _probs(gm, r):
    g = goal_markets(gm.score_matrix(r.home, r.away))
    return [g["p_home"], g["p_draw"], g["p_away"], g["over_2.5"], g["btts"]]


def collect(args) -> tuple[list[dict], dict]:
    lg, h, seasons, params = args
    h = h.sort_values("date", kind="stable").reset_index(drop=True)
    h["elo"] = _elo(h)
    rows = []
    for cut, chunk in _weeks(_test(h, seasons), 7):
        day = cut.date()
        try:
            goals = {xi: GoalsModel(xi=xi, w_goals=params["w_goals"], ridge=params["ridge"],
                                    use_xg=params["use_xg"]).fit(h, day, config.season_start_year) for xi in GOAL_XIS}
            goals["tiros"] = GoalsModel(xi=0.003, w_goals=0.0, ridge=params["ridge"],
                                        use_xg=params["use_xg"]).fit(h, day, config.season_start_year)
            counts = {(mk, xi, rg): _count_model(lg, mk, xi, rg).fit(h, day)
                      for mk in MARKETS for xi, rg in CONFIGS}
        except ValueError as e:
            print("SALTO", lg, day, e, flush=True)
            continue
        for r in chunk.itertuples(index=False):
            lh, la = goals[params["xi"]].rates(r.home, r.away)
            row = {"lg": lg, "season": int(r.season), "key": (lg, int(r.season), r.home, r.away),
                   "hg": int(r.hg), "ag": int(r.ag), "elo": r.elo / 100,
                   "igualdad": abs(math.log(lh / la)), "goles": math.log(lh + la),
                   "derbi": float(frozenset((r.home, r.away)) in config.DERBIES),
                   "fase": (pd.Timestamp(r.date) - pd.Timestamp(int(r.season), 8, 15)).days / 280,
                   "p": {k: _probs(m, r) for k, m in goals.items()}, "y": {}, "m": {}}
            ref = r.ref_key if isinstance(r.ref_key, str) else None
            for mk, (hc, ac, *_) in MARKETS.items():
                y = getattr(r, hc), getattr(r, ac)
                if pd.isna(y[0]) or pd.isna(y[1]):
                    continue
                row["y"][mk] = float(y[0] + y[1])
            for (mk, xi, rg), cm in counts.items():
                known = ref if ref in cm.params["ref"] else None
                row["m"][(mk, xi, rg)] = (sum(cm.means(r.home, r.away, known)), cm.k_total)
            rows.append(row)
    return rows


# ------------------------------------------------------------------ medidas

def _over(mean, k, line, poisson=False):
    mean = np.asarray(mean, float)
    if poisson:
        return stats.poisson.sf(line, mean)
    k = np.broadcast_to(np.asarray(k, float), mean.shape)
    return np.where(k >= 999, stats.poisson.sf(line, mean), stats.nbinom.sf(line, k, k / (k + mean)))


def _count_metrics(mk, y, mean, k) -> dict[str, np.ndarray]:
    _, _, lines, main, _ = MARKETS[mk]
    P = np.array([_over(mean, k, ln, mk == "first_half" and np.isscalar(k) and k == 1000) for ln in lines])
    Y = np.array([y > ln for ln in lines], float)
    i = list(lines).index(main)
    return {"brier": ((P - Y) ** 2).mean(0), "acierto": ((P > .5) == Y).mean(0),
            "acierto_principal": ((P[i] > .5) == Y[i]).astype(float), "seguridad_principal": np.maximum(P[i], 1 - P[i])}


def _boot(d: np.ndarray, seed=1) -> list[float]:
    rng = np.random.default_rng(seed)
    bs = np.array([d[rng.integers(0, len(d), len(d))].mean() for _ in range(2000)])
    return [round(float(x), 5) for x in (d.mean(), *np.percentile(bs, [2.5, 97.5]))]


def _versus(new, old, lgs) -> dict:
    out = {}
    for k in old:
        out[k] = {"antes": round(float(old[k].mean()), 4), "ahora": round(float(new[k].mean()), 4)}
        if k != "seguridad_principal":
            out[k]["dif"] = _boot(new[k] - old[k])
    first = next(iter(old))
    out["por_liga"] = {lg: _boot((new[first] - old[first])[lgs == lg]) for lg in sorted(set(lgs))}
    return out


# ------------------------------------------------------------------ 1 y 2) conteos

def _design(rows, mk, cfg, feats):
    lg = np.array([r["lg"] for r in rows])
    cols = [(lg == g).astype(float) for g in sorted(config.LEAGUES)]
    cols.append(np.log([r["m"][(mk, *cfg)][0] for r in rows]))
    cols += [np.array([r[f] for r in rows], float) for f in feats]
    return np.array(cols).T


def _fit_nb(X, y):
    """Media log-lineal con dispersión binomial negativa; los coeficientes se encogen un poco."""
    def nll(b):
        k = math.exp(b[-1])
        mu = np.exp(np.clip(X @ b[:-1], -5, 5))
        ll = special.gammaln(y + k) - special.gammaln(k) - special.gammaln(y + 1) + k * np.log(k / (k + mu)) \
            + y * np.log(mu / (k + mu))
        g = X.T @ ((y - mu) * k / (k + mu))
        gk = k * np.sum(special.digamma(y + k) - special.digamma(k) + np.log(k / (k + mu)) + (mu - y) / (k + mu))
        return -ll.sum(), -np.append(g, gk)
    n = len(config.LEAGUES)
    x0 = np.zeros(X.shape[1] + 1)
    x0[n], x0[-1] = 1.0, 3.0
    return optimize.minimize(nll, x0, jac=True, method="L-BFGS-B",
                             bounds=[(None, None)] * X.shape[1] + [(0, 6.9)]).x


def _second_stage(rows, mk, cfg, feats, judge):
    """Media y dispersión corregidas de las temporadas de `judge`, ajustadas solo con las anteriores a cada una."""
    y = np.array([r["y"][mk] for r in rows])
    s = np.array([r["season"] for r in rows])
    X = _design(rows, mk, cfg, feats)
    mean, k, coef = np.full(len(rows), np.nan), np.ones(len(rows)), None
    for season in judge:
        coef = _fit_nb(X[s < season], y[s < season])
        sel = s == season
        mean[sel], k[sel] = np.exp(X[sel] @ coef[:-1]), math.exp(coef[-1])
    return mean, k, coef


def study_counts(rows, choose, judge) -> None:
    for mk in MARKETS:
        d = [r for r in rows if mk in r["y"]]
        y = np.array([r["y"][mk] for r in d])
        s = np.array([r["season"] for r in d])
        lgs = np.array([r["lg"] for r in d])
        old, new = np.isin(s, choose), np.isin(s, judge)

        def base(cfg, sel):
            m = np.array([r["m"][(mk, *cfg)] for r in d])
            return _count_metrics(mk, y[sel], m[sel, 0], 1000 if mk == "first_half" else m[sel, 1])

        grid = {(xi, rg): float(base((xi, rg), old)["brier"].mean()) for xi in XIS for rg in RIDGES}
        best = min(grid, key=grid.get)
        now = base(NOW, new)
        print("CONTEO", mk, "n elegir/juzgar", int(old.sum()), int(new.sum()), "mejor ajuste", best,
              "rejilla", json.dumps({str(k): round(v, 5) for k, v in grid.items()}), flush=True)
        print("  AJUSTE", mk, best, json.dumps(_versus(base(best, new), now, lgs[new])), flush=True)
        for cfg in dict.fromkeys((NOW, best)):
            for name, feats in FEATURES.items():
                mean, k, coef = _second_stage(d, mk, cfg, feats, judge)
                res = _count_metrics(mk, y[new], mean[new], k[new])
                print("  ETAPA2", mk, cfg, name, json.dumps(_versus(res, now, lgs[new])),
                      "coef", [round(float(c), 3) for c in coef], flush=True)
        by = {f"{a}+": [int((now["seguridad_principal"] >= a).sum()),
                        round(float(now["acierto_principal"][now["seguridad_principal"] >= a].mean()), 3),
                        round(float(now["seguridad_principal"][now["seguridad_principal"] >= a].mean()), 3)]
              for a in (.6, .7, .8) if (now["seguridad_principal"] >= a).sum() > 30}
        print("  SEGURIDAD HOY (n, acierta, dice)", mk, json.dumps(by), flush=True)


# ------------------------------------------------------------------ 3) goles

def _softmax_fit(X, o, l2=1.0):
    n, k = X.shape

    def nll(b):
        B = b.reshape(k, 2)
        z = np.column_stack([X @ B[:, 0], np.zeros(n), X @ B[:, 1]])
        lp = z - special.logsumexp(z, axis=1, keepdims=True)
        e = np.exp(lp)
        e[np.arange(n), o] -= 1
        return -lp[np.arange(n), o].sum() + l2 * (b @ b) / 2, (X.T @ e[:, [0, 2]]).ravel() + l2 * b
    return optimize.minimize(nll, np.zeros(2 * k), jac=True, method="L-BFGS-B").x.reshape(k, 2)


def _softmax(X, B):
    z = np.column_stack([X @ B[:, 0], np.zeros(len(X)), X @ B[:, 1]])
    return special.softmax(z, axis=1)


def study_goals(rows, choose, judge, params) -> None:
    s = np.array([r["season"] for r in rows])
    lgs = np.array([r["lg"] for r in rows])
    o = np.array([outcome_1x2(r["hg"], r["ag"]) for r in rows])
    P = {k: np.clip(np.array([r["p"][k] for r in rows]), 1e-6, 1 - 1e-6) for k in rows[0]["p"]}
    elo = np.array([r["elo"] for r in rows])
    new = np.isin(s, judge)
    base = P[params["xi"]]

    def feats(keys, use_elo):
        cols = [np.ones(len(rows))]
        for k in keys:
            p = P[k]
            cols += [np.log(p[:, 0] / p[:, 1]), np.log(p[:, 2] / p[:, 1])]
        if use_elo:
            cols += [elo]
        return np.array(cols).T

    def metrics(Q):
        i = np.arange(new.sum())
        return {"logloss": -np.log(Q[new][i, o[new]]), "acierto": (Q[new].argmax(1) == o[new]).astype(float)}

    # la app de hoy: el modelo con su temperatura por liga, ajustada con las temporadas anteriores
    app = base[:, :3].copy()
    for season in judge:
        for lg in set(lgs):
            tr, te = (s < season) & (lgs == lg), (s == season) & (lgs == lg)
            f = lambda t: -np.log(special.softmax(np.log(base[tr, :3]) / t, axis=1)[np.arange(tr.sum()), o[tr]]).mean()
            t = optimize.minimize_scalar(f, bounds=(.6, 1.5), method="bounded").x
            app[te] = special.softmax(np.log(base[te, :3]) / t, axis=1)
    now = metrics(app)
    slow, fast = min(GOAL_XIS), max(GOAL_XIS)
    variants = {"recalibrar": ([params["xi"]], False), "+elo": ([params["xi"]], True),
                "+memoria larga": ([params["xi"], slow], False),
                "todo": ([slow, params["xi"], fast, "tiros"], True)}
    print("GOLES n", int(new.sum()), "sin calibrar", json.dumps(_versus(metrics(base[:, :3]), now, lgs[new])), flush=True)
    avg = np.exp(np.mean([np.log(P[k][:, :3]) for k in P], axis=0))
    print("  1X2 media simple de los 4 modelos", json.dumps(_versus(metrics(avg / avg.sum(1, keepdims=True)), now, lgs[new])))
    for name, (keys, e) in variants.items():
        X, Q = feats(keys, e), base[:, :3].copy()
        for season in judge:
            Q[s == season] = _softmax(X[s == season], _softmax_fit(X[s < season], o[s < season]))
        print("  1X2", name, json.dumps(_versus(metrics(Q), now, lgs[new])), flush=True)
    for col, label, y in ((3, "mas25", np.array([r["hg"] + r["ag"] > 2.5 for r in rows], float)),
                          (4, "btts", np.array([r["hg"] > 0 and r["ag"] > 0 for r in rows], float))):
        def m(q):
            return {"brier": (q[new] - y[new]) ** 2, "acierto": ((q[new] > .5) == y[new]).astype(float)}
        L = {k: special.logit(P[k][:, col]) for k in P}
        dummies = [(lgs == g).astype(float) for g in sorted(set(lgs))]
        extra = [np.log([r["m"][(mk, 0.003, 6.0)][0] for r in rows]) for mk in ("shots", "sot")]
        for name, cols in {"recalibrar": [L[params["xi"]]], "4 modelos": list(L.values()),
                           "4 modelos+remates": [*L.values(), *extra]}.items():
            X, q = np.array([*dummies, *cols]).T, P[params["xi"]][:, col].copy()
            for season in judge:
                tr = s < season
                f = lambda b: (np.logaddexp(0, X[tr] @ b).sum() - y[tr] @ (X[tr] @ b) + b @ b / 2,
                               X[tr].T @ (special.expit(X[tr] @ b) - y[tr]) + b)
                b = optimize.minimize(f, np.zeros(X.shape[1]), jac=True, method="L-BFGS-B").x
                q[s == season] = special.expit(X[s == season] @ b)
            print(" ", label, name, json.dumps(_versus(m(q), m(P[params["xi"]][:, col]), lgs[new])), flush=True)


# ------------------------------------------------------------------ 4) ascendidos con datos de Segunda

def _promoted_or_lower(d: pd.DataFrame, ref: dt.date, season_of) -> set[str]:
    """Equipos que el año anterior no estaban en Primera: los que están en Segunda y los recién ascendidos."""
    top = d[(d["tier"] == 1) & (d["season"] == season_of(ref) - 1)]
    return (set(d["home"]) | set(d["away"])) - set(top["home"]) - set(top["away"])


def promoted(args) -> list[dict]:
    lg, h, h2, seasons, params = args
    both = pd.concat([h.assign(tier=1), h2.assign(tier=2)], ignore_index=True)
    both["date"] = pd.to_datetime(both["date"])
    both = both.sort_values("date", kind="stable").reset_index(drop=True)
    original, rows = models._new_teams, []
    for cut, chunk in _weeks(_test(h, seasons), 7):
        day, season = cut.date(), config.season_start_year(cut.date())
        prev = h[h["season"] == season - 1]
        top = set(prev["home"]) | set(prev["away"])
        try:
            fits = {}
            for name, d in (("hoy", h), ("segunda", both)):
                models._new_teams = original if name == "hoy" else _promoted_or_lower
                gm = GoalsModel(xi=params["xi"], w_goals=params["w_goals"], ridge=params["ridge"],
                                use_xg=params["use_xg"]).fit(d, day, config.season_start_year)
                cms = {mk: _count_model(lg, mk, *NOW).fit(d, day) for mk in ("corners", "cards", "shots", "sot")}
                fits[name] = gm, cms
        except ValueError as e:
            print("SALTO", lg, day, e, flush=True)
            continue
        finally:
            models._new_teams = original
        for r in chunk.itertuples(index=False):
            row = {"lg": lg, "ascendido": r.home not in top or r.away not in top, "inicio": r.date.month in (8, 9, 10)}
            for name, (gm, cms) in fits.items():
                p = _probs(gm, r)
                o = outcome_1x2(r.hg, r.ag)
                row[f"logloss_{name}"], row[f"acierto_{name}"] = -math.log(max(p[o], 1e-9)), float(np.argmax(p[:3]) == o)
                row[f"mas25_{name}"] = (p[3] - (r.hg + r.ag > 2.5)) ** 2
                ref = r.ref_key if isinstance(r.ref_key, str) else None
                for mk, cm in cms.items():
                    hc, ac, *_ = MARKETS[mk]
                    y = getattr(r, hc) + getattr(r, ac)
                    if pd.notna(y):
                        mean = sum(cm.means(r.home, r.away, ref if ref in cm.params["ref"] else None))
                        row[f"{mk}_{name}"] = float(_count_metrics(mk, np.array([y]), np.array([mean]), cm.k_total)["brier"][0])
            rows.append(row)
    return rows


def report_promoted(rows) -> None:
    d = pd.DataFrame(rows)
    for view, sel in (("todos", d["ascendido"].notna()), ("con ascendido", d["ascendido"]),
                      ("con ascendido, ago-oct", d["ascendido"] & d["inicio"])):
        x = d[sel]
        for m in ("logloss", "acierto", "mas25", "corners", "cards", "shots", "sot"):
            a, b = x[f"{m}_hoy"], x[f"{m}_segunda"]
            ok = a.notna() & b.notna()
            print("ASCENDIDOS", view, m, "n", int(ok.sum()), "hoy", round(float(a[ok].mean()), 4),
                  "dif", _boot((b - a)[ok].to_numpy(float)), flush=True)


# ------------------------------------------------------------------ 5) confirmación de lo que mejora

def _sure(m) -> dict:
    p, hit = m["seguridad_principal"], m["acierto_principal"]
    return {f"{a}+": [int((p >= a).sum()), round(float(hit[p >= a].mean()), 3), round(float(p[p >= a].mean()), 3)]
            for a in (.6, .7, .8) if (p >= a).sum() > 30}


def confirm(rows, choose, judge) -> None:
    """Remates y tarjetas: rejilla ampliada, temporada a temporada, y cuánto cumple cada nivel de seguridad."""
    for mk in ("shots", "sot", "saves", "corners", "cards"):
        d = [r for r in rows if mk in r["y"]]
        y, s, lgs = (np.array(x) for x in zip(*[(r["y"][mk], r["season"], r["lg"]) for r in d]))
        cfgs = [k[1:] for k in d[0]["m"] if k[0] == mk]

        def base(cfg, sel):
            m = np.array([r["m"][(mk, *cfg)] for r in d])
            return _count_metrics(mk, y[sel], m[sel, 0], m[sel, 1])

        def report(name, m, sel):
            print("  CONFIRMA", mk, name, json.dumps(_versus(m, base(NOW, sel), lgs[sel])), flush=True)
            print("    CUMPLE", mk, name, "hoy", json.dumps(_sure(base(NOW, sel))), "nuevo", json.dumps(_sure(m)), flush=True)
            for season in sorted(set(s[sel])):
                i = s[sel] == season
                now = base(NOW, sel)
                print("    TEMPORADA", mk, name, int(season), int(i.sum()),
                      {k: _boot((m[k] - now[k])[i]) for k in ("brier", "acierto", "acierto_principal")}, flush=True)

        old, new = np.isin(s, choose), np.isin(s, judge)
        if mk != "cards":
            grid = {c: float(base(c, old)["brier"].mean()) for c in cfgs}
            best = min(grid, key=grid.get)
            print("CONFIRMA", mk, "mejor", best, json.dumps({str(k): round(v, 5) for k, v in grid.items()}), flush=True)
            report(f"ajuste {best}", base(best, new), new)
            for name in ("calibrar", "calibrar+partido"):
                mean, k, _ = _second_stage(d, mk, best, FEATURES[name], judge)
                report(f"{best} {name}", _count_metrics(mk, y[new], mean[new], k[new]), new)
        else:       # la primera temporada solo sirve para ajustar; la segunda comprueba la elección
            for name, feats in {"calibrar": (), "igualdad": ("igualdad",), "igualdad+derbi": ("igualdad", "derbi"),
                                "igualdad+derbi+fase": ("igualdad", "derbi", "fase")}.items():
                for view, seasons in (("elegir", choose[1:]), ("juzgar", judge)):
                    sel = np.isin(s, seasons)
                    mean, k, coef = _second_stage(d, mk, NOW, feats, seasons)
                    print("COEF", view, name, [round(float(c), 3) for c in coef], flush=True)
                    report(f"{view} {name}", _count_metrics(mk, y[sel], mean[sel], k[sel]), sel)


# ------------------------------------------------------------------ 6) prueba final con temporadas no miradas

def unseen(seasons: list[int]) -> None:
    config.HISTORY_SEASONS = config.season_start_year(dt.date.today()) - seasons[0] + 3
    jobs = []
    for lg in config.LEAGUES:
        h = prepare(fdcouk.load_history(lg)).assign(hxg=np.nan, axg=np.nan)
        h["ref_key"] = [names.referee_key(r, lg) for r in h["referee"]] if lg == "E0" else None
        jobs += [(lg, h[h["season"] <= seasons[-1]], [s], load_params()) for s in seasons]
    with ProcessPoolExecutor(os.cpu_count() or 1) as ex:
        rows = [r for part in ex.map(collect, jobs) for r in part]
    print("PARTIDOS", len(rows), seasons, flush=True)
    for mk in ("shots", "saves", "sot", "cards"):
        d = [r for r in rows if mk in r["y"]]
        y, s, lgs = (np.array(x) for x in zip(*[(r["y"][mk], r["season"], r["lg"]) for r in d]))
        base = {c: np.array([r["m"][(mk, *c)] for r in d]) for c in CONFIGS}
        if mk == "cards":       # la primera temporada solo ajusta los coeficientes
            sel = s > seasons[0]
            mean, k, coef = _second_stage(d, mk, NOW, ("igualdad", "derbi", "fase"), seasons[1:])
            print("COEF", [round(float(c), 3) for c in coef], flush=True)
        else:
            sel = np.ones(len(d), bool)
            mean, k = base[NEW].T
        now = _count_metrics(mk, y[sel], *base[NOW][sel].T)
        new = _count_metrics(mk, y[sel], mean[sel], k[sel])
        print("FINAL", mk, int(sel.sum()), json.dumps(_versus(new, now, lgs[sel])), flush=True)
        print("  CUMPLE", mk, "hoy", json.dumps(_sure(now)), "nuevo", json.dumps(_sure(new)), flush=True)
        for label, g in (("liga", lgs[sel]), ("temporada", s[sel])):
            for v in sorted(set(g)):
                print("  ACIERTO", mk, label, v, {m: _boot((new[m] - now[m])[g == v]) for m in ("acierto", "acierto_principal")},
                      flush=True)
        a, b = _boot(new["acierto"] - now["acierto"]), _boot(new["acierto_principal"] - now["acierto_principal"])
        print("  ENTRA" if a[1] > 0 and b[0] >= 0 else "  NO ENTRA", mk, flush=True)


# ------------------------------------------------------------------ principal

def run() -> None:
    if OLD:
        unseen(list(range(2017, 2022)))
        return
    from .pipeline import history
    cur = config.season_start_year(dt.date.today())
    choose, judge = [cur - 4, cur - 3], [cur - 2, cur - 1, cur]
    params = load_params()
    hists = {lg: history(lg) for lg in config.LEAGUES}
    lower = {lg: fdcouk.load_history(div) for lg, div in SECOND.items()}
    jobs = [(lg, h, [s], params) for lg, h in hists.items() for s in choose + judge]
    with ProcessPoolExecutor(os.cpu_count() or 1) as ex:
        rows = [r for part in ex.map(collect, jobs) for r in part]
        if CONFIRM:
            print("PARTIDOS", len(rows), "elegir", choose, "juzgar", judge, flush=True)
            confirm(rows, choose, judge)
            return
        up = [(lg, h, prepare(lower[lg]).assign(ref_key=None, hxg=np.nan, axg=np.nan), [s], params)
              for lg, h in hists.items() if len(lower[lg]) for s in judge]
        prom = [r for part in ex.map(promoted, up) for r in part]
    print("PARTIDOS", len(rows), "elegir", choose, "juzgar", judge, flush=True)
    study_counts(rows, choose, judge)
    study_goals(rows, choose, judge, params)
    if prom:
        report_promoted(prom)
