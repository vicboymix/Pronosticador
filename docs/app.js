"use strict";
const APP_VERSION = "20261221l";   // igual que ?v= en index.html y que version.json
const S = { data: {}, league: "", rep: { sel: "last", market: "" },
  calc: (() => { try { return JSON.parse(localStorage.getItem("calc")) || null; } catch { return null; } })() || { legs: [], odds: "", form: { key: "", market: "1x2", pick: "1" } } };
const pct = (p) => (p == null ? "–" : Math.round(p * 100) + "%");
const num = (x, d = 1) => (x == null ? "–" : Number(x).toFixed(d));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tz = "Europe/Madrid";
const fmtDay = (iso) => new Date(iso).toLocaleDateString("es-ES", { weekday: "long", day: "numeric", month: "long", timeZone: tz });
const fmtTime = (iso) => new Date(iso).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", timeZone: tz });
const fmtDT = (iso) => new Date(iso).toLocaleString("es-ES", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone: tz });

const beforeTxt = (min) => min == null ? "–" : (min < 120 ? `${min} min` : (min < 2880 ? `${Math.round(min / 60)} h` : `${Math.round(min / 1440)} días`));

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

// Resultado esperado: el marcador más probable dentro del 1X2 más probable (el más probable a secas casi siempre es 1-1)
function expectedScore(g, ts) {
  ts = ts || g.top_scores || [];
  if (!ts.length) return null;
  const ps = [g.p_home, g.p_draw, g.p_away], best = ps.indexOf(Math.max(...ps));
  return ts.find((s) => { const [a, b] = s.score.split("-").map(Number); return (a > b ? 0 : a === b ? 1 : 2) === best; }) || ts[0];
}

function kpi(label, value) {
  return `<div class="kpi"><div class="l">${label}</div><div class="v">${value}</div></div>`;
}

const sgn = (x) => (x == null ? "–" : (x >= 0 ? "+" : "−") + Math.abs(Math.round(x * 100)) + "%");
const book = (o) => o.best_book && o.best_book !== "mejor del mercado" ? esc(o.best_book) : "mejor casa";

function oddsTable(m) {
  const os = m.odds || [];
  if (!os.length) return "";
  const rows = os.map((o) => `<tr class="${o.value ? "val" : ""}"><td>${esc(o.label)}</td><td class="n">${pct(o.p)}</td>
    <td class="n">${num(o.fair, 2)}</td><td class="n"><b>${num(o.best, 2)}</b><div class="sub">${book(o)}</div></td>
    <td class="n">${sgn(o.vs_avg)}</td><td class="n">${o.value ? "<b>" + sgn(o.edge) + "</b>" : sgn(o.edge)}</td></tr>`).join("");
  const src = os[0].source ? `Fuente: ${esc(os[0].source)}${os[0].taken_at ? " · " + fmtDT(os[0].taken_at) : ""}.` : "";
  return `<h3>Cuotas</h3><table class="odds"><tr><th></th><th class="n">Prob.</th><th class="n">Justa</th><th class="n">Mejor</th><th class="n">Sobre media</th><th class="n">Valor</th></tr>${rows}</table>
    <p class="muted">Prob. = nuestra probabilidad (mezcla del modelo y del mercado). Justa = cuota que correspondería a esa probabilidad. Sobre media = cuánto paga la mejor casa por encima de la media de casas. Valor = prob. × mejor cuota − 1; en verde si es ≥ 5 %. ${src}</p>`;
}

const DIVS = { SP1: "LaLiga", E0: "Premier", D1: "Bundesliga", I1: "Serie A", F1: "Ligue 1", N1: "Eredivisie",
  P1: "Liga Portugal", B1: "Bélgica", T1: "Turquía", SC0: "Escocia", G1: "Grecia" };
const team = (t) => (S.data.strength?.teams || {})[t];
const rankTxt = (s, cup) => `${s.rank}º${cup ? " en " + (DIVS[s.div] || s.div) : ""}`;

function strengthTags(m) {
  const h = team(m.home), a = team(m.away), cup = m.league === "CL", tags = [];
  if (h || a) tags.push(`Nivel según el modelo: ${esc(m.home)} ${h ? rankTxt(h, cup) : "–"} · ${esc(m.away)} ${a ? rankTxt(a, cup) : "–"}`);
  const d = (s) => (s && s.difficulty ? s.difficulty : "–");
  if ((h && h.difficulty) || (a && a.difficulty)) tags.push(`Dificultad de los últimos 5 rivales: local ${d(h)} · visitante ${d(a)}`);
  return tags;
}

function recentTable(m) {
  const rows = [m.home, m.away].map((t) => {
    const s = team(t);
    if (!s || !s.recent?.length) return "";
    const games = s.recent.slice().reverse().map((g) => `<tr><td>${esc(g.home ? "vs " : "en ")}${esc(g.opp)} <span class="muted">${g.opp_rank ? g.opp_rank + "º" : ""}</span></td>
      <td class="n">${g.score ?? "–"}</td><td class="n"><span class="res ${g.res || ""}">${g.res || ""}</span></td></tr>`).join("");
    return `<tr><th colspan="3">${esc(t)} · ${rankTxt(s, true)} de ${s.n} · rivales de media ${num(s.avg_opp_rank)}º (dificultad ${s.difficulty || "–"})</th></tr>${games}`;
  }).join("");
  return rows ? `<h3>Últimos rivales y su nivel</h3><table>${rows}</table>
    <p class="muted">La posición es según la fuerza que calcula el modelo (ataque y defensa), no la clasificación. El modelo ya ajusta cada resultado según el nivel del rival: ganar al líder cuenta más que ganar al colista.</p>` : "";
}

// Cuándo publica cada fuente el árbitro designado
const REF_WHEN = { SP1: "la RFEF lo publica el jueves o el viernes", E0: "la Premier lo publica ~1 h antes" };

function renderAlerts(status) {
  const el = document.getElementById("alerts");
  const now = Date.now();
  const items = (status?.alerts || []).filter((a) => !a.kickoff || new Date(a.kickoff).getTime() > now)
    .map((a) => ({ level: a.level, text: a.text + (a.kickoff ? ` Empieza ${fmtDT(a.kickoff)}.` : "") }));
  items.push(...driftAlerts());
  if (status?.last_run) {
    const h = (now - new Date(status.last_run).getTime()) / 3600e3;
    if (h > 9) items.unshift({ level: "warn", text: `La última actualización fue hace ${Math.round(h)} h: GitHub está retrasando las ejecuciones programadas.` });
  }
  el.innerHTML = items.map((a) => `<div class="alert ${a.level === "error" ? "error" : ""}">${esc(a.text)}</div>`).join("");
}

function card(m) {
  const p = m.prediction, g = p.goals, c = p.corners, k = p.cards, ctx = p.context || {};
  const fh = p.first_half, sh = p.shots, st = p.sot, sv = p.saves, ab = p.absences;
  const conf = p.confidence || {};
  const tags = [];
  if (ctx.derby) tags.push("Derbi");
  tags.push(...strengthTags(m));
  const restTag = (who, d, comp, f) => `Descanso ${who}: ${d} d${comp ? " (viene de " + comp + ")" : ""}${f && f < 1 ? " · ataque −" + Math.round((1 - f) * 100) + "%" : ""}`;
  if (ctx.rest_home != null && ctx.rest_home < 60) tags.push(restTag("local", ctx.rest_home, ctx.last_comp_home, ctx.fatigue_home));
  if (ctx.rest_away != null && ctx.rest_away < 60) tags.push(restTag("visitante", ctx.rest_away, ctx.last_comp_away, ctx.fatigue_away));
  if (ctx.europe_home) tags.push("Local con semana europea");
  if (ctx.europe_away) tags.push("Visitante con semana europea");
  let ref = p.referee_name ? `Árbitro: ${esc(p.referee_name)}` : `Árbitro pendiente${REF_WHEN[m.league] ? " (" + REF_WHEN[m.league] + ")" : ""}`;
  if (p.referee_name && k && k.referee_avg != null) ref += ` · media ${num(k.referee_avg)} tarjetas (liga ${num(k.league_avg)})`;
  if (ab) {
    const nh = ab.home.filter((x) => x.chance < 75).length, na = ab.away.filter((x) => x.chance < 75).length;
    if (nh || na) tags.push(`Bajas/dudas: local ${nh} · visitante ${na}`);
  }
  const absList = (arr) => arr.length ? arr.map((x) => `<tr><td>${esc(x.player)} <span class="muted">${esc(x.position)}</span></td><td>${esc(x.status)}${x.chance ? " (" + x.chance + "%)" : ""}</td><td class="n">${pct(x.share)}</td></tr>`).join("") : `<tr><td class="muted">Sin bajas conocidas</td></tr>`;
  const perTeam = (o) => o ? ` (local ${num(o.mean_home)} · visitante ${num(o.mean_away)})` : "";
  const top = (g.top_scores || []).map((s) => `<tr><td>${s.score}</td><td class="n">${pct(s.p)}</td></tr>`).join("");
  const lines = (obj, ls) => ls.filter((l) => obj && obj["over_" + l] != null)
    .map((l) => `<tr><td>Más de ${l}</td><td class="n">${pct(obj["over_" + l])}</td><td class="n">${pct(1 - obj["over_" + l])}</td></tr>`).join("");
  const vals = (m.odds || []).filter((o) => o.value);
  return `<div class="card" id="m-${esc(m.key)}">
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
      ${(() => { const e = expectedScore(g), t = g.top_scores?.[0];
        return kpi("Resultado esperado", e ? `${e.score} <span class="muted">${pct(e.p)}</span>` + (t && t.score !== e.score ? `<div class="sub">más probable a secas: ${t.score} (${pct(t.p)})</div>` : "") : "–"); })()}
      ${kpi("Goles esperados", num(g.xg_home + g.xg_away) + ` <span class="muted">(${num(g.xg_home)}-${num(g.xg_away)})</span>`)}
      ${kpi("Más de 2,5 goles", pct(g["over_2.5"]))}
      ${fh ? kpi("Goles 1ª parte", num(fh.mean)) : ""}
      ${fh ? kpi("Gol en 1ª parte", pct(fh["over_0.5"])) : ""}
      ${kpi("Ambos marcan", pct(g.btts))}
      ${sh ? kpi("Remates", num(sh.mean, 0)) : ""}
      ${st ? kpi("Remates a puerta", num(st.mean)) : ""}
      ${sv ? kpi("Paradas provocadas", num(sv.mean)) : ""}
      ${c ? kpi("Córners", num(c.mean) + `<div class="sub">más de 9,5: ${pct(c["over_9.5"])}</div>`) : ""}
      ${k ? kpi("Tarjetas", num(k.mean) + `<div class="sub">más de 4,5: ${pct(k["over_4.5"])}</div>`) : ""}
      ${p.red ? kpi("Alguna expulsión", pct(p.red.p_any)) : ""}
    </div>
    ${vals.length ? `<div class="vchips">${vals.map((o) => `<span class="vchip">${esc(o.label)} @ ${num(o.best, 2)} · valor ${sgn(o.edge)}</span>`).join("")}</div>` : ""}
    <div class="tags"><span class="tag">${ref}</span>${tags.map((t) => `<span class="tag">${t}</span>`).join("")}</div>
    <details><summary>Más detalle</summary>
      ${oddsTable(m)}
      ${recentTable(m)}
      <h3>Marcadores</h3><table>${top}</table>
      <h3>Goles</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(g, ["0.5", "1.5", "2.5", "3.5", "4.5"])}</table>
      ${fh ? `<h3>Goles en la 1ª parte${perTeam(fh)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(fh, ["0.5", "1.5", "2.5"])}</table>` : ""}
      ${sh ? `<h3>Remates${perTeam(sh)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(sh, ["18.5", "20.5", "22.5", "24.5", "26.5"])}</table>` : ""}
      ${st ? `<h3>Remates a puerta${perTeam(st)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(st, ["6.5", "7.5", "8.5", "9.5", "10.5"])}</table>` : ""}
      ${sv ? `<h3>Paradas provocadas al portero rival${perTeam(sv)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(sv, ["3.5", "4.5", "5.5", "6.5", "7.5"])}</table>` : ""}
      ${c ? `<h3>Córners (local ${num(c.mean_home)} · visitante ${num(c.mean_away)})</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(c, ["7.5", "8.5", "9.5", "10.5", "11.5"])}</table>` : ""}
      ${c && m.league === "E0" ? `<p class="muted">En la Premier, los córners del modelo apenas mejoran la media de la liga en el backtest: tómalos con cautela.</p>` : ""}
      ${k ? `<h3>Tarjetas (local ${num(k.mean_home)} · visitante ${num(k.mean_away)})</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(k, ["2.5", "3.5", "4.5", "5.5", "6.5"])}</table>` : ""}
      ${k && k.referee_factor ? `<p class="muted">Efecto del árbitro: ×${num(k.referee_factor, 2)} sobre la media (${k.referee_matches} partidos en el histórico).</p>` : ""}
      ${k && k.referee_avg != null ? `<p class="muted">Media del árbitro: ${num(k.referee_avg)} tarjetas por partido en ${k.referee_matches} partidos (media de la liga ${num(k.league_avg)}).</p>` : ""}
      ${conf.cards_note ? `<p class="muted">${esc(conf.cards_note)}</p>` : ""}
      ${ab ? `<h3>Bajas y dudas</h3>
        <p class="muted">${esc(m.home)}: ataque ×${num(ab.home_factor, 2)} · ${esc(m.away)}: ataque ×${num(ab.away_factor, 2)}. % = peso en los goles y asistencias esperados del equipo. Fuente: ${esc(ab.source)}.</p>
        <table><tr><th colspan="3">${esc(m.home)}</th></tr>${absList(ab.home)}<tr><th colspan="3">${esc(m.away)}</th></tr>${absList(ab.away)}</table>` : ""}
      ${(conf.reasons || []).map((r) => `<p class="muted">${esc(r)}</p>`).join("")}
      <p class="muted">Portería a cero: local ${pct(g.home_cs)} · visitante ${pct(g.away_cs)}</p>
      <p class="muted">Guardado ${fmtDT(m.frozen_at)} · versión ${esc(p.model_version)} · ${m.versions} versión(es) antes del partido${m.checked_at ? ` · revisado por última vez ${fmtDT(m.checked_at)}` : ""}</p>
    </details>
  </div>`;
}

function valueSection() {
  const vs = (S.data.upcoming?.value || []).filter((v) => !S.league || v.league === S.league);
  const any = (S.data.upcoming?.matches || []).some((m) => (m.odds || []).length);
  if (!any) return `<div class="valbox"><h2>Valor de la jornada</h2><p class="muted">Todavía no hay cuotas cargadas para estos partidos.</p></div>`;
  const rows = vs.map((v) => `<tr onclick="document.getElementById('m-${esc(v.key)}')?.scrollIntoView({behavior:'smooth'})">
    <td><b>${esc(v.home)} – ${esc(v.away)}</b><div class="sub">${fmtDT(v.kickoff)} · ${leagueName(v.league)}</div>${esc(v.label)}</td>
    <td class="n"><b>${num(v.best, 2)}</b><div class="sub">${book(v)}</div></td>
    <td class="n">${sgn(v.vs_avg)}</td><td class="n val"><b>${sgn(v.edge)}</b></td></tr>`).join("");
  return `<div class="valbox"><h2>Valor de la jornada</h2>
    ${vs.length ? `<table class="odds"><tr><th></th><th class="n">Cuota</th><th class="n">Sobre media</th><th class="n">Valor</th></tr>${rows}</table>`
      : `<p class="muted">Ahora mismo ninguna cuota supera nuestro umbral de valor (5 %).</p>`}
    <p class="muted">Pronósticos cuya mejor cuota paga más de lo que debería según nuestra probabilidad. No es una garantía: mira "Rendimiento" para ver cómo les ha ido.</p></div>`;
}

function renderUpcoming() {
  const el = document.getElementById("proximos");
  const ms = (S.data.upcoming?.matches || []).filter((m) => !S.league || m.league === S.league);
  if (!ms.length) { el.innerHTML = `<div class="empty">No hay partidos en los próximos días.</div>`; return; }
  let html = S.data.upcoming?.value_rules ? valueSection() : "", day = "";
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
        ${p.expected_score ? `<tr><td>Resultado esperado ${p.expected_score.score}</td><td class="n">${mark(me.hit_score_pick ?? p.expected_score.score === `${r.hg}-${r.ag}`)}</td></tr>` : ""}
        <tr><td>Marcador más probable ${p.top_score}</td><td class="n">${mark(me.hit_score)}</td></tr>
        <tr><td>Más de 2,5 (${pct(g["over_2.5"])})</td><td class="n">${r.hg + r.ag} goles ${mark(me.hit_o25)}</td></tr>
        <tr><td>Ambos marcan (${pct(g.btts)})</td><td class="n">${mark(me.hit_btts)}</td></tr>
        ${r.hxg != null ? `<tr><td>xG real (Understat)</td><td class="n">${num(r.hxg, 2)} - ${num(r.axg, 2)}</td></tr>` : ""}
        ${r.hthg != null && p.first_half ? `<tr><td>Goles 1ª parte (esperados ${num(p.first_half.mean)})</td><td class="n">${r.hthg + r.htag} ${mark(me.hit_fh05)}</td></tr>` : ""}
        ${r.hs != null && p.shots ? `<tr><td>Remates (esperados ${num(p.shots.mean, 0)})</td><td class="n">${r.hs + r.as_}</td></tr>` : ""}
        ${r.hst != null && p.sot ? `<tr><td>Remates a puerta (esperados ${num(p.sot.mean)})</td><td class="n">${r.hst + r.ast}</td></tr>` : ""}
        ${r.hst != null && p.saves ? `<tr><td>Paradas provocadas (esperadas ${num(p.saves.mean)})</td><td class="n">${Math.max(r.hst - r.hg, 0) + Math.max(r.ast - r.ag, 0)}</td></tr>` : ""}
        ${corners != null && p.corners ? `<tr><td>Córners (esperados ${num(p.corners.mean)})</td><td class="n">${corners} ${mark(me.hit_c95)}</td></tr>` : ""}
        ${cards != null && p.cards ? `<tr><td>Tarjetas (esperadas ${num(p.cards.mean)})</td><td class="n">${cards} ${mark(me.hit_k45)}</td></tr>` : ""}
        ${corners == null && cards == null ? `<tr><td colspan="2" class="muted">Córners, tarjetas y remates: pendientes (football-data.co.uk los publica 2-5 días después del partido)</td></tr>` : ""}
        ${m.provisional && (corners != null || cards != null || r.hthg != null) ? `<tr><td colspan="2" class="muted">Córners, tarjetas, remates y descanso provisionales (ESPN). Se sustituyen por los oficiales de football-data.co.uk cuando se publican.</td></tr>` : ""}
        ${r.hr != null && p.red ? `<tr><td>Expulsión (${pct(p.red.p_any)})</td><td class="n">${r.hr + r.ar > 0 ? "Sí" : "No"}</td></tr>` : ""}
      </table>
      ${m.first ? `<details><summary>Cómo cambió el pronóstico (${m.n_versions} versiones)</summary><table>
        <tr><th></th><th class="n">Primera</th><th class="n">Final</th></tr>
        <tr><td>Guardado</td><td class="n">${fmtDT(m.first.at)}</td><td class="n">${fmtDT(m.predicted_at)}</td></tr>
        <tr><td>1 / X / 2</td><td class="n">${pct(m.first.prediction.goals.p_home)} / ${pct(m.first.prediction.goals.p_draw)} / ${pct(m.first.prediction.goals.p_away)}</td><td class="n">${pct(g.p_home)} / ${pct(g.p_draw)} / ${pct(g.p_away)}</td></tr>
        <tr><td>Más de 2,5</td><td class="n">${pct(m.first.prediction.goals["over_2.5"])}</td><td class="n">${pct(g["over_2.5"])}</td></tr>
        <tr><td>Ambos marcan</td><td class="n">${pct(m.first.prediction.goals.btts)}</td><td class="n">${pct(g.btts)}</td></tr>
        ${m.first.prediction.corners && p.corners ? `<tr><td>Córners</td><td class="n">${num(m.first.prediction.corners.mean)}</td><td class="n">${num(p.corners.mean)}</td></tr>` : ""}
        ${m.first.prediction.cards && p.cards ? `<tr><td>Tarjetas</td><td class="n">${num(m.first.prediction.cards.mean)}</td><td class="n">${num(p.cards.mean)}</td></tr>` : ""}
      </table><p class="muted">Lo que se evalúa es siempre la versión final, la última guardada antes del inicio.</p></details>` : ""}
      ${m.checked_min_before != null ? `<p class="muted">${m.late_check ? "⚠️ " : ""}Última revisión ${beforeTxt(m.checked_min_before)} antes del inicio${m.late_check ? ": pudo perderse alguna novedad de última hora (árbitro, bajas)" : ""}. Versión final guardada ${beforeTxt(m.frozen_min_before)} antes.</p>` : ""}
      <div class="muted">Pronóstico congelado ${fmtDT(m.predicted_at)} · modelo ${esc((m.model_version || "").split("+")[0])} · ${leagueName(m.league)}${m.matchday ? " · J" + m.matchday : ""}</div>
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
    ${row("Acierto marcador más probable", pct(o.hit_score), null)}
    ${row("Acierto resultado esperado", pct(o.hit_score_pick), null)}
    ${row("Error medio córners", f(o.corners_mae, 2), null)}
    ${row("Acierto más/menos 9,5 córners", pct(o.hit_c95), null)}
    ${row("Error medio tarjetas", f(o.cards_mae, 2), null)}
    ${row("Acierto más/menos 4,5 tarjetas", pct(o.hit_k45), null)}
    ${row("Error medio goles 1ª parte", f(o.fh_mae, 2), null)}
    ${row("Acierto gol en 1ª parte", pct(o.hit_fh05), null)}
    ${row("Error medio remates", f(o.shots_mae, 2), null)}
    ${row("Error medio remates a puerta", f(o.sot_mae, 2), null)}
    ${row("Error medio paradas provocadas", f(o.saves_mae, 2), null)}
    ${row("Brier expulsión", f(o.brier_red), null)}
  </table>`;
}

function calibTable(rows, label) {
  if (!rows || !rows.length) return "";
  return `<h3>Calibración: ${label}</h3><table><tr><th>Probabilidad</th><th class="n">Pronosticado</th><th class="n">Ocurrió</th><th class="n">Partidos</th></tr>
    ${rows.map((r) => `<tr><td>${r.bin}</td><td class="n">${pct(r.pred)}</td><td class="n">${pct(r.obs)}</td><td class="n">${r.n}</td></tr>`).join("")}</table>`;
}

const f3 = (x, d = 3) => (x == null ? "–" : Number(x).toFixed(d));
const vsMkt = (v, mk) => (v == null ? "–" : `${f3(v)}${mk != null ? ` <span class="${v <= mk ? "ok" : "bad"}">${v <= mk ? "▲" : "▼"}</span>` : ""}`);
const yardHead = `<tr><th></th><th class="n">Partidos</th><th class="n">Acierto 1X2</th><th class="n">Log-loss 1X2</th><th class="n">Mercado</th><th class="n">Error córners</th><th class="n">Error tarjetas</th><th class="n">Error a puerta</th></tr>`;
const yardRow = (label, s) => `<tr><td>${label}</td><td class="n">${s.n ?? "–"}</td><td class="n">${pct(s.hit_1x2)}</td>
  <td class="n">${vsMkt(s.logloss_1x2, s.mkt_logloss_1x2)}</td><td class="n">${f3(s.mkt_logloss_1x2)}</td>
  <td class="n">${f3(s.corners_mae, 2)}</td><td class="n">${f3(s.cards_mae, 2)}</td><td class="n">${f3(s.sot_mae, 2)}</td></tr>`;

function traceability(M) {
  const rounds = (M.rounds || []).filter((r) => !S.league || r.league === S.league);
  let html = `<h2>Trazabilidad</h2>
    <p class="muted">Vara de medir fija: siempre las mismas métricas, para comparar jornadas, versiones del modelo y backtests.
    Log-loss: cuanto más bajo, mejor; ▲ = mejor que el mercado, ▼ = peor. Errores: diferencia media con lo que pasó.</p>
    <h3>Por jornada</h3>`;
  html += rounds.length ? `<div class="scroll"><table>${yardHead}${rounds.map((r) => yardRow(`${leagueName(r.league)} ${typeof r.round === "number" ? "J" + r.round : esc(r.round)}`, r)).join("")}</table></div>`
    : `<p class="muted">Aparecerá en cuanto se juegue la primera jornada con pronósticos guardados.</p>`;
  const ck = M.checks;
  if (ck && ck.n) html += `<h3>Revisión antes del partido</h3><p class="muted">${ck.near} de ${ck.n} partidos se revisaron en las últimas ${Math.round(ck.late_after_min / 60)} h antes del inicio${ck.late ? `; ${ck.late} se quedaron con la última revisión más lejos (⚠️ en el historial)` : ""}${ck.unknown ? `; ${ck.unknown} sin dato (anteriores a este registro)` : ""}.</p>`;
  const vers = Object.entries(M.versions || {});
  html += `<h3>Por versión del modelo</h3>` + (vers.length ? `<div class="scroll"><table>${yardHead}${vers.map(([v, s]) => yardRow("v" + esc(v), s)).join("")}</table></div>`
    : `<p class="muted">Versión actual: ${esc(M.model_version || "–")}. Cada pronóstico guarda la versión que lo hizo.</p>`);
  const bh = (M.backtest_history || []).slice().reverse();
  if (bh.length) {
    const codes = S.league ? [S.league] : Object.keys(bh[0].leagues || {});
    html += `<h3>Evolución del backtest</h3><p class="muted">Una foto cada vez que se repite el backtest (cada lunes y tras cada cambio del modelo).</p>
      <div class="scroll"><table>${yardHead}${bh.flatMap((b) => codes.filter((c) => b.leagues?.[c]).map((c) =>
        yardRow(`${new Date(b.date).toLocaleDateString("es-ES", { day: "numeric", month: "short" })} · v${esc(b.model_version)} · ${leagueName(c)}`, b.leagues[c]))).join("")}</table></div>`;
  }
  const cl = M.changelog || [];
  if (cl.length) {
    html += `<h3>Historial de cambios</h3>` + cl.map((c) => `<div class="change ${c.type === "descartado" ? "disc" : ""}">
      <div><b>${c.type === "descartado" ? "Probado y descartado" : (c.type === "comprobado" ? "Comprobado" : "v" + esc(c.version))}</b> <span class="muted">· ${esc(c.date)}</span></div>
      <div>${esc(c.what)}</div><div class="muted">Por qué: ${esc(c.why)}</div><div class="muted">Efecto: ${esc(c.effect)}</div></div>`).join("");
  }
  return html;
}

const DRIFT_TXT = { pocos_datos: "Pocos datos", ok: "En línea", acierta_menos: "⚠️ Por debajo", acierta_mas: "⚠️ Por encima" };
function driftRows(gs, minN) {
  return gs.map((g) => `<tr class="${g.status.startsWith("acierta") ? "miss" : ""}"><td>${esc(g.label)}</td><td class="n">${g.n}${g.n < minN ? `<span class="muted">/${minN}</span>` : ""}</td>
    <td class="n">${pct(g.hit_rate)}</td><td class="n">${pct(g.expected)}</td>
    <td class="${g.status === "ok" ? "ok" : g.status === "pocos_datos" ? "muted" : "bad"}">${DRIFT_TXT[g.status] || g.status}</td></tr>`).join("");
}
function driftSection(M) {
  const D = M.drift;
  if (!D || !D.leagues) return "";
  const lg = S.league || "ALL", L = D.leagues[lg];
  if (!L) return "";
  const head = `<tr><th></th><th class="n">N</th><th class="n">Acierto</th><th class="n">Esp.</th><th>Estado</th></tr>`;
  return `<h2>Vigilancia del modelo</h2>
    <p class="muted">Con los pronósticos reales guardados antes de cada partido. Para cada mercado y tramo se compara el acierto con
    el esperado (la media de las probabilidades dadas). Solo se marca un aviso cuando hay al menos ${D.min_n} pronósticos y la
    diferencia es mayor de lo que explicaría la suerte (más de ${String(D.z_alert).replace(".", ",")} desviaciones típicas). "Por debajo" quiere decir
    que el modelo se está confiando de más en ese grupo; "por encima", que se queda corto. Es la señal para revisar ese mercado,
    no una corrección automática (la recalibración semanal ya ajusta lo que mejora fuera de muestra).</p>
    <h3>Por mercado</h3><table class="stats">${head}${driftRows(L.markets, D.min_n)}</table>
    <h3>Por tramo de probabilidad</h3><table class="stats">${head}${driftRows(L.bins, D.min_n)}</table>`;
}
function driftAlerts() {
  const D = S.data.metrics?.drift;
  if (!D || !D.leagues) return [];
  const flags = [];
  for (const [lg, L] of Object.entries(D.leagues)) {
    for (const g of [...L.markets, ...L.bins]) {
      if (!g.status.startsWith("acierta")) continue;
      flags.push(`${g.label} (${lg === "ALL" ? "todas las ligas" : leagueName(lg)}): ${pct(g.hit_rate)} de acierto frente a ${pct(g.expected)} esperado`);
    }
  }
  if (!flags.length) return [];
  return [{ level: "warn", text: `Vigilancia del modelo: ${flags.length === 1 ? "un grupo se sale" : flags.length + " grupos se salen"} de lo esperado. ${flags.slice(0, 3).join("; ")}${flags.length > 3 ? "; …" : "."} Detalle en Rendimiento.` }];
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
  if (M.live_value) html += valueMetrics(M, codes);
  html = driftSection(M) + traceability(M) + html;
  el.innerHTML = html;
}

function valueRow(label, s) {
  if (!s || !s.n) return `<tr><td>${label}</td><td class="n" colspan="4">sin apuestas</td></tr>`;
  return `<tr><td>${label}</td><td class="n">${s.n}</td><td class="n">${pct(s.hit_rate)}</td><td class="n">${sgn(s.roi)}</td><td class="n">${s.clv == null ? "–" : sgn(s.clv)}</td></tr>`;
}

function valueMetrics(M, codes) {
  const lv = M.live_value || {}, bt = M.backtest || {};
  const head = `<tr><th></th><th class="n">Apuestas</th><th class="n">Acierto</th><th class="n">Rentab.</th><th class="n">vs cierre</th></tr>`;
  let html = `<h2>Apuestas de valor</h2>
    <p class="muted">Rentab. = beneficio por cada euro apostado (apuesta fija de 1). vs cierre = cuánto mejor era la cuota cogida que la mejor cuota justo antes del partido; si es positivo de forma sostenida es la señal más fiable de valor real.</p>
    <h3>En directo</h3><table>${head}${valueRow("Todas", S.league ? lv[S.league] : lv.ALL)}</table>`;
  for (const c of codes) {
    const V = (bt.leagues || {})[c]?.value;
    if (!V) continue;
    html += `<h3>Backtest ${leagueName(c)}</h3><table>${head}
      ${valueRow("Solo modelo", V.model_only)}${valueRow("Modelo + mercado", V.all)}
      ${Object.entries(V.by_edge || {}).map(([k, s]) => valueRow("Valor " + k, s)).join("")}
      ${Object.entries(V.by_market || {}).map(([k, s]) => valueRow(k === "1x2" ? "1X2" : "Más/menos", s)).join("")}</table>
      <p class="muted">Peso del modelo frente al mercado: 1X2 ${pct(V.blend?.["1x2"])}, goles ${pct(V.blend?.totals)} (lo elige el backtest).</p>`;
  }
  return html;
}

// ------------------------------------------------------------------ informe de jornada

const BINS = [[0, 0.5, "Menos del 50%"], [0.5, 0.6, "50-60%"], [0.6, 0.7, "60-70%"], [0.7, 0.8, "70-80%"],
  [0.8, 0.9, "80-90%"], [0.9, 1.01, "90% o más"]];
const binOf = (p) => BINS.findIndex(([lo, hi]) => p >= lo && p < hi);

// Convierte un partido jugado en la lista de pronósticos evaluables (lo que la app daba como más probable en cada mercado).
function picksOf(m) {
  const r = m.result, p = m.prediction || {}, g = p.goals || {}, out = [];
  const add = (market, pick, prob, hit, real) => out.push({ m, market, pick, p: prob, hit, real,
    prov: m.provisional && !["1X2", "Goles", "Ambos marcan"].includes(market) && hit != null });
  const ou = (market, unit, line, over, total) => {
    if (over == null) return;
    const isOver = over >= 0.5;
    add(market, `${isOver ? "Más" : "Menos"} de ${String(line).replace(".", ",")}${unit}`, isOver ? over : 1 - over,
      total == null ? null : (total > line) === isOver, total == null ? "pendiente" : String(total));
  };
  const goals = r.hg + r.ag;
  if (g.p_home != null) {
    const ps = [g.p_home, g.p_draw, g.p_away], i = ps.indexOf(Math.max(...ps));
    const real = r.hg > r.ag ? 0 : r.hg === r.ag ? 1 : 2;
    add("1X2", ["1 (" + m.home + ")", "X (empate)", "2 (" + m.away + ")"][i], ps[i], i === real, `${r.hg}-${r.ag}`);
  }
  ou("Goles", "", 1.5, g["over_1.5"], goals);
  ou("Goles", "", 2.5, g["over_2.5"], goals);
  ou("Goles", "", 3.5, g["over_3.5"], goals);
  if (g.btts != null) {
    const yes = g.btts >= 0.5, both = r.hg > 0 && r.ag > 0;
    add("Ambos marcan", yes ? "Sí" : "No", yes ? g.btts : 1 - g.btts, both === yes, both ? "Sí" : "No");
  }
  const fh = p.first_half, ht = r.hthg != null ? r.hthg + r.htag : null;
  if (fh) { ou("1ª parte", " goles", 0.5, fh["over_0.5"], ht); ou("1ª parte", " goles", 1.5, fh["over_1.5"], ht); }
  if (p.corners) ou("Córners", " córners", 9.5, p.corners["over_9.5"], r.hc != null ? r.hc + r.ac : null);
  if (p.cards) ou("Tarjetas", " tarjetas", 4.5, p.cards["over_4.5"], r.hk != null ? r.hk + r.ak : null);
  if (p.red && p.red.p_any != null) {
    const any = p.red.p_any >= 0.5, real = r.hr != null ? r.hr + r.ar > 0 : null;
    add("Expulsión", any ? "Habrá expulsión" : "Sin expulsiones", any ? p.red.p_any : 1 - p.red.p_any,
      real == null ? null : real === any, real == null ? "pendiente" : real ? "Sí" : "No");
  }
  return out;
}

function roundsOf(ms) {
  const rs = new Map();
  for (const m of ms) {
    if (m.matchday == null) continue;
    const id = `${m.league}|${m.matchday}`;
    if (!rs.has(id)) rs.set(id, { id, league: m.league, md: m.matchday, last: m.kickoff });
    if (m.kickoff > rs.get(id).last) rs.get(id).last = m.kickoff;
  }
  return [...rs.values()].sort((a, b) => b.last.localeCompare(a.last));
}

function reportMatches(sel, ms) {
  if (sel === "all") return ms;
  if (sel === "last") {
    const latest = {};
    for (const r of roundsOf(ms)) if (!(r.league in latest)) latest[r.league] = r.md;
    return ms.filter((m) => latest[m.league] === m.matchday);
  }
  const [lg, md] = sel.split("|");
  return ms.filter((m) => m.league === lg && String(m.matchday) === md);
}

const hitPct = (h, n) => (n ? Math.round((100 * h) / n) + "%" : "–");
function statCells(ps) {
  const done = ps.filter((x) => x.hit != null), h = done.filter((x) => x.hit).length, n = done.length;
  const exp = n ? done.reduce((s, x) => s + x.p, 0) / n : null;
  const diff = n && exp != null ? h / n - exp : null;
  const dTxt = diff == null ? "–" : `<span class="${diff >= 0 ? "ok" : "bad"}">${diff >= 0 ? "+" : "−"}${Math.abs(Math.round(diff * 100))}</span>`;
  if (!n) return `<td class="n muted" colspan="6">pendiente (${ps.length})</td>`;
  return `<td class="n">${n}</td><td class="n ok">${h}</td><td class="n bad">${n - h}</td><td class="n"><b>${hitPct(h, n)}</b></td><td class="n">${pct(exp)}</td><td class="n">${dTxt}</td>`;
}
const statHead = (first) => `<tr><th>${first}</th><th class="n">N</th><th class="n">✓</th><th class="n">✗</th><th class="n">Acierto</th><th class="n">Esp.</th><th class="n">Dif.</th></tr>`;

function pickTable(ps, showMarket = true) {
  const rows = ps.slice().sort((a, b) => b.p - a.p).map((x) => `<tr class="${x.hit === false ? "miss" : ""}">
    <td>${esc(x.m.home)} - ${esc(x.m.away)}<div class="sub">${leagueName(x.m.league)}${x.m.matchday ? " · J" + x.m.matchday : ""}</div></td>
    <td>${showMarket ? `<span class="muted">${esc(x.market)}:</span> ` : ""}${esc(x.pick)}</td><td class="n">${pct(x.p)}</td>
    <td class="n">${esc(x.real)}${x.prov ? ` <span class="muted" title="Provisional (ESPN)">*</span>` : ""}</td><td class="n">${x.hit == null ? "<span class=\"muted\">…</span>" : mark(x.hit)}</td></tr>`).join("");
  return `<div class="scroll"><table class="picks"><tr><th>Partido</th><th>Pronóstico</th><th class="n">Prob.</th><th class="n">Real</th><th></th></tr>${rows}</table></div>`;
}

function groupBlock(title, groups, firstCol, showMarket) {
  let html = `<h3>${title}</h3><table class="stats">${statHead(firstCol)}${groups.map(([label, ps]) => `<tr><td>${esc(label)}</td>${statCells(ps)}</tr>`).join("")}</table>`;
  html += groups.filter(([, ps]) => ps.length).map(([label, ps]) => {
    const done = ps.filter((x) => x.hit != null), h = done.filter((x) => x.hit).length;
    return `<details class="grp"><summary><b>${esc(label)}</b> · ${ps.length} pronósticos · ${h} ✓ / ${done.length - h} ✗${ps.length > done.length ? ` · ${ps.length - done.length} pendientes` : ""}</summary>${pickTable(ps, showMarket)}</details>`;
  }).join("");
  return html;
}

function renderReport() {
  const el = document.getElementById("informe");
  const all = (S.data.history?.matches || []).filter((m) => !S.league || m.league === S.league);
  if (!all.length) { el.innerHTML = `<div class="empty">El informe aparecerá cuando se juegue el primer partido con pronóstico guardado.</div>`; return; }
  const rounds = roundsOf(all);
  if (S.rep.sel !== "last" && S.rep.sel !== "all" && !rounds.some((r) => r.id === S.rep.sel)) S.rep.sel = "last";
  const ms = reportMatches(S.rep.sel, all);
  let picks = ms.flatMap(picksOf);
  const markets = [...new Set(all.flatMap(picksOf).map((x) => x.market))];
  if (S.rep.market && !markets.includes(S.rep.market)) S.rep.market = "";
  if (S.rep.market) picks = picks.filter((x) => x.market === S.rep.market);

  const opts = [["last", "Última jornada de cada liga"], ...rounds.map((r) => [r.id, `${leagueName(r.league)} · Jornada ${r.md}`]), ["all", `Todos los partidos jugados (${all.length})`]];
  let html = `<h2>Informe de jornada</h2>
    <div class="repfilters">
      <select id="rep-sel">${opts.map(([v, l]) => `<option value="${esc(v)}" ${v === S.rep.sel ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>
      <select id="rep-market"><option value="">Todos los mercados</option>${markets.map((k) => `<option ${k === S.rep.market ? "selected" : ""}>${esc(k)}</option>`).join("")}</select>
    </div>`;

  // partidos que aún faltan de las jornadas mostradas
  const shown = new Set(ms.map((m) => `${m.league}|${m.matchday}`));
  const pending = (S.data.upcoming?.matches || []).filter((m) => shown.has(`${m.league}|${m.matchday}`)).length;
  const done = picks.filter((x) => x.hit != null), hits = done.filter((x) => x.hit).length;
  const provN = done.filter((x) => x.prov).length;
  const sc = ms.filter((m) => m.metrics?.hit_score != null), scHits = sc.filter((m) => m.metrics.hit_score).length;
  const ex = ms.filter((m) => m.prediction?.top_scores), exHits = ex.filter((m) => expectedScore(m.prediction.goals, m.prediction.top_scores).score === `${m.result.hg}-${m.result.ag}`).length;
  const inTop = ms.filter((m) => m.prediction?.top_scores), inTopHits = inTop.filter((m) => m.prediction.top_scores.some((s) => s.score === `${m.result.hg}-${m.result.ag}`)).length;
  html += `<div class="grid">
    ${kpi("Partidos", ms.length + (pending ? `<div class="sub">faltan ${pending} por jugar</div>` : ""))}
    ${kpi("Pronósticos evaluados", done.length + (picks.length > done.length ? `<div class="sub">${picks.length - done.length} pendientes de datos</div>` : ""))}
    ${kpi("Acierto global", hitPct(hits, done.length) + `<div class="sub">esperado ${pct(done.length ? done.reduce((s, x) => s + x.p, 0) / done.length : null)}</div>`)}
  </div>
  <p class="muted">Cada pronóstico es la opción que la app daba como más probable en cada mercado, en su versión final congelada antes del partido.
    <b>Esperado</b> = media de las probabilidades que se dieron: si el modelo está bien calibrado, el acierto real debería parecerse.
    <b>Dif.</b> = puntos de acierto por encima (verde) o por debajo (rojo) de lo esperado. Pulsa cada grupo para ver el detalle.
    Córners, tarjetas, remates y goles de la 1ª parte llegan de ESPN a las pocas horas del partido como provisionales (*) y se
    sustituyen por los oficiales de football-data.co.uk cuando se publican (2-5 días); el informe se recalcula solo.${provN ? ` Ahora mismo hay ${provN} pronósticos evaluados con datos provisionales.` : ""}</p>`;

  const byBin = BINS.map(([, , label], i) => [label, picks.filter((x) => binOf(x.p) === i)]).filter(([, ps]) => ps.length);
  html += groupBlock("Por tramo de probabilidad", byBin, "Probabilidad dada", true);
  const byMarket = markets.map((k) => [k, picks.filter((x) => x.market === k)]).filter(([, ps]) => ps.length);
  if (!S.rep.market) html += groupBlock("Por mercado", byMarket, "Mercado", true);

  if (!S.rep.market && sc.length) {
    html += `<h3>Marcador exacto</h3><table>
      ${ex.length ? `<tr><td>Resultado esperado acertado (marcador más probable dentro del 1X2 favorito)</td><td class="n"><b>${exHits} de ${ex.length}</b> (${hitPct(exHits, ex.length)})</td></tr>` : ""}
      <tr><td>Marcador más probable acertado</td><td class="n"><b>${scHits} de ${sc.length}</b> (${hitPct(scHits, sc.length)})</td></tr>
      ${inTop.length ? `<tr><td>Resultado real entre los 6 marcadores más probables</td><td class="n"><b>${inTopHits} de ${inTop.length}</b> (${hitPct(inTopHits, inTop.length)})</td></tr>` : ""}
    </table>
    <details class="grp"><summary>Ver marcador pronosticado y real de cada partido</summary><div class="scroll"><table class="picks">
      <tr><th>Partido</th><th class="n">Esperado</th><th class="n">Más probable</th><th class="n">Real</th></tr>
      ${ms.map((m) => { const real = `${m.result.hg}-${m.result.ag}`, e = m.prediction?.top_scores ? expectedScore(m.prediction.goals, m.prediction.top_scores) : null;
        return `<tr><td>${esc(m.home)} - ${esc(m.away)}</td><td class="n">${e ? `${e.score} ${mark(e.score === real)}` : "–"}</td>
        <td class="n">${esc(m.prediction?.top_score)} ${mark(!!m.metrics?.hit_score)}</td><td class="n">${real}</td></tr>`; }).join("")}
    </table></div></details>
    <p class="muted">El marcador exacto se lleva aparte porque su probabilidad casi nunca pasa del 15%: acertar 1 de cada 8 o 9 es lo normal.
      El "más probable a secas" casi siempre es 1-1; el "resultado esperado" es coherente con el 1X2 y acierta un poco menos a cambio de no repetir siempre el mismo marcador.</p>`;
  }
  el.innerHTML = html;
  document.getElementById("rep-sel").addEventListener("change", (e) => { S.rep.sel = e.target.value; renderReport(); });
  document.getElementById("rep-market").addEventListener("change", (e) => { S.rep.market = e.target.value; renderReport(); });
}

// ------------------------------------------------------------------ calculadora de combinadas

const lgamma = (x) => {
  const c = [76.18009172947146, -86.50532032941677, 24.01409824083091, -1.231739572450155, 0.1208650973866179e-2, -0.5395239384953e-5];
  let y = x, t = x + 5.5; t -= (x + 0.5) * Math.log(t);
  let ser = 1.000000000190015;
  for (const ci of c) ser += ci / ++y;
  return -t + Math.log(2.5066282746310005 * ser / x);
};
function countPmf(mean, k, kmax = 80) {
  const out = [];
  for (let n = 0; n <= kmax; n++) {
    out.push(k == null ? Math.exp(n * Math.log(mean) - mean - lgamma(n + 1))
      : Math.exp(lgamma(n + k) - lgamma(k) - lgamma(n + 1) + k * Math.log(k / (k + mean)) + n * Math.log(mean / (k + mean))));
  }
  const s = out.reduce((a, b) => a + b, 0);
  return out.map((x) => x / s);
}
const tail = (pmf, line) => pmf.reduce((a, x, n) => a + (n > line ? x : 0), 0);
// Dispersión que mejor reproduce las líneas que ya da la app (sin las recalibradas)
function fitDisp(d, skip) {
  const lines = Object.keys(d).filter((k) => k.startsWith("over_") && k !== skip).map((k) => [parseFloat(k.slice(5)), d[k]]);
  if (!lines.length || !d.mean) return null;
  let best = null, bestErr = Infinity;
  for (const k of [null, ...Array.from({ length: 60 }, (_, i) => Math.exp(Math.log(1) + i * Math.log(500) / 59))]) {
    const pmf = countPmf(d.mean, k);
    const err = lines.reduce((a, [ln, p]) => a + (tail(pmf, ln) - p) ** 2, 0);
    if (err < bestErr) { bestErr = err; best = k; }
  }
  return best;
}
const normCdf = (x) => { const t = 1 / (1 + 0.2316419 * Math.abs(x)), d = 0.3989423 * Math.exp(-x * x / 2);
  const p = d * t * (0.3193815 + t * (-0.3565638 + t * (1.781478 + t * (-1.821256 + t * 1.330274)))); return x > 0 ? 1 - p : p; };
function normInv(p) {
  p = Math.min(Math.max(p, 1e-9), 1 - 1e-9);
  const a = [-39.69683028665376, 220.9460984245205, -275.9285104469687, 138.357751867269, -30.66479806614716, 2.506628277459239];
  const b = [-54.47609879822406, 161.5858368580409, -155.6989798598866, 66.80131188771972, -13.28068155288572];
  const c = [-0.007784894002430293, -0.3223964580411365, -2.400758277161838, -2.549732539343734, 4.374664141464968, 2.938163982698783];
  const d = [0.007784695709041462, 0.3224671290700398, 2.445134137142996, 3.754408661907416];
  const q = p < 0.02425 ? Math.sqrt(-2 * Math.log(p)) : p > 1 - 0.02425 ? Math.sqrt(-2 * Math.log(1 - p)) : null;
  if (q == null) { const r = (p - 0.5) ** 2, u = p - 0.5;
    return (((((a[0] * r + a[1]) * r + a[2]) * r + a[3]) * r + a[4]) * r + a[5]) * u / (((((b[0] * r + b[1]) * r + b[2]) * r + b[3]) * r + b[4]) * r + 1); }
  const v = (((((c[0] * q + c[1]) * q + c[2]) * q + c[3]) * q + c[4]) * q + c[5]) / ((((d[0] * q + d[1]) * q + d[2]) * q + d[3]) * q + 1);
  return p < 0.5 ? v : -v;
}

const CALC_MARKETS = {
  "1x2": { label: "Resultado (1X2)", v: "gd", opts: [["1", "Gana el local"], ["X", "Empate"], ["2", "Gana el visitante"], ["1X", "Doble oportunidad 1X"], ["X2", "Doble oportunidad X2"], ["12", "Doble oportunidad 12"]] },
  btts: { label: "Ambos marcan", v: "btts", opts: [["si", "Sí"], ["no", "No"]] },
  goals: { label: "Goles totales", v: "tg", lines: [0.5, 6.5] },
  goals_h: { label: (m) => `Goles de ${m.home}`, v: "tg", team: "h", lines: [0.5, 4.5] },
  goals_a: { label: (m) => `Goles de ${m.away}`, v: "tg", team: "a", lines: [0.5, 4.5] },
  fh: { label: "Goles en la 1ª parte", v: "fh", key: "first_half", lines: [0.5, 3.5] },
  corners: { label: "Córners", v: "corners", key: "corners", skip: "over_9.5", lines: [4.5, 16.5] },
  corners_h: { label: (m) => `Córners de ${m.home}`, v: "corners", key: "corners", skip: "over_9.5", team: "h", lines: [0.5, 11.5] },
  corners_a: { label: (m) => `Córners de ${m.away}`, v: "corners", key: "corners", skip: "over_9.5", team: "a", lines: [0.5, 11.5] },
  cards: { label: "Tarjetas", v: "cards", key: "cards", skip: "over_4.5", lines: [0.5, 10.5] },
  cards_h: { label: (m) => `Tarjetas de ${m.home}`, v: "cards", key: "cards", skip: "over_4.5", team: "h", lines: [0.5, 6.5] },
  cards_a: { label: (m) => `Tarjetas de ${m.away}`, v: "cards", key: "cards", skip: "over_4.5", team: "a", lines: [0.5, 6.5] },
  shots: { label: "Remates", v: "shots", key: "shots", lines: [14.5, 36.5] },
  shots_h: { label: (m) => `Remates de ${m.home}`, v: "shots", key: "shots", team: "h", lines: [4.5, 24.5] },
  shots_a: { label: (m) => `Remates de ${m.away}`, v: "shots", key: "shots", team: "a", lines: [4.5, 24.5] },
  sot: { label: "Remates a puerta", v: "sot", key: "sot", lines: [2.5, 16.5] },
  sot_h: { label: (m) => `Remates a puerta de ${m.home}`, v: "sot", key: "sot", team: "h", lines: [0.5, 10.5] },
  sot_a: { label: (m) => `Remates a puerta de ${m.away}`, v: "sot", key: "sot", team: "a", lines: [0.5, 10.5] },
  saves: { label: "Paradas (los dos porteros)", v: "saves", key: "saves", lines: [1.5, 12.5] },
  // Las paradas del portero local son los tiros a puerta del visitante que no acaban en gol, y al revés
  saves_gk_h: { label: (m) => `Paradas del portero de ${m.home}`, v: "saves", key: "saves", team: "a", lines: [0.5, 8.5] },
  saves_gk_a: { label: (m) => `Paradas del portero de ${m.away}`, v: "saves", key: "saves", team: "h", lines: [0.5, 8.5] },
};
const mkLabel = (mk, m) => (typeof mk.label === "function" ? mk.label(m) : mk.label);
// Parte de un equipo en un total (para repartir la relación entre mercados y la dispersión)
function teamShare(m, mk) {
  if (!mk.team) return 1;
  const P = m.prediction;
  if (mk.v === "tg") return mk.team === "h" ? P.goals.xg_home / (P.goals.xg_home + P.goals.xg_away) : P.goals.xg_away / (P.goals.xg_home + P.goals.xg_away);
  const d = P[mk.key];
  return d && d.mean ? d[mk.team === "h" ? "mean_home" : "mean_away"] / d.mean : 0.5;
}
const calcMatch = (key) => (S.data.upcoming?.matches || []).find((m) => m.key === key);
const fmtLine = (x) => String(x).replace(".", ",");

// Probabilidad que da la app a una selección (la misma que en la ficha del partido cuando existe)
function legProb(m, leg) {
  const P = m.prediction, g = P.goals, mk = CALC_MARKETS[leg.market];
  if (!mk) return null;
  if (leg.market === "1x2") {
    const v = { "1": g.p_home, X: g.p_draw, "2": g.p_away, "1X": g.p_home + g.p_draw, X2: g.p_draw + g.p_away, "12": g.p_home + g.p_away };
    return v[leg.pick];
  }
  if (leg.market === "btts") return leg.pick === "si" ? g.btts : 1 - g.btts;
  let over;
  if (leg.market === "goals") over = g["over_" + leg.line] ?? tail(countPmf(g.xg_home + g.xg_away, null), leg.line);
  else if (mk.v === "tg") over = tail(countPmf(mk.team === "h" ? g.xg_home : g.xg_away, null), leg.line);
  else {
    const d = P[mk.key];
    if (!d) return null;
    if (mk.team) {
      // Binomial negativa del equipo con la misma "p" que la del total: las dos partes suman exactamente el total
      const mean = d[mk.team === "h" ? "mean_home" : "mean_away"];
      if (mean == null) return null;
      const k = fitDisp(d, mk.skip);
      over = tail(countPmf(mean, k == null ? null : k * mean / d.mean), leg.line);
    } else {
      over = d["over_" + leg.line];
      if (over == null) over = tail(countPmf(d.mean, leg.market === "fh" ? null : fitDisp(d, mk.skip)), leg.line);
    }
  }
  return leg.pick === "mas" ? over : 1 - over;
}
function legText(leg, m) {
  const mk = CALC_MARKETS[leg.market];
  const label = mkLabel(mk, m || calcMatch(leg.key) || { home: "local", away: "visitante" });
  if (mk.opts) return `${label}: ${mk.opts.find(([k]) => k === leg.pick)[1]}`;
  return `${label}: ${leg.pick === "mas" ? "más" : "menos"} de ${fmtLine(leg.line)}`;
}

function corrFor(league) {
  const sg = S.data.upcoming?.sgp?.leagues || {};
  if (sg[league]) return sg[league];
  const all = Object.values(sg).filter(Boolean);   // Champions: media de las ligas
  if (!all.length) return null;
  const vars = all[0].vars;
  return { vars, corr: vars.map((_, i) => vars.map((_, j) => all.reduce((a, x) => a + x.corr[i][j], 0) / all.length)) };
}
function cholesky(a) {
  const n = a.length, L = a.map(() => Array(n).fill(0));
  for (let i = 0; i < n; i++) for (let j = 0; j <= i; j++) {
    let s = a[i][j];
    for (let k = 0; k < j; k++) s -= L[i][k] * L[j][k];
    L[i][j] = i === j ? Math.sqrt(Math.max(s, 1e-9)) : s / L[j][j];
  }
  return L;
}
// Probabilidad de que salgan todas las selecciones de un partido, con cópula normal sobre las sorpresas
function jointProb(m, legs, N = 40000) {
  const C = corrFor(m.league);
  const tok = (l) => { const mk = CALC_MARKETS[l.market]; return mk.v + (mk.team ? "@" + mk.team : ""); };
  const vars = [...new Set(legs.map(tok))];
  if (!C || vars.length === 1 && legs.length === 1) return { p: legs.reduce((a, l) => a * l.p, 1), corr: !!C };
  // Un total es la suma de dos partes independientes (local y visitante): cada parte hereda la relación del total
  // con los demás mercados en proporción a la raíz de su peso; las dos partes del mismo total no van relacionadas.
  const info = vars.map((t) => { const [v, team] = t.split("@"); const l = legs.find((x) => tok(x) === t);
    return { v, team, a: team ? Math.sqrt(teamShare(m, CALC_MARKETS[l.market])) : 1, i: C.vars.indexOf(v) }; });
  const sub = info.map((x, r) => info.map((y, c) => {
    if (r === c) return 1;
    if (x.v === y.v) return x.team && y.team ? 0 : x.a * y.a;
    const tg = (u) => u.v === "tg" && u.team, gd = (u) => u.v === "gd";
    if (tg(x) && gd(y) || tg(y) && gd(x)) { const t = tg(x) ? x : y; return (t.team === "h" ? 1 : -1) * t.a; }
    return x.i < 0 || y.i < 0 ? 0 : C.corr[x.i][y.i] * x.a * y.a;
  }));
  const L = cholesky(sub);
  const g = m.prediction.goals;
  const conds = legs.map((l) => {
    const vi = vars.indexOf(tok(l));
    if (l.market === "1x2") {
      const lo = normInv(g.p_away), hi = normInv(1 - g.p_home);   // z < lo: gana visitante; z > hi: gana local
      const f = { "1": (z) => z > hi, X: (z) => z >= lo && z <= hi, "2": (z) => z < lo, "1X": (z) => z >= lo, X2: (z) => z <= hi, "12": (z) => z < lo || z > hi }[l.pick];
      return (zs) => f(zs[vi]);
    }
    const pOver = l.pick === "mas" || l.pick === "si" ? l.p : 1 - l.p, t = normInv(1 - pOver);
    return l.pick === "mas" || l.pick === "si" ? (zs) => zs[vi] > t : (zs) => zs[vi] <= t;
  });
  let seed = 12345;
  const rnd = () => { seed = (seed + 0x6D2B79F5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
  let hit = 0;
  const e = Array(vars.length), zs = Array(vars.length);
  for (let s = 0; s < N; s++) {
    for (let i = 0; i < vars.length; i++) e[i] = Math.sqrt(-2 * Math.log(rnd() || 1e-12)) * Math.cos(2 * Math.PI * rnd());
    for (let i = 0; i < vars.length; i++) { let z = 0; for (let k = 0; k <= i; k++) z += L[i][k] * e[k]; zs[i] = z; }
    if (conds.every((f) => f(zs))) hit++;
  }
  return { p: hit / N, corr: true };
}

// Combinada "segura": en cada mercado, la línea con más cuota que aún tiene al menos TARGET de probabilidad;
// se añaden de la más probable a la menos mientras la combinada siga por encima de MIN_JOINT.
const SAFE_TARGET = 0.85, SAFE_MIN_JOINT = 0.5, SAFE_MAX_LEGS = 5;
// Líneas de "más de" que ofrece la casa en cada mercado (editables en la calculadora).
// Por defecto, las de Bet365 que conocemos: paradas de portero desde 2,5 y remates de 2 en 2.
const DEFAULT_LINES = { saves_gk_h: "2,5 3,5 4,5 5,5 6,5 7,5", saves_gk_a: "2,5 3,5 4,5 5,5 6,5 7,5",
  shots: "16,5 18,5 20,5 22,5 24,5 26,5 28,5 30,5 32,5" };
const SUGGEST_MARKETS = ["goals", "fh", "corners", "cards", "shots", "sot", "saves", "saves_gk_h", "saves_gk_a"];
const lineText = (market) => { const v = (S.calc.lines || {})[market]; return v == null ? DEFAULT_LINES[market] || "" : v; };
// null = cualquier línea; "no" = la casa no lo ofrece; si no, la lista de líneas
function offeredLines(market) {
  const t = lineText(market).trim().toLowerCase();
  if (!t) return null;
  if (t === "no" || t === "-") return "no";
  const xs = t.split(/[\s;]+/).map((x) => parseFloat(x.replace(",", "."))).filter((x) => Number.isFinite(x));
  return xs.length ? xs : null;
}
function suggestCombo(m) {
  const cands = [];
  const perGk = S.calc.savesMode === "gk";
  for (const [market, mk] of Object.entries(CALC_MARKETS)) {
    if (mk.team && !market.startsWith("saves_gk")) continue;   // la sugerencia usa los totales del partido
    if (market === "saves" ? perGk : market.startsWith("saves_gk") && !perGk) continue;
    const offered = offeredLines(market);
    if (offered === "no") continue;   // la casa no ofrece este mercado
    let best = null;
    const opts = mk.opts ? mk.opts.map(([k]) => ({ pick: k, line: null }))
      : Array.from({ length: mk.lines[1] - mk.lines[0] + 1 }, (_, i) => mk.lines[0] + i).map((x) => ({ pick: "mas", line: x }));   // "más de": las líneas bajas que más se ofrecen
    for (const o of opts) {
      if (offered && o.line != null && !offered.some((x) => Math.abs(x - o.line) < 1e-6)) continue;
      const leg = { key: m.key, market, ...o };
      const p = legProb(m, leg);
      if (p == null || p < SAFE_TARGET || p > 0.95) continue;   // por encima del 95% la casa apenas paga
      if (!best || p < best.p) best = { ...leg, p };
    }
    if (best) cands.push(best);
  }
  cands.sort((a, b) => b.p - a.p);
  const legs = [];
  for (const c of cands) {
    if (legs.length >= SAFE_MAX_LEGS) break;
    const r = jointProb(m, [...legs, c]);
    if (r.p >= SAFE_MIN_JOINT) legs.push(c);
  }
  return legs.map(({ p, ...l }) => l);
}

// Cuota mínima con valor (+5%) de cada selección sencilla del partido, para comparar con la casa
function minOddsTable(m) {
  const rows = [];
  for (const [market, mk] of Object.entries(CALC_MARKETS)) {
    const opts = mk.opts ? mk.opts.map(([k]) => ({ pick: k, line: null }))
      : Array.from({ length: mk.lines[1] - mk.lines[0] + 1 }, (_, i) => mk.lines[0] + i).flatMap((x) => [{ pick: "mas", line: x }, { pick: "menos", line: x }]);
    for (const o of opts) {
      const l = { key: m.key, market, ...o }, p = legProb(m, l);
      if (p != null && p >= 0.5 && p <= 0.9) rows.push({ l, p });
    }
  }
  return `<details class="grp"><summary><b>Cuotas mínimas con valor</b> · selecciones sencillas de este partido entre el 50% y el 90%</summary>
    <p class="muted">Si la casa paga una cuota igual o mayor que la mínima, esa selección tiene valor (+5%) según el modelo. Pulsa una fila para añadirla a la combinada.</p>
    <table class="picks"><tr><th>Selección</th><th class="n">Prob.</th><th class="n">Justa</th><th class="n">Mínima</th></tr>
    ${rows.map(({ l, p }, i) => `<tr class="c-addrow" data-i="${i}" style="cursor:pointer"><td>${esc(legText(l, m))}</td><td class="n">${pct(p)}</td><td class="n">${num(1 / p, 2)}</td><td class="n"><b>${num(1.05 / p, 2)}</b></td></tr>`).join("")}
    </table></details>`;
}

// Resultado que depende de la cuota y del bank: se recalcula al escribir, sin redibujar la calculadora
function calcResult(pJoint, pIndep, nLegs, showIndep) {
  const odds = parseFloat(String(S.calc.odds || "").replace(",", "."));
  const ev = pJoint != null && odds > 1 ? pJoint * odds - 1 : null;
  const bank = parseFloat(String(S.calc.bank || "").replace(",", "."));
  // Cuánto apostar: un cuarto de Kelly sobre el bank actual, con tope por número de selecciones
  const cap = nLegs <= 1 ? 0.05 : nLegs <= 3 ? 0.02 : 0.01;
  const frac = ev != null && ev >= 0.05 ? Math.min(ev / (odds - 1) / 4, cap) : 0;
  const capTxt = nLegs <= 1 ? "apuestas simples" : nLegs <= 3 ? "combinadas de 2-3 selecciones" : "combinadas de 4 o más";
  const verdict = ev == null ? `<p class="muted">Escribe la cuota de la casa para ver si tiene valor.</p>`
    : ev >= 0.05 ? `<p><span class="ok"><b>Con valor</b></span>: la casa paga más de lo que el modelo cree justo.</p>`
    : ev > -0.05 ? `<p><b>Cuota justa</b>: prácticamente lo que el modelo cree que vale.</p>` : `<p><span class="bad"><b>Sin valor</b></span>: la casa paga menos de lo que el modelo cree justo.</p>`;
  let stake;
  if (!(bank > 0)) stake = `<div class="stake muted">Escribe tu bank para ver cuánto apostar.</div>`;
  else if (ev == null) stake = `<div class="stake muted">Escribe la cuota de la casa para calcular cuánto apostar de tus ${num(bank, 2).replace(".", ",")} €.</div>`;
  else if (frac > 0) stake = `<div class="stake ok-box"><div class="l">Apuesta sugerida</div><div class="v">${(bank * frac).toFixed(2).replace(".", ",")} €</div>
      <div class="sub">${(frac * 100).toFixed(1).replace(".", ",")}% de tu bank de ${num(bank, 2).replace(".", ",")} € · un cuarto de Kelly, con tope del ${cap * 100}% en ${capTxt}</div></div>`;
  else stake = `<div class="stake bad-box"><div class="l">Apuesta sugerida</div><div class="v">0 € · no apuestes</div>
      <div class="sub">Sin un valor de al menos +5% no compensa arriesgar el bank${pJoint ? `: necesitas una cuota de ${num(1.05 / pJoint, 2).replace(".", ",")} o más` : ""}.</div></div>`;
  return `<div class="grid">
      ${kpi("Probabilidad (modelo)", (pJoint == null ? "–" : (pJoint * 100).toFixed(1) + "%") + (showIndep ? `<div class="sub">si fueran independientes: ${(pIndep * 100).toFixed(1)}%</div>` : ""))}
      ${kpi("Cuota justa", pJoint ? num(1 / pJoint, 2) : "–")}
      ${kpi("Valor esperado", ev == null ? "–" : sgn(ev) + `<div class="sub">por cada euro apostado</div>`)}
    </div>
    ${pJoint ? `<p>Cuota mínima para que tenga valor (+5%): <b>${num(1.05 / pJoint, 2)}</b>. Si la casa da menos, no compensa.</p>` : ""}
    ${verdict}${stake}`;
}

function calcSave() { try { localStorage.setItem("calc", JSON.stringify(S.calc)); } catch { /* sin almacenamiento */ } }
function renderCalc() {
  const el = document.getElementById("combinada");
  const ms = (S.data.upcoming?.matches || []).filter((m) => !S.league || m.league === S.league);
  S.calc.legs = S.calc.legs.filter((l) => calcMatch(l.key) && CALC_MARKETS[l.market]);   // fuera los partidos ya empezados
  if (!ms.length && !S.calc.legs.length) { el.innerHTML = `<div class="empty">No hay partidos próximos con pronóstico.</div>`; return; }
  const f = S.calc.form;
  if (!ms.some((m) => m.key === f.key)) f.key = ms[0]?.key || "";
  const mk = CALC_MARKETS[f.market];
  let pickOpts;
  if (mk.opts) { pickOpts = mk.opts; if (!mk.opts.some(([k]) => k === f.pick)) f.pick = mk.opts[0][0]; }
  else {
    pickOpts = [];
    for (let x = mk.lines[0]; x <= mk.lines[1]; x++) pickOpts.push([`mas|${x}`, `Más de ${fmtLine(x)}`], [`menos|${x}`, `Menos de ${fmtLine(x)}`]);
    if (!pickOpts.some(([k]) => k === f.pick)) f.pick = pickOpts[Math.min(pickOpts.length - 1, 2 * Math.floor((mk.lines[1] - mk.lines[0]) / 2))][0];
  }
  const legs = S.calc.legs.map((l) => ({ ...l, m: calcMatch(l.key) })).map((l) => ({ ...l, p: legProb(l.m, l) }));
  const byMatch = {};
  for (const l of legs) (byMatch[l.key] ||= []).push(l);
  let pJoint = legs.length ? 1 : null, pIndep = legs.length ? 1 : null, anyCorr = false, noCorr = false;
  for (const [k, ls] of Object.entries(byMatch)) {
    const r = jointProb(calcMatch(k), ls);
    pJoint *= r.p; pIndep *= ls.reduce((a, l) => a * l.p, 1);
    if (ls.length > 1) { anyCorr ||= r.corr; noCorr ||= !r.corr; }
  }
  const matchOpts = ms.map((m) => `<option value="${esc(m.key)}" ${m.key === f.key ? "selected" : ""}>${esc(m.home)} - ${esc(m.away)} · ${fmtDT(m.kickoff)}</option>`).join("");
  el.innerHTML = `<h2>Calculadora de combinadas</h2>
    <p class="muted">"Sugerir combinada segura" elige, en cada mercado del partido, la línea de "más de" que paga más sin bajar del ${SAFE_TARGET * 100}% de probabilidad
      (por ejemplo, más de 7,5 córners en vez de más de 9,5) y las junta mientras la combinada siga por encima del ${SAFE_MIN_JOINT * 100}%. Puedes quitar o cambiar las que quieras.</p>
    <p class="muted">Añade las selecciones de tu combinada y la cuota que te da la casa. La app calcula la probabilidad de que salgan todas,
      teniendo en cuenta que las del mismo partido van relacionadas, y te dice si la cuota merece la pena.</p>
    <div class="card calcform">
      <select id="c-match">${matchOpts}</select>
      <div class="repfilters">
        <select id="c-market">${Object.entries(CALC_MARKETS).map(([k, v]) => `<option value="${k}" ${k === f.market ? "selected" : ""}>${esc(mkLabel(v, calcMatch(f.key) || { home: "local", away: "visitante" }))}</option>`).join("")}</select>
        <select id="c-pick">${pickOpts.map(([k, l]) => `<option value="${k}" ${k === f.pick ? "selected" : ""}>${l}</option>`).join("")}</select>
      </div>
      <div class="repfilters"><button id="c-add" class="btn">Añadir selección</button><button id="c-safe" class="btn ghost">Sugerir combinada segura</button></div>
      <select id="c-saves"><option value="total" ${S.calc.savesMode !== "gk" ? "selected" : ""}>Sugerencia con paradas de los dos porteros juntas</option>
        <option value="gk" ${S.calc.savesMode === "gk" ? "selected" : ""}>Sugerencia con paradas de cada portero (como Bet365)</option></select>
      <details><summary>Líneas que ofrece tu casa</summary>
        <p class="muted">La sugerencia solo usa las líneas de "más de" que escribas para cada mercado, separadas por espacios (por ejemplo, "20,5 22,5 24,5").
          Déjalo vacío si tu casa ofrece cualquier línea, o escribe "no" si no ofrece ese mercado. "Más de 2" en la casa es la línea 2,5.</p>
        <table>${SUGGEST_MARKETS.map((k) => `<tr><td>${esc(mkLabel(CALC_MARKETS[k], calcMatch(f.key) || { home: "local", away: "visitante" }))}</td>
          <td><input class="c-lines" data-k="${k}" value="${esc(lineText(k))}" placeholder="Cualquiera"></td></tr>`).join("")}</table>
        <button id="c-lines-reset" class="btn ghost">Volver a las de Bet365</button>
      </details>
    </div>
    ${calcMatch(f.key) ? minOddsTable(calcMatch(f.key)) : ""}
    ${legs.length ? `<table class="picks"><tr><th>Selección</th><th class="n">Prob. app</th><th></th></tr>
      ${legs.map((l, i) => `<tr><td>${esc(l.m.home)} - ${esc(l.m.away)}<div class="sub">${esc(legText(l, l.m))}</div></td><td class="n">${l.p == null ? "–" : pct(l.p)}</td>
        <td class="n"><button class="btn-x" data-i="${i}" aria-label="Quitar">✕</button></td></tr>`).join("")}</table>
      <div class="repfilters"><label class="fld">Cuota total de la casa<input id="c-odds" inputmode="decimal" placeholder="p. ej. 3,15" value="${esc(S.calc.odds || "")}"></label><button id="c-clear" class="btn ghost">Vaciar</button></div>
      <div class="repfilters"><label class="fld">Tu bank en €<input id="c-bank" inputmode="decimal" placeholder="p. ej. 20" value="${esc(S.calc.bank || "")}"></label><span></span></div>
      <div id="c-res">${calcResult(pJoint, pIndep, legs.length, Object.keys(byMatch).length < legs.length)}</div>
      <details><summary>Cómo se calcula la apuesta sugerida</summary><p class="muted">Se usa el criterio de Kelly, que dice qué parte del bank
        apostar para hacerlo crecer lo más rápido posible según la ventaja que tengas (probabilidad × cuota − 1) y la cuota. Como las probabilidades
        del modelo tienen margen de error, se apuesta solo un cuarto de lo que dice Kelly y nunca más del 5% en una simple, del 2% en una combinada
        de 2-3 selecciones ni del 1% con 4 o más. Calcula siempre sobre el bank que tengas en ese momento: si baja, las apuestas bajan solas, y así
        varias fallidas seguidas no lo hunden (con un 2% por apuesta, 5 fallos seguidos dejan el bank en un 90%). Si no hay valor, no se apuesta.</p></details>
      <p class="muted">Cada selección usa la misma probabilidad que la ficha del partido. La relación entre selecciones del mismo partido (por ejemplo, más tiros a puerta suele traer más paradas y más goles) se mide en el backtest comparando lo que pasó con lo que se esperaba.
      ${noCorr ? "<b>Todavía no hay relaciones medidas: se calcula como si fueran independientes.</b>" : ""}
      Son estimaciones: con un margen de error de unos puntos, un valor de ±5% es casi un empate. Las casas cobran margen en cada selección, por eso las combinadas largas casi nunca tienen valor. Esto son probabilidades, no consejos de apuesta.</p>`
      : `<p class="muted">Todavía no hay selecciones.</p>`}`;

  const rerender = () => { calcSave(); renderCalc(); };
  document.getElementById("c-match")?.addEventListener("change", (e) => { f.key = e.target.value; rerender(); });
  document.getElementById("c-market").addEventListener("change", (e) => { f.market = e.target.value; f.pick = ""; rerender(); });
  document.getElementById("c-pick").addEventListener("change", (e) => { f.pick = e.target.value; calcSave(); });
  document.getElementById("c-add").addEventListener("click", () => {
    if (!f.key) return;
    const [pick, line] = f.pick.includes("|") ? f.pick.split("|") : [f.pick, null];
    S.calc.legs.push({ key: f.key, market: f.market, pick, line: line == null ? null : parseFloat(line) });
    rerender();
  });
  el.querySelectorAll(".c-lines").forEach((inp) => inp.addEventListener("change", (e) => {
    S.calc.lines = { ...(S.calc.lines || {}), [inp.dataset.k]: e.target.value }; calcSave();
  }));
  document.getElementById("c-lines-reset")?.addEventListener("click", () => { S.calc.lines = {}; calcSave(); renderCalc(); });
  document.getElementById("c-saves").addEventListener("change", (e) => { S.calc.savesMode = e.target.value; calcSave(); });
  document.getElementById("c-safe").addEventListener("click", () => {
    const m = calcMatch(f.key);
    if (!m) return;
    S.calc.legs = suggestCombo(m); S.calc.odds = ""; S.calc.suggested = true;
    rerender();
  });
  if (calcMatch(f.key)) {
    const m0 = calcMatch(f.key), rowsLegs = [];
    for (const [market, mk] of Object.entries(CALC_MARKETS)) {
      const opts = mk.opts ? mk.opts.map(([k]) => ({ pick: k, line: null }))
        : Array.from({ length: mk.lines[1] - mk.lines[0] + 1 }, (_, i) => mk.lines[0] + i).flatMap((x) => [{ pick: "mas", line: x }, { pick: "menos", line: x }]);
      for (const o of opts) { const l = { key: m0.key, market, ...o }, p = legProb(m0, l); if (p != null && p >= 0.5 && p <= 0.9) rowsLegs.push(l); }
    }
    el.querySelectorAll(".c-addrow").forEach((tr) => tr.addEventListener("click", () => { S.calc.legs.push(rowsLegs[+tr.dataset.i]); rerender(); }));
  }
  el.querySelectorAll(".btn-x").forEach((b) => b.addEventListener("click", () => { S.calc.legs.splice(+b.dataset.i, 1); rerender(); }));
  document.getElementById("c-clear")?.addEventListener("click", () => { S.calc.legs = []; S.calc.odds = ""; rerender(); });
  const refresh = () => { calcSave(); const r = document.getElementById("c-res");
    if (r) r.innerHTML = calcResult(pJoint, pIndep, legs.length, Object.keys(byMatch).length < legs.length); };
  document.getElementById("c-bank")?.addEventListener("input", (e) => { S.calc.bank = e.target.value; refresh(); });
  document.getElementById("c-odds")?.addEventListener("input", (e) => { S.calc.odds = e.target.value; refresh(); });
}

function renderAll() { renderUpcoming(); renderResults(); renderReport(); renderCalc(); renderMetrics(); }

async function main() {
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === b.dataset.tab));
  }));
  const [upcoming, history, metrics, status, strength] = await Promise.all(["upcoming", "history", "metrics", "status", "strength"].map(load));
  S.data = { upcoming, history, metrics, status, strength };
  const sel = document.getElementById("league");
  for (const [code, l] of Object.entries(upcoming?.leagues || {})) {
    sel.insertAdjacentHTML("beforeend", `<option value="${code}">${l.flag} ${l.name}</option>`);
  }
  sel.addEventListener("change", () => { S.league = sel.value; renderAll(); });
  if (status?.last_run) document.getElementById("updated").textContent = `Actualizado ${fmtDT(status.last_run)}`;
  renderAlerts(status);
  renderAll();
  checkVersion();
}

// El navegador guarda index.html hasta 10 minutos: si hay una versión nueva publicada, se ofrece recargar
async function checkVersion() {
  const v = await load("../version");
  if (!v || !v.version || v.version === APP_VERSION) return;
  const el = document.getElementById("alerts");
  el.insertAdjacentHTML("afterbegin", `<div class="alert" id="newver" style="cursor:pointer"><b>Hay una versión nueva de la app.</b> Pulsa aquí para actualizar.</div>`);
  document.getElementById("newver").addEventListener("click", () => { location.href = location.pathname + "?v=" + v.version; });
}
main();
