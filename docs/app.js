"use strict";
const APP_VERSION = "20261229a";   // igual que ?v= en index.html y que version.json
const S = { data: {}, league: "", rep: { sel: "last", market: "" } };
const pct = (p) => (p == null ? "–" : Math.round(p * 100) + "%");
// 1, X y 2 en enteros que siempre suman 100: se redondea hacia abajo y los puntos que faltan van a los mayores restos
function pct1x2(g) {
  const ps = [g.p_home, g.p_draw, g.p_away], total = ps.reduce((s, p) => s + p, 0);
  if (ps.some((p) => p == null) || !(total > 0)) return ps.map(pct);
  const exact = ps.map((p) => (100 * p) / total), out = exact.map(Math.floor);
  const rest = [0, 1, 2].sort((a, b) => (exact[b] - out[b]) - (exact[a] - out[a]));
  for (let i = 0, left = 100 - out[0] - out[1] - out[2]; i < left; i++) out[rest[i]]++;
  return out.map((n) => n + "%");
}
const pctNo = (p) => (p == null ? "–" : 100 - Math.round(p * 100) + "%");   // el "no" de un sí/no: suma 100 con pct(p)
const num = (x, d = 1) => (x == null ? "–" : Number(x).toFixed(d));
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const tz = "Europe/Madrid";
const fmtDay = (iso) => new Date(iso).toLocaleDateString("es-ES", { weekday: "long", day: "numeric", month: "long", timeZone: tz });
// 00:00 UTC exactas = la liga aún no ha fijado la hora
const fmtTime = (iso) => iso.endsWith("T00:00:00Z") ? "Hora por confirmar" : new Date(iso).toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit", timeZone: tz });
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
const REF_WHEN = { SP1: "la RFEF lo publica el jueves o el viernes", E0: "suele salir alrededor de un día antes",
  I1: "se conoce el mismo día del partido" };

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
  let ref = p.referee_name ? `Árbitro: ${esc(p.referee_name)}` : m.league === "D1" ? "Tarjetas sin tener en cuenta al árbitro" : `Árbitro pendiente${REF_WHEN[m.league] ? " (" + REF_WHEN[m.league] + ")" : ""}`;
  if (p.referee_name && k && k.referee_avg != null) ref += ` · media ${num(k.referee_avg)} tarjetas (liga ${num(k.league_avg)})`;
  if (ab) {
    const nh = ab.home.filter((x) => x.chance < 75).length, na = ab.away.filter((x) => x.chance < 75).length;
    if (nh || na) tags.push(`Bajas/dudas: local ${nh} · visitante ${na}`);
  }
  const absList = (arr) => arr.length ? arr.map((x) => `<tr><td>${esc(x.player)} <span class="muted">${esc(x.position)}</span></td><td>${esc(x.status)}${x.chance ? " (" + x.chance + "%)" : ""}</td><td class="n">${pct(x.share)}</td></tr>`).join("") : `<tr><td class="muted">Sin bajas conocidas</td></tr>`;
  const perTeam = (o) => o ? ` (local ${num(o.mean_home)} · visitante ${num(o.mean_away)})` : "";
  const top = (g.top_scores || []).map((s) => `<tr><td>${s.score}</td><td class="n">${pct(s.p)}</td></tr>`).join("");
  const lines = (obj, ls) => ls.filter((l) => obj && obj["over_" + l] != null)
    .map((l) => `<tr><td>Más de ${l}</td><td class="n">${pct(obj["over_" + l])}</td><td class="n">${pctNo(obj["over_" + l])}</td></tr>`).join("");
  const vals = (m.odds || []).filter((o) => o.value);
  const [p1, pX, p2] = pct1x2(g);
  return `<div class="card" id="m-${esc(m.key)}">
    <div class="row"><div class="teams">${esc(m.home)} <span class="vs">vs</span> ${esc(m.away)}</div>
      <span class="badge ${conf.level || ""}">Confianza ${conf.level || "–"}</span></div>
    <div class="muted">${fmtTime(m.kickoff)} · ${leagueName(m.league)}${m.matchday ? " · J" + m.matchday : ""}</div>
    <div class="bar">
      <div class="h" style="flex:${g.p_home}">${p1}</div>
      <div class="d" style="flex:${g.p_draw}">${pX}</div>
      <div class="a" style="flex:${g.p_away}">${p2}</div>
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
      ${m.league === "I1" ? `<p class="muted">En la Serie A, el más/menos 2,5 goles y el ambos marcan apenas mejoran la media de la liga en el backtest: tómalos con cautela.</p>` : ""}
      ${fh ? `<h3>Goles en la 1ª parte${perTeam(fh)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(fh, ["0.5", "1.5", "2.5"])}</table>` : ""}
      ${sh ? `<h3>Remates${perTeam(sh)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(sh, ["18.5", "20.5", "22.5", "24.5", "26.5"])}</table>` : ""}
      ${st ? `<h3>Remates a puerta${perTeam(st)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(st, ["6.5", "7.5", "8.5", "9.5", "10.5"])}</table>` : ""}
      ${sv ? `<h3>Paradas provocadas al portero rival${perTeam(sv)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(sv, ["3.5", "4.5", "5.5", "6.5", "7.5"])}</table>` : ""}
      ${c ? `<h3>Córners (local ${num(c.mean_home)} · visitante ${num(c.mean_away)})</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(c, ["7.5", "8.5", "9.5", "10.5", "11.5"])}</table>` : ""}
      ${c && (m.league === "E0" || m.league === "D1") ? `<p class="muted">En ${m.league === "E0" ? "la Premier" : "la Bundesliga"}, los córners del modelo apenas mejoran la media de la liga en el backtest: tómalos con cautela.</p>` : ""}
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

// Sin conexión o descarga fallida: decirlo, en vez de dar a entender que no hay partidos
const noData = () => `<div class="empty">No se han podido cargar los datos. Comprueba la conexión.<br><br><button class="btn" onclick="refresh(true)">Reintentar</button></div>`;

function renderUpcoming() {
  const el = document.getElementById("proximos");
  const ms = (S.data.upcoming?.matches || []).filter((m) => !S.league || m.league === S.league);
  if (!S.data.upcoming) { el.innerHTML = noData(); return; }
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
  if (!S.data.history) { el.innerHTML = noData(); return; }
  if (!ms.length) { el.innerHTML = `<div class="empty">Aún no hay partidos jugados con pronóstico guardado. Aparecerán aquí tras la primera jornada.</div>`; return; }
  el.innerHTML = ms.map((m) => {
    const r = m.result, p = m.prediction, me = m.metrics, g = p.goals;
    const corners = r.hc != null ? r.hc + r.ac : null, cards = r.hk != null ? r.hk + r.ak : null;
    return `<div class="card">
      <div class="row"><div class="teams">${esc(m.home)} <span class="result">${r.hg}-${r.ag}</span> ${esc(m.away)}</div>
        <span class="muted">${fmtDT(m.kickoff)}</span></div>
      <table>
        <tr><td>1X2 (pronóstico ${me.pick}: ${pct1x2(g)["1X2".indexOf(me.pick)]})</td><td class="n">${me.outcome} ${mark(me.hit_1x2)}</td></tr>
        ${p.expected_score ? `<tr><td>Resultado esperado ${p.expected_score.score}</td><td class="n">${mark(me.hit_score_pick ?? p.expected_score.score === `${r.hg}-${r.ag}`)}</td></tr>` : ""}
        <tr><td>Marcador más probable ${p.top_score}</td><td class="n">${mark(me.hit_score)}</td></tr>
        <tr><td>Más de 2,5 (${pct(g["over_2.5"])})</td><td class="n">${r.hg + r.ag} goles ${mark(me.hit_o25)}</td></tr>
        <tr><td>Ambos marcan (${pct(g.btts)})</td><td class="n">${mark(me.hit_btts)}</td></tr>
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
        <tr><td>1 / X / 2</td><td class="n">${pct1x2(m.first.prediction.goals).join(" / ")}</td><td class="n">${pct1x2(g).join(" / ")}</td></tr>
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
  if (!S.data.metrics) { el.innerHTML = noData(); return; }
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
  const add = (market, pick, prob, hit, real, txt = pct(prob)) => out.push({ m, market, pick, p: prob, hit, real, txt,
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
    add("1X2", ["1 (" + m.home + ")", "X (empate)", "2 (" + m.away + ")"][i], ps[i], i === real, `${r.hg}-${r.ag}`, pct1x2(g)[i]);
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
    <td>${showMarket ? `<span class="muted">${esc(x.market)}:</span> ` : ""}${esc(x.pick)}</td><td class="n">${x.txt}</td>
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
  if (!S.data.history) { el.innerHTML = noData(); return; }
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

function renderAll() { renderUpcoming(); renderResults(); renderReport(); renderMetrics(); }

async function main() {
  document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => {
    document.querySelectorAll("#tabs button").forEach((x) => x.classList.toggle("active", x === b));
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === b.dataset.tab));
  }));
  document.getElementById("league").addEventListener("change", (e) => { S.league = e.target.value; renderAll(); });
  await refresh(true);
  // En el móvil la app se queda abierta en segundo plano: al volver a ella se piden los datos otra vez
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && Date.now() - S.loadedAt > 5 * 60e3) refresh();
  });
}

const FILES = ["upcoming", "history", "metrics", "status", "strength"];
async function refresh(force) {
  S.loadedAt = Date.now();
  const got = await Promise.all(FILES.map(load));
  const before = S.data.status?.last_run;
  FILES.forEach((f, i) => { if (got[i]) S.data[f] = got[i]; });   // si una descarga falla, se queda lo que había
  if (got.some((x) => !x)) S.loadedAt = 0;
  const { upcoming, status } = S.data, sel = document.getElementById("league");
  for (const [code, l] of Object.entries(upcoming?.leagues || {})) {
    if (![...sel.options].some((o) => o.value === code)) sel.insertAdjacentHTML("beforeend", `<option value="${code}">${l.flag} ${l.name}</option>`);
  }
  if (status?.last_run) document.getElementById("updated").textContent = `Actualizado ${fmtDT(status.last_run)}`;
  renderAlerts(status);
  if (force || status?.last_run !== before) renderAll();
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
