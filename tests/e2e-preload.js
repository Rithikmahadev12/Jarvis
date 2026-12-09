"use strict";
// Preload for tests/revamp-e2e.js: stubs B2 persistence and fakes Firecrawl + Vercel over global fetch.
const path = require("path");
const ROOT = path.join(__dirname, "..");
const pp = require.resolve(path.join(ROOT, "persistence.js"));
require.cache[pp] = { id: pp, filename: pp, loaded: true, exports: { pullAll: async () => {}, flush: async () => 0, isConfigured: () => false, getJSON: async () => null, putJSON: async () => true, listKeys: async () => [], deleteRemote: async () => true } };

const WEAK = `<html><head><title>Joe's Electric | Home</title></head><body><table width="960"><tr><td><font size=2>Welcome</font></td></tr></table><center>x</center>
<table><tr><td></td></tr></table><table><tr><td></td></tr></table><table><tr><td></td></tr></table>
<a href="tel:+15125550100">Call</a> <a href="mailto:joe@joeselectric.com">email</a> <a href="/contact-us">Contact Us</a><div style="color:#d97706">a</div><div style="color:#d97706">b</div></body></html>`;
const FORM = `<form><input name="email" type="email" required><textarea></textarea><button type="submit">Send</button></form>`;
const pages = { "https://joeselectric.com": WEAK, "https://joeselectric.com/contact-us": FORM };
const J = (o, s = 200) => ({ ok: s < 400, status: s, url: "", text: async () => JSON.stringify(o), json: async () => o });
let projectName = "joe-s-electric-0000", uploaded = new Set();
global.fetch = async (url, init = {}) => {
  const u = new URL(url), method = init.method || "GET";
  if (u.hostname === "api.firecrawl.dev") {
    if (u.pathname.endsWith("/search")) return J({ success: true, data: { web: [{ url: "https://www.yelp.com/x" }, { url: "https://joeselectric.com/about" }] } });
    return J({ success: true, data: { html: pages[JSON.parse(init.body).url] || "" } });
  }
  if (u.hostname === "api.vercel.com") {
    if (u.pathname === "/v9/projects" && method === "GET") return J({ projects: [{ id: "a" }, { id: "b" }], pagination: { next: null } });
    if (u.pathname === "/v2/files") { uploaded.add(init.headers["x-vercel-digest"]); return J({}); }
    if (u.pathname === "/v13/deployments" && method === "POST") { const b = JSON.parse(init.body); projectName = b.name; return J({ id: "dpl_9", url: "raw-url.vercel.app", projectId: "prj_9", readyState: "QUEUED" }); }
    if (u.pathname === "/v13/deployments/dpl_9") return J({ readyState: "READY", alias: [`${projectName}.vercel.app`] });
    if (u.pathname.startsWith("/v9/projects/")) return J({});
  }
  if (u.hostname.endsWith("vercel.app")) return { ok: true, status: 200, url, text: async () => "<!doctype html><html><body>site</body></html>" };
  throw new Error("e2e fake: unexpected fetch " + method + " " + url);
};
