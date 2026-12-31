"""Champions League.

Cada equipo se valora con su modelo doméstico (ataque, defensa, córners, tarjetas...) y se
pone en una escala común con un desplazamiento por liga. Ese nivel de cada liga parte de un
valor previo y se reajusta con los partidos europeos de la temporada. Córners, tarjetas,
remates y paradas se recalibran con las estadísticas reales de la Champions (Highlightly);
hasta tener suficientes partidos se marcan como "sin calibrar".
"""
from __future__ import annotations

import datetime as dt
import difflib
import json
import logging
import math

import numpy as np
import pandas as pd
from scipy import optimize, stats

from . import config, fdcouk, fdorg, highlightly, names
from .forecast import CARD_LINES, CORNER_LINES, EXTRA, LeagueModels, fingerprint, prepare
from .models import count_markets, goal_markets

log = logging.getLogger(__name__)
RHO = -0.05
MIN_CALIB = 25           # partidos con estadísticas para considerar calibrado un mercado
BIG5 = ("E0", "SP1", "D1", "I1", "F1")


# ------------------------------------------------------------------ equipos

def refresh_team_index(con, hists: dict[str, pd.DataFrame]) -> int:
    """Asocia cada equipo de football-data.org con su liga y su nombre en football-data.co.uk."""
    cur = config.season_start_year(dt.date.today())
    n = 0
    con.execute("DELETE FROM team_index WHERE div IS NULL")   # se vuelven a intentar
    for div, code in config.DOMESTIC.items():
        if not code or div not in hists:
            continue
        h = hists[div]
        known = set(h.loc[h["season"] >= cur - 1, "home"]) | set(h.loc[h["season"] >= cur - 1, "away"])
        for t in fdorg.competition_teams(code):
            canon = names.canonical_team(t["name"], t["short"], known)
            con.execute("INSERT OR REPLACE INTO team_index(fd_id, div, canonical, fd_name) VALUES (?,?,?,?)",
                        (t["id"], div if canon in known else None, canon, t["name"]))
            n += 1
    return n


def _resolve_unknown(con, tid, name, short, hists) -> tuple[str | None, str]:
    """Equipo de la Champions de una liga sin calendario en football-data.org: busca por nombre."""
    cur = config.season_start_year(dt.date.today())
    for div in config.DOMESTIC:
        if div not in hists:
            continue
        h = hists[div]
        known = set(h.loc[h["season"] >= cur - 1, "home"])
        alias = names.ALIASES.get(names.norm(name)) or (names.ALIASES.get(names.norm(short)) if short else None)
        if alias and alias in known:
            con.execute("INSERT OR REPLACE INTO team_index(fd_id, div, canonical, fd_name) VALUES (?,?,?,?)",
                        (tid, div, alias, name))
            return div, alias
    best, best_div, best_score = None, None, 0.0
    for div, code in config.DOMESTIC.items():
        if code or div not in hists:
            continue
        h = hists[div]
        known = set(h.loc[h["season"] >= cur - 1, "home"])
        for k in known:
            for cand in (name, short):
                if not cand:
                    continue
                sc = difflib.SequenceMatcher(None, names.norm(cand), names.norm(k)).ratio()
                if sc > best_score:
                    best, best_div, best_score = k, div, sc
    if best_score >= 0.8:
        con.execute("INSERT OR REPLACE INTO team_index(fd_id, div, canonical, fd_name) VALUES (?,?,?,?)",
                    (tid, best_div, best, name))
        return best_div, best
    canon = short or name
    con.execute("INSERT OR REPLACE INTO team_index(fd_id, div, canonical, fd_name) VALUES (?,?,?,?)",
                (tid, None, canon, name))
    return None, canon


def team_of(con, tid, name, short, hists) -> tuple[str | None, str]:
    r = con.execute("SELECT div, canonical FROM team_index WHERE fd_id=?", (tid,)).fetchone()
    if r is not None:
        return r["div"], r["canonical"]
    return _resolve_unknown(con, tid, name, short, hists)


# ------------------------------------------------------------------ datos

def domestic_histories(base: dict[str, pd.DataFrame]) -> dict[str, pd.DataFrame]:
    out = dict(base)
    for div in config.DOMESTIC:
        if div in out:
            continue
        try:
            h = fdcouk.load_history(div)
            if not h.empty:
                h = prepare(h)
                h["ref_key"] = None
                out[div] = h
        except Exception as e:  # noqa: BLE001
            log.warning("Sin histórico de %s: %s", div, e)
    return out


def cl_observed(con) -> pd.DataFrame:
    """Partidos de Champions terminados con goles (football-data.org) y estadísticas (Highlightly)."""
    rows = con.execute("SELECT m.*, th.div AS home_div, ta.div AS away_div, o.hthg AS ht_h, o.htag AS ht_a, "
                       "(m.stage = 'FINAL') AS neutral FROM matches m "
                       "LEFT JOIN team_index th ON th.fd_id = m.home_fd_id "
                       "LEFT JOIN team_index ta ON ta.fd_id = m.away_fd_id "
                       "LEFT JOIN outcomes o ON o.match_key = m.match_key "
                       "WHERE m.league='CL' AND m.hg IS NOT NULL AND m.status IN ('FINISHED','AWARDED')").fetchall()
    out = []
    for m in rows:
        rec = dict(m)
        rec.update(_hl_stats(m))
        out.append(rec)
    return pd.DataFrame(out)


def _hl_stats(m) -> dict:
    date = (m["kickoff_utc"] or "")[:10]
    lp = highlightly.DIR / "lists" / f"CL_{date}.json"
    if not lp.exists():
        return {}
    best, score = None, 0.0
    for it in json.loads(lp.read_text()):
        sc = (difflib.SequenceMatcher(None, names.norm(it["home"]), names.norm(m["home"])).ratio() +
              difflib.SequenceMatcher(None, names.norm(it["away"]), names.norm(m["away"])).ratio()) / 2
        if sc > score:
            best, score = it, sc
    if not best or score < 0.55:
        return {}
    p = highlightly.DIR / "matches" / f"{best['id']}.json"
    if not p.exists():
        return {}
    d = json.loads(p.read_text())
    st = d.get("stats") or {}
    H, A = st.get("home", {}), st.get("away", {})

    def num(x):
        try:
            return float(str(x).rstrip("%"))
        except (TypeError, ValueError):
            return None

    out = {"hl_referee": highlightly.referee_name(d.get("referee"))}
    for k, (a, b) in {"hc": ("corners", "home"), "ac": ("corners", "away"), "hy_": ("yellow", "home"),
                      "ay_": ("yellow", "away"), "hr": ("red", "home"), "ar": ("red", "away"),
                      "hst": ("sot", "home"), "ast": ("sot", "away"), "hxg": ("xg", "home"),
                      "axg": ("xg", "away")}.items():
        out[k] = num((H if b == "home" else A).get(a))
    for side, S in (("h", H), ("a", A)):
        parts = [num(S.get(x)) for x in ("sot", "soff", "sblk")]
        out[f"{side}s_tot"] = sum(parts) if all(v is not None for v in parts) else None
    if out.get("hy_") is not None:
        out["hk"] = out["hy_"] + (out.get("hr") or 0)
    if out.get("ay_") is not None:
        out["ak"] = out["ay_"] + (out.get("ar") or 0)
    return out


# ------------------------------------------------------------------ modelo

def _div(x):
    return x if isinstance(x, str) and x else None


class ChampionsModel:
    def __init__(self, hists: dict[str, pd.DataFrame], ref: dt.date, observed: pd.DataFrame):
        self.ref = ref
        self.dom: dict[str, LeagueModels] = {}
        for div, h in hists.items():
            try:
                self.dom[div] = LeagueModels(h, ref, own_fit=False)   # en Champions el ajuste propio no está medido
            except Exception as e:  # noqa: BLE001
                log.warning("Modelo doméstico %s no disponible: %s", div, e)
        self.observed = observed if observed is not None else pd.DataFrame()
        self._fit_offsets()
        self._fit_count_calibration()

    # --- goles
    def _team_goal_params(self, div, team):
        lm = self.dom.get(div) if div else None
        if lm is None:
            return 0.0, 0.0, False
        p = lm.goals.params
        if team not in p["att"]:
            pa, pd_ = lm.goals.prior_new
            return pa, pd_, False
        return p["att"][team], p["dfn"][team], True

    def _fit_offsets(self):
        leagues = sorted(config.LEAGUE_STRENGTH_PRIOR)
        ix = {l: i for i, l in enumerate(leagues)}
        prior = np.array([config.LEAGUE_STRENGTH_PRIOR[l] for l in leagues])
        rows = []
        obs = self.observed
        if not obs.empty:
            for r in obs.itertuples(index=False):
                dh, da = _div(getattr(r, "home_div", None)), _div(getattr(r, "away_div", None))
                ah, dfh, _ = self._team_goal_params(dh, r.home)
                aa, dfa, _ = self._team_goal_params(da, r.away)
                t = dt.datetime.fromisoformat(r.kickoff_utc.replace("Z", "+00:00")).date()
                w = math.exp(-0.002 * max((self.ref - t).days, 0))
                rows.append((ix[dh or "OTHER"], ix[da or "OTHER"], ah, dfh, aa, dfa, r.hg, r.ag,
                             0.0 if getattr(r, "neutral", 0) else 1.0, w))
        self.n_fit = len(rows)
        mu0, home0 = 0.25, 0.22
        if len(rows) < 20:
            self.params = {"mu": mu0, "home": home0, "att": dict(zip(leagues, prior)),
                           "def": dict(zip(leagues, -prior))}
            return
        R = np.array(rows, float)
        lh_i, la_i = R[:, 0].astype(int), R[:, 1].astype(int)
        nL = len(leagues)
        lam_ridge = 8.0

        def nll(x):
            mu, home, oa, od = x[0], x[1], x[2:2 + nL], x[2 + nL:]
            lh = mu + home * R[:, 8] + R[:, 2] + oa[lh_i] + R[:, 5] + od[la_i]
            la = mu + R[:, 4] + oa[la_i] + R[:, 3] + od[lh_i]
            ll = np.sum(R[:, 9] * (R[:, 6] * lh - np.exp(lh) + R[:, 7] * la - np.exp(la)))
            pen = lam_ridge * (np.sum((oa - prior) ** 2) + np.sum((od + prior) ** 2)) + 4 * (home - home0) ** 2
            return -(ll - pen)

        x0 = np.concatenate([[mu0, home0], prior, -prior])
        res = optimize.minimize(nll, x0, method="L-BFGS-B")
        x = res.x
        self.params = {"mu": float(x[0]), "home": float(x[1]), "att": dict(zip(leagues, x[2:2 + nL].tolist())),
                       "def": dict(zip(leagues, x[2 + nL:].tolist()))}

    def rates(self, hdiv, home, adiv, away, neutral=False):
        p = self.params
        ah, dfh, okh = self._team_goal_params(hdiv, home)
        aa, dfa, oka = self._team_goal_params(adiv, away)
        Lh, La = hdiv or "OTHER", adiv or "OTHER"
        lh = math.exp(p["mu"] + (0 if neutral else p["home"]) + ah + p["att"][Lh] + dfa + p["def"][La])
        la = math.exp(p["mu"] + aa + p["att"][La] + dfh + p["def"][Lh])
        return lh, la, okh, oka

    # --- conteos
    def _count_parts(self, key):
        mods = []
        for div in BIG5:
            lm = self.dom.get(div)
            if not lm:
                continue
            m = lm.corners if key == "corners" else lm.cards if key == "cards" else lm.extra.get(key)
            if m is not None:
                mods.append(m)
        return mods

    def _count_means(self, key, hdiv, home, adiv, away, neutral=False):
        base = self._count_parts(key)
        if not base:
            return None
        mu = float(np.mean([m.params["mu"] for m in base]))
        hm = 0.0 if neutral else float(np.mean([m.params["home"] for m in base]))

        def eff(div, team, which):
            lm = self.dom.get(div) if div else None
            if not lm:
                return 0.0
            m = lm.corners if key == "corners" else lm.cards if key == "cards" else lm.extra.get(key)
            return m.params[which].get(team, 0.0) if m is not None else 0.0

        mh = math.exp(mu + hm + eff(hdiv, home, "for") + eff(adiv, away, "against"))
        ma = math.exp(mu + eff(adiv, away, "for") + eff(hdiv, home, "against"))
        k = float(np.mean([m.k_total for m in base]))
        return mh, ma, k

    def _fit_count_calibration(self):
        """Factor por mercado = observado / previsto en partidos de Champions con estadísticas."""
        cols = {"corners": ("hc", "ac"), "cards": ("hk", "ak"), "sot": ("hst", "ast"),
                "shots": ("hs_tot", "as_tot"), "first_half": ("ht_h", "ht_a")}
        self.calib = {}
        obs = self.observed
        for key, (c1, c2) in cols.items():
            if obs.empty or c1 not in obs or c2 not in obs:
                self.calib[key] = {"factor": 1.0, "n": 0}
                continue
            o, p = 0.0, 0.0
            n = 0
            for r in obs.itertuples(index=False):
                v1, v2 = getattr(r, c1), getattr(r, c2)
                if v1 is None or v2 is None or (isinstance(v1, float) and math.isnan(v1)) or \
                        (isinstance(v2, float) and math.isnan(v2)):
                    continue
                mm = self._count_means(key, _div(getattr(r, "home_div", None)), r.home,
                                       _div(getattr(r, "away_div", None)), r.away)
                if not mm:
                    continue
                o += v1 + v2
                p += mm[0] + mm[1]
                n += 1
            f = (o / p) if p > 0 and n >= 5 else 1.0
            # encogimiento hacia 1 con pocos partidos
            w = n / (n + 15)
            self.calib[key] = {"factor": float(1 + w * (f - 1)), "n": n}
        # paradas = remates a puerta - goles: hereda la calibración de remates a puerta
        self.calib["saves"] = dict(self.calib.get("sot", {"factor": 1.0, "n": 0}))

    def forecast(self, hdiv, home, adiv, away, neutral=False, referee=None, mult_h=1.0, mult_a=1.0) -> dict:
        hdiv, adiv = _div(hdiv), _div(adiv)
        lh, la, okh, oka = self.rates(hdiv, home, adiv, away, neutral)
        lh, la = lh * mult_h, la * mult_a
        g_ = np.arange(11)
        m = np.outer(stats.poisson.pmf(g_, lh), stats.poisson.pmf(g_, la))
        m[0, 0] *= 1 - lh * la * RHO
        m[0, 1] *= 1 + lh * RHO
        m[1, 0] *= 1 + la * RHO
        m[1, 1] *= 1 - RHO
        m /= m.sum()
        g = goal_markets(m)
        out = {"goals": g, "raw": {k: g[k] for k in ("p_home", "p_draw", "p_away", "over_2.5", "btts")}}
        uncal = []
        for key, lines in (("corners", CORNER_LINES), ("cards", CARD_LINES)) + tuple(
                (k, v[2]) for k, v in EXTRA.items()):
            mm = self._count_means(key, hdiv, home, adiv, away, neutral)
            if not mm:
                continue
            mh, ma, k = mm
            cal = self.calib.get(key, {"factor": 1.0, "n": 0})
            mh, ma = mh * cal["factor"] * mult_h, ma * cal["factor"] * mult_a
            if key == "first_half":
                kk = np.arange(16)
                dist = stats.poisson.pmf(kk, mh + ma)
            else:
                kk = np.arange(81)
                tot = mh + ma
                dist = stats.poisson.pmf(kk, tot) if k >= 999 else stats.nbinom.pmf(kk, k, k / (k + tot))
            x = count_markets(dist / dist.sum(), lines)
            x.update({"mean_home": mh, "mean_away": ma, "calibrated_n": cal["n"]})
            if cal["n"] < MIN_CALIB:
                uncal.append({"corners": "córners", "cards": "tarjetas", "sot": "remates a puerta",
                              "shots": "remates", "saves": "paradas", "first_half": "goles 1ª parte"}[key])
            out[key] = x
        if "cards" in out:
            out["cards"].update({"referee": referee, "referee_matches": 0, "referee_factor": None,
                                 "referee_avg": None, "league_avg": None})
            reds = [lm.red_rate / max(lm.cards_mean_recent, 0.5) for d, lm in self.dom.items() if d in BIG5]
            lam_r = (float(np.mean(reds)) if reds else 0.05) * out["cards"]["mean"]
            out["red"] = {"p_any": 1 - math.exp(-lam_r), "expected": lam_r}
        reasons = []
        level = 2
        if not (okh and oka):
            level = 0
            reasons.append("Algún equipo de una liga sin datos: se usa la media de su nivel")
        if self.n_fit < 60:
            level = min(level, 1)
            reasons.append(f"Nivel entre ligas ajustado con solo {self.n_fit} partidos europeos")
        out["confidence"] = {"level": ["baja", "media", "alta"][level], "reasons": reasons,
                             "cards_note": ("Sin calibrar todavía con datos de Champions: " + ", ".join(uncal))
                             if uncal else None}
        out["leagues"] = {"home": hdiv, "away": adiv}
        out["fingerprint"] = fingerprint(out)
        return out
