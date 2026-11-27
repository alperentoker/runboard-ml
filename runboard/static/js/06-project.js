/* ================= project: data ================= */
let dataBuild = null;
async function renderData() {
  if (!$("#jobbox")) $("#content").innerHTML = `<div class="card"><div class="empty">${t("loading")}</div></div>`;
  let d; try { d = await api(`/api/p/${P.key}/data`); } catch (e) { if (!stale("data")) $("#content").innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; return; }
  if (stale("data")) return;
  const remote = Object.fromEntries(d.remote.map(x => [x.key, x])), cols = d.columns;
  const uses = k => P.runs.filter(r => r.data_key === k).map(r => r.id).join(", ");
  const size = r => cols.size_mb ? fsize(r[cols.size_mb]) : "—";
  dataBuild = d.build;
  morph($("#content"), `
  <div class="kpis">
    <div class="kpi"><div class="l">${t("packages")} · ${t("local")}</div><div class="v">${d.rows.filter(r => r._on_disk).length}</div></div>
    <div class="kpi"><div class="l">${t("on_kaggle")}</div><div class="v">${d.remote.filter(x => x.exists).length}<small> / ${d.rows.length}</small></div></div>
    ${cols.size_mb ? `<div class="kpi"><div class="l">${t("total_size")}</div><div class="v">${fsize(d.rows.reduce((a, r) => a + +(r[cols.size_mb] || 0), 0))}</div></div>` : ""}
  </div>
  <div class="card"><div class="ch"><h2>${t("packages")}</h2><div class="sp"><button class="btn" id="dref">${t("refresh")}</button>${d.build ? `<button class="btn" id="build">${esc(tx(P.jobs[d.build]?.title) || t("rebuild"))}</button>` : ""}<button class="btn primary" id="up">${t("upload")}</button></div></div>
    <div class="cb" style="padding-bottom:6px"><p class="desc">${t("data_desc")}</p>${d.error ? `<div class="msg bad">Kaggle: ${esc(d.error)}</div>` : ""}</div>
    <div class="cb flush tw"><table><tr><th style="width:36px"></th><th>${t("data")}</th>${Object.keys(cols).filter(k => k !== "size_mb").map(k => `<th class="${k === "folder" ? "" : "n"}">${T[LANG][k] ? t(k) : en(k)}</th>`).join("")}<th class="n">${t("size")}</th><th>Kaggle</th><th>${t("runs")}</th></tr>
    ${d.rows.map(r => { const k = remote[r._key];
      return `<tr><td><input type="checkbox" class="pk" value="${esc(r._key)}" ${r._on_disk ? "" : "disabled"} aria-label="${esc(r._key)}"></td><td><b>${esc(r._key)}</b>${r._on_disk ? "" : ` <span class="muted">(${t("missing")})</span>`}</td>
      ${Object.entries(cols).filter(([k]) => k !== "size_mb").map(([k, c]) => k === "folder" ? `<td class="mono">${esc(r[c])}</td>` : `<td class="n">${(+r[c] || 0).toLocaleString(LANG)}</td>`).join("")}<td class="n">${size(r)}</td>
      <td>${k?.exists ? `${chip(k.status === "ready" ? "ready" : "running", k.status === "ready" ? t("ready") : esc(k.status || "?"))} <span class="muted" style="font-size:12px">${esc(k.dataset)} · v${esc(k.version)} · ${fsize(k.gb * 1024)}${k.private ? " · " + t("private") : ""}</span>${k.private === false ? ` <span class="chip ERROR">${t("public")}</span>` : ""}` : `<span class="muted">${t("not_uploaded")}</span>`}</td>
      <td class="muted" style="font-size:12px">${esc(uses(r._key))}</td></tr>`; }).join("")}</table></div></div>
  <div class="card"><div class="ch"><h2>${t("job")}</h2></div><div class="cb" id="jobbox" data-keep><span class="muted">${t("no_job")}</span></div></div>
  ${(d.unused || []).length ? `<div class="card"><div class="ch"><h2>${t("unused_ds")}</h2></div><div class="cb"><p class="desc">${t("unused_ds_desc")}</p></div><div class="cb flush tw"><table><tr><th>${t("data")}</th><th class="n">${t("size")}</th><th></th></tr>
    ${d.unused.map(u => `<tr><td><a href="${esc(u.url)}" target="_blank" rel="noopener">${esc(u.dataset)}</a></td><td class="n">${fsize(u.gb * 1024)}</td><td>${u.private === false ? chip("ERROR", t("public")) : chip("ready", t("private"))}</td></tr>`).join("")}</table></div></div>` : ""}`);
  $("#dref").onclick = renderData;
  $("#up").onclick = async () => {
    const keys = [...document.querySelectorAll(".pk:checked")].map(x => x.value);
    if (!keys.length) return say(t("pick"));
    if (!await ask(t("sure_upload", {k: keys.join(", ")}))) return;
    try { await api(`/api/p/${P.key}/data/upload`, {json: {keys}}); } catch (e) { say(e.message); }
  };
  if ($("#build")) $("#build").onclick = async () => {
    if (!await ask(t("sure_job", {j: tx(P.jobs[d.build]?.title) || d.build}))) return;
    try { await api(`/api/p/${P.key}/job/${d.build}`, {json: {}}); } catch (e) { say(e.message); }
  };
  showJobs(P.key);
}

/* ================= jobs ================= */
// Job output arrives as `job` events (everything once, then only new lines); each box shows one job at a time and a
// running job takes the box over.
const JOBS = {};
function jobEvent(j) {
  const k = `${j.project}:${j.kind}`, prev = JOBS[k];
  JOBS[k] = {...j, lines: j.reset || !prev ? j.lines : prev.lines.concat(j.lines).slice(-2000)};
  paintJob(j.project, j.kind, j.reset || !prev ? null : j.lines);
}
function jobBox(pkey, kind) {
  if (route.view === "system") return $(`#jobbox-${pkey}`);
  if (route.view === "project" && route.tab === "data" && pkey === P?.key && (kind === "upload" || kind === dataBuild)) return $("#jobbox");
  if (route.view === "project" && pkey === P?.key && P.jobs?.[kind]) {  // a run's own jobs on its page, the project's on the overview
    if (["runs", "run"].includes(route.tab) && P.jobs[kind].per_run) return $("#runjob");
    if (route.tab === "overview" && !P.jobs[kind].per_run) return $("#pjob");
  }
}
function paintJob(pkey, kind, added) {
  const el = jobBox(pkey, kind), J = JOBS[`${pkey}:${kind}`]; if (!el || !J) return;
  const cur = el.dataset.job;
  if (cur && cur !== kind && JOBS[`${pkey}:${cur}`]?.status === "running" && J.status !== "running") return;
  if (cur !== kind) { el.dataset.job = kind; el.innerHTML = `<div class="toolbar jh"></div><div class="log short"></div>`; added = null; }
  morph(el.querySelector(".jh"), `<b>${esc(tx(J.title))}</b>${chip(J.status === "running" ? "RUNNING" : J.status === "ok" ? "COMPLETE" : "ERROR", t(J.status === "running" ? "RUNNING" : J.status === "ok" ? "COMPLETE" : "ERROR"))}<span class="muted" style="font-size:12px">${J.seconds} s</span>`);
  const lg = el.querySelector(".log"), end = !lg.childNodes.length || atEnd(lg);
  if (added && lg.childNodes.length && lg.childNodes.length < 400) { if (added.length) lg.append("\n" + added.join("\n")); }
  else lg.textContent = J.lines.join("\n");
  if (end) lg.scrollTop = lg.scrollHeight;
}
function showJobs(pkey) {  // a freshly drawn box: show what is already known (a running job first)
  const mine = Object.values(JOBS).filter(j => j.project === pkey && jobBox(pkey, j.kind));
  const pick = mine.find(j => j.status === "running") || mine.at(-1);
  if (pick) paintJob(pkey, pick.kind);
}

/* ================= project: results ================= */
async function renderResults() {
  let d; try { d = await api(`/api/p/${P.key}/results`); } catch (e) { if (!stale("results")) $("#content").innerHTML = `<div class="msg bad">${esc(e.message)}</div>`; return; }
  if (stale("results")) return;
  const R = d.rows, lab = tx(d.labels.primary) || "score", lab2 = tx(d.labels.secondary) || "";
  const v = (id, k = "primary") => R[id]?.metrics?.[k];
  // the column after the run: results.column in runboard.yaml, else the second field of the plan
  const col = d.column || Object.keys(Object.values(R)[0]?.fields || {})[1] || "";
  const head = `<tr><th class="ck"></th><th>${t("run")}</th><th>${en(col)}</th><th class="n">${esc(lab)}</th>${lab2 ? `<th class="n">${esc(lab2)}</th>` : ""}${d.classes.map(c => `<th class="n">${en(c)}</th>`).join("")}<th class="n">${t("best_epoch")}</th><th class="n">${t("duration")}</th></tr>`;
  // the main score carries a bar sized against the highest score of its table, so the order reads at a glance
  const row = (id, top) => { const r = R[id]; if (!r) return ""; const f2 = r.fields?.[col], x = v(id), bar = top > 0 && x != null && x >= 0;
    return `<tr class="click" tabindex="0" role="link" data-go="${runPage(id)}"><td class="ck"><input type="checkbox" data-cmp="${esc(id)}" aria-label="${esc(t("compare"))} ${esc(id)}" ${CMP.has(id) ? "checked" : ""}></td><td><b>${esc(id)}</b></td><td>${f2 == null ? `<span class="muted">${t("pending")}</span>` : esc(short(f2))}</td><td class="n">${bar ? `<span class="dbar" aria-hidden="true"><i style="width:${(x / top * 100).toFixed(1)}%"></i></span>` : ""}<b>${fmt(x)}</b></td>${lab2 ? `<td class="n">${fmt(v(id, "secondary"))}</td>` : ""}${d.classes.map(c => `<td class="n">${fmt(r.classes?.[c])}</td>`).join("")}<td class="n">${v(id, "best_epoch") != null ? `${v(id, "best_epoch")}/${v(id, "epochs") ?? "?"}` : "—"}</td><td class="n">${dur(v(id, "hours"))}</td></tr>`; };
  const rows = ids => { const xs = ids.map(i => v(i)).filter(x => x != null); const top = xs.length && Math.min(...xs) >= 0 ? Math.max(...xs) : 0; return ids.map(i => row(i, top)).join(""); };
  const stat = ids => { const xs = ids.map(i => v(i)).filter(x => x != null); if (!xs.length) return "—";
    const m = xs.reduce((a, b) => a + b) / xs.length, s = xs.length > 1 ? Math.sqrt(xs.reduce((a, b) => a + (b - m) ** 2, 0) / (xs.length - 1)) : null;
    return `<b>${m.toFixed(2)}</b>${s != null ? " ± " + s.toFixed(2) : ""} <span class="muted">(n=${xs.length})</span>`; };
  const tables = d.tables.length ? d.tables : [{title: t("results"), runs: Object.keys(R)}];
  const extras = Object.values(R).filter(r => r.extra).map(r => r.id);
  const none = !Object.values(R).some(r => r.metrics?.primary != null);
  morph($("#content"), compareCard(R, d, lab, lab2) + (none ? invite(t("res_empty_h"), t("res_empty_p"), `#/p/${P.key}/runs`, t("go_runs")) : "") + `<div class="msg warn">${esc(tx(d.note) || t("results_note"))}</div>` + tables.map(tb => {
    if (tb.groups) return `<div class="card"><div class="ch"><h2>${esc(tx(tb.title))}</h2>${tb.subtitle ? `<span class="muted" style="font-size:12px">${esc(tx(tb.subtitle))}</span>` : ""}</div><div class="cb flush tw"><table>
      <tr><th></th><th>${t("runs")}</th><th class="n">${esc(lab)}</th></tr>${tb.groups.map(g => `<tr><td>${esc(tx(g.label))}</td><td>${esc(g.runs.join(", "))}</td><td class="n">${stat(g.runs)}</td></tr>`).join("")}</table></div>
      ${groupPlot(tb.groups, v)}
      ${tb.note ? `<div class="cb muted" style="font-size:12px;border-top:1px solid var(--line)">${esc(tx(tb.note))}</div>` : ""}</div>`;
    const cpts = tb.curve ? Object.entries(tb.curve.x).filter(([i]) => v(i) != null).map(([i, x]) => [x, v(i)]).sort((a, b) => a[0] - b[0]) : [];
    const wide = cpts.length >= 3 && cpts[0][0] > 0 && cpts.at(-1)[0] / cpts[0][0] >= 20;  // sizes of data spread over decades read better on a log axis
    const curve = !tb.curve ? "" : cpts.length >= 2 ? `<div class="cb" style="border-top:1px solid var(--line)">${chart(`${lab} · ${tx(tb.curve.label) || ""}`, [{name: lab, color: COLORS[0], pts: cpts}], {xlabel: tx(tb.curve.label) || "x", dots: true, logx: wide})}</div>`
      : `<div class="cb muted" style="border-top:1px solid var(--line);font-size:12px">${esc(tx(tb.curve.label) || "")} · ${t("curve_wait")}</div>`;
    return `<div class="card"><div class="ch"><h2>${esc(tx(tb.title))}</h2>${tb.subtitle ? `<span class="muted" style="font-size:12px">${esc(tx(tb.subtitle))}</span>` : ""}</div><div class="cb flush tw"><table>${head}${rows(tb.runs)}</table></div>${curve}</div>`;
  }).join("") + (extras.length ? `<div class="card"><div class="ch"><h2>${t("extra")}</h2></div><div class="cb flush tw"><table>${head}${rows(extras)}</table></div></div>` : "")
    + classPanels(d.classes, Object.keys(R).filter(id => !R[id].extra), (id, c) => R[id]?.classes?.[c]));
  document.querySelectorAll("[data-cmp]").forEach(cb => cb.onchange = () => { cb.checked ? CMP.add(cb.dataset.cmp) : CMP.delete(cb.dataset.cmp); renderResults(); });
  if ($("#cmpclr")) $("#cmpclr").onclick = () => { CMP.clear(); renderResults(); };
  if ($("#cmpcur")) $("#cmpcur").onclick = () => { const [first, ...rest] = [...CMP]; compare = new Set(rest); sub = "charts"; go(runPage(first)); };
}
// Runs ticked on this page, side by side: every number of the first one chosen, and how far each other run is from it.
const CMP = new Set();
function compareCard(R, d, lab, lab2) {
  const ids = [...CMP].filter(id => R[id]);
  if (!ids.length) return "";
  if (ids.length < 2) return `<div class="msg ok cmpbar">${t("cmp_pick")} · <b>${esc(ids[0])}</b></div>`;
  const val = (id, k) => k.startsWith("c:") ? R[id]?.classes?.[k.slice(2)] : R[id]?.metrics?.[k];
  const keys = [["primary", lab], ...(lab2 ? [["secondary", lab2]] : []), ...d.classes.map(c => ["c:" + c, c]), ["best_epoch", t("best_epoch")], ["hours", t("duration")]];
  const lower = k => k === "hours";  // a shorter run is the better one; for every score higher is better
  return `<div class="card cmp"><div class="ch"><h2>${t("cmp_title", {n: ids.length})}</h2><span class="muted" style="font-size:12px">${t("cmp_desc")}</span>
    <div class="sp"><button class="btn" id="cmpcur">${t("cmp_curves")}</button><button class="btn" id="cmpclr">${t("cmp_clear")}</button></div></div>
    <div class="cb flush tw"><table><tr><th></th>${ids.map((id, i) => `<th class="n">${esc(id)}</th>${i ? `<th class="n">Δ</th>` : ""}`).join("")}</tr>
    ${keys.filter(([k]) => ids.some(id => val(id, k) != null)).map(([k, l]) => { const a = val(ids[0], k);
      return `<tr><td>${esc(l)}</td>${ids.map((id, i) => { const x = val(id, k), dd = i && x != null && a != null ? x - a : null, good = dd == null || dd === 0 || k === "best_epoch" ? "" : (dd > 0) !== lower(k) ? "up" : "down";
        return `<td class="n">${k === "hours" ? dur(x) : fmt(x, k === "best_epoch" ? 0 : 2)}</td>${i ? `<td class="n ${good}">${dd == null ? "—" : (dd > 0 ? "+" : "") + (k === "hours" ? dur(Math.abs(dd)).replace(/^/, dd < 0 ? "-" : "") : fmt(dd, k === "best_epoch" ? 0 : 2))}</td>` : ""}`; }).join("")}</tr>`; }).join("")}</table></div></div>`;
}
// One small panel per class, the same runs in the same order in each, every bar from zero against the highest score
// of all classes: a class that is harder for every run, or a run that loses one class only, shows at a glance.
function classPanels(classes, ids, val) {
  if (classes.length < 2) return "";
  const has = ids.filter(id => classes.some(c => val(id, c) != null)); if (!has.length) return "";
  const all = has.flatMap(id => classes.map(c => val(id, c))).filter(x => x != null), top = Math.max(...all);
  if (!(top > 0) || Math.min(...all) < 0) return "";
  return `<div class="card"><div class="ch"><h2>${t("per_class")}</h2><span class="muted" style="font-size:12px">${t("per_class_desc")}</span></div>
    <div class="cb"><div class="cpanels">${classes.map(c => { const xs = has.map(id => val(id, c)).filter(x => x != null), m = xs.length ? Math.max(...xs) : null;
      return `<div class="cpanel"><div class="cph">${en(c)}<span>${m != null ? `${t("highest")} ${fmt(m)}` : ""}</span></div>${has.map(id => { const x = val(id, c);
        return `<div class="cpr" tabindex="0" role="link" data-go="${runPage(id)}"><span>${esc(id)}</span><span class="dbar wide"><i style="width:${x == null ? 0 : (x / top * 100).toFixed(1)}%${x === m ? ";background:var(--s2)" : ""}"></i></span><b>${fmt(x)}</b></div>`; }).join("")}</div>`; }).join("")}</div></div></div>`;
}
// A group's runs (seeds, usually) as rings over their mean, with ± one standard deviation. The axis starts at zero
// when the values are near it; when they all sit far above it, it starts near them and the mean is a mark, not a bar
// (a bar that starts anywhere but zero would overstate the differences).
function groupPlot(groups, v) {
  const rows = groups.map(g => {
    const xs = g.runs.map(i => [i, v(i)]).filter(x => x[1] != null), m = xs.length ? xs.reduce((a, x) => a + x[1], 0) / xs.length : null;
    return {g, xs, m, sd: xs.length > 1 ? Math.sqrt(xs.reduce((a, x) => a + (x[1] - m) ** 2, 0) / (xs.length - 1)) : null};
  }).filter(r => r.xs.length);
  if (!rows.length) return "";
  const vals = rows.flatMap(r => r.xs.map(x => x[1]).concat(r.sd != null ? [r.m - r.sd, r.m + r.sd] : []));
  const dmin = Math.min(...vals), dmax = Math.max(...vals), fromZero = dmin <= 0 || dmin < dmax * .5;
  let lo = fromZero ? Math.min(0, dmin) : dmin - (dmax - dmin) * .25, hi = dmax + (dmax - dmin) * .05 || 1;
  const tk = niceTicks(lo, hi, 6), st = tk.length > 1 ? tk[1] - tk[0] : 1;
  lo = Math.floor(lo / st + 1e-9) * st; hi = Math.ceil(hi / st - 1e-9) * st;
  const pos = x => (x - lo) / (hi - lo || 1) * 100, ticks = [];
  for (let x = lo; x <= hi + st * 1e-6; x += st) ticks.push(+x.toFixed(8));
  return `<div class="gplot">${rows.map(({g, xs, m, sd}) => `<div class="grow"><span class="gl" title="${esc(tx(g.label))}">${esc(tx(g.label))}</span><div class="gtrack">
      ${fromZero ? `<span class="gb" style="left:${pos(Math.min(0, m))}%;width:${Math.abs(pos(m) - pos(0))}%"></span>` : `<span class="gm" style="left:${pos(m)}%"></span>`}
      ${sd != null ? `<span class="ge" style="left:${pos(m - sd)}%;width:${pos(m + sd) - pos(m - sd)}%"></span>` : ""}
      ${xs.map(([id, x]) => `<span class="gs" style="left:${pos(x)}%" title="${esc(id)}: ${fmt(x)}"></span>`).join("")}</div>
      <span class="gv">${m.toFixed(2)}${sd != null ? ` ± ${sd.toFixed(2)}` : ""} <span class="muted">n=${xs.length}</span></span></div>`).join("")}
    <div class="grow"><span></span><div class="faxis">${ticks.map((x, i) => `<span class="${i === 0 ? "l" : i === ticks.length - 1 ? "r" : ""}" style="left:${pos(x)}%">${+x.toFixed(4)}</span>`).join("")}</div><span></span></div>
    <div class="muted" style="font-size:12px;margin-top:2px">${t("r_mean_sd")} · ${t("r_seeds")}</div></div>`;
}

