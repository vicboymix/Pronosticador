"""Modelos estadísticos.

- GoalsModel: Dixon-Coles (Poisson bivariante corregido en marcadores bajos) con
  ponderación temporal, ventaja de campo y tiros a puerta como señal de ataque.
- CountModel: modelo log-lineal por equipo (a favor / en contra, casa/fuera) con
  dispersión binomial negativa. Se usa para córners y tarjetas (con factor árbitro).
"""
from __future__ import annotations

import datetime as dt
import math
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy import optimize, stats

MAX_GOALS = 10


def _days_ago(dates: pd.Series, ref: dt.date) -> np.ndarray:
    d = pd.to_datetime(dates)
    return (pd.Timestamp(ref) - d).dt.days.to_numpy(dtype=float)


def _new_teams(df: pd.DataFrame, ref: dt.date, season_of) -> set[str]:
    """Equipos que no jugaron la temporada anterior en esta liga (ascendidos)."""
    cur = season_of(ref)
    prev = set(df.loc[df["season"] == cur - 1, "home"]) | set(df.loc[df["season"] == cur - 1, "away"])
    now = set(df.loc[df["season"] == cur, "home"]) | set(df.loc[df["season"] == cur, "away"])
    if not prev:
        return set()
    return now - prev


@dataclass
class GoalsModel:
    xi: float = 0.0019          # decaimiento por día (vida media ~ 1 año)
    w_goals: float = 0.7        # peso de goles reales frente a "goles esperados" por tiros a puerta
    ridge: float = 2.0          # encogimiento hacia el prior
    window_days: int = 1100
    prior_new: tuple[float, float] = (-0.20, 0.15)   # (ataque, defensa) de un ascendido
    use_xg: bool = True
    xg_coverage: float = 0.0
    teams: list[str] = field(default_factory=list)
    params: dict = field(default_factory=dict)
    n_matches: dict = field(default_factory=dict)

    def fit(self, df: pd.DataFrame, ref: dt.date, season_of) -> "GoalsModel":
        d = df[(pd.to_datetime(df["date"]) < pd.Timestamp(ref))].copy()
        days = _days_ago(d["date"], ref)
        d = d[days <= self.window_days]
        days = days[days <= self.window_days]
        if len(d) < 50:
            raise ValueError("Pocos datos para ajustar el modelo de goles")
        w = np.exp(-self.xi * days)
        teams = sorted(set(d["home"]) | set(d["away"]))
        ix = {t: i for i, t in enumerate(teams)}
        h = d["home"].map(ix).to_numpy()
        a = d["away"].map(ix).to_numpy()
        hg = d["hg"].to_numpy(float)
        ag = d["ag"].to_numpy(float)
        yh, ya = hg.copy(), ag.copy()
        if "hst" in d and d["hst"].notna().mean() > 0.5 and self.w_goals < 1:
            hst = d["hst"].to_numpy(float)
            ast = d["ast"].to_numpy(float)
            ok = ~np.isnan(hst) & ~np.isnan(ast)
            conv = (hg[ok].sum() + ag[ok].sum()) / max(hst[ok].sum() + ast[ok].sum(), 1)
            yh[ok] = self.w_goals * hg[ok] + (1 - self.w_goals) * conv * hst[ok]
            ya[ok] = self.w_goals * ag[ok] + (1 - self.w_goals) * conv * ast[ok]
        if self.use_xg and "hxg" in d and self.w_goals < 1:
            hx = d["hxg"].to_numpy(float)
            ax = d["axg"].to_numpy(float)
            okx = ~np.isnan(hx) & ~np.isnan(ax)
            # Donde hay xG se usa en lugar de la aproximación por tiros a puerta
            yh[okx] = self.w_goals * hg[okx] + (1 - self.w_goals) * hx[okx]
            ya[okx] = self.w_goals * ag[okx] + (1 - self.w_goals) * ax[okx]
            self.xg_coverage = float(okx.mean())
        n = len(teams)
        new = _new_teams(d, ref, season_of)
        pa = np.array([self.prior_new[0] if t in new else 0.0 for t in teams])
        pdf = np.array([self.prior_new[1] if t in new else 0.0 for t in teams])

        def unpack(x):
            return x[0], x[1], x[2:2 + n], x[2 + n:]

        def nll(x):
            mu, home, att, dfn = unpack(x)
            lh = mu + home + att[h] + dfn[a]
            la = mu + att[a] + dfn[h]
            eh, ea = np.exp(lh), np.exp(la)
            ll = np.sum(w * (yh * lh - eh + ya * la - ea))
            pen = self.ridge * (np.sum((att - pa) ** 2) + np.sum((dfn - pdf) ** 2))
            g_lh = w * (yh - eh)
            g_la = w * (ya - ea)
            g = np.zeros_like(x)
            g[0] = g_lh.sum() + g_la.sum()
            g[1] = g_lh.sum()
            gatt = np.bincount(h, g_lh, n) + np.bincount(a, g_la, n)
            gdfn = np.bincount(a, g_lh, n) + np.bincount(h, g_la, n)
            g[2:2 + n] = gatt - 2 * self.ridge * (att - pa)
            g[2 + n:] = gdfn - 2 * self.ridge * (dfn - pdf)
            return -(ll - pen), -g

        x0 = np.zeros(2 + 2 * n)
        x0[0] = math.log(max((yh.mean() + ya.mean()) / 2, 0.1))
        x0[1] = 0.2
        res = optimize.minimize(nll, x0, jac=True, method="L-BFGS-B")
        mu, home, att, dfn = unpack(res.x)
        lh = np.exp(mu + home + att[h] + dfn[a])
        la = np.exp(mu + att[a] + dfn[h])

        def nll_rho(rho):
            t = _tau(hg, ag, lh, la, rho)
            return -np.sum(w * np.log(np.clip(t, 1e-9, None)))

        rr = optimize.minimize_scalar(nll_rho, bounds=(-0.25, 0.25), method="bounded")
        self.teams = teams
        self.params = {"mu": float(mu), "home": float(home), "rho": float(rr.x),
                       "att": dict(zip(teams, att.tolist())), "dfn": dict(zip(teams, dfn.tolist())),
                       "new": sorted(new)}
        cnt = pd.concat([d["home"], d["away"]]).value_counts()
        recent = d[days <= 365]
        cnt_recent = pd.concat([recent["home"], recent["away"]]).value_counts()
        self.n_matches = {t: int(cnt_recent.get(t, 0)) for t in teams}
        return self

    def rates(self, home: str, away: str) -> tuple[float, float]:
        p = self.params
        pa, pd_ = self.prior_new
        ah, dh = p["att"].get(home, pa), p["dfn"].get(home, pd_)
        aa, da = p["att"].get(away, pa), p["dfn"].get(away, pd_)
        lh = math.exp(p["mu"] + p["home"] + ah + da)
        la = math.exp(p["mu"] + aa + dh)
        return lh, la

    def score_matrix(self, home: str, away: str, mult_h: float = 1.0, mult_a: float = 1.0) -> np.ndarray:
        lh, la = self.rates(home, away)
        lh, la = lh * mult_h, la * mult_a
        g = np.arange(MAX_GOALS + 1)
        m = np.outer(stats.poisson.pmf(g, lh), stats.poisson.pmf(g, la))
        rho = self.params["rho"]
        m[0, 0] *= 1 - lh * la * rho
        m[0, 1] *= 1 + lh * rho
        m[1, 0] *= 1 + la * rho
        m[1, 1] *= 1 - rho
        m = np.clip(m, 0, None)
        return m / m.sum()


def _tau(x, y, lh, la, rho):
    t = np.ones_like(lh)
    t = np.where((x == 0) & (y == 0), 1 - lh * la * rho, t)
    t = np.where((x == 0) & (y == 1), 1 + lh * rho, t)
    t = np.where((x == 1) & (y == 0), 1 + la * rho, t)
    t = np.where((x == 1) & (y == 1), 1 - rho, t)
    return t


def goal_markets(m: np.ndarray) -> dict:
    n = m.shape[0]
    i, j = np.indices(m.shape)
    tot = i + j
    out = {
        "p_home": float(m[i > j].sum()), "p_draw": float(np.trace(m)), "p_away": float(m[i < j].sum()),
        "xg_home": float((i * m).sum()), "xg_away": float((j * m).sum()),
        "btts": float(m[(i > 0) & (j > 0)].sum()),
    }
    for line in (0.5, 1.5, 2.5, 3.5, 4.5):
        out[f"over_{line}"] = float(m[tot > line].sum())
    flat = [(float(m[a, b]), f"{a}-{b}") for a in range(n) for b in range(n)]
    flat.sort(reverse=True)
    out["top_scores"] = [{"score": s, "p": round(p, 4)} for p, s in flat[:6]]
    out["home_cs"] = float(m[:, 0].sum())   # portería a cero del local
    out["away_cs"] = float(m[0, :].sum())
    return out


@dataclass
class CountModel:
    """Conteos por equipo (córners o tarjetas)."""
    home_col: str = "hc"
    away_col: str = "ac"
    xi: float = 0.0019
    ridge: float = 6.0
    ref_ridge: float = 15.0
    use_referee: bool = False
    aux: tuple[str, str] | None = None   # señal de apoyo (p. ej. remates para los córners)
    w_own: float = 1.0          # peso del propio conteo; el resto, la señal de apoyo escalada
    window_days: int = 1100
    params: dict = field(default_factory=dict)
    k_total: float = 50.0
    league_mean: float = 0.0
    n_ref: dict = field(default_factory=dict)

    def fit(self, df: pd.DataFrame, ref: dt.date) -> "CountModel":
        d = df[(pd.to_datetime(df["date"]) < pd.Timestamp(ref))].copy()
        d = d.dropna(subset=[self.home_col, self.away_col])
        days = _days_ago(d["date"], ref)
        keep = days <= self.window_days
        d, days = d[keep], days[keep]
        if len(d) < 50:
            raise ValueError(f"Pocos datos para {self.home_col}")
        w = np.exp(-self.xi * days)
        teams = sorted(set(d["home"]) | set(d["away"]))
        ix = {t: i for i, t in enumerate(teams)}
        h = d["home"].map(ix).to_numpy()
        a = d["away"].map(ix).to_numpy()
        yh = d[self.home_col].to_numpy(float).copy()
        ya = d[self.away_col].to_numpy(float).copy()
        y_real = yh + ya            # la dispersión y la media se miden con el conteo real
        if self.aux and self.w_own < 1 and all(c in d for c in self.aux):
            xh, xa = (d[c].to_numpy(float) for c in self.aux)
            ok = ~np.isnan(xh) & ~np.isnan(xa)
            conv = y_real[ok].sum() / max(xh[ok].sum() + xa[ok].sum(), 1)
            yh[ok] = self.w_own * yh[ok] + (1 - self.w_own) * conv * xh[ok]
            ya[ok] = self.w_own * ya[ok] + (1 - self.w_own) * conv * xa[ok]
        n = len(teams)
        refs = []
        if self.use_referee and "ref_key" in d:
            rk = d["ref_key"].fillna("__none__")
            refs = sorted(set(rk) - {"__none__"})
        rix = {r: i for i, r in enumerate(refs)}
        r_idx = d["ref_key"].map(rix).fillna(-1).astype(int).to_numpy() if refs else np.full(len(d), -1)
        has_r = r_idx >= 0
        nr = len(refs)

        def unpack(x):
            return x[0], x[1], x[2:2 + n], x[2 + n:2 + 2 * n], x[2 + 2 * n:]

        def nll(x):
            mu, home, f, ag_, rf = unpack(x)
            radd = np.where(has_r, rf[np.clip(r_idx, 0, None)] if nr else 0.0, 0.0)
            lh = mu + home + f[h] + ag_[a] + radd
            la = mu + f[a] + ag_[h] + radd
            eh, ea = np.exp(lh), np.exp(la)
            ll = np.sum(w * (yh * lh - eh + ya * la - ea))
            pen = self.ridge * (np.sum(f ** 2) + np.sum(ag_ ** 2)) + self.ref_ridge * np.sum(rf ** 2)
            gh, ga = w * (yh - eh), w * (ya - ea)
            g = np.zeros_like(x)
            g[0] = gh.sum() + ga.sum()
            g[1] = gh.sum()
            g[2:2 + n] = np.bincount(h, gh, n) + np.bincount(a, ga, n) - 2 * self.ridge * f
            g[2 + n:2 + 2 * n] = np.bincount(a, gh, n) + np.bincount(h, ga, n) - 2 * self.ridge * ag_
            if nr:
                gr = np.bincount(r_idx[has_r], (gh + ga)[has_r], nr)
                g[2 + 2 * n:] = gr - 2 * self.ref_ridge * rf
            return -(ll - pen), -g

        x0 = np.zeros(2 + 2 * n + nr)
        x0[0] = math.log(max((yh.mean() + ya.mean()) / 2, 0.05))
        res = optimize.minimize(nll, x0, jac=True, method="L-BFGS-B")
        mu, home, f, ag_, rf = unpack(res.x)
        self.params = {"mu": float(mu), "home": float(home),
                       "for": dict(zip(teams, f.tolist())), "against": dict(zip(teams, ag_.tolist())),
                       "ref": dict(zip(refs, rf.tolist()))}
        if refs:
            self.n_ref = d.loc[has_r, "ref_key"].value_counts().to_dict()
        # Dispersión del total (binomial negativa) por momentos ponderados
        radd = np.where(has_r, rf[np.clip(r_idx, 0, None)] if nr else 0.0, 0.0)
        m_tot = np.exp(mu + home + f[h] + ag_[a] + radd) + np.exp(mu + f[a] + ag_[h] + radd)
        y_tot = y_real
        excess = np.sum(w * ((y_tot - m_tot) ** 2 - m_tot)) / np.sum(w * m_tot ** 2)
        self.k_total = float(1 / excess) if excess > 1e-3 else 1000.0
        self.league_mean = float(np.average(y_tot, weights=w))
        return self

    def means(self, home: str, away: str, referee: str | None = None) -> tuple[float, float]:
        p = self.params
        r = p["ref"].get(referee, 0.0) if referee else 0.0
        mh = math.exp(p["mu"] + p["home"] + p["for"].get(home, 0) + p["against"].get(away, 0) + r)
        ma = math.exp(p["mu"] + p["for"].get(away, 0) + p["against"].get(home, 0) + r)
        return mh, ma

    def total_dist(self, mean: float, kmax: int = 40) -> np.ndarray:
        return nb_dist(mean, self.k_total, kmax)


def nb_dist(mean: float, r: float, kmax: int = 40) -> np.ndarray:
    """Probabilidad de cada total con binomial negativa de dispersión r (Poisson si r es muy grande)."""
    k = np.arange(kmax + 1)
    pm = stats.poisson.pmf(k, mean) if r >= 999 else stats.nbinom.pmf(k, r, r / (r + mean))
    return pm / pm.sum()


def count_markets(dist: np.ndarray, lines) -> dict:
    k = np.arange(len(dist))
    out = {"mean": float((k * dist).sum())}
    for ln in lines:
        out[f"over_{ln}"] = float(dist[k > ln].sum())
    return out
