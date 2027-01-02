"use strict";
const APP_VERSION = "20270102a";   // igual que ?v= en index.html y que version.json
const S = { data: {}, league: "", rep: { sel: "all", market: "", src: "live", sort: "adv", min: "" } };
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

// Mercados que en el backtest casi no mejoran la media de la liga
const CORNERS_WEAK = { E0: "la Premier", D1: "la Bundesliga", F1: "la Ligue 1" };
const GOALS_WEAK = { I1: "la Serie A, el pronóstico de más/menos 2,5 goles y de ambos marcan", P1: "la liga portuguesa, el pronóstico de ambos marcan" };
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
// Ligas en las que el árbitro no entra en las tarjetas (config.py, "referee": False); si se sabe, solo se muestra
const NO_REF = new Set(["D1", "F1", "P1"]);
const REF_WHEN = { SP1: "la RFEF lo publica el jueves o el viernes", E0: "suele salir alrededor de un día antes",
  I1: "suele salir uno o dos días antes" };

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
  let ref = NO_REF.has(m.league) ? (m.referee ? `Árbitro: ${esc(m.referee)} · no cambia las tarjetas` : "Tarjetas sin tener en cuenta al árbitro") : p.referee_name ? `Árbitro: ${esc(p.referee_name)}` : `Árbitro pendiente${REF_WHEN[m.league] ? " (" + REF_WHEN[m.league] + ")" : ""}`;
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
    ${goodPicks(m)}
    ${vals.length ? `<div class="vchips">${vals.map((o) => `<span class="vchip">${esc(o.label)} @ ${num(o.best, 2)} · valor ${sgn(o.edge)}</span>`).join("")}</div>` : ""}
    <div class="tags"><span class="tag">${ref}</span>${tags.map((t) => `<span class="tag">${t}</span>`).join("")}</div>
    <details><summary>Más detalle</summary>
      ${oddsTable(m)}
      ${recentTable(m)}
      <h3>Marcadores</h3><table>${top}</table>
      <h3>Goles</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(g, ["0.5", "1.5", "2.5", "3.5", "4.5"])}</table>
      ${GOALS_WEAK[m.league] ? `<p class="muted">En ${GOALS_WEAK[m.league]} apenas mejora la media de la liga en el backtest: tómalo con cautela.</p>` : ""}
      ${fh ? `<h3>Goles en la 1ª parte${perTeam(fh)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(fh, ["0.5", "1.5", "2.5"])}</table>` : ""}
      ${sh ? `<h3>Remates${perTeam(sh)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(sh, ["18.5", "20.5", "22.5", "24.5", "26.5"])}</table>` : ""}
      ${st ? `<h3>Remates a puerta${perTeam(st)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(st, ["6.5", "7.5", "8.5", "9.5", "10.5"])}</table>` : ""}
      ${sv ? `<h3>Paradas provocadas al portero rival${perTeam(sv)}</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(sv, ["3.5", "4.5", "5.5", "6.5", "7.5"])}</table>` : ""}
      ${c ? `<h3>Córners (local ${num(c.mean_home)} · visitante ${num(c.mean_away)})</h3><table><tr><th></th><th class="n">Más</th><th class="n">Menos</th></tr>${lines(c, ["7.5", "8.5", "9.5", "10.5", "11.5"])}</table>` : ""}
      ${c && CORNERS_WEAK[m.league] ? `<p class="muted">En ${CORNERS_WEAK[m.league]}, los córners del modelo apenas mejoran la media de la liga en el backtest: tómalos con cautela.</p>` : ""}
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

// Mercados en los que la simulación de temporadas pasadas de esa liga gana a decir siempre lo mismo (verdict: "good")
function goodMarkets(league) {
  const rows = S.data.metrics?.backtest?.leagues?.[league]?.markets || [];
  return new Map(rows.filter((r) => verdict(r)[0] === "good" && familyOf(r.label) !== "Marcador exacto").map((r) => [r.label, r]));
}
function goodPicks(m) {
  const good = goodMarkets(m.league);
  const ps = picksOf(m).filter((x) => good.has(x.key)).sort((a, b) => b.p - a.p);
  if (!ps.length) return "";
  const txt = (x) => x.key === "1X2" ? `Gana ${x.pick.startsWith("1") ? esc(m.home) : x.pick.startsWith("2") ? esc(m.away) : "nadie (empate)"}`
    : /^Más\/menos/.test(x.key) ? esc(x.key.replace("Más/menos", x.pick.split(" ")[0] + " de")) : `${esc(x.key)}: ${esc(x.pick.split(": ").pop())}`;
  return `<div class="goodbox"><div class="l">★ Donde la app aporta en esta liga</div>
    <div class="vchips">${ps.map((x) => `<span class="vchip${x.p < 0.6 ? " soft" : ""}">${txt(x)} · ${x.txt}</span>`).join("")}</div></div>`;
}
function goodLegend(ms) {
  const codes = [...new Set(ms.map((m) => m.league))], withData = codes.filter((c) => goodMarkets(c).size);
  if (!withData.length) return "";
  return lazyDetails("★ Qué significa «donde la app aporta»", () => `<p>Son los mercados en los que, simulando temporadas pasadas de esa liga, la app acertó más que diciendo siempre lo mismo, y por más de lo que explicaría la suerte. El porcentaje es la probabilidad que da la app en ese partido; en gris, los que no llegan al 60%.</p>
    <p><b>No quiere decir que sea rentable apostar</b>: no se ha comparado con las cuotas. Un 55% sigue fallando casi la mitad de las veces.</p>
    ${withData.map((c) => { const g = [...goodMarkets(c).values()]; return `<p><b>${leagueName(c)}</b> (${g[0].n} partidos simulados): ${g.map((r) => `${esc(r.label.replace("Más/menos ", "más/menos "))} (acierta ${hitPct(r.hits, r.n)}, siempre igual ${hitPct(r.base, r.n)})`).join("; ")}.</p>`; }).join("")}
    ${codes.includes("CL") ? `<p class="muted">En la Champions no se marca nada: no hay simulación.</p>` : ""}`);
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
  let html = (S.data.upcoming?.value_rules ? valueSection() : "") + goodLegend(ms), day = "";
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
  const old = ms.filter((m) => m.compact).length;
  el.innerHTML = ms.filter((m) => !m.compact).map((m) => {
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
      ${lazyDetails(`Todos los mercados: ${tallyTxt(tally(picksOf(m)))}`, () => matchPicks(picksOf(m)), "")}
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
  }).join("") + (old ? `<p class="muted">Los ${old} partidos anteriores están en el Informe, por jornadas.</p>` : "");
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
  html += rounds.length ? `<div class="scroll"><table>${yardHead}${rounds.map((r) => yardRow(`${leagueName(r.league)} ${typeof r.round === "number" ? "J" + r.round : esc(STAGES[r.round] || r.round)}`, r)).join("")}</table></div>`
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

// Mercados con varias líneas. Los nombres y las reglas coinciden con all_picks (pronosticador/drift.py).
const LINES = [
  { market: "1ª parte", sec: "first_half", unit: "goles en la 1ª parte", lines: [0.5, 1.5, 2.5], real: (r) => [r.hthg, r.htag] },
  { market: "Remates", sec: "shots", unit: "remates", lines: [18.5, 20.5, 22.5, 24.5, 26.5], real: (r) => [r.hs, r.as_] },
  { market: "Remates a puerta", sec: "sot", unit: "remates a puerta", lines: [6.5, 7.5, 8.5, 9.5, 10.5], real: (r) => [r.hst, r.ast] },
  { market: "Paradas", sec: "saves", unit: "paradas", lines: [3.5, 4.5, 5.5, 6.5, 7.5],
    real: (r) => (r.hst == null || r.ast == null ? [null, null] : [Math.max(r.hst - r.hg, 0), Math.max(r.ast - r.ag, 0)]) },
  { market: "Córners", sec: "corners", unit: "córners", lines: [7.5, 8.5, 9.5, 10.5, 11.5], real: (r) => [r.hc, r.ac] },
  { market: "Tarjetas", sec: "cards", unit: "tarjetas", lines: [2.5, 3.5, 4.5, 5.5, 6.5], real: (r) => [r.hk, r.ak] },
];
const NOT_PROV = ["1X2", "Goles", "Ambos marcan", "Portería a cero", "Marcador exacto"];
// Líneas principales: el informe da también el acierto solo con ellas, porque las demás dicen casi lo mismo en el mismo partido
const MAIN = { "Goles": [1.5, 2.5, 3.5], "1ª parte": [0.5, 1.5], "Remates": [24.5], "Remates a puerta": [8.5], "Paradas": [5.5],
  "Córners": [9.5], "Tarjetas": [4.5], "Marcador exacto": [] };
const total2 = ([a, b]) => (a == null || b == null ? null : a + b);
const comma = (x) => String(x).replace(".", ",");

// Convierte un partido jugado en la lista de pronósticos evaluables (lo que la app daba como más probable en cada mercado).
// Con un partido por jugar da los mismos pronósticos, sin acierto (hit = null).
// key = nombre completo del mercado, con su línea; out = lo que pasó, para comparar con "decir siempre lo mismo".
function picksOf(m) {
  if (m._picks) return m._picks;
  const r = m.result || {}, p = m.prediction || {}, g = p.goals || {}, out = [], played = r.hg != null && r.ag != null;
  const add = (market, key, pick, prob, hit, real, res, txt = pct(prob), line = null) => out.push({ m, market, key, main: !MAIN[market] || MAIN[market].includes(line), pick, p: prob, hit, real, out: res, txt,
    prov: m.provisional && !NOT_PROV.includes(market) && hit != null });
  const ou = (market, unit, line, over, total) => {
    if (over == null) return;
    const isOver = over >= 0.5, was = total == null ? null : total > line;
    add(market, `Más/menos ${comma(line)} ${unit}`, `${isOver ? "Más" : "Menos"} de ${comma(line)}`, isOver ? over : 1 - over,
      was == null ? null : was === isOver, total == null ? "pendiente" : String(total), was, undefined, line);
  };
  const yesNo = (market, key, prob, was, yesTxt, noTxt) => {
    if (prob == null) return;
    const yes = prob >= 0.5;
    add(market, key, yes ? yesTxt : noTxt, yes ? prob : 1 - prob, was == null ? null : was === yes, was == null ? "pendiente" : was ? "Sí" : "No", was);
  };
  const score = `${r.hg}-${r.ag}`;
  if (g.p_home != null) {
    const ps = [g.p_home, g.p_draw, g.p_away], i = ps.indexOf(Math.max(...ps));
    const real = r.hg > r.ag ? 0 : r.hg === r.ag ? 1 : 2;
    add("1X2", "1X2", ["1 (" + m.home + ")", "X (empate)", "2 (" + m.away + ")"][i], ps[i], played ? i === real : null, played ? score : "pendiente", real, pct1x2(g)[i]);
  }
  for (const line of [0.5, 1.5, 2.5, 3.5, 4.5]) ou("Goles", "goles", line, g["over_" + line], total2([r.hg, r.ag]));
  yesNo("Ambos marcan", "Ambos marcan", g.btts, played ? r.hg > 0 && r.ag > 0 : null, "Sí", "No");
  yesNo("Portería a cero", "Portería a cero del local", g.home_cs, played ? r.ag === 0 : null, `${m.home}: sí`, `${m.home}: no`);
  yesNo("Portería a cero", "Portería a cero del visitante", g.away_cs, played ? r.hg === 0 : null, `${m.away}: sí`, `${m.away}: no`);
  for (const c of LINES) for (const line of c.lines) ou(c.market, c.unit, line, (p[c.sec] || {})["over_" + line], total2(c.real(r)));
  const reds = total2([r.hr, r.ar]);
  yesNo("Expulsión", "Expulsión", p.red?.p_any, reds == null ? null : reds > 0, "Habrá expulsión", "Sin expulsiones");
  if (played && p.top_scores?.length) {
    for (const [key, s] of [["Resultado esperado", expectedScore(g, p.top_scores)], ["Marcador más probable", p.top_scores[0]]]) {
      add("Marcador exacto", key, `${key}: ${s.score}`, s.p, s.score === score, score, score);
    }
  }
  Object.defineProperty(m, "_picks", { value: out });
  return out;
}

// Eliminatorias de la Champions: la ronda va al final de la clave del partido y se agrupa por ella, no por jornada
const STAGES = { PLAYOFFS: "Playoff", KNOCKOUT_ROUND_PLAY_OFFS: "Playoff", LAST_16: "Octavos", QUARTER_FINALS: "Cuartos",
  SEMI_FINALS: "Semifinales", FINAL: "Final" };
function roundOf(m) {
  const season = m.key.split("-")[1], st = m.league === "CL" ? Object.keys(STAGES).find((s) => m.key.endsWith("-" + s)) : null;
  if (!st && m.matchday == null) return null;
  return { id: `${m.league}|${season}|${st || m.matchday}`, league: m.league, name: st ? STAGES[st] : `Jornada ${m.matchday}` };
}

function roundsOf(ms) {
  const rs = new Map();
  for (const m of ms) {
    const r = roundOf(m);
    if (!r) continue;
    if (!rs.has(r.id)) rs.set(r.id, { ...r, first: m.kickoff, last: m.kickoff, ms: [] });
    const x = rs.get(r.id);
    x.ms.push(m);
    if (m.kickoff > x.last) x.last = m.kickoff;
    if (m.kickoff < x.first) x.first = m.kickoff;
  }
  // Se ordenan por el partido central: uno aplazado meses no convierte una jornada vieja en la última
  for (const x of rs.values()) x.mid = x.ms.map((m) => m.kickoff).sort()[Math.floor((x.ms.length - 1) / 2)];
  return [...rs.values()].sort((a, b) => b.mid.localeCompare(a.mid));
}

function reportMatches(sel, ms) {
  if (sel === "all") return ms;
  const rounds = roundsOf(ms);
  if (sel !== "last") return rounds.find((r) => r.id === sel)?.ms || [];
  const seen = new Set();
  return rounds.filter((r) => !seen.has(r.league) && seen.add(r.league)).flatMap((r) => r.ms);
}

// Desplegables que se rellenan al abrirlos: con todos los mercados, dibujarlo todo de golpe haría lento el móvil
const LAZY = new Map();
let lazyId = 0;
function lazyDetails(summary, body, cls = "grp") {
  const id = "z" + ++lazyId;
  LAZY.set(id, body);
  return `<details class="${cls}" data-lazy="${id}"><summary>${summary}</summary></details>`;
}
document.addEventListener("toggle", (e) => {
  const id = e.target.dataset?.lazy;
  if (!id || !e.target.open || !LAZY.has(id)) return;
  e.target.insertAdjacentHTML("beforeend", LAZY.get(id)());
  LAZY.delete(id);
}, true);

const tally = (ps) => {
  const done = ps.filter((x) => x.hit != null), h = done.filter((x) => x.hit).length;
  return { n: done.length, h, wait: ps.length - done.length, exp: done.length ? done.reduce((s, x) => s + x.p, 0) / done.length : null };
};
const tallyTxt = (t) => t.n ? `<span class="ok">${t.h} ✓</span> <span class="bad">${t.n - t.h} ✗</span> · <b>${hitPct(t.h, t.n)}</b>${t.wait ? ` · ${t.wait} pendientes` : ""}` : `pendiente de datos`;

// Todos los mercados de un partido: qué dijo la app, con qué probabilidad, qué pasó y si acertó
function matchPicks(ps) {
  let html = "", cur = "";
  for (const x of ps) {
    if (x.market !== cur) {
      cur = x.market;
      const c = LINES.find((l) => l.market === cur), mean = c && x.m.prediction[c.sec]?.mean;
      const real = c || cur === "Goles" ? x.real : null;
      html += `<tr class="fam"><th colspan="3">${esc(cur)}${real != null ? ` <span class="muted">· ${mean != null ? `se esperaban ${comma(num(mean))}, ` : ""}hubo ${esc(real)}</span>` : ""}</th></tr>`;
    }
    html += `<tr class="${x.hit === false ? "miss" : ""}"><td>${esc(x.pick)}</td><td class="n">${x.txt}</td><td class="n">${x.hit == null ? `<span class="muted">…</span>` : mark(x.hit)}</td></tr>`;
  }
  return `<table class="picks"><tr><th>La app decía</th><th class="n">Prob.</th><th></th></tr>${html}</table>
    ${ps.some((x) => x.prov) ? `<p class="muted">Remates, córners, tarjetas y 1ª parte aún provisionales (ESPN).</p>` : ""}`;
}

const fmtShort = (iso) => new Date(iso).toLocaleDateString("es-ES", { day: "numeric", month: "short", timeZone: tz });
function roundsSection(rounds, wanted) {
  const block = (r) => {
    const ps = r.ms.flatMap(picksOf).filter(wanted), t = tally(ps);
    const left = (S.data.upcoming?.matches || []).filter((m) => roundOf(m)?.id === r.id).length;
    const days = fmtShort(r.first) === fmtShort(r.last) ? fmtShort(r.first) : `${fmtShort(r.first)} - ${fmtShort(r.last)}`;
    return lazyDetails(`<b>${leagueName(r.league)} · ${r.name}</b><div class="sub">${days} · ${r.ms.length} ${r.ms.length === 1 ? "partido" : "partidos"}${left ? ` (faltan ${left})` : ""}</div><div>${tallyTxt(t)}</div>`,
      () => r.ms.slice().sort((a, b) => a.kickoff.localeCompare(b.kickoff)).map((m) => {
        const mp = picksOf(m).filter(wanted);
        return lazyDetails(`<b>${esc(m.home)} ${m.result.hg}-${m.result.ag} ${esc(m.away)}</b><div>${tallyTxt(tally(mp))}</div>`, () => matchPicks(mp), "grp in");
      }).join(""));
  };
  const SHOW = 6, first = rounds.reduce((a, r) => (r.first < a ? r.first : a), rounds[0]?.first);
  return `<h3>Jornadas jugadas</h3>
    <p class="muted">Pulsa una jornada para ver sus partidos, y un partido para ver qué dijo la app en cada mercado y si acertó (✓) o falló (✗).</p>
    ${rounds.slice(0, SHOW).map(block).join("")}
    ${rounds.length > SHOW ? lazyDetails(`Ver ${rounds.length - SHOW} jornadas anteriores`, () => rounds.slice(SHOW).map(block).join("")) : ""}
    ${first ? `<p class="muted">Solo salen partidos cuyo pronóstico se guardó antes de empezar; el primero es del ${fmtShort(first)}. Nada está calculado después.</p>` : ""}`;
}

// ------------------------------------------------------------------ ¿en qué mercados acierta más?

const MIN_MARKET_N = 40, SURE_Z = 2.5;   // mismos umbrales que la vigilancia (drift.py)
// Igual que market_stats (drift.py): base = aciertos de decir siempre lo que más veces pasó en esa liga
const STAT_KEYS = ["n", "hits", "exp", "base", "only", "only_base"], MIN_PROBS = ["0.6", "0.7", "0.8"];
function marketStats(ms, min = 0) {
  const acc = new Map();
  for (const x of ms.flatMap(picksOf)) {
    if (x.hit == null) continue;
    const id = `${x.m.league}|${x.key}`;
    if (!acc.has(id)) acc.set(id, []);
    acc.get(id).push(x);
  }
  return [...acc.values()].map((ps) => {
    const count = new Map();
    for (const x of ps) count.set(x.out, (count.get(x.out) || 0) + 1);
    const [mode] = [...count].reduce((a, b) => (b[1] > a[1] ? b : a));
    const rs = ps.filter((x) => x.p >= min);   // "siempre igual" es la misma respuesta con cualquier seguridad mínima
    return { label: ps[0].key, n: rs.length, hits: rs.filter((x) => x.hit).length, exp: rs.reduce((s, x) => s + x.p, 0),
      base: rs.filter((x) => x.out === mode).length,
      only: rs.filter((x) => x.hit && x.out !== mode).length, only_base: rs.filter((x) => !x.hit && x.out === mode).length };
  }).filter((r) => r.n);
}
function sumMarkets(rows) {
  const by = new Map();
  for (const r of rows) {
    const t = by.get(r.label) || { label: r.label, n: 0, hits: 0, exp: 0, base: 0, only: 0, only_base: 0 };
    for (const k of STAT_KEYS) t[k] += r[k];
    by.set(r.label, t);
  }
  return [...by.values()];
}
function verdict(r) {
  if (r.n < MIN_MARKET_N) return ["few", "Pocos partidos"];
  const d = r.only + r.only_base, z = d ? (r.only - r.only_base) / Math.sqrt(d) : 0;
  if (z >= SURE_Z) return ["good", "Aporta"];
  if (z <= -SURE_Z) return ["weak", "Flojo"];
  return r.hits / r.n >= 0.7 ? ["easy", "Es fácil"] : ["same", "No destaca"];
}
const familyOf = (label) => /marcador|resultado/i.test(label) ? "Marcador exacto" : label.startsWith("Portería") ? "Portería a cero"
  : LINES.find((c) => label.endsWith(" " + c.unit))?.market || (label.endsWith(" goles") ? "Goles" : label);

// Resumen de las líneas principales con una columna por liga; las mismas cuentas que "¿En qué mercados acierta más?"
const SUMMARY = [["1X2", "Quién gana"], ["Más/menos 2,5 goles", "2,5 goles"], ["Ambos marcan", "Ambos marcan"],
  ["Más/menos 1,5 goles en la 1ª parte", "1,5 goles 1ª parte"], ["Más/menos 9,5 córners", "9,5 córners"],
  ["Más/menos 4,5 tarjetas", "4,5 tarjetas"], ["Más/menos 24,5 remates", "24,5 remates"],
  ["Más/menos 8,5 remates a puerta", "8,5 a puerta"], ["Más/menos 5,5 paradas", "5,5 paradas"], ["Expulsión", "Expulsión"]];
function summaryTables(byLeague, cell) {
  const codes = Object.keys(byLeague), out = [];
  for (let i = 0; i < codes.length; i += 3) {
    const cs = codes.slice(i, i + 3);
    const head = (c) => `<th class="n">${esc(DIVS[c] || (c === "CL" ? "Champions" : c))}<div class="sub">${Math.max(...byLeague[c].map((r) => r.n))} part.</div></th>`;
    out.push(`<table class="stats"><tr><th></th>${cs.map(head).join("")}</tr>${SUMMARY.map(([key, label]) => `<tr><td>${label}</td>${cs.map((c) => {
      const r = byLeague[c].find((x) => x.label === key);
      return `<td class="n">${r ? cell(r) : "–"}</td>`;
    }).join("")}</tr>`).join("")}</table>`);
  }
  return out.join("");
}
function summarySection(all) {
  const bt = S.data.metrics?.backtest || {}, sim = {}, real = {};
  for (const c of S.league ? [S.league] : Object.keys(bt.leagues || {})) if (bt.leagues?.[c]?.markets?.length) sim[c] = bt.leagues[c].markets;
  for (const c of Object.keys(S.data.history?.leagues || {})) { const rs = marketStats(all.filter((m) => m.league === c)); if (rs.length) real[c] = rs; }
  const simCell = (r) => { const t = hitPct(r.hits, r.n); return `${verdict(r)[0] === "good" ? `<b class="ok">★ ${t}</b>` : t}<div class="sub">${hitPct(r.base, r.n)}</div>`; };
  const realCell = (r) => `<b>${r.hits}</b> de ${r.n}<div class="sub">${hitPct(r.hits, r.n)}</div>`;
  return `<h3>Resumen por liga</h3>
    ${Object.keys(sim).length ? lazyDetails("Simulación de temporadas pasadas", () => `<p class="muted">Lo que acierta el modelo de ahora en temporadas pasadas, usando en cada partido solo datos anteriores. Debajo, en pequeño, lo que se acertaría diciendo siempre lo más habitual. ★ = la ventaja es mayor de lo que explicaría la suerte.</p>${summaryTables(sim, simCell)}`)
      : `<p class="muted">${S.league === "CL" ? "La Champions no tiene simulación de temporadas pasadas." : "La simulación de temporadas pasadas aún no está calculada."}</p>`}
    ${Object.keys(real).length ? lazyDetails("Partidos reales", () => `<p class="muted">Pronósticos guardados antes del partido y que ya se han jugado. Con menos de ${MIN_MARKET_N} partidos por liga, estos números cambian mucho.</p>${summaryTables(real, realCell)}`)
      : `<p class="muted">Aún no se ha jugado ningún partido con pronóstico guardado.</p>`}`;
}

function marketsSection(all) {
  const bt = S.data.metrics?.backtest || {}, codes = S.league ? [S.league] : Object.keys(bt.leagues || {});
  const min = S.rep.min, raw = codes.flatMap((c) => bt.leagues?.[c]?.markets || []);
  const btRows = sumMarkets(min ? raw.filter((r) => r.min?.[min]?.[0]).map((r) => ({ label: r.label, ...Object.fromEntries(STAT_KEYS.map((k, i) => [k, r.min[min][i]])) })) : raw);
  const src = raw.length ? S.rep.src : "live";
  let rows = src === "bt" ? btRows : sumMarkets(marketStats(all, +min));
  if (S.rep.market) rows = rows.filter((r) => familyOf(r.label) === S.rep.market);
  const adv = (r) => (r.hits - r.base) / r.n;
  rows.sort(S.rep.sort === "hit" ? (a, b) => b.hits / b.n - a.hits / a.n : (a, b) => adv(b) - adv(a));
  const most = Math.max(0, ...rows.map((r) => r.n)), few = src === "live" && most < MIN_MARKET_N;
  const line = (r) => {
    const [cls, txt] = verdict(r), d = Math.round(100 * adv(r));
    return `<tr><td>${esc(r.label)}<div><span class="verd ${cls}">${txt}</span></div></td><td class="n">${r.n}</td><td class="n"><b>${hitPct(r.hits, r.n)}</b></td>
      <td class="n">${hitPct(r.base, r.n)}</td><td class="n ${d > 0 ? "ok" : d < 0 ? "bad" : ""}">${d > 0 ? "+" : d < 0 ? "−" : ""}${Math.abs(d)}</td></tr>`;
  };
  const head = `<tr><th>Mercado</th><th class="n">Part.</th><th class="n">Acierto</th><th class="n">Siempre igual</th><th class="n">Ventaja</th></tr>`;
  const table = (rs) => `<table class="stats">${head}${rs.map(line).join("")}</table>`, SHOW = 12;
  return `<h3>¿En qué mercados acierta más?</h3>
    <div class="repfilters">
      <select id="rep-src"><option value="live">Partidos reales (${all.length})</option>${raw.length ? `<option value="bt" ${src === "bt" ? "selected" : ""}>Simulación de temporadas pasadas</option>` : ""}</select>
      <select id="rep-sort"><option value="adv">Primero, más ventaja</option><option value="hit" ${S.rep.sort === "hit" ? "selected" : ""}>Primero, más acierto</option></select>
    </div>
    <select id="rep-min"><option value="">Todos los pronósticos</option>${MIN_PROBS.map((t) => `<option value="${t}" ${t === min ? "selected" : ""}>Solo cuando la app daba el ${Math.round(t * 100)}% o más</option>`).join("")}</select>
    ${few && rows.length ? `<div class="alert">Todavía hay pocos partidos (${most}): estos porcentajes pueden cambiar mucho. ${raw.length ? "Para decidir en qué fijarte, mira la simulación de temporadas pasadas." : `Hacen falta al menos ${MIN_MARKET_N} por mercado para empezar a fiarse.`}</div>` : ""}
    ${src === "bt" ? `<p class="muted">Esto no son pronósticos hechos en su día: es el modelo de ahora aplicado a temporadas pasadas (${esc((bt.seasons || []).map((s) => `${s}-${String(s + 1).slice(2)}`).join(", "))}), usando en cada partido solo datos anteriores. No incluye la Champions.</p>` : ""}
    ${rows.length ? table(rows.slice(0, SHOW)) : `<p class="muted">${min ? "Ningún pronóstico llega a esa seguridad." : "Sin datos todavía."}</p>`}
    ${rows.length > SHOW ? lazyDetails(`Ver los otros ${rows.length - SHOW} mercados`, () => table(rows.slice(SHOW))) : ""}
    ${lazyDetails("Cómo leer esta tabla", () => `<p><b>Acierto</b>: de cada 100 partidos, en cuántos pasó lo que la app daba como más probable.</p>
      <p><b>Siempre igual</b>: lo que se acertaría sin saber nada, repitiendo siempre la respuesta más habitual. Por ejemplo, "más de 0,5 goles" se cumple en más de 9 de cada 10 partidos: acertarlo no tiene mérito.</p>
      <p><b>Solo cuando la app daba el 70% o más</b>: deja fuera los pronósticos menos seguros. "Part." dice cuántos quedan: si son pocos, ese filtro apenas se podrá usar.</p>
      <p><b>Ventaja</b>: lo que la app acierta de más. Es lo que dice si un mercado se le da bien.</p>
      <p><span class="verd good">Aporta</span> gana a "siempre igual" por más de lo que explicaría la suerte.<br>
      <span class="verd easy">Es fácil</span> acierta mucho (70% o más), pero sin ventaja clara: lo haría cualquiera.<br>
      <span class="verd same">No destaca</span> ni acierta mucho ni tiene ventaja clara.<br>
      <span class="verd weak">Flojo</span> sería mejor decir siempre lo mismo.<br>
      <span class="verd few">Pocos partidos</span> menos de ${MIN_MARKET_N}: aún no se puede saber.</p>
      <p class="muted">Acertar mucho no significa ganar dinero: eso depende también de la cuota, y las cuotas de lo fácil son muy bajas.</p>`)}`;
}

// Lo que la app da como cifra (no como porcentaje): cuánto se esperaba, cuánto hubo y por cuánto se falla de media
function figuresTable(ms, market) {
  const rows = [{ market: "Goles", get: (p) => p.goals && [p.goals.xg_home, p.goals.xg_away], real: (r) => [r.hg, r.ag] },
    ...LINES.map((c) => ({ market: c.market === "1ª parte" ? "Goles 1ª parte" : c.market, fam: c.market, get: (p) => p[c.sec] && [p[c.sec].mean_home, p[c.sec].mean_away], real: c.real }))]
    .filter((c) => !market || (c.fam || c.market) === market).map((c) => {
      const xs = ms.map((m) => [c.get(m.prediction || {}), c.real(m.result)]).filter(([e, r]) => e && total2(e) != null && total2(r) != null);
      if (!xs.length) return "";
      const avg = (f) => comma(num(xs.reduce((s, x) => s + f(x), 0) / xs.length));
      return `<tr><td>${c.market}</td><td class="n">${avg(([e]) => total2(e))}</td><td class="n">${avg(([, r]) => total2(r))}</td>
        <td class="n">±${avg(([e, r]) => Math.abs(total2(e) - total2(r)))}</td><td class="n">±${avg(([e, r]) => (Math.abs(e[0] - r[0]) + Math.abs(e[1] - r[1])) / 2)}</td></tr>`;
    }).join("");
  return rows && `<h3>Cifras esperadas</h3><table class="stats"><tr><th>Por partido</th><th class="n">Esperado</th><th class="n">Real</th><th class="n">Fallo medio</th><th class="n">Por equipo</th></tr>${rows}</table>
    <p class="muted">Fallo medio = por cuánto se equivoca normalmente en un partido, por arriba o por abajo. Por equipo = lo mismo con la cifra de cada equipo.</p>`;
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
  const MAX = 200;
  const rows = ps.slice().sort((a, b) => b.p - a.p).slice(0, MAX).map((x) => `<tr class="${x.hit === false ? "miss" : ""}">
    <td>${esc(x.m.home)} - ${esc(x.m.away)}<div class="sub">${leagueName(x.m.league)}${x.m.matchday ? " · J" + x.m.matchday : ""}</div></td>
    <td>${showMarket && x.market !== "Marcador exacto" ? `<span class="muted">${esc(x.market)}:</span> ` : ""}${esc(x.pick)}</td><td class="n">${x.txt}</td>
    <td class="n">${esc(x.real)}${x.prov ? ` <span class="muted" title="Provisional (ESPN)">*</span>` : ""}</td><td class="n">${x.hit == null ? "<span class=\"muted\">…</span>" : mark(x.hit)}</td></tr>`).join("");
  return `<div class="scroll"><table class="picks"><tr><th>Partido</th><th>Pronóstico</th><th class="n">Prob.</th><th class="n">Real</th><th></th></tr>${rows}</table></div>${ps.length > MAX ? `<p class="muted">Se ven los ${MAX} de mayor probabilidad, de ${ps.length}. Elige una jornada para verlos todos.</p>` : ""}`;
}

function groupBlock(title, groups, firstCol, showMarket) {
  let html = `<h3>${title}</h3><table class="stats">${statHead(firstCol)}${groups.map(([label, ps]) => `<tr><td>${esc(label)}</td>${statCells(ps)}</tr>`).join("")}</table>`;
  html += groups.filter(([, ps]) => ps.length).map(([label, ps]) => {
    const done = ps.filter((x) => x.hit != null), h = done.filter((x) => x.hit).length;
    return lazyDetails(`<b>${esc(label)}</b> · ${ps.length} pronósticos · ${h} ✓ / ${done.length - h} ✗${ps.length > done.length ? ` · ${ps.length - done.length} pendientes` : ""}`, () => pickTable(ps, showMarket));
  }).join("");
  return html;
}

function renderReport() {
  const el = document.getElementById("informe");
  const all = (S.data.history?.matches || []).filter((m) => !S.league || m.league === S.league);
  if (!S.data.history) { el.innerHTML = noData(); return; }
  if (!all.length) { el.innerHTML = `<h2>Informe de aciertos</h2>${summarySection(all)}<div class="empty">El detalle aparecerá cuando se juegue el primer partido con pronóstico guardado.</div>`; return; }
  const rounds = roundsOf(all);
  if (S.rep.sel !== "last" && S.rep.sel !== "all" && !rounds.some((r) => r.id === S.rep.sel)) S.rep.sel = "all";
  const ms = reportMatches(S.rep.sel, all);
  const wanted = (x) => !S.rep.market || x.market === S.rep.market;
  const markets = [...new Set(all.flatMap(picksOf).map((x) => x.market))];   // en el orden de picksOf
  if (S.rep.market && !markets.includes(S.rep.market)) S.rep.market = "";
  const picks = ms.flatMap(picksOf).filter(wanted);

  const opts = [["all", `Todos los partidos jugados (${all.length})`], ["last", "Última jornada de cada liga"], ...rounds.map((r) => [r.id, `${leagueName(r.league)} · ${r.name}`])];
  let html = `<h2>Informe de aciertos</h2>
    <select id="rep-market"><option value="">Todos los mercados</option>${markets.map((k) => `<option ${k === S.rep.market ? "selected" : ""}>${esc(k)}</option>`).join("")}</select>
    <select id="rep-sel">${opts.map(([v, l]) => `<option value="${esc(v)}" ${v === S.rep.sel ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;

  // partidos que aún faltan de las jornadas mostradas
  const shown = new Set(ms.map((m) => roundOf(m)?.id));
  const pending = (S.data.upcoming?.matches || []).filter((m) => { const r = roundOf(m); return r && shown.has(r.id); }).length;
  const done = picks.filter((x) => x.hit != null), hits = done.filter((x) => x.hit).length;
  const provN = done.filter((x) => x.prov).length;
  const sc = ms.filter((m) => m.metrics?.hit_score != null), scHits = sc.filter((m) => m.metrics.hit_score).length;
  const ex = ms.filter((m) => m.prediction?.top_scores), exHits = ex.filter((m) => expectedScore(m.prediction.goals, m.prediction.top_scores).score === `${m.result.hg}-${m.result.ag}`).length;
  const inTop = ms.filter((m) => m.prediction?.top_scores), inTopHits = inTop.filter((m) => m.prediction.top_scores.some((s) => s.score === `${m.result.hg}-${m.result.ag}`)).length;
  const tm = tally(picks.filter((x) => x.main));
  html += `<div class="grid">
    ${kpi("Partidos", ms.length + (pending ? `<div class="sub">faltan ${pending} por jugar</div>` : ""))}
    ${kpi("Pronósticos evaluados", done.length + (picks.length > done.length ? `<div class="sub">${picks.length - done.length} pendientes de datos</div>` : ""))}
    ${kpi("Acierto global", hitPct(hits, done.length) + `<div class="sub">esperado ${pct(done.length ? done.reduce((s, x) => s + x.p, 0) / done.length : null)}</div>`)}
  </div>
  ${!S.rep.market && tm.n ? `<p class="muted">Cuenta todos los mercados con todas sus líneas. Contando solo las líneas principales: <b>${hitPct(tm.h, tm.n)}</b> (esperado ${pct(tm.exp)}).</p>` : ""}
  ${lazyDetails("Cómo se cuenta", () => `<p class="muted">Cada pronóstico es la opción que la app daba como más probable en cada mercado, en su versión final congelada antes del partido.
    ${S.rep.market ? "" : `<b>Qué entra en la cuenta:</b> todos los mercados y todas sus líneas, también el marcador exacto. Hasta el 30-12-2026 faltaban
    los remates, las paradas, las porterías a cero, el marcador y muchas líneas, así que estas cifras no se pueden comparar con las de antes.
    Las líneas de un mismo mercado suelen acertar o fallar juntas: por eso se da también la cifra solo con las principales.`}
    <b>Esperado</b> = media de las probabilidades que se dieron: si el modelo está bien calibrado, el acierto real debería parecerse.
    <b>Dif.</b> = puntos de acierto por encima (verde) o por debajo (rojo) de lo esperado. 
    Si hay prórroga, cuenta el resultado a los 90 minutos. Las paradas se calculan: remates a puerta menos goles. Córners, tarjetas, remates y goles de la 1ª parte llegan de ESPN a las pocas horas del partido como provisionales (*) y se
    sustituyen por los oficiales de football-data.co.uk cuando se publican (2-5 días); el informe se recalcula solo.${provN ? ` Ahora mismo hay ${provN} pronósticos evaluados con datos provisionales.` : ""}</p>`)}`;
  html += summarySection(all) + roundsSection(rounds, wanted) + marketsSection(all);
  html += `<h2>Más detalle: ${esc(opts.find(([v]) => v === S.rep.sel)[1])}</h2>`;

  const byBin = BINS.map(([, , label], i) => [label, picks.filter((x) => binOf(x.p) === i)]).filter(([, ps]) => ps.length);
  html += groupBlock("Por tramo de probabilidad", byBin, "Probabilidad dada", true);
  html += figuresTable(ms, S.rep.market);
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
    <p class="muted">Aquí se ve el marcador con más detalle. Su probabilidad casi nunca pasa del 15%: acertar 1 de cada 8 o 9 es lo normal.
      El "más probable a secas" casi siempre es 1-1; el "resultado esperado" es coherente con el 1X2 y acierta un poco menos a cambio de no repetir siempre el mismo marcador.</p>`;
  }
  el.innerHTML = html;
  document.getElementById("rep-sel").addEventListener("change", (e) => { S.rep.sel = e.target.value; renderReport(); });
  document.getElementById("rep-market").addEventListener("change", (e) => { S.rep.market = e.target.value; renderReport(); });
  document.getElementById("rep-src").addEventListener("change", (e) => { S.rep.src = e.target.value; renderReport(); });
  document.getElementById("rep-min").addEventListener("change", (e) => { S.rep.min = e.target.value; renderReport(); });
  document.getElementById("rep-sort").addEventListener("change", (e) => { S.rep.sort = e.target.value; renderReport(); });
}

function renderAll() { LAZY.clear(); renderUpcoming(); renderResults(); renderReport(); renderMetrics(); }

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
