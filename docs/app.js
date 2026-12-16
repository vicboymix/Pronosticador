"use strict";
const S = { data: {}, league: "" };
const pct = (p) => (p == null ? "–" : Math.round(p * 100) + "%");
const num = (x, d = 1) => (x == null ? "–" : Number(x).toFixed(d));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tz = "Europe/Madrid";
const fmtDay = (iso) => new Date(iso).toLocaleDateString("es-ES", { weekday: "long", day: "numeric", month: "long", timeZone: tz });
const fmtTime = (iso) => new Date(iso).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", timeZone: tz });
const fmtDT = (iso) => new Date(iso).toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: tz });

async function load(name) {
  try {
    const r = await fetch(`data/${name}.json?t=${Date.now()}`);
    return r.ok ? await r.json() : null;
  } catch { return null; }
}

function leagueName(code) {
  const l = (S.data.upcoming?.leagues || {})[code];
  return l ? `${l.flag} ${l.name}` : code;
}

function kpi(label, value) {
  return `<div class="kpi"><div class="l">${label}</div><div class="v">${value}</div></div>`;
}

function card(m) {
  const p = m.prediction, g = p.goals, c = p.corners, k = p.cards, ctx = p.context || {};
  const conf = p.confidence || {};
  const tags = [];
  if (ctx.derby) tags.push("Derbi");
  if (ctx.rest_home != null && ctx.rest_home < 60) tags.push(`Descanso local: ${ctx.rest_home} d`);
  if (ctx.rest_away != null && ctx.rest_away < 60) tags.push(`Descanso visitante: ${ctx.rest_away} d`);
  if (ctx.europe_home) tags.push("Local con semana europea");
  if (ctx.europe_away) tags.push("Visitante con semana europea");
  const ref = p.referee_name ? `Árbitro: ${esc(p.referee_name)}` : "Árbitro pendiente";
  const top = (g.top_scores || []).map((s) => `<tr><td>${s.score}</td><td class="n">${pct(s.p)}</td></tr>`).join("");
  const lines = (obj, ls) => ls.filter((l) => obj && obj["over_" + l] != null)
    .map((l) => `<tr><td>Más de ${l}</td><td class="n">${pct(obj["over_" + l])}</td><td class="n">${pct(1 - obj["over_" + l])}</td></tr>`).join("");
  return `<div class="card">
    <div class="row"><div class="teams">${esc(m.home)} <span class="vs">vs</span> ${esc(m.away)}</div>
      <span class="badge ${conf.level || ""}">Confianza ${conf.level || "–"}</span></div>
    <div class="muted">${fmtTime(m.kickoff)} · ${leagueName(m.league)}${m.matchday ? " · J" + m.matchday : ""}</div>
    <div class="bar">
      <div class="h" style="flex:${g.p_home}">${pct(g.p_home)}</div>
      <div class="d" style="flex:${g.p_draw}">${pct(g.p_draw)}</div>
      <div class="a" style="flex:${g.p_away}">${pct(g.p_away)}</div>
    </div>
    <div class="row muted"><span>1 local</span><span>X</span><span>2 visitante</span></div>
    <div class="grid">
      ${kpi("Marcador más probable", g.top_scores?.[0]?.score ?? "–")}
      ${kpi("Goles esperados", num(g.xg_home) + " - " + num(g.xg_away))}
      ${kpi("Más de 2,5 goles", pct(g["over_2.5"]))}
      ${kpi("Ambos marcan", pct(g.btts))}
      ${c ? kpi("Córners esperados", num(c.mean)) : ""}
      ${k ? kpi("Tarjetas esperadas", num(k.mean)) : ""}
      ${c ? kpi("Más de 9,5 córners", pct(c["over_9.5"])) : ""}
      ${k ? kpi("Más de 4,5 tarjetas", pct(k["over_4.5"])) : ""}
      ${p.red ? kpi("Alguna expulsión", pct(p.red.p_any)) : ""}
    </div>
    <div class="tags"><span class="tag">${ref}</span>${tags.map((t) => `<span class="tag">${t}</span>`).join("")}</div>
    <details><summary>Más detalle</summary>
      <h3>Marcadores</h3><table>${top}</table>
      <h3>Goles</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(g, ["0.5", "1.5", "2.5", "3.5", "4.5"])}</table>
      ${c ? `<h3>Córners (local ${num(c.mean_home)} · visitante ${num(c.mean_away)})</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(c, ["7.5", "8.5", "9.5", "10.5", "11.5"])}</table>` : ""}
      ${k ? `<h3>Tarjetas (local ${num(k.mean_home)} · visitante ${num(k.mean_away)})</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(k, ["2.5", "3.5", "4.5", "5.5", "6.5"])}</table>` : ""}
      ${k && k.referee_factor ? `<p class="muted">Efecto del árbitro: ×${num(k.referee_factor, 2)} sobre la media (${k.referee_matches} partidos en el histórico).</p>` : ""}
      ${conf.cards_note ? `<p class="muted">${esc(conf.cards_note)}</p>` : ""}
      ${(conf.reasons || []).map((r) => `<p class="muted">${esc(r)}</p>`).join("")}
      <p class="muted">Portería a cero: local ${pct(g.home_cs)} · visitante ${pct(g.away_cs)}</p>
      <p class="muted">Guardado ${fmtDT(m.frozen_at)} · versión ${esc(p.model_version)} · ${m.versions} versión(es) antes del partido</p>
    </details>
  </div>`;
}

function renderUpcoming() {
  const el = document.getElementById("proximos");
  const ms = (S.data.upcoming?.matches || []).filter((m) => !S.league || m.league === S.league);
  if (!ms.length) { el.innerHTML = `<div class="empty">No hay partidos en los próximos días.</div>`; return; }
  let html = "", day = "";
  for (const m of ms) {
    const d = fmtDay(m.kickoff);
    if (d !== day) { html += `<div class="day">${d}</div>`; day = d; }
    html += card(m);
  }
  el.innerHTML = html;
}

function mark(ok) { return ok == null ? "" : ok ? `<span class="ok">✓</span>` : `<span class="bad">✗</span>`; }

function renderResults() {
  const el = document.getElementById("resultados");
  const ms = (S.data.history?.matches || []).filter((m) => !S.league || m.league === S.league);
  if (!ms.length) { el.innerHTML = `<div class="empty">Aún no hay partidos jugados con pronóstico guardado. Aparecerán aquí tras la primera jornada.</div>`; return; }
  el.innerHTML = ms.map((m) => {
    const r = m.result, p = m.prediction, me = m.metrics, g = p.goals;
    const corners = r.hc != null ? r.hc + r.ac : null, cards = r.hk != null ? r.hk + r.ak : null;
    return `<div class="card">
      <div class="row"><div class="teams">${esc(m.home)} <span class="result">${r.hg}-${r.ag}</span> ${esc(m.away)}</div>
        <span class="muted">${fmtDT(m.kickoff)}</span></div>
      <table>
        <tr><td>1X2 (pronóstico ${me.pick}: ${pct(Math.max(g.p_home, g.p_draw, g.p_away))})</td><td class="n">${me.outcome} ${mark(me.hit_1x2)}</td></tr>
        <tr><td>Marcador más probable ${p.top_score}</td><td class="n">${mark(me.hit_score)}</td></tr>
        <tr><td>Más de 2,5 (${pct(g["over_2.5"])})</td><td class="n">${r.hg + r.ag} goles ${mark(me.hit_o25)}</td></tr>
        <tr><td>Ambos marcan (${pct(g.btts)})</td><td class="n">${mark(me.hit_btts)}</td></tr>
        ${corners != null && p.corners ? `<tr><td>Córners (esperados ${num(p.corners.mean)})</td><td class="n">${corners} ${mark(me.hit_c95)}</td></tr>` : ""}
        ${cards != null && p.cards ? `<tr><td>Tarjetas (esperadas ${num(p.cards.mean)})</td><td class="n">${cards} ${mark(me.hit_k45)}</td></tr>` : ""}
        ${r.hr != null && p.red ? `<tr><td>Expulsión (${pct(p.red.p_any)})</td><td class="n">${r.hr + r.ar > 0 ? "Sí" : "No"}</td></tr>` : ""}
      </table>
      <div class="muted">Pronóstico guardado ${fmtDT(m.predicted_at)} · ${leagueName(m.league)}</div>
    </div>`;
  }).join("");
}

function metricsTable(o) {
  if (!o || !o.n) return `<p class="muted">Sin datos todavía.</p>`;
  const row = (label, v, mk, better) => {
    if (v == null) return "";
    let cmp = "";
    if (mk != null) cmp = (better === "low" ? v <= mk : v >= mk) ? `<span class="ok">mejor</span>` : `<span class="bad">peor</span>`;
    return `<tr><td>${label}</td><td class="n">${v}</td><td class="n">${mk ?? "–"}</td><td class="n">${cmp}</td></tr>`;
  };
  const f = (x, d = 3) => (x == null ? null : Number(x).toFixed(d));
  return `<table><tr><th>Partidos</th><th class="n">Modelo</th><th class="n">Mercado (cierre)</th><th></th></tr>
    <tr><td>Partidos evaluados</td><td class="n">${o.n}</td><td></td><td></td></tr>
    ${row("Acierto 1X2", pct(o.hit_1x2), o.mkt_hit_1x2 != null ? pct(o.mkt_hit_1x2) : null, "high")}
    ${row("Log-loss 1X2 (menor es mejor)", f(o.logloss_1x2), f(o.mkt_logloss_1x2), "low")}
    ${row("RPS 1X2 (menor es mejor)", f(o.rps), f(o.mkt_rps), "low")}
    ${row("Brier más/menos 2,5", f(o.brier_o25), f(o.mkt_brier_o25), "low")}
    ${row("Acierto más/menos 2,5", pct(o.hit_o25), null)}
    ${row("Acierto ambos marcan", pct(o.hit_btts), null)}
    ${row("Acierto marcador exacto", pct(o.hit_score), null)}
    ${row("Error medio córners", f(o.corners_mae, 2), null)}
    ${row("Acierto más/menos 9,5 córners", pct(o.hit_c95), null)}
    ${row("Error medio tarjetas", f(o.cards_mae, 2), null)}
    ${row("Acierto más/menos 4,5 tarjetas", pct(o.hit_k45), null)}
    ${row("Brier expulsión", f(o.brier_red), null)}
  </table>`;
}

function calibTable(rows, label) {
  if (!rows || !rows.length) return "";
  return `<h3>Calibración: ${label}</h3><table><tr><th>Probabilidad</th><th class="n">Pronosticado</th><th class="n">Ocurrió</th><th class="n">Partidos</th></tr>
    ${rows.map((r) => `<tr><td>${r.bin}</td><td class="n">${pct(r.pred)}</td><td class="n">${pct(r.obs)}</td><td class="n">${r.n}</td></tr>`).join("")}</table>`;
}

function renderMetrics() {
  const el = document.getElementById("rendimiento");
  const M = S.data.metrics || {};
  const live = M.live || {}, bt = M.backtest || {};
  const codes = S.league ? [S.league] : Object.keys(M.leagues || {});
  let html = `<h2>En directo (pronósticos guardados antes de cada partido)</h2>`;
  html += S.league ? metricsTable(live[S.league]) : metricsTable(live.ALL);
  html += `<p class="muted">${M.predictions_stored ?? 0} versiones de pronóstico guardadas en total.</p>`;
  html += `<h2>Backtest (temporadas ${(bt.seasons || []).join(", ")})</h2>
    <p class="muted">Simulación semana a semana sin mirar el futuro, comparada con la cuota de cierre del mercado.</p>`;
  for (const c of codes) {
    const L = (bt.leagues || {})[c];
    if (!L) continue;
    html += `<h3>${leagueName(c)}</h3>${metricsTable(L.overall)}`;
    html += calibTable(L.calibration?.home_win, "victoria local");
    html += calibTable(L.calibration?.["over_2.5"], "más de 2,5 goles");
    html += calibTable(L.calibration?.["corners_over_9.5"], "más de 9,5 córners");
    html += calibTable(L.calibration?.["cards_over_4.5"], "más de 4,5 tarjetas");
  }
  el.innerHTML = html;
}

function renderAll() { renderUpcoming(); renderResults(); renderMetrics(); }

async function main() {
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === b.dataset.tab));
  }));
  const [upcoming, history, metrics, status] = await Promise.all(["upcoming", "history", "metrics", "status"].map(load));
  S.data = { upcoming, history, metrics, status };
  const sel = document.getElementById("league");
  for (const [code, l] of Object.entries(upcoming?.leagues || {})) {
    sel.insertAdjacentHTML("beforeend", `<option value="${code}">${l.flag} ${l.name}</option>`);
  }
  sel.addEventListener("change", () => { S.league = sel.value; renderAll(); });
  if (status?.last_run) document.getElementById("updated").textContent = `Actualizado ${fmtDT(status.last_run)}`;
  renderAll();
}
main();
