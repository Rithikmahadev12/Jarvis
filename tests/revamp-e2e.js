"use strict";
// End-to-end: runs the real scripts/revamp-build.js and scripts/revamp-send.js as child processes
// against fake Firecrawl/Vercel APIs and a REAL headless browser filling a local contact form.
//   NODE_PATH=<where playwright lives> node tests/revamp-e2e.js
const { spawn } = require("child_process");
const http = require("http"), fs = require("fs"), path = require("path"), assert = require("assert");
const ROOT = path.join(__dirname, "..");
const JOBS = path.join(ROOT, "data", "revamp", "jobs");
fs.rmSync(path.join(ROOT, "data", "revamp"), { recursive: true, force: true });

const posts = [];
const server = http.createServer((req, res) => {
  if (req.method === "POST") { let b = ""; req.on("data", d => b += d); req.on("end", () => { posts.push(Object.fromEntries(new URLSearchParams(b))); res.end("<h1>Thank you</h1><p>We received your message.</p>"); }); return; }
  res.setHeader("Content-Type", "text/html");
  res.end(`<form method="post"><input name="name" placeholder="Your name" required><input name="email" type="email" required><textarea name="message" required></textarea><button type="submit">Send</button></form>`);
});

// Async on purpose: the local form server lives in THIS process, so we must not block the event loop.
function run(script, extraEnv) {
  return new Promise((resolve) => {
    const child = spawn("node", ["-r", path.join(__dirname, "e2e-preload.js"), path.join(ROOT, "scripts", script)], {
      cwd: ROOT,
      env: { ...process.env, WHATSAPP_OWNER_API_KEY: "", FIRECRAWL_API_KEY: "fc-e2e", VERCEL_TOKEN: "tok-e2e", REVAMP_SENDER_EMAIL: "jarvis@agentmail.test",
        REVAMP_CONTACT_PHONE: "+1 555 010 0199", GITHUB_REPO: "me/jarvis", ...extraEnv },
    });
    let out = "";
    child.stdout.on("data", d => out += d); child.stderr.on("data", d => out += d);
    const timer = setTimeout(() => child.kill("SIGKILL"), 120000);
    child.on("close", (code) => { clearTimeout(timer); resolve({ code, out }); });
  });
}

server.listen(0, "127.0.0.1", async () => {
  const base = `http://127.0.0.1:${server.address().port}`;
  try {
    // 1. BUILD
    const b = await run("revamp-build.js", { REVAMP_INDUSTRY: "electrician", REVAMP_CITY: "Austin, TX", REVAMP_COUNT: "3" });
    console.log(b.out.split("\n").filter(l => /REVAMP|Preview ready|Reply "yes/.test(l)).join("\n"));
    assert.strictEqual(b.code, 0, "build exits 0");
    const files = fs.readdirSync(JOBS); assert.strictEqual(files.length, 1, "exactly one job built");
    const jobPath = path.join(JOBS, files[0]); const job = JSON.parse(fs.readFileSync(jobPath, "utf8"));
    assert.strictEqual(job.status, "awaiting_approval"); assert.match(job.previewUrl, /^https:\/\/joe-s-electric-[0-9a-f]{4}\.vercel\.app$/);
    assert.strictEqual(job.business.contact_url, "https://joeselectric.com/contact-us"); assert.strictEqual(job.vercel.accountIndex, 1);
    assert.match(job.message.text, /\$25/); assert.match(job.message.text, /jarvis@agentmail\.test/);
    assert.match(b.out, new RegExp(`Reply "yes ${job.id}"`)); assert.strictEqual(posts.length, 0, "NOTHING sent before approval");
    console.log("\n✔ build: preview deployed, job awaiting approval, nothing sent");

    // 2. SEND without approval → must do nothing
    const s0 = await run("revamp-send.js", {}); assert.strictEqual(s0.code, 0); assert.strictEqual(posts.length, 0);
    assert.strictEqual(JSON.parse(fs.readFileSync(jobPath, "utf8")).status, "awaiting_approval");
    console.log("✔ send with no approval: sent nothing");

    // 3. Approve (as the WhatsApp reply would) and point the form at the local test server
    job.status = "approved"; job.business.contact_url = base + "/contact"; fs.writeFileSync(jobPath, JSON.stringify(job));
    const s1 = await run("revamp-send.js", {});
    console.log(s1.out.split("\n").filter(l => /REVAMP|Sent to|Couldn't/.test(l)).join("\n"));
    assert.strictEqual(s1.code, 0, s1.out); assert.strictEqual(posts.length, 1, "exactly one submission");
    assert.strictEqual(posts[0].email, "jarvis@agentmail.test"); assert.match(posts[0].message, /Joe's Electric|solid content/);
    const done = JSON.parse(fs.readFileSync(jobPath, "utf8")); assert.strictEqual(done.status, "submitted");
    console.log("✔ send: approved job submitted once, status=submitted");

    // 4. Run again → idempotent
    const s2 = await run("revamp-send.js", {}); assert.strictEqual(s2.code, 0); assert.strictEqual(posts.length, 1, "never sends twice");
    console.log("✔ second send run: nothing re-sent");

    // 5. A job left in 'contacting' (crash mid-send) is never picked up again
    done.status = "contacting"; fs.writeFileSync(jobPath, JSON.stringify(done));
    await run("revamp-send.js", {}); assert.strictEqual(posts.length, 1); console.log("✔ crashed ('contacting') job is not retried");
    console.log("\nE2E PASSED");
  } catch (e) { console.error("\nE2E FAILED:", e.message); process.exitCode = 1; }
  finally { server.close(); fs.rmSync(path.join(ROOT, "data", "revamp"), { recursive: true, force: true }); }
});
