'use strict';
/**
 * initiative/execute.js — on "do", run the patch through the guards.
 *
 * safe-deploy is the whole reason this is safe to allow: it backs main up,
 * clones, applies, and refuses to ship unless syntax, the removal guard, the
 * export probe and a clean boot all pass. So this module never writes to the
 * live tree itself — it hands each target over and reports where it stopped.
 *
 * Nothing here runs without a recorded "do" on the gate record.
 */

const gate = require('../approval-gate');
const state = require('./state');

function summarise(rec, results) {
  const passed = results.filter((r) => r.ok).length;
  const died = results.find((r) => !r.ok);
  const lines = [];

  if (!died) {
    lines.push(`🛠️ Built "${rec.title}" — ${passed} file${passed === 1 ? '' : 's'} through the guards and shipped.`);
    lines.push('');
    lines.push('It opens a PR and merges once the guards pass, so it goes live on the next deploy.');
    return lines.join('\n');
  }

  lines.push(`🛠️ "${rec.title}" stopped at ${died.failedAt || 'a guard'} on ${died.relFilePath}.`);
  if (died.reason) lines.push('', died.reason);
  lines.push('', `Main is untouched.${died.backup ? ` Backup: ${died.backup}` : ''}`);
  if (passed) lines.push(`${passed} file${passed === 1 ? '' : 's'} did ship before it stopped.`);
  return lines.join('\n');
}

/**
 * run(id, { safeDeploy, send })
 * → { ok, results, report }
 */
async function run(id, { safeDeploy, send = null } = {}) {
  const rec = gate.getIdea(id);
  if (!rec) return { ok: false, why: 'no such idea' };
  if (rec.status === 'pending') return { ok: false, why: 'not approved — it still needs a "do"' };
  if (rec.chosen !== 'do') return { ok: false, why: `already ${rec.chosen}` };

  if (String(rec.key).startsWith('workflow:')) {
    let report; let ok = true;
    try {
      await require('./brain').runWorkflow(rec.key.slice(9));
      report = `▶️ Started "${rec.title}". Its progress is in the GitHub Actions tab.`;
    } catch (e) { ok = false; report = `I couldn't start "${rec.title}": ${e.message}`; }
    gate.finishIdea(id, ok ? 'shipped' : 'failed', report);
    state.outcome(id, ok ? 'started' : 'failed', report);
    if (send) { try { await send(report); } catch { /* loss is not fatal */ } }
    return { ok, results: [], report };
  }

  if (!(rec.targets || []).length) {                // an AI idea: there is no code to ship
    let report; let ok = true;
    try {
      const brain = require('./brain');
      const url = brain.save(id, await brain.build(rec));
      report = `✅ Built "${rec.title}". It's finished, nothing for you to add:\n${url}`;
    } catch (e) { ok = false; report = `I couldn't build "${rec.title}": ${e.message}`; }
    gate.finishIdea(id, ok ? 'shipped' : 'failed', report);
    state.outcome(id, ok ? 'built' : 'failed', report);
    if (send) { try { await send(report); } catch { /* loss is not fatal */ } }
    return { ok, results: [], report };
  }

  const deploy = safeDeploy || require('../safe-deploy');
  const results = [];

  for (const target of rec.targets || []) {
    const generate = target.body ? (() => target.body) : null;
    let out;
    try {
      out = await deploy.runSafeSelfHeal({
        relFilePath: target.relFilePath,
        bugDescription: target.bugDescription || rec.title,
        generate,
        autoMerge: true,
      });
    } catch (e) {
      out = { success: false, failedAt: 'throw', reason: e.message };
    }

    const row = {
      ok: Boolean(out && out.success),
      relFilePath: target.relFilePath,
      failedAt: out && out.failedAt,
      reason: out && out.reason,
      backup: out && out.backup && out.backup.zipPath,
      pr: out && out.ship && out.ship.pr && out.ship.pr.number,
    };
    results.push(row);
    if (!row.ok) break; // stop at the first failure, do not stack damage
  }

  const report = summarise(rec, results);
  const why = results.find((r) => !r.ok)?.reason || '';
  const verdict = results.every((r) => r.ok) ? 'shipped' : 'failed';
  gate.finishIdea(id, verdict, why);
  state.outcome(id, verdict, why || 'shipped');

  if (send) { try { await send(report); } catch { /* loss is not fatal */ } }
  return { ok: verdict === 'shipped', results, report };
}

module.exports = { run, summarise };
