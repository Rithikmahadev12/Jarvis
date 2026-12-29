"use strict";
// ═══════════════════════════════════════════════════════════════
// J.A.R.V.I.S — WEBSITE REVAMP: generic template renderer
//
// Turns { business, content, photos } into ONE static index.html. No React,
// no build step, no JavaScript at runtime, so it is instant to generate and
// to host. Content (headline, services, about…) comes from revamp-copy.js.
//
// Look: same family as the electrician template (Cormorant Garamond display,
// Plus Jakarta Sans body, JetBrains Mono labels) but laid out like a printed
// page: hairline rules, a numbered service list, one accent colour taken from
// the business. No gradients, glass, icon cards or emoji.
//
// REQUIRED SLOTS: phone, street, city, hours. required() lists what is
// missing and the caller refuses to publish while anything is unfilled.
// ═══════════════════════════════════════════════════════════════

const esc = (s) => String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");

// ── colour maths (WCAG contrast) ──────────────────────────────
const toRgb = (hex) => [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16));
const toHex = (rgb) => "#" + rgb.map((v) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, "0")).join("");
function luminance(hex) {
  const [r, g, b] = toRgb(hex).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
function contrast(a, b) { const [x, y] = [luminance(a), luminance(b)].sort((p, q) => q - p); return (x + 0.05) / (y + 0.05); }
const mix = (a, b, t) => toHex(toRgb(a).map((v, i) => v + (toRgb(b)[i] - v) * t));

/** Nudge the accent until it reads as text on the page background. */
function accentForText(accent, bg, dark) {
  let c = accent;
  for (let i = 0; i < 20 && contrast(c, bg) < 4.5; i++) c = mix(c, dark ? "#ffffff" : "#000000", 0.12);
  return c;
}
const textOn = (bg) => (contrast("#ffffff", bg) >= contrast("#111111", bg) ? "#ffffff" : "#111111");

const THEMES = {
  light: { bg: "#f5f2ec", panel: "#ebe6dc", ink: "#14181f", muted: "#575f6b", line: "rgba(20,24,31,.16)" },
  dark:  { bg: "#0b1220", panel: "#111b2e", ink: "#eef1f6", muted: "#a0aabb", line: "rgba(255,255,255,.16)" },
};

function css(t, accent, accentText, onAccent) {
  return `
:root{--bg:${t.bg};--panel:${t.panel};--ink:${t.ink};--muted:${t.muted};--line:${t.line};--accent:${accent};--accent-text:${accentText};--on-accent:${onAccent};
--serif:"Cormorant Garamond",Georgia,"Times New Roman",serif;--sans:"Plus Jakarta Sans",system-ui,-apple-system,"Segoe UI",sans-serif;--mono:"JetBrains Mono",ui-monospace,Menlo,Consolas,monospace}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:84px}
body{margin:0;background:var(--bg);color:var(--ink);font:400 1.0625rem/1.65 var(--sans);-webkit-font-smoothing:antialiased}
img{display:block;max-width:100%}a{color:inherit}
.wrap{max-width:1180px;margin:0 auto;padding:0 28px}
.skip{position:absolute;left:-999px;top:8px;background:var(--ink);color:var(--bg);padding:8px 14px;z-index:20}.skip:focus{left:8px}
a:focus-visible,button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible{outline:2px solid var(--accent-text);outline-offset:3px}
.mono{font:500 .75rem/1.2 var(--mono);letter-spacing:.14em;text-transform:uppercase}
header{position:sticky;top:0;z-index:10;background:var(--bg);border-bottom:1px solid var(--line)}
.bar{display:flex;align-items:center;justify-content:space-between;gap:20px;height:72px}
.brand{font:600 1.55rem/1 var(--serif);text-decoration:none;letter-spacing:.005em}
.brand svg{display:inline-block;vertical-align:-.28em;margin-right:.5em}
nav{display:flex;align-items:center;gap:30px}
nav a.l{text-decoration:none;font-size:.92rem;color:var(--muted)}nav a.l:hover{color:var(--ink)}
.tel{text-decoration:none;font-size:.92rem;font-variant-numeric:tabular-nums;border-bottom:1px solid var(--line);padding-bottom:2px}
.tel:hover{border-color:var(--accent)}
.btn{display:inline-block;background:var(--accent);color:var(--on-accent);padding:15px 26px;border-radius:2px;text-decoration:none;font-weight:600;font-size:1rem;border:1px solid var(--accent)}
.btn:hover{filter:brightness(1.07)}
.btn.ghost{background:transparent;color:var(--ink);border-color:var(--ink)}.btn.ghost:hover{background:var(--ink);color:var(--bg);filter:none}
.hero{display:grid;grid-template-columns:7fr 5fr;gap:64px;align-items:center;padding-top:72px;padding-bottom:88px}
.kicker{color:var(--accent-text);margin:0 0 26px}
h1{font:500 clamp(2.7rem,6.2vw,5.3rem)/1.02 var(--serif);letter-spacing:-.012em;margin:0 0 28px;text-wrap:balance}
.lede{font-size:1.2rem;line-height:1.6;color:var(--muted);max-width:34em;margin:0 0 36px}
.actions{display:flex;flex-wrap:wrap;align-items:center;gap:26px}
.more{font-size:.95rem;color:var(--ink);text-underline-offset:4px}
.visual{margin:0}.visual img{width:100%;aspect-ratio:4/5;object-fit:cover;filter:saturate(1.08) contrast(1.02)}
.mark{aspect-ratio:4/5;background:var(--panel);border:1px solid var(--line);display:flex;flex-direction:column;justify-content:space-between;padding:26px}
.mark b{font:500 clamp(9rem,17vw,15rem)/.8 var(--serif);color:var(--accent-text)}
.mark span{color:var(--muted)}
section{border-top:1px solid var(--line);padding:84px 0}
.head{display:grid;grid-template-columns:4fr 8fr;gap:64px;margin-bottom:44px}
.head .mono{color:var(--accent-text);padding-top:14px}
h2{font:500 clamp(2rem,4vw,3.1rem)/1.08 var(--serif);letter-spacing:-.008em;margin:0;text-wrap:balance}
.svc{list-style:none;margin:0;padding:0;border-top:1px solid var(--line)}
.svc li{display:grid;grid-template-columns:4fr 4fr 4fr;gap:64px;align-items:baseline;padding:26px 0;border-bottom:1px solid var(--line);position:relative}
.svc li::before{content:"";position:absolute;left:-28px;top:0;bottom:0;width:3px;background:var(--accent);opacity:0;transition:opacity .2s}
.svc li:hover::before{opacity:1}
.svc .n{font:500 .8rem/1 var(--mono);color:var(--muted);letter-spacing:.1em;margin-right:18px}
.svc h3{font:500 1.75rem/1.15 var(--serif);margin:0;display:flex;align-items:baseline}
.svc p{margin:0;color:var(--muted);grid-column:2 / span 2;max-width:36em}
.band{display:grid;grid-template-columns:2fr 1fr;gap:18px;margin-top:0;padding-bottom:84px}
.band img{width:100%;height:100%;object-fit:cover;min-height:260px;max-height:460px}
.about{display:grid;grid-template-columns:4fr 8fr;gap:64px}
.about p{margin:0 0 1.15em;max-width:38em;font-size:1.1rem}
.trust{display:flex;flex-wrap:wrap;gap:10px 34px;list-style:none;margin:34px 0 0;padding:26px 0 0;border-top:1px solid var(--line)}
.trust li{font:500 .78rem/1.3 var(--mono);letter-spacing:.09em;text-transform:uppercase;color:var(--muted)}
.contact{background:var(--panel)}
.big{font:500 clamp(2rem,4.6vw,3.6rem)/1.1 var(--serif);text-decoration:none;border-bottom:2px solid var(--accent);display:inline-block;margin:0 0 14px;word-break:break-word;font-variant-numeric:tabular-nums}
.rows{display:grid;grid-template-columns:1fr 1fr;gap:48px;margin-top:40px;border-top:1px solid var(--line);padding-top:34px}
.rows h3{margin:0 0 10px;color:var(--muted)}.rows p{margin:0 0 6px}.rows a{text-underline-offset:3px}
.hours{list-style:none;margin:0;padding:0;font-variant-numeric:tabular-nums}
.hours li{display:flex;justify-content:space-between;gap:20px;padding:5px 0;border-bottom:1px solid var(--line);max-width:22em}
.hours li:last-child{border-bottom:0}
.hours .d{color:var(--muted)}
form{display:grid;grid-template-columns:1fr 1fr;gap:16px;margin-top:44px;max-width:44em}
form h3{grid-column:1 / -1;margin:0 0 4px;font:500 1.5rem/1.2 var(--serif);color:var(--ink)}
form .note{grid-column:1 / -1;margin:0 0 6px;color:var(--muted);font-size:.95rem}
.field{display:flex;flex-direction:column;gap:6px}
.field.wide{grid-column:1 / -1}
label{font:500 .72rem/1.3 var(--mono);letter-spacing:.1em;text-transform:uppercase;color:var(--muted)}
input,textarea{font:400 1rem/1.5 var(--sans);color:var(--ink);background:var(--bg);border:1px solid var(--line);border-radius:2px;padding:11px 13px}
input:focus,textarea:focus{border-color:var(--accent)}
textarea{resize:vertical;min-height:7em}
form .submit{grid-column:1 / -1;justify-self:start}
.hp{position:absolute;left:-9999px;width:1px;height:1px;overflow:hidden}
footer{border-top:1px solid var(--line);padding:44px 0 52px;color:var(--muted);font-size:.9rem;background:var(--bg)}
.fcols{display:grid;grid-template-columns:2fr 1fr 1fr;gap:44px}
.fcols b{display:block;font:600 1.15rem/1.3 var(--serif);color:var(--ink);margin-bottom:10px}
.fcols p{margin:0 0 6px;max-width:24em}
.fcols a{text-underline-offset:3px}
.end{display:flex;flex-wrap:wrap;justify-content:space-between;gap:10px 40px;margin-top:40px;padding-top:22px;border-top:1px solid var(--line);font-size:.82rem}
@media (prefers-reduced-motion:no-preference){.hero>*{animation:in .7s ease both}.hero>*:nth-child(2){animation-delay:.12s}@keyframes in{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}}
@media (max-width:860px){
.wrap{padding:0 20px}nav a.l{display:none}
.hero{grid-template-columns:1fr;gap:40px;padding-top:44px;padding-bottom:52px}.visual img,.mark{aspect-ratio:16/11}.mark b{font-size:8rem}
section{padding:56px 0}.head,.about{grid-template-columns:1fr;gap:14px}.head .mono{padding-top:0}
.svc li{grid-template-columns:1fr;gap:8px}.svc p{grid-column:auto}.svc li::before{left:-20px}
.band{grid-template-columns:1fr;padding-bottom:56px}.rows,.fcols{grid-template-columns:1fr;gap:28px}
form{grid-template-columns:1fr}}
`;
}

const telHref = (p) => "tel:" + String(p).replace(/[^+0-9]/g, "");

/**
 * Show a phone the way a human writes it, never as a raw digit blob.
 * 18007520379 -> 1-800-752-0379, +441615551234 -> +44 1615 551 234.
 * Anything we cannot parse is returned unchanged.
 */
function formatPhone(input) {
  const raw = String(input == null ? "" : input).trim();
  const digits = raw.replace(/[^0-9]/g, "");
  if (!digits) return raw;
  if (digits.length === 11 && digits[0] === "1") return `1-${digits.slice(1, 4)}-${digits.slice(4, 7)}-${digits.slice(7)}`;
  if (digits.length === 10) return `${digits.slice(0, 3)}-${digits.slice(3, 6)}-${digits.slice(6)}`;
  if (raw.startsWith("+") && digits.length > 8 && digits.length <= 13) {
    const cc = digits.slice(0, 2);
    const rest = digits.slice(2);
    return `+${cc} ${rest.replace(/(\d{3,4})(?=\d)/g, "$1 ").trim()}`;
  }
  if (digits.length > 6 && digits.length <= 15) return digits.replace(/(\d{3,4})(?=\d)/g, "$1 ").trim();
  return raw;
}

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

/**
 * normaliseHours accepts the two shapes the scraper and the call transcript give:
 *   { Monday: "9am to 5pm", …, Sunday: "closed" }   and   [{ day, text }]
 * Returns [{ label, text }], collapsing runs of identical days into Mon to Fri.
 */
function normaliseHours(input) {
  if (!input) return [];
  let rows = [];
  if (Array.isArray(input)) {
    rows = input.map((r) => ({ day: String((r && r.day) || "").trim(), text: String((r && (r.text || r.hours)) || "").trim() }));
  } else if (typeof input === "object") {
    rows = DAYS.map((d) => ({ day: d, text: String(input[d] || input[d.toLowerCase()] || "").trim() }));
  }
  rows = rows.filter((r) => r.day && r.text);
  const out = [];
  for (const row of rows) {
    const prev = out[out.length - 1];
    if (prev && prev.text.toLowerCase() === row.text.toLowerCase() && prev.seq) { prev.to = row.day; continue; }
    out.push({ from: row.day, to: row.day, text: row.text, seq: true });
  }
  return out.map((r) => ({ label: r.from === r.to ? r.from : `${r.from} to ${r.to}`, text: r.text }));
}

/** Human trade labels, so the eyebrow never reads "TIRE". */
const TRADE_LABEL = [
  [/tyre|tire/i, "Tyres"], [/auto|car\b|mechanic|garage|motor/i, "Auto repair"],
  [/caf[eé]|coffee/i, "Coffee"], [/restaurant|bistro|diner|grill/i, "Food"],
  [/bakery/i, "Bakery"], [/barber/i, "Barber"], [/salon|beauty|nail/i, "Salon"],
  [/plumb|heating|boiler/i, "Plumbing"], [/electric/i, "Electrical"],
  [/roof/i, "Roofing"], [/landscap|garden|lawn/i, "Gardening"],
  [/clean/i, "Cleaning"], [/dent/i, "Dentistry"], [/law|solicitor/i, "Legal"],
];
function tradeLabel(industry) {
  const t = String(industry || "").trim();
  if (!t) return "";
  for (const [re, label] of TRADE_LABEL) if (re.test(t)) return label;
  return t[0].toUpperCase() + t.slice(1).toLowerCase();
}

/** Required slots. Empty list means the page is complete enough to publish. */
function required(business) {
  const b = business || {};
  const miss = [];
  if (!String(b.phone || "").trim()) miss.push("phone");
  if (!String(b.street || "").trim()) miss.push("street");
  if (!String(b.city || "").trim()) miss.push("city");
  if (!normaliseHours(b.hours).length) miss.push("hours");
  return miss;
}

/** Drop a leading "About <name>" so the About eyebrow is not repeated in the heading. */
function stripAbout(heading) {
  return String(heading || "").replace(/^\s*about\s+(?=[A-Z0-9])/i, "").trim();
}

const initialOf = (name) => ((String(name || "").match(/[A-Za-z0-9]/) || ["•"])[0]).toUpperCase();

function favicon(b, accent) {
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" fill="${accent}"/><text x="32" y="45" font-family="Georgia,serif" font-size="38" font-weight="600" text-anchor="middle" fill="#fff">${initialOf(b.name)}</text></svg>`;
  return "data:image/svg+xml," + encodeURIComponent(svg);
}

/**
 * photos: [{ file: "images/photo-1.jpg", alt: "…" }]   stockCredit: true to add the Pexels line
 * formAction: where the enquiry form posts. Omitted means the form is not rendered.
 */
function render({ business, content, photos = [], stockCredit = false, formAction = "" }) {
  const b = business, c = content;
  const mode = c.mode === "dark" ? "dark" : "light";
  const t = THEMES[mode];
  const accent = /^#[0-9a-f]{6}$/i.test(b.theme_color || "") ? b.theme_color.toLowerCase() : "#2563eb";
  const accentText = accentForText(accent, t.bg, mode === "dark");
  const onAccent = textOn(accent);

  const phone = b.phone ? formatPhone(b.phone) : "";
  const address = [b.street, b.city, b.zip].filter(Boolean).join(", ");
  const mapsUrl = address ? "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(`${b.name} ${address}`) : "";
  const trade = tradeLabel(b.industry);
  // Eyebrow: trade and city only. Never the brand, which the header already carries.
  const kicker = [trade, b.city].filter(Boolean).join("  ·  ");
  const cta = phone ? { href: telHref(b.phone), label: "Call " + phone } : { href: "mailto:" + b.email, label: "Email us" };

  // The name is printed in the header; drop it from the headline when it leads.
  let headline = String(c.hero.headline || "").trim();
  const nameRe = new RegExp("^" + String(b.name).replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "\\s*[,\\-:]?\\s*", "i");
  headline = headline.replace(nameRe, "").trim();
  if (headline.length < 3) headline = c.hero.headline;

  const hero = photos[0]
    ? `<figure class="visual"><img src="${esc(photos[0].file)}" alt="${esc(photos[0].alt)}" width="800" height="1000" fetchpriority="high"></figure>`
    : `<div class="mark" aria-hidden="true"><span class="mono">${esc(kicker || b.name)}</span><b>${esc(initialOf(b.name))}</b></div>`;

  const services = c.services.map((s, i) =>
    `<li><h3><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(s.title)}</h3><p>${esc(s.text)}</p></li>`).join("");

  const band = photos.length > 1
    ? `<div class="wrap band">${photos.slice(1, 3).map((p) => `<img src="${esc(p.file)}" alt="${esc(p.alt)}" loading="lazy">`).join("")}</div>` : "";

  const hours = normaliseHours(b.hours);
  const facts = [
    b.city && ["Based in", b.city],
    phone && ["Phone", `<a href="${esc(telHref(b.phone))}">${esc(phone)}</a>`],
    b.email && ["Email", `<a href="mailto:${esc(b.email)}">${esc(b.email)}</a>`],
  ].filter(Boolean);

  const trust = (Array.isArray(b.trust) ? b.trust : []).filter((x) => String(x || "").trim()).slice(0, 5);

  const form = formAction ? `<form action="${esc(formAction)}" method="post">
<h3>Send an enquiry</h3>
<p class="note">Tell us what you need and we will come back to you. Or call ${esc(phone)}.</p>
<div class="field"><label for="f-name">Name</label><input id="f-name" name="name" required autocomplete="name" maxlength="120"></div>
<div class="field"><label for="f-contact">Phone or email</label><input id="f-contact" name="contact" required autocomplete="tel" maxlength="160"></div>
<div class="field wide"><label for="f-message">What do you need?</label><textarea id="f-message" name="message" required maxlength="2000"></textarea></div>
<div class="hp"><label for="f-hp">Leave this empty</label><input id="f-hp" name="website" tabindex="-1" autocomplete="off"></div>
<input type="hidden" name="t" value=""><noscript><p class="note">JavaScript is off, so the form still works but without the spam check.</p></noscript>
<button class="btn submit" type="submit">Send enquiry</button>
</form>
<script>(function(f){if(!f)return;f.t.value=Date.now()})(document.currentScript.previousElementSibling)</script>` : "";

  const title = c.meta.title || b.name;
  const header = `<header><div class="wrap bar">
<a class="brand" href="#top"><svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true"><rect width="18" height="18" fill="${esc(accent)}"/></svg>${esc(b.name)}</a>
<nav aria-label="Main"><a class="l" href="#services">Services</a><a class="l" href="#about">About</a><a class="l" href="#contact">Contact</a>${phone ? `<a class="tel" href="${esc(telHref(b.phone))}">${esc(phone)}</a>` : ""}</nav>
</div></header>`;

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<meta name="theme-color" content="${esc(t.bg)}">
<title>${esc(title)}</title>
<meta name="description" content="${esc(c.meta.description)}">
<meta property="og:title" content="${esc(title)}">
<meta property="og:description" content="${esc(c.meta.description)}">
<meta property="og:site_name" content="${esc(b.name)}">
<link rel="icon" type="image/svg+xml" href="${esc(favicon(b, accent))}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;1,500&family=JetBrains+Mono:wght@500&family=Plus+Jakarta+Sans:wght@400;600&display=swap" rel="stylesheet">
<style>${css(t, accent, accentText, onAccent)}</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
${header}
<main id="main"><span id="top"></span>
<div class="wrap hero">
<div>${kicker ? `<p class="kicker mono">${esc(kicker)}</p>` : ""}<h1>${esc(headline)}</h1><p class="lede">${esc(c.hero.sub)}</p>
<div class="actions"><a class="btn" href="${esc(cta.href)}">${esc(cta.label)}</a><a class="more" href="#services">What we do</a></div></div>
${hero}
</div>
<section id="services"><div class="wrap"><div class="head"><span class="mono">Services</span><h2>What ${esc(b.name)} does</h2></div><ol class="svc">${services}</ol></div></section>
${band}
<section id="about"><div class="wrap about"><div><span class="mono" style="color:var(--accent-text)">About</span><h2 style="margin-top:14px">${esc(stripAbout(c.about.heading))}</h2></div>
<div>${c.about.paragraphs.map((p) => `<p>${esc(p)}</p>`).join("")}${facts.length ? `<dl>${facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>` : ""}${trust.length ? `<ul class="trust">${trust.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div></div></section>
<section id="contact" class="contact"><div class="wrap"><span class="mono" style="color:var(--accent-text)">Contact</span><h2 style="margin:14px 0 30px">${esc(c.contact.heading)}</h2>
${phone ? `<a class="big" href="${esc(telHref(b.phone))}">${esc(phone)}</a>` : `<a class="big" href="mailto:${esc(b.email)}">${esc(b.email)}</a>`}
<p style="margin:0;max-width:34em;color:var(--muted)">${esc(c.contact.note)}</p>
<div class="rows">
${b.street || b.city || b.zip ? `<div><h3 class="mono">Where</h3><p>${esc(b.street || "")}</p><p>${esc([b.city, b.zip].filter(Boolean).join(", "))}</p>${mapsUrl ? `<p><a href="${esc(mapsUrl)}" rel="noopener">Open in maps</a></p>` : ""}</div>` : ""}
${hours.length ? `<div><h3 class="mono">Opening hours</h3><ul class="hours">${hours.map((h) => `<li><span class="d">${esc(h.label)}</span><span>${esc(h.text)}</span></li>`).join("")}</ul></div>` : ""}
${phone && b.email ? `<div><h3 class="mono">Email</h3><p><a href="mailto:${esc(b.email)}">${esc(b.email)}</a></p></div>` : ""}
</div>
${form}
</div></section>
</main>
<footer><div class="wrap">
<div class="fcols">
<div><b>${esc(b.name)}</b><p>${esc(address)}</p>${phone ? `<p><a href="${esc(telHref(b.phone))}">${esc(phone)}</a></p>` : ""}</div>
<div><b>Pages</b><p><a href="#services">Services</a></p><p><a href="#about">About</a></p><p><a href="#contact">Contact</a></p></div>
<div><b>Enquiries</b><p>${phone ? `Call ${esc(phone)}` : "Use the form above"}${b.email ? ` or email ${esc(b.email)}` : ""}.</p></div>
</div>
<div class="end"><span>${esc(b.name)}${b.city ? ` · ${esc(b.city)}` : ""}</span><span>Design preview. A draft of a new website, not the live one.${stockCredit ? " Stock photos from Pexels." : ""}</span></div>
</div></footer>
</body>
</html>
`;
}

module.exports = { render, required, formatPhone, normaliseHours, tradeLabel, accentForText, textOn, contrast, THEMES };
