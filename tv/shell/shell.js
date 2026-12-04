"use strict";
/* App installata sulla TV (LG webOS / Samsung Tizen): chiede l'indirizzo del PC e apre la TV di Pozzo servita dal PC
   (http://indirizzo/tv/). L'interfaccia vera arriva con Pozzo: aggiornando Pozzo si aggiorna anche la TV.
   JavaScript del 2017 e nessuna libreria: gira anche sulle TV del 2019. */

var T = {  // pochi testi: il guscio non ha ancora il PC da cui scaricare le traduzioni
  it: ["Scrivi l'indirizzo che il PC mostra in Impostazioni › Telefono › App per la TV.", "Connetti", "PC non raggiungibile: Pozzo è aperto e l'App per la TV è attiva?"],
  en: ["Type the address your PC shows in Settings › Phone › TV app.", "Connect", "PC not reachable: is Pozzo open with the TV app turned on?"],
  de: ["Gib die Adresse ein, die der PC unter Einstellungen › Telefon › TV-App anzeigt.", "Verbinden", "PC nicht erreichbar: Ist Pozzo geöffnet und die TV-App aktiv?"],
  es: ["Escribe la dirección que muestra el PC en Ajustes › Teléfono › App para la TV.", "Conectar", "PC no disponible: ¿Pozzo está abierto con la app para la TV activada?"],
  fr: ["Saisis l'adresse affichée par le PC dans Paramètres › Téléphone › App TV.", "Connecter", "PC injoignable : Pozzo est-il ouvert avec l'app TV activée ?"],
  "pt-BR": ["Digite o endereço que o PC mostra em Configurações › Telefone › App para TV.", "Conectar", "PC inacessível: o Pozzo está aberto com o app para TV ativado?"],
};
var lang = navigator.language || "en";
var S = T[lang] || T[lang.split("-")[0]] || T.en;
var addr = document.getElementById("addr"), go = document.getElementById("go"), err = document.getElementById("err");
document.getElementById("hint").textContent = S[0];
go.textContent = S[1];

function saved() { try { return localStorage.getItem("pozzo.addr") || ""; } catch (e) { return ""; } }
function base(v) {
  v = v.trim().replace(/^https?:\/\//, "").replace(/\/.*$/, "");
  return v && v.indexOf(":") < 0 ? v + ":8767" : v;  // porta predefinita: quella del telefono (8766) + 1
}

function connect() {
  var b = base(addr.value);
  if (!b) return;
  err.textContent = "";
  go.disabled = true;
  var done = false, timer = setTimeout(function () { fail(); }, 6000);
  function fail() { if (done) return; done = true; go.disabled = false; err.textContent = S[2]; }
  fetch("http://" + b + "/tv/api/hello").then(function (r) { return r.json(); }).then(function (h) {
    if (done || h.app !== "pozzo") return fail();
    done = true; clearTimeout(timer);
    try { localStorage.setItem("pozzo.addr", b); } catch (e) { /* senza memoria si riscrive la prossima volta */ }
    location.href = "http://" + b + "/tv/";  // Indietro dalla libreria torna qui
  }, fail);
}

// fuoco: frecce su/giu' tra campo e pulsante, OK conferma; Indietro chiude l'app
var items = [addr, go], idx = saved() ? 1 : 0;
function focus(i) {
  idx = i;
  items.forEach(function (el, j) { el.classList.toggle("on", j === i); });
  items[i].focus();
}
function exit() {
  try { if (window.tizen) return tizen.application.getCurrentApplication().exit(); } catch (e) { /* */ }
  try { if (window.webOS && webOS.platformBack) return webOS.platformBack(); } catch (e) { /* */ }
  window.close();
}
document.addEventListener("keydown", function (e) {
  var k = e.keyCode;
  if (k === 38 || k === 40) { e.preventDefault(); focus(k === 38 ? 0 : 1); }
  else if (k === 13 && idx === 1) { e.preventDefault(); connect(); }  // OK sul campo: apre la tastiera della TV
  else if (k === 461 || k === 10009) { e.preventDefault(); exit(); }
});
go.onclick = connect;
addr.value = saved();
focus(idx);
