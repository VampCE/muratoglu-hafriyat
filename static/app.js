"use strict";
const csrf = document.body.dataset.csrf;
const fold = s => s.toLocaleLowerCase("tr").replace(/[çğıöşüâîû]/g, c => "cgiosuaiu"["çğıöşüâîû".indexOf(c)]).replace(/[^a-z0-9]/g, "");
const known = {};
const names = id => known[id] ??= new Set([...document.getElementById(id).options].map(o => fold(o.value)));

// Listede olmayan ad yazılırsa yazım hatası olabileceğini göster
function mark(el) {
  const isNew = el.value.trim() && !names(el.getAttribute("list")).has(fold(el.value));
  el.classList.toggle("yeni", !!isNew);
  let n = el.nextElementSibling;
  if (isNew && !n) { n = document.createElement("small"); n.textContent = "Yeni tanım olarak eklenecek"; el.after(n); }
  else if (!isNew && n) n.remove();
}
document.querySelectorAll("[data-yeni]").forEach(el => { mark(el); el.addEventListener("input", () => mark(el)); });

async function send(url, body, box) {
  body.append("csrf", csrf);
  try {
    const r = await fetch(url, { method: "POST", body, headers: { "X-CSRF": csrf } });
    const j = await r.json();
    if (j.ok) return j;
    box.textContent = j.hata;
  } catch { box.textContent = "Bağlantı kurulamadı. Fiş işlenmemiş olabilir, sayfayı yenileyip kontrol edin."; }
  return null;
}
function done(card, text) {
  const next = card.nextElementSibling;
  const p = document.createElement("p"); p.className = "bitti"; p.textContent = text; p.setAttribute("role", "status");
  card.replaceWith(p);
  const b = document.querySelector("nav .say");
  if (b && b.textContent > 0) b.textContent -= 1;
  next?.querySelector?.("button.onay")?.focus({ preventScroll: true });
}
document.querySelectorAll(".fisform").forEach(f => f.addEventListener("submit", async e => {
  e.preventDefault();
  const card = f.closest(".fis"), box = f.querySelector(".hataicin"), btn = f.querySelector("button.onay");
  box.textContent = ""; btn.disabled = true;
  const j = await send(`/fis/${f.dataset.id}/onayla`, new FormData(f), box);
  btn.disabled = false;
  if (!j) return;
  done(card, "Onaylandı ve kayıtlara eklendi" + (j.ogrenilen ? `. Şirket öğrenildi, ${j.ogrenilen} bekleyen fiş daha dolduruldu; görmek için sayfayı yenileyin` : ""));
}));
document.addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.sor && !confirm(b.dataset.sor)) { e.preventDefault(); return; }
  const what = b.dataset.is;
  if (!what) return;
  const card = b.closest(".fis"), form = b.closest(".fisform"), id = b.dataset.id || form.dataset.id, body = new FormData();
  if (what === "reddet") {
    const why = prompt("Reddetme nedeni (çalışan görür, boş bırakabilirsiniz):", "");
    if (why === null) return;
    body.append("neden", why);
  }
  if (what === "gerial" && !confirm("Fiş yeniden onay bekleyene dönsün mü? Onaylanmışsa kaydı silinir.")) return;
  let box = card.querySelector(".hataicin");
  if (!box) { box = document.createElement("p"); box.className = "hataicin"; b.after(box); }
  b.disabled = true;
  const j = await send(`/fis/${id}/${what}`, body, box);
  b.disabled = false;
  if (j?.yenile) location.reload();
  else if (j) done(card, what === "reddet" ? "Reddedildi" : "Onay bekleyenlere döndü");
});
document.querySelector("[data-hepsi]")?.addEventListener("change", e =>
  document.querySelectorAll('input[name="id"]').forEach(c => { c.checked = e.target.checked; }));
