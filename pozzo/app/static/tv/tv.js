"use strict";
/* Pozzo Launcher - TV: libreria col telecomando (frecce, OK, Indietro), avvio e chiusura dei giochi sul PC.
   JavaScript del 2017 (niente ?. e ??): i browser delle TV LG/Samsung del 2019-2021 non li capiscono. */

var $ = function (s, el) { return (el || document).querySelector(s); };
var esc = function (s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); };
var hue = function (s) { var h = 0; for (var i = 0; i < s.length; i++) h = (h * 31 + s.charCodeAt(i)) % 360; return h; };
var STR = {};
// copertina mancante: resta il riquadro col titolo (niente onerror inline: la CSP lo blocca)
document.addEventListener("error", function (e) { if (e.target.tagName === "IMG") e.target.remove(); }, true);
function t(key, p) {
  var s = STR[key] || key;
  return p ? s.replace(/\{(\w+)\}/g, function (m, k) { return k in p ? p[k] : m; }) : s;
}
var KEY = { left: 37, up: 38, right: 39, down: 40, ok: 13 };
var BACK = [461, 10009, 27, 8];  // webOS, Tizen, Esc e Backspace (browser del PC, per provarla)
var SHORT = { megadrive: "MD", psx: "PS1", ps2: "PS2", ps3: "PS3", psp: "PSP", gc: "GC", wiiu: "WII U", "switch": "SWITCH",
  nds: "DS", "3ds": "3DS", n64: "N64", snes: "SNES", nes: "NES", gba: "GBA", gb: "GB", gbc: "GBC", wii: "WII", dreamcast: "DC" };

function api(path, body) {
  var init = { method: body ? "POST" : "GET", headers: { "Content-Type": "application/json" }, credentials: "same-origin" };
  if (body) init.body = JSON.stringify(body);
  return fetch(path, init).then(function (r) {
    if (r.status === 401) { showPair(); throw new Error(""); }
    if (!r.ok) return r.json().then(function (j) { throw new Error(j.detail || r.statusText); }, function () { throw new Error(r.statusText); });
    return r.status === 204 ? null : r.json();
  });
}

var toastT = 0;
function toast(msg, err) {
  if (!msg) return;
  var el = $("#toast");
  el.textContent = msg; el.className = err ? "err" : ""; el.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(function () { el.hidden = true; }, 3500);
}

function loadI18n() {
  return fetch("/api/i18n").then(function (r) { return r.json(); }).then(function (d) {
    var want = navigator.language || "it", list = d.languages || [];
    var lang = [want, want.split("-")[0]].filter(function (l) { return list.indexOf(l) >= 0; })[0] || "en";
    document.documentElement.lang = lang;
    return fetch("/api/i18n/" + lang).then(function (r) { return r.json(); });
  }).then(function (d) {
    STR = d.strings || {};
    [].forEach.call(document.querySelectorAll("[data-i18n]"), function (e) { e.textContent = t(e.getAttribute("data-i18n")); });
  }).catch(function () { /* restano i testi italiani dell'HTML */ });
}

/* ------------------------------------------------------------------ fuoco con le frecce */
var cur = null;
function focus(el) {
  if (!el) return;
  if (cur) cur.classList.remove("on");
  cur = el; el.classList.add("on");
  if (el.scrollIntoView) el.scrollIntoView({ block: "center", behavior: "smooth" });
  if (el.dataset.i && +el.dataset.i >= LIB.shown - 12) moreCards();
}
function layer() { return !$("#detail").hidden ? $("#detail") : !$("#pair").hidden ? $("#pair") : $("#lib"); }
function move(dir) {
  var items = [].slice.call(layer().querySelectorAll(".f")).filter(function (e) { return e.offsetParent; });
  if (!cur || items.indexOf(cur) < 0) return focus(items[0]);
  var a = cur.getBoundingClientRect(), ax = a.left + a.width / 2, ay = a.top + a.height / 2, best = null, bs = 1e9;
  items.forEach(function (e) {
    if (e === cur) return;
    var b = e.getBoundingClientRect(), dx = b.left + b.width / 2 - ax, dy = b.top + b.height / 2 - ay;
    var main = dir === "left" ? -dx : dir === "right" ? dx : dir === "up" ? -dy : dy;
    var side = dir === "left" || dir === "right" ? Math.abs(dy) : Math.abs(dx);
    if (main <= 1) return;
    var s = main + side * 3;  // prima la stessa riga/colonna, poi la piu' vicina
    if (s < bs) { bs = s; best = e; }
  });
  if (best) focus(best);
}
document.addEventListener("keydown", function (e) {
  var k = e.keyCode;
  if (k === KEY.left || k === KEY.right || k === KEY.up || k === KEY.down) {
    e.preventDefault();
    move(k === KEY.left ? "left" : k === KEY.right ? "right" : k === KEY.up ? "up" : "down");
  } else if (k === KEY.ok) {
    e.preventDefault();
    if (cur) cur.click();
  } else if (BACK.indexOf(k) >= 0) {
    e.preventDefault();
    back();
  } else if (!$("#pair").hidden && ((k >= 48 && k <= 57) || (k >= 96 && k <= 105))) {
    digit(String(k >= 96 ? k - 96 : k - 48));  // tasti numerici o tastierino numerico
  }
});
function back() {
  if (!$("#detail").hidden) return closeDetail();
  // radice: si torna all'app installata sulla TV (scelta del PC, uscita)
  if (history.length > 1) history.back();
}

/* ------------------------------------------------------------------ abbinamento */
var CODE = "";
function showPair() {
  clearTimeout(runT);
  $("#lib").hidden = true; $("#detail").hidden = true; $("#pair").hidden = false;
  CODE = ""; drawCode();
  var keys = ["1", "2", "3", "4", "5", "6", "7", "8", "9", "⌫", "0", "OK"];
  $("#pair-pad").innerHTML = keys.map(function (k) {
    return '<button class="f' + (k === "OK" ? " primary" : "") + '" data-k="' + k + '">' + k + "</button>";
  }).join("");
  focus($("#pair-pad [data-k='1']"));
}
function drawCode() { $("#pair-code").textContent = (CODE + "______").slice(0, 6); }
function digit(d) {
  if (CODE.length < 6) CODE += d;
  drawCode();
  if (CODE.length === 6) pair();
}
$("#pair-pad").onclick = function (e) {
  var k = e.target.getAttribute("data-k");
  if (!k) return;
  if (k === "⌫") { CODE = CODE.slice(0, -1); drawCode(); }
  else if (k === "OK") pair();
  else digit(k);
};
function pair() {
  $("#pair-err").textContent = "";
  var name = /Web0S|webOS/i.test(navigator.userAgent) ? "LG TV" : /Tizen/i.test(navigator.userAgent) ? "Samsung TV" : "TV";
  api("/tv/api/pair", { code: CODE, name: name }).then(start, function (e) {
    $("#pair-err").textContent = e.message; CODE = ""; drawCode();
  });
}

/* ------------------------------------------------------------------ libreria */
var LIB = { games: [], tab: "recent", items: [], shown: 0 };
var TABS = [["recent", "k.tv.recent"], ["fav", "k.tv.favs"], ["pc", "k.tv.pc"], ["all", "k.tv.all"]];

function decode(lib) {  // stesso formato compatto della libreria del telefono (m.js)
  var gc = {}, rc = {};
  lib.games.cols.forEach(function (c, i) { gc[c] = i; });
  lib.groups.cols.forEach(function (c, i) { rc[c] = i; });
  var groups = lib.groups.rows;
  LIB.games = lib.games.rows.map(function (r) {
    var g = groups[r[gc.group]];
    return { id: r[gc.id], title: r[gc.title], sort: r[gc.sort] || r[gc.title], platform: r[gc.platform], cover: r[gc.cover],
      store: r[gc.store] || null, primary: g[rc.primary] === r[gc.id], fav: g[rc.favorite], hidden: g[rc.hidden],
      last: g[rc.last_played], playtime: g[rc.playtime] };
  }).filter(function (g) { return g.primary && !g.hidden && g.store !== "online"; });
}

function pick() {
  var gs = LIB.games.slice(), by = function (a, b) { return String(a.sort).localeCompare(String(b.sort)); };
  if (LIB.tab === "recent") return gs.filter(function (g) { return g.last; }).sort(function (a, b) { return b.last - a.last; });
  if (LIB.tab === "fav") return gs.filter(function (g) { return g.fav; }).sort(by);
  if (LIB.tab === "pc") return gs.filter(function (g) { return g.store; }).sort(by);
  return gs.sort(by);
}

function card(g, i) {
  var tag = g.store ? "PC" : (SHORT[g.platform] || String(g.platform).toUpperCase());
  return '<div class="card f" data-i="' + i + '" data-id="' + g.id + '"><div class="cv" style="--h:' + hue(g.title) + '"><div class="ph">'
    + esc(g.title) + "</div>" + (g.cover ? '<img src="/img/' + g.id + '/cover?w=300" alt="">' : "")
    + '<span class="tag">' + esc(tag) + '</span></div><div class="t">' + esc(g.title) + "</div></div>";
}
function moreCards() {
  var next = LIB.items.slice(LIB.shown, LIB.shown + 60);
  if (!next.length) return;
  $("#grid").insertAdjacentHTML("beforeend", next.map(function (g, j) { return card(g, LIB.shown + j); }).join(""));
  LIB.shown += next.length;
}
function renderLib(keepTab) {
  // niente giocati di recente (prima volta): si parte da «Tutti»
  if (!keepTab && LIB.tab === "recent" && !LIB.games.some(function (g) { return g.last; })) LIB.tab = "all";
  $("#tabs").innerHTML = TABS.map(function (x) {
    return '<button class="f' + (x[0] === LIB.tab ? " sel" : "") + '" data-tab="' + x[0] + '">' + esc(t(x[1])) + "</button>";
  }).join("");
  LIB.items = pick(); LIB.shown = 0;
  $("#grid").innerHTML = "";
  $("#grid").scrollTop = 0;
  moreCards();
  $("#empty").hidden = LIB.items.length > 0;
}
$("#tabs").onclick = function (e) {
  var tab = e.target.getAttribute("data-tab");
  if (!tab) return;
  LIB.tab = tab; renderLib(true);
  focus($("#tabs [data-tab='" + tab + "']"));
};
$("#grid").onclick = function (e) {
  var c = e.target.closest ? e.target.closest(".card") : null;
  if (c) openDetail(+c.getAttribute("data-id"), c);
};

/* ------------------------------------------------------------------ dettaglio */
var back_to = null;
function hours(s) {
  var h = Math.floor((s || 0) / 3600), m = Math.round(((s || 0) % 3600) / 60);
  return h ? h + " h " + m + " min" : m + " min";
}
function openDetail(id, from) {
  var g = LIB.games.filter(function (x) { return x.id === id; })[0];
  if (!g) return;
  back_to = from;
  var d = $("#detail");
  d.innerHTML = '<div class="cv" style="--h:' + hue(g.title) + '"><div class="ph">' + esc(g.title) + "</div>"
    + (g.cover ? '<img src="/img/' + g.id + '/cover?w=500" alt="">' : "") + "</div>"
    + "<div><h2>" + esc(g.title) + '</h2><p class="muted">' + esc(g.store ? "PC" : (SHORT[g.platform] || g.platform))
    + (g.playtime ? " · " + esc(t("k.tv.playtime", { t: hours(g.playtime) })) : "") + "</p>"
    + '<button class="f primary" id="d-play">' + esc(t("k.m.play")) + '</button><button class="f" id="d-back">' + esc(t("k.tv.back")) + "</button>"
    + '<p class="muted hint">' + esc(t("k.tv.stream")) + "</p></div>";
  d.hidden = false;
  focus($("#d-play"));
  $("#d-back").onclick = closeDetail;
  $("#d-play").onclick = function () {
    api("/api/game/" + id + "/play", {}).then(function () {
      toast(t("k.tv.started", { title: g.title })); closeDetail(); pollRun(true);
    }, function (e) { toast(e.message, true); });
  };
}
function closeDetail() {
  $("#detail").hidden = true;
  focus(back_to && back_to.isConnected !== false ? back_to : $("#grid .card"));
}

/* ------------------------------------------------------------------ gioco in esecuzione */
var runT = 0;
function pollRun(soon) {
  api("/api/running").then(function (r) { return r; }, function () { return {}; }).then(function (r) {
    var on = ["starting", "extracting", "running"].indexOf(r.status) >= 0, el = $("#run");
    var had = !el.hidden;
    el.hidden = !on;
    if (on) el.innerHTML = '<span class="dot"></span><span class="muted">' + esc(t("k.tv.running")) + "</span><b>" + esc(r.title) + "</b>"
      + '<button class="f" id="run-stop">✕ ' + esc(t("k.tv.stop")) + "</button>";
    if (had && !on && cur && !cur.offsetParent) focus($("#tabs .sel"));  // il fuoco era sul pulsante sparito
    clearTimeout(runT);
    runT = setTimeout(pollRun, on || soon ? 2000 : 6000);
  });
}
$("#run").onclick = function (e) {
  if (e.target.id !== "run-stop") return;
  api("/api/running/stop", {}).then(function () { pollRun(true); }, function (err) { toast(err.message, true); });
};

/* ------------------------------------------------------------------ avvio */
function start() {
  $("#pair").hidden = true;
  return api("/api/library?part=owned").then(function (lib) {
    decode(lib);
    $("#lib").hidden = false;
    renderLib();
    focus($("#grid .card") || $("#tabs .sel"));
    pollRun();
  }, function (e) { toast(e.message, true); });
}

loadI18n().then(function () {
  return fetch("/tv/api/hello", { credentials: "same-origin" }).then(function (r) { return r.json(); });
}).then(function (h) { return h.paired ? start() : showPair(); }, function () { toast(t("k.tv.offline"), true); });
