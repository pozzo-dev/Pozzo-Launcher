"use strict";
/* Pozzo Launcher - frontend: pagine: giochi gratis, port e app PC. Script classico: ambito globale condiviso con gli altri file di js/ (ordine in index.html). */

/* ---- pagina: giochi gratis */
const FREE_F = { console: store.get("freeConsole", ""), kind: "", status: "", q: "", sort: store.get("freeSort", "todo") };
const FREE_SORTS = { todo: "i.free.sort.todo", ending: "i.free.sort.ending", worth: "i.free.sort.worth", name: "a.sort.title" };
const remoteImg = (u) => (u ? `/remote-img?u=${encodeURIComponent(u)}` : "");
async function renderFree(pv, force = false) {
  pv.innerHTML = `<div class="page"><p class="muted">${t("i.free.searching")}</p></div>`;
  let d;
  try { d = await api(`/api/free${force ? "?force=1" : ""}`); } catch (e) { pv.innerHTML = `<div class="page"><p>${esc(e.message)}</p></div>`; return; }
  if (d.first) d.items.forEach((i) => { i.new = false; }); // prima apertura: non sono tutti «nuovi»
  freeBadge(d);
  const endOf = (i) => (i.end ? Date.parse(i.end.replace(" ", "T")) || Infinity : Infinity);  // senza scadenza in fondo
  const worth = (i) => parseFloat(String(i.worth || "").replace(",", ".").replace(/[^\d.]/g, "")) || 0;
  const done = (i) => i.claimed || i.owned;
  const byTitle = (a, b) => collator.compare(a.title, b.title);
  const SORT = {
    todo: (a, b) => done(a) - done(b) || endOf(a) - endOf(b),  // prima quelli ancora da prendere, poi chi scade prima
    ending: (a, b) => endOf(a) - endOf(b) || byTitle(a, b),
    worth: (a, b) => worth(b) - worth(a) || byTitle(a, b),
    name: byTitle,
  };
  if (!FREE_SORTS[FREE_F.sort]) FREE_F.sort = "todo";
  api("/api/free/mark", { body: { seen: true } }).catch(() => {}); // da ora non sono piu' nuovi (l'etichetta resta in questa pagina)
  const kinds = [...new Set(d.items.map((i) => i.kind))];
  const cons = [...new Set(d.items.map((i) => i.console))];
  if (FREE_F.console && !cons.includes(FREE_F.console)) FREE_F.console = "";  // console salvata senza offerte oggi
  const cname = (c) => ({ pc: "PC", playstation: "PlayStation", xbox: "Xbox", switch: "Switch" })[c] || c;
  const n = (pred) => d.items.filter(pred).length;
  pv.innerHTML = `<div class="page">
      <div class="page-head"><div><h2>🎁 ${t("i.free.title")}</h2>
        <p class="muted small">${t("i.free.intro")}
          ${t("i.free.sources")} <a href="#" data-open="https://www.allkeyshop.com/blog/daily-game-deals/">allkeyshop.com</a> ·
          <a href="#" data-open="https://www.gamerpower.com/">GamerPower</a> ·
          <a href="#" data-open="https://store.steampowered.com/search/?specials=1&maxprice=free">Steam</a> ·
          <a href="#" data-open="https://github.com/eikowagenknecht/lootscraper">LootScraper</a> (Prime)${d.time ? ` · ${t("i.common.updatedAt", { d: new Date(d.time * 1000).toLocaleString(GSI18n.lang, { dateStyle: "short", timeStyle: "short" }) })}` : ""}</p>
        ${d.errors.length ? `<p class="warn small">⚠ ${t("i.free.noReply", { src: d.errors.map((e) => esc(e.split(":")[0])).join(", "), what: d.stale ? t("i.common.lastList") : t("i.free.partialList") })}</p>` : ""}</div>
        <button class="btn" id="free-refresh">↻ ${t("i.common.update")}</button></div>
      ${pageTools({
        search: { value: FREE_F.q },
        filters: [
          toolSelect('data-f="status"', t("b.tools.status"), [["", t("i.free.all")], ["todo", t("i.free.f.todo")], ["done", t("i.free.f.done")]], FREE_F.status),
          cons.length > 1 ? toolSelect('data-f="console"', t("a.nav.consoles"), [["", t("i.free.allConsoles")], ...cons.map((c) => [c, `${cname(c)} (${n((i) => i.console === c)})`])], FREE_F.console) : "",
          kinds.length > 1 ? toolSelect('data-f="kind"', t("i.free.f.offer"), [["", t("i.free.everyOffer")], ...kinds.map((k) => [k, `${t(FREE_KIND[k] || k)} (${n((i) => i.kind === k)})`])], FREE_F.kind) : "",
        ],
        sort: toolSelect("data-sort", t("a.toolbar.sortBy"), Object.entries(FREE_SORTS).map(([k, l]) => [k, t(l)]), FREE_F.sort),
      })}
      <div class="free-grid" id="free-rows"></div></div>`;
  const draw = () => {
    const q = fold(FREE_F.q);
    const items = d.items.filter((i) => (!FREE_F.console || i.console === FREE_F.console) && (!FREE_F.kind || i.kind === FREE_F.kind)
      && (!FREE_F.status || (FREE_F.status === "done") === !!done(i)) && (!q || fold(`${i.title} ${i.full_title || ""}`).includes(q)))
      .sort(SORT[FREE_F.sort]);
    pageToolsState(pv, items.length, d.items.length, FREE_F.console || FREE_F.kind || FREE_F.status || q);
    // schede come in .free-grid (minmax 170px, gap 16px): si disegnano solo quelle visibili
    vlist(pv, $("#free-rows", pv), items, (i) => `<div class="free-card${i.owned || i.claimed ? " owned" : ""}" data-n="${d.items.indexOf(i)}">
        <div class="fc-cover">${i.cover ? `<img loading="lazy" src="${remoteImg(i.cover)}" alt="" data-onerr="remove">` : ""}
          <span class="fc-kind k-${fold(i.kind).replace(/[^a-z]+/g, "")}">${esc(t(FREE_KIND[i.kind] || i.kind))}</span>
          ${i.drm && i.drm !== "none" ? `<img class="fc-drm" src="/icons/store/${esc(({ amazon: "amazon", epic: "epic", steam: "steam", gog: "gog", battlenet: "battlenet" })[i.drm] || "manual")}" alt="" data-onerr="remove">` : ""}
          ${i.owned ? `<span class="fc-owned">✓ ${t("i.free.owned")}</span>` : i.claimed ? `<span class="fc-owned">✓ ${t("i.free.claimed")}</span>` : i.new ? `<span class="fc-new">${t("i.free.new")}</span>` : ""}
          ${i.wished && !i.owned ? `<span class="fc-wish" title="${t("i.free.wishTitle")}">♡</span>` : ""}</div>
        <div class="fc-info"><b title="${esc(i.full_title || i.title)}">${esc(i.title)}</b>
          <span class="muted small">${esc([({ pc: "PC", playstation: "PlayStation", xbox: "Xbox" })[i.console] || i.console,
            i.end ? t("i.free.until", { d: new Date(i.end.replace(" ", "T")).toLocaleDateString(GSI18n.lang) }) : "", i.worth ? t("i.free.worth", { v: i.worth }) : ""].filter(Boolean).join(" · "))}</span>
          <span class="fc-btns"><button class="btn primary fc-open" data-n="${d.items.indexOf(i)}">${t("i.common.open")} ↗</button>
          ${i.owned ? "" : `<button class="btn fc-claim" data-n="${d.items.indexOf(i)}" title="${t("i.free.claimTitle")}">${i.claimed ? "↺" : "✓ " + t("i.free.claim")}</button>`}</span></div></div>`, { cols: () => Math.max(1, Math.floor(($("#free-rows", pv).clientWidth + 16) / (170 + 16))), gap: 16, rowClass: "free-grid" });
    if (!items.length) $("#free-rows", pv).innerHTML = `<p class="muted">${t("i.free.none")}</p>`;
  };
  draw();
  wirePageTools(pv, {
    onSearch: (q) => { FREE_F.q = q; draw(); },
    onFilter: (k, v) => { FREE_F[k] = v; if (k === "console") store.set("freeConsole", v); draw(); },
    onSort: (v) => { FREE_F.sort = v; store.set("freeSort", v); draw(); },
    onReset: () => { Object.assign(FREE_F, { console: "", kind: "", status: "", q: "" }); store.set("freeConsole", ""); draw(); },
  });
  pv.onclick = (e) => {
    if (e.target.id === "free-refresh") { renderFree(pv, true); return; }
    const o = e.target.closest("[data-open]");
    if (o) { e.preventDefault(); api("/api/open", { body: { url: o.dataset.open } }); return; }
    const cl = e.target.closest(".fc-claim");
    if (cl) {
      const it = d.items[+cl.dataset.n];
      api("/api/free/mark", { body: { claim: it.id, value: !it.claimed } }).then(() => { it.claimed = !it.claimed; it.new = false; freeBadge(d); draw(); })
        .catch((err) => toast(err.message, true));
      return;
    }
    const c = e.target.closest(".fc-open, .free-card");
    if (c) api("/api/open", { body: { url: d.items[+c.dataset.n].url } }).then(() => toast(t("i.free.opening")));
  };
}
/** Numero nella barra laterale: le offerte nuove (🆕), altrimenti quante sono ancora da prendere. */
function freeBadge(d) {
  const todo = d.items.filter((i) => !i.upcoming && !i.owned && !i.claimed).length;
  $("#cnt-free").textContent = d.new ? `🆕 ${d.new}` : todo || "";
}
const FREE_KIND = { "Free to keep": "i.free.kind.keep", "Free with Prime": "i.free.kind.prime", "Free with PS+": "i.free.kind.psPlus", Gamepass: "i.free.kind.gamepass",
  "Free DLC": "i.free.kind.dlc", "Free weekend": "i.free.kind.weekend", "Free to play": "i.free.kind.f2p", "Play for free": "i.free.kind.playFree", "In arrivo": "i.free.kind.upcoming" };

/* ---- pagina: port e app PC (port, giochi ed emulatori dal catalogo di Quiver Launcher) */
const PORTS_F = { console: store.get("portsConsole", ""), type: store.get("portsType", ""), kind: store.get("portsKind", ""),
  sort: store.get("portsSort", "auto"), mine: "", q: "", open: null };
/** Ordinamenti della pagina: "auto" = prima quelli da aggiornare, installati, con la ROM (poi giocati di recente). */
const PORT_SORTS = { auto: "i.ports.sort.auto", recent: "a.sort.lastPlayed", popular: "i.ports.sort.popular", name: "a.sort.title", console: "a.nav.consoles" };
const PORT_SRC = { decomp: "i.ports.src.decomp", recomp: "i.ports.src.recomp" };
// tipi del catalogo Quiver: quasi tutte sono ricompilazioni (port) ma ci sono anche giochi ed emulatori
const WINDOW_MODES = { "": "i.ports.win.ask", windowed: "i.ports.win.windowed", borderless: "i.ports.win.borderless", fullscreen: "i.ports.win.fullscreen" };
const PORT_KIND = { port: "i.ports.kind.port", game: "i.ports.kind.game", emulator: "i.ports.kind.emulator", tool: "i.ports.kind.tool" };
/** Il catalogo si apre subito dalla copia salvata e si aggiorna in background: a fine aggiornamento la pagina si ridisegna. */
async function followPortsRefresh(pv) {
  if (PORTS_F.following) return;
  PORTS_F.following = true;
  try {
    let r;
    do {
      await new Promise((ok) => setTimeout(ok, 1500));
      r = await api("/api/ports/refreshing");
      // primo download (lista vuota o parziale): si ridisegna ogni ~300 voci arrivate, senza aspettare la fine
      if (r.refreshing && r.partial - (S.ports?.items.length || 0) >= 300 && S.view.type === "ports" && pv.isConnected && !PORTS_F.open) {
        S.ports = null;
        renderPorts(pv);
      }
    } while (r.refreshing);
  } catch { return; } finally { PORTS_F.following = false; }
  if (S.view.type === "ports" && pv.isConnected && !PORTS_F.open) { S.ports = null; renderPorts(pv); }
}

async function renderPorts(pv, force = false) {
  if (PORTS_F.open) return renderPort(pv, PORTS_F.open);
  pv.innerHTML = `<div class="page"><p class="muted">${t("i.ports.reading")}</p></div>`;
  let d;
  try { d = await api(`/api/ports${force ? "?force=1" : ""}`); } catch (e) { pv.innerHTML = `<div class="page"><p>${esc(e.message)}</p></div>`; return; }
  S.ports = d;
  portsBadge(d);
  if (d.refreshing) followPortsRefresh(pv);
  const rank = (i) => (i.installed?.update ? 0 : i.installed ? 1 : i.roms.length ? 2 : 3);
  const last = (i) => S.byId?.get(i.installed?.game_id)?.grp?.last || 0;
  const cname = (i) => d.consoles[i.consoles[0]] || "~";
  const byName = (a, b) => collator.compare(a.name, b.name);
  const SORT = {
    auto: (a, b) => rank(a) - rank(b) || last(b) - last(a) || b.recommended - a.recommended || byName(a, b),
    recent: (a, b) => last(b) - last(a) || rank(a) - rank(b) || byName(a, b),
    popular: (a, b) => b.recommended - a.recommended || byName(a, b),
    name: byName,
    console: (a, b) => collator.compare(cname(a), cname(b)) || byName(a, b),
  };
  const srcs = Object.keys(PORT_SRC).map((id) => [id, d.items.filter((i) => i.kind === id).length]).filter((k) => k[1]);
  const cons = Object.entries(d.consoles).map(([id, name]) => [id, name, d.items.filter((i) => i.consoles.includes(id)).length])
    .sort((a, b) => b[2] - a[2]);
  const kinds = Object.entries(PORT_KIND).map(([id, label]) => [id, label, d.items.filter((i) => (i.type || "port") === id).length])
    .filter((k) => k[2]);
  const upd = d.items.filter((i) => i.installed?.update).length;
  // un filtro salvato che non esiste piu' (console sparita dal catalogo) non deve nascondere tutto
  if (PORTS_F.console && !d.consoles[PORTS_F.console]) PORTS_F.console = "";
  if (!PORT_SORTS[PORTS_F.sort]) PORTS_F.sort = "auto";
  const sel = (k, label, opts) => toolSelect(`data-f="${k}"`, label, opts, PORTS_F[k]);
  pv.innerHTML = `<div class="page">
    <div class="page-head"><div><h2>🕹 ${t("i.ports.title")}</h2>
      <p class="muted small">${t("i.ports.intro")}
        <a href="#" data-open="https://github.com/tgeorgiadis/quiver-launcher">Quiver Launcher</a>${d.time ? ` · ${t("i.common.updatedAt", { d: new Date(d.time * 1000).toLocaleString(GSI18n.lang, { dateStyle: "short", timeStyle: "short" }) })}` : ""}</p>
      ${d.error ? `<p class="warn small">⚠ ${t("i.ports.noReply", { err: esc(d.error), what: d.stale ? t("i.common.lastList") : t("i.ports.noList") })}</p>` : ""}
      ${d.refreshing ? `<p class="muted small" role="status">↻ ${t("i.ports.refreshingNote")}</p>` : ""}</div>
      <span class="fc-btns pt-tools">${upd ? `<button class="btn primary" id="pt-update-all">⬆ ${t("i.ports.updateAll", { n: upd })}</button>` : ""}<button class="btn" id="pt-add">＋ ${t("i.ports.addManual")}</button><button class="btn" id="pt-set">⚙</button>
        <button class="btn" id="pt-refresh">↻ ${t("i.common.update")}</button></span></div>
    <div id="pt-form"></div>
    ${pageTools({
      search: { value: PORTS_F.q },
      filters: [
        sel("mine", t("b.tools.status"), [["", t("i.ports.all")], ["rom", t("i.ports.hasRom")], ["inst", t("i.ports.installedList")], ["upd", t("i.ports.toUpdate")]]),
        srcs.length ? sel("kind", t("i.ports.f.source"), [["", t("i.ports.src.all")], ...srcs.map(([id, n]) => [id, `${t(PORT_SRC[id])} (${n})`])]) : "",
        kinds.length > 1 ? sel("type", t("a.common.type"), [["", t("i.ports.everyType")], ...kinds.map(([id, label, n]) => [id, `${t(label)} (${n})`])]) : "",
        sel("console", t("a.nav.consoles"), [["", t("i.ports.everyConsole")], ...cons.map(([id, name, n]) => [id, `${name} (${n})`])]),
      ],
      sort: toolSelect("data-sort", t("a.toolbar.sortBy"), Object.entries(PORT_SORTS).map(([k, l]) => [k, t(l)]), PORTS_F.sort),
    })}
    <div class="free-grid" id="pt-grid"></div></div>`;
  const draw = () => {
    const q = fold(PORTS_F.q);
    const items = d.items.filter((i) => (!PORTS_F.console || i.consoles.includes(PORTS_F.console))
      && (!PORTS_F.type || (i.type || "port") === PORTS_F.type)
      && (!PORTS_F.kind || i.kind === PORTS_F.kind)
      && (!PORTS_F.mine || (PORTS_F.mine === "rom" ? i.roms.length : PORTS_F.mine === "inst" ? i.installed : i.installed?.update))
      && (!q || fold(`${i.name} ${i.project} ${i.developer} ${i.tags.join(" ")}`).includes(q))).sort(SORT[PORTS_F.sort]);
    pageToolsState(pv, items.length, d.items.length, ["mine", "kind", "type", "console"].some((k) => PORTS_F[k]) || q);
    vlist(pv, $("#pt-grid", pv), items, (i) => `<div class="free-card" data-slug="${esc(i.slug)}">
      <div class="fc-cover">${i.cover ? `<img loading="lazy" src="${remoteImg(gridThumb(i.cover))}" ${gridThumb(i.cover) !== i.cover ? `data-fb="${esc(remoteImg(i.cover))}"` : ""} alt="" data-onerr="remove">` : ""}
        <span class="fc-kind">${esc((i.type && i.type !== "port" ? [t(PORT_KIND[i.type] || i.type)] : i.kind ? [t(PORT_SRC[i.kind])] : []).concat(i.consoles.map((c) => d.consoles[c] || c)).join(" · ") || t(PORT_KIND.port))}</span>
        ${i.installed?.update ? `<span class="fc-new">⬆ ${esc(i.installed.latest)}</span>` : i.installed ? `<span class="fc-owned">✓ ${t("i.common.installed")}</span>` : ""}
        ${i.roms.length ? `<span class="fc-wish pt-rom" title="${t("i.ports.hasRomTitle", { list: esc(i.roms.map((r) => r.title).join(", ")) })}">🎮 ROM</span>`
          : i.in_store?.length ? `<span class="fc-wish pt-rom" title="${t("i.ports.romInStoreTitle")}">🛒 ${t("i.ports.romInStores")}</span>` : ""}</div>
      <div class="fc-info"><b title="${esc(i.name)}">${esc(i.name)}</b>
        <span class="muted small">${esc([i.project !== i.name ? i.project : "", i.developer, i.installed?.version || i.version].filter(Boolean).join(" · "))}</span></div></div>`, { cols: () => Math.max(1, Math.floor(($("#pt-grid", pv).clientWidth + 16) / (170 + 16))), gap: 16, rowClass: "free-grid" });
    if (!items.length) $("#pt-grid", pv).innerHTML = `<p class="muted">${t("i.ports.none")}</p>`;
  };
  draw();
  const SAVED = { console: "portsConsole", type: "portsType", kind: "portsKind" };
  pv.onchange = null;  // quello della pagina di un port non serve qui
  wirePageTools(pv, {
    onSearch: (q) => { PORTS_F.q = q; draw(); },
    onFilter: (k, v) => { PORTS_F[k] = v; if (SAVED[k]) store.set(SAVED[k], v); draw(); },
    onSort: (v) => { PORTS_F.sort = v; store.set("portsSort", v); draw(); },
    onReset: () => {  // Azzera: filtri e ricerca, l'ordinamento resta
      for (const k of ["mine", "kind", "type", "console"]) PORTS_F[k] = "";
      for (const k of Object.values(SAVED)) store.set(k, "");
      PORTS_F.q = "";
      draw();
    },
  });
  pv.onclick = async (e) => {
    const o = e.target.closest("[data-open]");
    if (o) { e.preventDefault(); api("/api/open", { body: { url: o.dataset.open } }); return; }
    if (e.target.id === "pt-update-all") {
      // un'installazione alla volta: il server ne accetta una sola, qui si aspetta la fine di ciascuna
      const todo = d.items.filter((i) => i.installed?.update);
      if (!todo.length) return;
      $("#pt-form", pv).innerHTML = `<div class="d-note"><p class="small" id="pt-all-msg"></p></div>`;
      e.target.disabled = true;
      for (let n = 0; n < todo.length; n++) {
        const msg = $("#pt-all-msg", pv);
        if (msg) msg.textContent = t("i.ports.updating", { n: n + 1, of: todo.length, name: todo[n].name });
        try { await api(`/api/ports/${encodeURIComponent(todo[n].slug)}/update`, { body: { slug: todo[n].slug } }); }
        catch (err) { toast(`${todo[n].name}: ${err.message}`, true); continue; }
        let j;
        do {
          await new Promise((ok) => setTimeout(ok, 1000));
          j = await api("/api/ports/job").catch(() => ({ status: "done" }));
        } while (j.status === "running");
        if (j.status === "error") toast(`${todo[n].name}: ${j.log.slice(-1)[0] || t("i.ports.updateFailed")}`, true);
      }
      toast(t("i.ports.updateDone"));
      pollStores(true);
      S.ports = null;
      return renderPorts(pv);
    }
    if (e.target.id === "pt-refresh") return renderPorts(pv, true);
    if (e.target.id === "pt-set") {
      $("#pt-form", pv).innerHTML = `<div class="d-note"><p class="small">${t("i.ports.dirLabel")}</p>
        <input class="field" id="pt-dir" value="${esc(d.dir)}" style="width:100%">
        <p class="small">${t("i.ports.tokenLabel")} ${d.token ? `· <b>${t("i.ports.tokenSet")}</b>` : ""}</p>
        <input class="field" id="pt-tok" type="password" placeholder="${d.token ? t("i.ports.tokenKeep") : "ghp_…"}" style="width:100%">
        ${[["gitlab", "i.ports.tokenGitlab", "glpat-…"], ["forgejo", "i.ports.tokenForgejo", "Codeberg / Forgejo"]].map(([k, l, ph]) => `<p class="small">${t(l)} ${d.tokens?.[k] ? `· <b>${t("i.ports.tokenSet")}</b>` : ""}</p>
        <input class="field" id="pt-tok-${k}" type="password" placeholder="${d.tokens?.[k] ? t("i.ports.tokenKeep") : esc(ph)}" style="width:100%">`).join("")}
        <p class="small">${t("i.ports.shortDir")}</p>
        <input class="field" id="pt-short-dir" value="${esc(d.short_dir || "")}" placeholder="${t("i.ports.auto")}" style="width:100%">
        <label class="small" style="display:flex;gap:6px;align-items:center;margin-top:8px">
          <input type="checkbox" id="pt-auto"${d.auto ? " checked" : ""}> ${t("i.ports.autoUpdate")}</label>
        <p><button class="btn primary" id="pt-set-save">${t("i.common.save")}</button></p></div>`;
      return;
    }
    if (e.target.id === "pt-set-save") {
      const body = { dir: $("#pt-dir", pv).value, auto: $("#pt-auto", pv).checked, short_dir: $("#pt-short-dir", pv).value };

      if ($("#pt-tok", pv).value) body.token = $("#pt-tok", pv).value;
      for (const k of ["gitlab", "forgejo"]) if ($(`#pt-tok-${k}`, pv).value) body[`${k}_token`] = $(`#pt-tok-${k}`, pv).value;
      try { await api("/api/ports-settings", { body }); } catch (err) { return toast(err.message, true); }
      toast(t("i.ports.savedSettings"));
      return renderPorts(pv);
    }
    if (e.target.id === "pt-add") {
      $("#pt-form", pv).innerHTML = `<div class="d-note"><p class="small">${t("i.ports.addHelp")}</p>
        <input class="field" id="pt-repo" placeholder="utente/progetto" style="width:100%">
        <input class="field" id="pt-folder" placeholder="${t("i.ports.orFolder")}" style="width:100%">
        <input class="field" id="pt-name" placeholder="${t("i.ports.nameOpt")}">
        <select class="field" id="pt-con"><option value="">${t("i.ports.originalConsole")}</option>${cons.map(([id, name]) => `<option value="${esc(id)}">${esc(name)}</option>`).join("")}</select>
        <p><button class="btn primary" id="pt-add-go">${t("i.ports.add")}</button></p></div>`;
      return;
    }
    if (e.target.id === "pt-add-go") {
      const body = { repo: $("#pt-repo", pv).value, folder: $("#pt-folder", pv).value, name: $("#pt-name", pv).value, console: $("#pt-con", pv).value };
      let r;
      try { r = await api("/api/ports/manual", { body }); } catch (err) { return toast(err.message, true); }
      if (r.status === "running") { PORTS_F.open = null; return followPortJob(pv); }
      toast(t("i.ports.added", { name: r.name }));
      pollStores(true);
      return renderPorts(pv);
    }
    const c = e.target.closest(".free-card");
    if (c) { PORTS_F.open = c.dataset.slug; renderPort(pv, c.dataset.slug); }
  };
}

/** Copertine di SteamGridDB: la miniatura (~50 KB) invece del PNG originale (~700 KB). */
const gridThumb = (u) => u.replace(/^(https:\/\/cdn2\.steamgriddb\.com)\/grid\/(\w+)\.\w+$/, "$1/thumb/$2.jpg");

function portsBadge(d) {
  const n = d.items.filter((i) => i.installed?.update).length;
  $("#cnt-ports").textContent = n ? `⬆ ${n}` : "";
}

async function renderPort(pv, slug) {
  if (!S.ports) { try { S.ports = await api("/api/ports"); } catch (e) { return toast(e.message, true); } }
  const i = S.ports.items.find((x) => x.slug === slug);
  if (!i) { PORTS_F.open = null; return renderPorts(pv); }
  const inst = i.installed;
  let m = null;
  if (inst) { try { m = await api(`/api/ports/${encodeURIComponent(slug)}`); } catch { /* cartella sparita: si vede come non installato */ } }
  const cname = (c) => S.ports.consoles[c] || c;
  const romFile = (r) => r.file.split(/[\\/]/).pop();
  pv.innerHTML = `<div class="page port-page">
    <p><button class="btn" id="pt-back">← ${t("i.ports.title")}</button></p>
    ${i.hero ? `<div class="pt-hero"><img src="${remoteImg(i.hero)}" alt="" data-onerr="parent"></div>` : ""}
    <h2>${esc(i.name)}</h2>
    <p class="muted">${esc([i.type && i.type !== "port" ? t(PORT_KIND[i.type]) : "", i.project !== i.name ? i.project : "", i.consoles.map(cname).join(", "), i.developer, inst ? `${t("i.ports.installedVer", { v: inst.version })}${inst.sha256 ? ` ✓ ${t("i.ports.verified")}` : ""}` : i.version ? t("i.ports.latestVer", { v: i.version }) : ""].filter(Boolean).join(" · "))}</p>
    ${i.broken ? `<p class="warn small">⚠ ${t(i.broken === 1 ? "i.ports.broken1" : "i.ports.brokenN", { n: i.broken })}</p>` : ""}
    <p>${esc(i.description)}</p>
    <div class="d-actions">
      ${!inst ? `<button class="btn primary" id="pt-install">⬇ ${t("i.common.install")}</button>`
        : `<button class="btn primary" id="pt-play">▶ ${t("i.ports.play")}</button>${inst.game_id ? `<button class="btn" id="pt-lib">${t("i.ports.libCard")}</button>
             <button class="btn" id="pt-folder">📁 ${t("i.ports.folder")}</button>` : ""}
           ${inst.update ? `<button class="btn primary" id="pt-update">⬆ ${t("i.ports.updateTo", { v: esc(inst.latest) })}</button>
             <button class="btn" id="pt-skip" title="${t("i.ports.skipTitle")}">${t("i.ports.skip")}</button>` : ""}
           ${inst.repo_url ? `<button class="btn" data-open="${esc(inst.repo_url)}">${t("i.ports.project")} ↗</button>` : ""}
           <button class="btn" id="pt-remove">🗑 ${t("i.ports.uninstall")}</button>`}
    </div>
    ${m && m.path ? `<div class="d-note"><p class="warn small">⚠ ${t("i.ports.pathLong", { len: m.path.length, limit: m.path.limit })}</p>
      <p class="small">${m.path.short ? t("i.ports.moveShort", { p: esc(m.path.short) }) : t("i.ports.moveNone")}</p>
      ${m.path.short ? `<p><button class="btn primary" id="pt-short">📦 ${t("i.ports.moveButton")}</button></p>` : ""}</div>` : ""}
    <div id="pt-job"></div>
    ${m ? `<div class="d-h">${t("i.ports.versions")}</div>
      ${inst.pin ? `<p class="small">🔒 ${t("i.ports.pinned", { v: esc(inst.pin) })} <button class="btn" id="pt-unpin">${t("i.ports.unpin")}</button></p>` : ""}
      ${inst.update && inst.notes ? `<details class="small"><summary>${t("i.ports.notes", { v: esc(inst.latest) })}</summary><pre class="pt-notes">${esc(inst.notes)}</pre></details>` : ""}
      <label class="small">${t("i.ports.autoLabel")} <select class="field" id="pt-auto">
        ${[["", "i.ports.autoDefault"], ["1", "i.ports.autoOn"], ["0", "i.ports.autoOff"]].map(([v, k]) => `<option value="${esc(v)}"${v === (inst.auto == null ? "" : inst.auto ? "1" : "0") ? " selected" : ""}>${t(k)}</option>`).join("")}</select></label>
      <div id="pt-versions"><button class="btn" id="pt-versions-load">${t("i.ports.otherVersions")}</button></div>` : ""}
    ${m && m.candidates.length > 1 ? `<div class="d-h">${t("i.ports.exe")}</div>
      <select class="field" id="pt-exe">${m.candidates.map((x) => `<option${x === m.exe ? " selected" : ""}>${esc(x)}</option>`).join("")}</select>` : ""}
    ${m ? `<div class="d-h">${t("i.ports.window")}</div>
      <select class="field" id="pt-window">${Object.entries(WINDOW_MODES).map(([k, l]) => `<option value="${k}"${k === (m.window || "") ? " selected" : ""}>${t(l)}</option>`).join("")}</select>` : ""}
    ${i.type === "port" || i.roms.length || i.in_store?.length ? `<div class="d-h">${t("i.ports.romOriginal")}</div>
    ${i.roms.length ? i.roms.map((r) => `<div class="sv-row"><span>🎮 ${esc(r.title)}${r.verify === "verificata" ? ` <span class="small" title="${t("i.ports.romVerifiedT")}">✓ ${t("i.ports.romVerified")}</span>`
        : r.verify === "sconosciuta" ? ` <span class="warn small" title="${t("i.ports.romUnknownT")}">⚠ ${t("i.ports.romUnknown")}</span>` : ""}</span><span class="muted small" title="${esc(r.file)}">${esc(romFile(r))}</span>
        ${i.pozzo?.setup === "in-app" ? `<button class="btn" data-copy-rom="${esc(r.file)}" title="${t("i.ports.copyRomPathT")}">📋 ${t("i.ports.copyRomPath")}</button>` : ""}
        ${i.pozzo?.reveal ? `<a href="#" class="small" data-game-folder="${r.id}">${t("i.ports.showInFolder")}</a>` : ""}
        <button class="btn" data-game="${r.id}">${t("i.common.open")}</button></div>`).join("")
      : i.in_store?.length ? `<p class="warn small">${t("i.ports.noRomStores")}</p>`
        + i.in_store.map((r) => `<div class="sv-row"><span>🛒 ${esc(r.title)}</span><span class="muted small">${esc(platName(r.platform))}</span>
        <button class="btn primary" data-game="${r.id}">⬇ ${t("i.ports.downloadRom")}</button></div>`).join("")
      : `<p class="muted small">${t("i.ports.noRomLib")}</p>`}` : ""}
    ${m && m.setup.length ? m.setup.map((s) => `<div class="sv-row"><span>${esc(s.label)} <span class="muted small">→ ${esc(s.destination)}${s.accepted.filter(Boolean).length ? ` (${esc(s.accepted.filter(Boolean).join(", "))})` : ""}</span></span>
        ${s.present ? `<span class="muted small">✓ ${t("i.ports.present")}</span>` : ""}
        ${i.roms.length ? `<button class="btn" data-setup="${esc(s.id)}">${s.present ? t("i.ports.recopy") : t("i.ports.copyFromLib")}</button>` : ""}
        <button class="btn" data-setup-pick="${esc(s.id)}" title="${t("i.ports.pickRomT")}">📂 ${t("i.ports.pickRom")}</button></div>`).join("")
      : inst && i.roms.length ? `<p class="muted small">${t("i.ports.askRom", { f: esc(romFile(i.roms[0])) })}
        (<a href="#" data-game-folder="${i.roms[0].id}">${t("i.ports.showInFolder")}</a>).</p>` : ""}
    ${i.pozzo?.first_run ? `<p class="small">💡 ${t("i.ports.firstRun")}: ${esc(i.pozzo.first_run)}</p>` : ""}
    ${m ? `<p class="muted small">${t("i.ports.userFiles", { n: m.user_files })}
      ${t("i.ports.userFiles2")}</p>` : ""}
    ${m && m.mods ? `<div class="d-h">${t("i.ports.mods")}</div><div id="pt-mods"><button class="btn" id="pt-mods-load">${t("i.ports.showMods")}</button></div>` : ""}
  </div>`;
  pv.onclick = async (e) => {
    const t = e.target, enc = encodeURIComponent(slug);
    const o = t.closest("[data-open]");
    if (o) { e.preventDefault(); api("/api/open", { body: { url: o.dataset.open } }); return; }
    if (t.id === "pt-back") { PORTS_F.open = null; return renderPorts(pv); }
    if (t.id === "pt-install" || t.id === "pt-update") {
      try { await api(t.id === "pt-install" ? "/api/ports/install" : `/api/ports/${enc}/update`, { body: { slug } }); } catch (err) { return toast(err.message, true); }
      return followPortJob(pv);
    }
    if (t.id === "pt-play") {
      if (inst.game_id) { await play(inst.game_id); return renderPort(pv, slug); }
      try {
        let r = await api(`/api/ports/${enc}/play`, { body: {} });
        if (r.ask) { const w = await askWindow(); if (!w) return; r = await api(`/api/ports/${enc}/play`, { body: w }); }
        pollRunning();
      } catch (err) { toast(err.message, true); }
      return renderPort(pv, slug); // «ricorda» cambia il menu della modalità
    }
    if (t.id === "pt-lib") return openDetail(inst.game_id);
    if (t.id === "pt-folder") return api(`/api/game/${inst.game_id}/open-folder`, { body: {} }).catch((err) => toast(err.message, true));
    if (t.id === "pt-skip") {
      await api(`/api/ports/${enc}/skip`, { body: { version: inst.latest } }).catch((err) => toast(err.message, true));
      S.ports = null;
      return renderPort(pv, slug);
    }
    if (t.id === "pt-short") {
      const p = m.path;
      if (!confirm(window.t("i.ports.confirmShort", { name: i.name, path: p.short, limit: p.limit, len: p.length }))) return;
      t.disabled = true;
      try { await api(`/api/ports/${enc}/short-path`, { body: {} }); } catch (err) { t.disabled = false; return toast(err.message, true); }
      return followPortJob(pv, window.t("i.ports.movedShort"));
    }
    if (t.id === "pt-remove") {
      if (!confirm(window.t("i.ports.confirmUninstall", { name: i.name }))) return;
      try { await api(`/api/ports/${enc}/uninstall`, { body: {} }); } catch (err) { return toast(err.message, true); }
      toast(window.t("i.ports.uninstalled", { name: i.name }));
      pollStores(true);
      S.ports = null;
      return renderPort(pv, slug);
    }
    if (t.dataset.game) return openDetail(+t.dataset.game);
    if (t.dataset.gameFolder) { e.preventDefault(); return api(`/api/game/${t.dataset.gameFolder}/open-folder`, { body: {} }).catch((err) => toast(err.message, true)); }
    if (t.dataset.setup || t.dataset.setupPick) {
      const path = t.dataset.setupPick ? await pickPath("file") : "";
      if (t.dataset.setupPick && !path) return;
      t.disabled = true;
      try { const r = await api(`/api/ports/${enc}/rom`, { body: { id: t.dataset.setup || t.dataset.setupPick, path } }); toast(window.t("i.ports.romCopied", { path: r.path })); }
      catch (err) { t.disabled = false; return toast(err.message, true); }
      return renderPort(pv, slug);
    }
    if (t.id === "pt-mods-load" || t.dataset.mod || t.dataset.modDel) return portMods(pv, slug, t);
    if (t.id === "pt-versions-load") return portVersions(slug);
    if (t.dataset.copyRom) {  // il recomp chiede la ROM nel suo menu: si incolla il percorso
      return navigator.clipboard.writeText(t.dataset.copyRom).then(() => toast(window.t("i.ports.romPathCopied")), (err) => toast(err.message, true));
    }
    if (t.id === "pt-unpin") {
      try { await api(`/api/ports/${enc}/prefs`, { body: { pin: null } }); } catch (err) { return toast(err.message, true); }
      S.ports = null;
      return renderPort(pv, slug);
    }
    if (t.id === "pt-ver-install" || t.dataset.rollback) {
      const tag = t.dataset.rollback || $("#pt-ver").value;
      if (!confirm(window.t("i.ports.confirmVersion", { v: tag }))) return;
      try {
        await api(t.dataset.rollback ? `/api/ports/${enc}/rollback` : "/api/ports/install",
          { body: t.dataset.rollback ? { version: tag } : { slug, tag } });
      } catch (err) { return toast(err.message, true); }
      return followPortJob(pv);
    }
  };
  pv.onchange = async (e) => {
    if (e.target.id === "pt-auto") {
      const v = e.target.value;
      try { await api(`/api/ports/${encodeURIComponent(slug)}/prefs`, { body: { auto: v === "" ? null : v === "1" } }); } catch (err) { return toast(err.message, true); }
      return toast(t("i.ports.savedAuto"));
    }
    if (e.target.id === "pt-window") {
      try { await api(`/api/ports/${encodeURIComponent(slug)}/window`, { body: { window: e.target.value } }); } catch (err) { return toast(err.message, true); }
      return toast(t("i.ports.savedMode"));
    }
    if (e.target.id !== "pt-exe") return;
    try { await api(`/api/ports/${encodeURIComponent(slug)}/exe`, { body: { exe: e.target.value } }); } catch (err) { return toast(err.message, true); }
    toast(t("i.ports.savedExe"));
    pollStores(true);
  };
  const j = await api("/api/ports/job").catch(() => null);
  if (j && j.status === "running" && j.slug === slug) followPortJob(pv);
}

async function portMods(pv, slug, t) {
  const enc = encodeURIComponent(slug), box = $("#pt-mods", pv);
  try {
    if (t.dataset.mod) { t.disabled = true; await api(`/api/mods/${enc}/install`, { body: { id: t.dataset.mod } }); toast(window.t("i.ports.modInstalled")); }
    if (t.dataset.modDel) { await api(`/api/mods/${enc}/${encodeURIComponent(t.dataset.modDel)}`, { method: "DELETE" }); toast(window.t("i.ports.modRemoved")); }
  } catch (err) { t.disabled = false; return toast(err.message, true); }
  box.innerHTML = `<p class="muted">${window.t("i.ports.loadingMods")}</p>`;
  let r;
  try { r = await api(`/api/mods/${enc}`); } catch (err) { box.innerHTML = `<p class="muted">${esc(err.message)}</p>`; return; }
  box.innerHTML = `${r.links.map((l) => `<a href="#" class="small" data-open="${esc(l.url)}">${esc(l.provider)} ↗</a>`).join(" · ")}
    ${r.items.filter((x) => !x.nsfw).slice(0, 60).map((x) => `<div class="sv-row"><span><b>${esc(x.name)}</b> <span class="muted small">${esc(x.owner)} · ${esc(x.version)}</span><br>
      <span class="muted small">${esc(x.description)}</span></span>
      ${r.installed[x.id] ? `<button class="btn" data-mod-del="${esc(x.id)}">${window.t("i.ports.modRemove")}</button>` : `<button class="btn" data-mod="${esc(x.id)}">${window.t("i.common.install")}</button>`}</div>`).join("")
      || `<p class="muted small">${window.t("i.ports.noMods")}</p>`}`;
}

/** Avanzamento di installazione/aggiornamento; alla fine la libreria si aggiorna con il port. */
/** Release installabili (la scelta resta bloccata) e versioni precedenti tenute per tornare indietro. */
async function portVersions(slug) {
  const box = $("#pt-versions");
  box.innerHTML = `<p class="muted small">${t("i.ports.reading")}</p>`;
  let v;
  try { v = await api(`/api/ports/${encodeURIComponent(slug)}/versions`); } catch (err) { box.innerHTML = `<p class="warn small">${esc(err.message)}</p>`; return; }
  const rels = v.releases.filter((r) => r.tag !== v.current);
  box.innerHTML = (v.manual ? "" : rels.length ? `<p class="sv-row"><select class="field" id="pt-ver">${rels.map((r) => `<option value="${esc(r.tag)}">${esc(r.tag)}${r.prerelease ? " (beta)" : ""}</option>`).join("")}</select>
      <button class="btn" id="pt-ver-install">${t("i.ports.installVersion")}</button></p>` : `<p class="muted small">${t("i.ports.noOtherVersions")}</p>`)
    + (v.kept.length ? `<p class="small">${t("i.ports.keptVersions")}</p>` + v.kept.map((k) => `<div class="sv-row"><span>${esc(k)}</span>
      <button class="btn" data-rollback="${esc(k)}">↩ ${t("i.ports.rollback")}</button></div>`).join("") : "");
}

async function followPortJob(pv, done = t("i.ports.installedAdded")) {
  let j;
  do {
    try { j = await api("/api/ports/job"); } catch { return; }
    const box = $("#pt-job", pv);
    if (box) {
      const pct = j.total ? Math.round((j.done / j.total) * 100) : 0;
      box.innerHTML = `<p class="small">${j.status === "running" ? `⏳ ${j.total ? `${pct}% · ${fmtSize(j.done)} di ${fmtSize(j.total)}` : j.done ? fmtSize(j.done) : ""}` : ""}</p>
        <pre class="log">${esc(j.log.slice(-8).join("\n"))}</pre>`;
    }
    if (j.status === "running") await new Promise((r) => setTimeout(r, 1000));
  } while (j.status === "running");
  if (j.status === "error") return toast(j.log[j.log.length - 1] || t("i.common.installFailed"), true);
  toast(done);

  pollStores(true);
  S.ports = null;
  if (PORTS_F.open && S.view.type === "ports") renderPort(pv, PORTS_F.open);
  else if (S.view.type === "ports") renderPorts(pv);
}

/** Prezzo dei negozi di key (GG.deals), con lo sconto rispetto al prezzo pieno (es. 60 € su Steam -> 9,50 € = -84%). */
function keyPrice(w, money, full) {
  const cut = full ? Math.round((1 - w.key_price / full) * 100) : 0;
  return `<span class="wl-key" title="${t("i.ports.keyShops")}${w.key_low != null ? ` · ${t("i.ports.keyLow", { p: money(w.key_low, w.currency) })}` : ""}">🔑 `
    + `${cut > 0 ? `<span class="cut">-${cut}%</span>` : ""}<b>${money(w.key_price, w.currency)}</b>`
    + `${w.key_low != null ? `<span class="muted small">${t("i.ports.keyMin", { p: money(w.key_low, w.currency) })}</span>` : ""}</span>`;
}

/** Grafichino dello storico (un punto al giorno: il prezzo piu' basso tra store e negozi di key). */
function priceSpark(hist, money, cur) {
  const pts = (hist || []).map(([d, p, k]) => [d, Math.min(...[p, k].filter((v) => v != null))]).filter(([, v]) => isFinite(v));
  if (pts.length < 2) return "";
  const vs = pts.map(([, v]) => v), lo = Math.min(...vs), hi = Math.max(...vs), W = 90, H = 22;
  const xy = pts.map(([, v], i) => `${(i / (pts.length - 1) * W).toFixed(1)},${(hi === lo ? H / 2 : H - 2 - (v - lo) / (hi - lo) * (H - 4)).toFixed(1)}`);
  return `<span class="wl-spark" title="${t("i.ports.sparkTitle", { d: pts[0][0], lo: money(lo, cur), hi: money(hi, cur) })}">`
    + `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}"><polyline points="${xy.join(" ")}" fill="none" stroke="currentColor" stroke-width="1.5"/></svg>`
    + `${t("i.ports.sparkMin", { p: money(lo, cur) })}</span>`;
}
