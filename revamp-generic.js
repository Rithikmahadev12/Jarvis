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
a:focus-visible,button:focus-visible{outline:2px solid var(--accent-text);outline-offset:3px}
.mono{font:500 .75rem/1.2 var(--mono);letter-spacing:.14em;text-transform:uppercase}
header{position:sticky;top:0;z-index:10;background:var(--bg);border-bottom:1px solid var(--line)}
.bar{display:flex;align-items:center;justify-content:space-between;gap:20px;height:72px}
.brand{font:600 1.55rem/1 var(--serif);text-decoration:none;letter-spacing:.005em}
nav{display:flex;align-items:center;gap:30px}
nav a.l{text-decoration:none;font-size:.92rem;color:var(--muted)}nav a.l:hover{color:var(--ink)}
.btn{display:inline-block;background:var(--accent);color:var(--on-accent);padding:13px 22px;border-radius:2px;text-decoration:none;font-weight:600;font-size:.95rem;border:1px solid var(--accent)}
.btn:hover{filter:brightness(1.07)}
.btn.ghost{background:transparent;color:var(--ink);border-color:var(--ink)}.btn.ghost:hover{background:var(--ink);color:var(--bg);filter:none}
.hero{display:grid;grid-template-columns:7fr 5fr;gap:64px;align-items:center;padding-top:72px;padding-bottom:88px}
.kicker{color:var(--accent-text);margin:0 0 26px}
h1{font:500 clamp(2.7rem,6.2vw,5.3rem)/1.02 var(--serif);letter-spacing:-.012em;margin:0 0 28px;text-wrap:balance}
.lede{font-size:1.2rem;line-height:1.6;color:var(--muted);max-width:34em;margin:0 0 36px}
.actions{display:flex;flex-wrap:wrap;gap:14px}
.visual{margin:0}.visual img{width:100%;aspect-ratio:4/5;object-fit:cover}
.mark{aspect-ratio:1/1;background:var(--panel);border:1px solid var(--line);display:flex;flex-direction:column;justify-content:space-between;padding:26px}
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
dl{margin:34px 0 0;display:grid;grid-template-columns:auto 1fr;gap:12px 28px;border-top:1px solid var(--line);padding-top:26px;max-width:38em}
dt{color:var(--muted)}dd{margin:0}
.contact{background:var(--panel)}
.big{font:500 clamp(2rem,4.6vw,3.6rem)/1.1 var(--serif);text-decoration:none;border-bottom:2px solid var(--accent);display:inline-block;margin:0 0 14px;word-break:break-word}
.rows{display:grid;grid-template-columns:1fr 1fr;gap:48px;margin-top:40px}
.rows h3{margin:0 0 8px;color:var(--muted)}.rows p{margin:0 0 6px}.rows a{text-underline-offset:3px}
footer{border-top:1px solid var(--line);padding:30px 0 44px;color:var(--muted);font-size:.86rem}
footer .wrap{display:flex;flex-wrap:wrap;justify-content:space-between;gap:12px 40px}
@media (prefers-reduced-motion:no-preference){.hero>*{animation:in .7s ease both}.hero>*:nth-child(2){animation-delay:.12s}@keyframes in{from{opacity:0;transform:translateY(10px)}to{opacity:1;transform:none}}}
@media (max-width:860px){
.wrap{padding:0 20px}nav a.l{display:none}
.hero{grid-template-columns:1fr;gap:40px;padding-top:44px;padding-bottom:52px}.visual img,.mark{aspect-ratio:16/11}.mark b{font-size:8rem}
section{padding:56px 0}.head,.about{grid-template-columns:1fr;gap:14px}.head .mono{padding-top:0}
.svc li{grid-template-columns:1fr;gap:8px}.svc p{grid-column:auto}.svc li::before{left:-20px}
.band{grid-template-columns:1fr;padding-bottom:56px}.rows{grid-template-columns:1fr;gap:28px}}
`;
}

/** Display the phone the way the business wrote it; link it digits-only. */
const telHref = (p) => "tel:" + String(p).replace(/[^+0-9]/g, "");

/**
 * photos: [{ file: "images/photo-1.jpg", alt: "…" }]   stockCredit: true to add the Pexels line
 */
function render({ business, content, photos = [], stockCredit = false }) {
  const b = business, c = content;
  const mode = c.mode === "dark" ? "dark" : "light";
  const t = THEMES[mode];
  const accent = /^#[0-9a-f]{6}$/i.test(b.theme_color || "") ? b.theme_color.toLowerCase() : "#2563eb";
  const accentText = accentForText(accent, t.bg, mode === "dark");
  const onAccent = textOn(accent);

  const address = [b.street, b.city, b.zip].filter(Boolean).join(", ");
  const mapsUrl = address ? "https://www.google.com/maps/search/?api=1&query=" + encodeURIComponent(`${b.name} ${address}`) : "";
  const trade = String(b.industry || "").trim();
  const kicker = [trade && trade[0].toUpperCase() + trade.slice(1), b.city].filter(Boolean).join("  ·  ");
  const cta = b.phone ? { href: telHref(b.phone), label: "Call " + b.phone } : { href: "mailto:" + b.email, label: "Email us" };

  const hero = photos[0]
    ? `<figure class="visual"><img src="${esc(photos[0].file)}" alt="${esc(photos[0].alt)}" width="800" height="1000" fetchpriority="high"></figure>`
    : `<div class="mark" aria-hidden="true"><span class="mono">${esc(kicker || b.name)}</span><b>${esc((b.name.match(/[A-Za-z0-9]/) || ["•"])[0].toUpperCase())}</b></div>`;

  const services = c.services.map((s, i) =>
    `<li><h3><span class="n">${String(i + 1).padStart(2, "0")}</span>${esc(s.title)}</h3><p>${esc(s.text)}</p></li>`).join("");

  const band = photos.length > 1
    ? `<div class="wrap band">${photos.slice(1, 3).map((p) => `<img src="${esc(p.file)}" alt="${esc(p.alt)}" loading="lazy">`).join("")}</div>` : "";

  const facts = [
    b.city && ["Based in", b.city],
    b.phone && ["Phone", `<a href="${esc(telHref(b.phone))}">${esc(b.phone)}</a>`],
    b.email && ["Email", `<a href="mailto:${esc(b.email)}">${esc(b.email)}</a>`],
  ].filter(Boolean);

  const title = c.meta.title || b.name;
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
<link rel="icon" type="image/svg+xml" href="/favicon.svg">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Cormorant+Garamond:ital,wght@0,500;0,600;1,500&family=JetBrains+Mono:wght@500&family=Plus+Jakarta+Sans:wght@400;600&display=swap" rel="stylesheet">
<style>${css(t, accent, accentText, onAccent)}</style>
</head>
<body>
<a class="skip" href="#main">Skip to content</a>
<header><div class="wrap bar">
<a class="brand" href="#top">${esc(b.name)}</a>
<nav aria-label="Main"><a class="l" href="#services">Services</a><a class="l" href="#about">About</a><a class="l" href="#contact">Contact</a><a class="btn" href="${esc(cta.href)}">${esc(cta.label)}</a></nav>
</div></header>
<main id="main"><span id="top"></span>
<div class="wrap hero">
<div>${kicker ? `<p class="kicker mono">${esc(kicker)}</p>` : ""}<h1>${esc(c.hero.headline)}</h1><p class="lede">${esc(c.hero.sub)}</p>
<div class="actions"><a class="btn" href="${esc(cta.href)}">${esc(cta.label)}</a><a class="btn ghost" href="#services">What we do</a></div></div>
${hero}
</div>
<section id="services"><div class="wrap"><div class="head"><span class="mono">Services</span><h2>What ${esc(b.name)} does</h2></div><ol class="svc">${services}</ol></div></section>
${band}
<section id="about"><div class="wrap about"><div><span class="mono" style="color:var(--accent-text)">About</span><h2 style="margin-top:14px">${esc(c.about.heading)}</h2></div>
<div>${c.about.paragraphs.map((p) => `<p>${esc(p)}</p>`).join("")}${facts.length ? `<dl>${facts.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${v}</dd>`).join("")}</dl>` : ""}</div></div></section>
<section id="contact" class="contact"><div class="wrap"><span class="mono" style="color:var(--accent-text)">Contact</span><h2 style="margin:14px 0 30px">${esc(c.contact.heading)}</h2>
${b.phone ? `<a class="big" href="${esc(telHref(b.phone))}">${esc(b.phone)}</a>` : `<a class="big" href="mailto:${esc(b.email)}">${esc(b.email)}</a>`}
<p style="margin:0;max-width:34em;color:var(--muted)">${esc(c.contact.note)}</p>
<div class="rows">${address ? `<div><h3 class="mono">Address</h3><p>${esc(address)}</p><p><a href="${esc(mapsUrl)}" rel="noopener">Open in maps</a></p></div>` : ""}${b.phone && b.email ? `<div><h3 class="mono">Email</h3><p><a href="mailto:${esc(b.email)}">${esc(b.email)}</a></p></div>` : ""}</div></div></section>
</main>
<footer><div class="wrap"><span>${esc(b.name)}</span><span>Design preview. This is a draft of a new website, not the live one.${stockCredit ? " Stock photos from Pexels." : ""}</span></div></footer>
</body>
</html>
`;
}

module.exports = { render, accentForText, textOn, contrast, THEMES };
