"use strict";
const fs = require("fs"), path = require("path"), assert = require("assert");
const R = require("../revamp-replies");
const STATE = path.join(__dirname, "..", "data", "revamp-replies.json");
const backup = fs.existsSync(STATE) ? fs.readFileSync(STATE) : null;
fs.rmSync(STATE, { force: true });

const job = { id: "a3f9", status: "submitted", previewUrl: "https://p.example", business: { name: "Joe's", email: "joe@joes.com" } };
const mail = (id, text) => ({
  isConfigured: () => true,
  getOrCreateInbox: async () => ({ inbox_id: "i", email: "jarvis@agentmail.to" }),
  listMessages: async () => ({ messages: [{ message_id: id, from: "Joe <joe@joes.com>" }] }),
  getMessage: async () => ({ from: "joe@joes.com", text }),
});

(async () => {
  const notes = [], calls = [], outs = [];
  const deps = {
    Store: { listJobs: async () => [job] },
    notifyOwner: async (t) => { notes.push(t); return { sent: true }; },
    askJSON: async () => ({ question: true, wantsCall: true, summary: "Can you keep our menu?" }),
    addOptOut: (b) => outs.push(b),
  };
  await R.checkOnce({ ...deps, AgentMail: mail("1", "Can you keep our menu? Call (512) 555-0100\nOn Tue Jarvis wrote:\n> stop") });
  assert.match(notes[0], /call them at \+15125550100\?.*yes a3f9/s);
  assert.strictEqual(outs.length, 0);
  await R.checkOnce({ ...deps, AgentMail: mail("1", "again") });
  assert.strictEqual(notes.length, 1);
  assert.strictEqual(await R.processCallDecision("yes"), null);
  assert.strictEqual(await R.processCallDecision("yes beef"), null);
  await R.processCallDecision("yes a3f9", { processOwnerCall: async (t) => { calls.push(t); return "Calling Joe's now."; } });
  assert.deepStrictEqual(calls, ["call a3f9 +15125550100"]);
  assert.strictEqual(await R.processCallDecision("yes a3f9"), null);
  await R.checkOnce({ ...deps, AgentMail: mail("2", "stop") });
  assert.ok(outs.length && /do-not-contact/.test(notes[1]));
  await R.checkOnce({ ...deps, AgentMail: mail("3", "How much is it?") });
  assert.match(notes[2], /didn't leave a phone number/);
  console.log("revamp-replies: all passed");
})().catch((e) => { console.error(e); process.exitCode = 1; })
  .finally(() => { backup ? fs.writeFileSync(STATE, backup) : fs.rmSync(STATE, { force: true }); });
