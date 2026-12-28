'use strict';
/** Fresh ideas and next steps from Inferway, so nobody has to feed the loop. */
const fs = require('fs');
const path = require('path');
const inferway = require('../inferway-brain');

const ask = async (system, user, chat = inferway.chat, maxTokens = 1200) =>
  String((await chat([{ role: 'system', content: system }, { role: 'user', content: user }],
    { maxTokens, temperature: 0.9, timeoutMs: maxTokens > 1200 ? 240000 : 90000 })).content || '');

// Only the earning jobs: the outreach ones contact strangers, so Jarvis doesn't start those.
const WORKFLOWS = {
  'earn-cycle.yml': 'Run the Earn Cycle',
  'bounty-hunt.yml': 'Run a Bounty Hunt',
  'superteam-earn.yml': 'Run the Superteam Earn agent',
};

async function think({ ctx = {}, past = [], chat } = {}) {
  const text = await ask(
    'You are Jarvis, taking initiative for your owner. Suggest ONE thing. First choice: help with something on their to-do list right now. '
    + 'If nothing there needs help, suggest a workflow that could earn money, or else a new earning idea. It must be legal, honest and free to start. '
    + 'Only suggest what you can finish completely by yourself as ONE static web page or written document: '
    + 'no step may need the owner to add screenshots, photos, text, accounts or anything else. '
    + 'No spam, gambling, token trading or anything that deceives people. Do not promise earnings. '
    + 'First look for something useful you can do right now. If nothing new is worth it, you may instead pick one existing job to run: '
    + `${Object.keys(WORKFLOWS).join(', ')}. `
    + 'Reply with only JSON: {"title": "...", "why": "...", "firstStep": "..."} or {"workflow": "<file>", "why": "..."}',
    `Situation: ${JSON.stringify(ctx)}\nAlready suggested, do not repeat:\n${past.join('\n') || 'nothing'}`, chat);
  const j = JSON.parse((text.match(/\{[\s\S]*\}/) || ['null'])[0]);
  if (j && Object.hasOwn(WORKFLOWS, j.workflow)) {
    return { key: `workflow:${j.workflow}`, title: WORKFLOWS[j.workflow], why: String(j.why || '').slice(0, 500), targets: [] };
  }
  if (!j || !j.title) throw new Error('the AI did not return an idea');
  const why = `${String(j.why || '').slice(0, 300)} First step: ${String(j.firstStep || '').slice(0, 250)}`;
  return { key: 'ai', title: String(j.title).slice(0, 180), why, targets: [] };
}

const plan = (rec, chat) => ask(
  'The owner approved this idea. Write a short, concrete plan of at most 8 steps, saying which steps need him. '
  + 'Do not claim anything is already done.', `${rec.title}\n${rec.why}`, chat);

// Scripts and outside requests are blocked: the page is served from Jarvis's own address.
const CSP = '<meta charset="utf-8"><meta name="robots" content="noindex">'
  + '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; img-src data:">';

/** Build an approved idea into a finished page. Nothing is left for the owner to fill in. */
async function build(rec, chat) {
  const text = await ask(
    'Make the finished deliverable for this idea as one complete, mobile-friendly HTML document with inline CSS. '
    + 'No scripts, no links to outside files or images. No placeholders and nothing left for the owner to add. '
    + 'If it needs before/after examples or screenshots, draw both versions yourself with HTML and CSS, '
    + 'use invented businesses, and label them clearly as sample concepts, not client work. '
    + 'Never invent clients, reviews or results. Reply with only the HTML.',
    `${rec.title}\n${rec.why}`, chat, 8000);
  const html = (text.match(/<!doctype html[\s\S]*<\/html>|<html[\s\S]*<\/html>/i) || [])[0];
  if (!html) throw new Error('the AI did not return a finished page');
  return html.replace(/<head[^>]*>|<html[^>]*>/i, (tag) => tag + CSP)
    .replace(CSP + '<head>', '<head>' + CSP);
}

/** Save the page under /sites and return its address. */
function save(id, html, dir = require('../site-builder').SITES_DIR) {
  const slug = `idea-${String(id).replace(/[^a-z0-9]/gi, '')}`;
  fs.mkdirSync(path.join(dir, slug), { recursive: true });
  fs.writeFileSync(path.join(dir, slug, 'index.html'), html);
  const base = String(process.env.PUBLIC_BASE_URL || process.env.STORE_BASE_URL
    || process.env.RENDER_EXTERNAL_URL || '').replace(/\/+$/, '');
  return `${base}/sites/${slug}/`;
}

async function runWorkflow(file, fetchImpl = fetch) {
  if (!Object.hasOwn(WORKFLOWS, file)) throw new Error(`${file} is not a job I may start`);
  const token = process.env.GITHUB_TOKEN;
  if (!token) throw new Error('GITHUB_TOKEN is not set on the server');
  const repo = process.env.GITHUB_REPO || 'Rithikmahadev12/Jarvis';
  const res = await fetchImpl(`https://api.github.com/repos/${repo}/actions/workflows/${file}/dispatches`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${token}`, Accept: 'application/vnd.github+json', 'User-Agent': 'jarvis' },
    body: JSON.stringify({ ref: 'main' }),
  });
  if (!res.ok) throw new Error(`GitHub answered ${res.status} for ${repo}`);
}

module.exports = { think, plan, build, save, runWorkflow, WORKFLOWS };
