#!/usr/bin/env python3
"""Jarvis router patch. Run from the repo root (next to server.js).

Edits three files, each edit applied only if its anchor text is found exactly once:
  hermes-engine.js  dead-key cooldowns, 413 shrink-and-retry, sandbox text emergency tier
  computer.js       prewarm hosts the text model AND the vision model
  server.js         VOICE-CORRECT skipped for typed / cat messages

Safe to run twice. Saves <file>.bak, syntax-checks with node, restores on failure.
"""
import shutil
import subprocess
import sys
from pathlib import Path

MARK = "[ROUTER-FIX]"

HELPERS = r'''// [ROUTER-FIX] Emergency helpers: dead-key cooldowns and a slim, tool-free message set.
function tierCooldownFor(e) {
  const msg = (e && e.message) || "";
  // 401/402/403 and "no credits" will not heal in a minute. Skip the tier for 30 min.
  if (/\b(401|402|403)\b|unauthenticated|invalid api key|api key not valid|usage credits/i.test(msg)) return 30 * 60_000;
  return TIER_COOLDOWN_MS;
}
function slimMessagesForEmergency(messages, maxSystemChars = 6000, keepLast = 4) {
  const list = Array.isArray(messages) ? messages : [];
  const system = list.filter(m => m && m.role === "system");
  const rest = list.filter(m => m && m.role !== "system" && m.role !== "tool" && !m.tool_calls);
  const sys = system.map(m => String(m.content || "")).join("\n").slice(0, maxSystemChars);
  const out = [];
  if (sys) out.push({ role: "system", content: sys });
  for (const m of rest.slice(-keepLast)) out.push({ role: m.role, content: String(m.content || "").slice(0, 4000) });
  return out;
}

'''

FINAL_OLD = '''  try {
    const result = await groqFetchRaw(messages, options);
    return normalizeMessage(result);
  } catch (groqErr) {
    console.error(`[HERMES] Groq (last resort) also failed: ${groqErr.message}`);
    throw lastErr || groqErr;
  }
}'''

FINAL_NEW = '''  try {
    const result = await groqFetchRaw(messages, options);
    return normalizeMessage(result);
  } catch (groqErr) {
    console.error(`[HERMES] Groq (last resort) also failed: ${groqErr.message}`);
    // [ROUTER-FIX] 1) 413 / TPM means the request is too fat, not that Groq is down.
    //              Shrink it, drop the tools, retry Groq once.
    const slim = slimMessagesForEmergency(messages);
    const { tools: _t, tool_choice: _tc, ...plainOptions } = options || {};
    if (/\\b413\\b|too large|tokens per minute/i.test(groqErr.message || "")) {
      try {
        const result = await groqFetchRaw(slim, plainOptions);
        console.warn("[HERMES] Groq 413 recovered with a slim, tool-free request.");
        return normalizeMessage(result);
      } catch (slimErr) {
        console.error(`[HERMES] Groq slim retry failed: ${slimErr.message}`);
      }
    }
    // 2) Self-hosted text model on the sandbox. Text only, no tools, short prompt.
    if (Computer.isDesktopConfigured() && !Computer.isSandboxBooting()) {
      try {
        const result = await callSandboxOllama(slim, plainOptions);
        console.warn("[HERMES] Answered by the self-hosted sandbox text model (emergency tier).");
        return normalizeMessage(result);
      } catch (sandboxErr) {
        console.error(`[HERMES] Sandbox emergency tier failed: ${sandboxErr.message}`);
      }
    }
    throw lastErr || groqErr;
  }
}'''

PREWARM_OLD = '''    await ensureOllama(SANDBOX_OLLAMA_TEXT_MODEL);
    sandboxPrewarmed = true;
    console.log("[COMPUTER] Sandbox pre-warm complete ✓ — tier-1 Ollama is hot and ready.");'''

PREWARM_NEW = '''    await ensureOllama(SANDBOX_OLLAMA_TEXT_MODEL);
    sandboxPrewarmed = true;
    sandboxBooting = false; // [ROUTER-FIX] text tier is usable now; the vision pull must not block it
    console.log("[COMPUTER] Sandbox pre-warm complete ✓ — tier-1 Ollama is hot and ready.");
    // [ROUTER-FIX] Host the vision model alongside the text model. Failure here never touches text chat.
    if (SANDBOX_OLLAMA_VISION_MODEL !== SANDBOX_OLLAMA_TEXT_MODEL) {
      try {
        await ensureOllama(SANDBOX_OLLAMA_VISION_MODEL);
        console.log(`[COMPUTER] Sandbox hosts both: text "${SANDBOX_OLLAMA_TEXT_MODEL}" + vision "${SANDBOX_OLLAMA_VISION_MODEL}" ✓`);
      } catch (ve) {
        console.warn(`[COMPUTER] Vision model "${SANDBOX_OLLAMA_VISION_MODEL}" not hosted (text model still fine): ${ve.message}`);
      }
    }'''

VOICE_OLD = '''  message = correctMishearings(message);
  if (message !== heardMessage) console.log('''

VOICE_NEW = '''  // [ROUTER-FIX] Mishearing repair is for spoken input only. Typed text, the cat and long prompts skip it.
  const isTypedInput = source === "cat" || source === "cat-job" || heardMessage.length > 300;
  if (!isTypedInput) message = correctMishearings(message);
  if (message !== heardMessage) console.log('''

EDITS = {
    "hermes-engine.js": [
        ("async function groqFetchRawWithFallback(messages, options = {}) {",
         HELPERS + "async function groqFetchRawWithFallback(messages, options = {}) {"),
        ("onFail: () => { ollamaCooldownUntil = Date.now() + TIER_COOLDOWN_MS; },",
         "onFail: (e) => { ollamaCooldownUntil = Date.now() + tierCooldownFor(e); },"),
        ("onFail: () => { geminiCooldownUntil = Date.now() + TIER_COOLDOWN_MS; },",
         "onFail: (e) => { geminiCooldownUntil = Date.now() + tierCooldownFor(e); },"),
        ("      tier.onFail();\n", "      tier.onFail(e);\n"),
        (FINAL_OLD, FINAL_NEW),
    ],
    "computer.js": [
        (PREWARM_OLD, PREWARM_NEW),
        ("Pulling self-hosted vision model", "Pulling self-hosted model"),
    ],
    "server.js": [
        (VOICE_OLD, VOICE_NEW),
    ],
}


def node_check(path: Path) -> bool:
    try:
        r = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
    except FileNotFoundError:
        print("  node not found, skipping syntax check")
        return True
    if r.returncode != 0:
        print(r.stderr.strip())
    return r.returncode == 0


def patch(name: str, edits) -> bool:
    path = Path(name)
    if not path.exists():
        print(f"{name}: not found here. Run from the repo root.")
        return False
    raw = path.read_bytes().decode("utf-8")
    crlf = "\r\n" in raw
    text = raw.replace("\r\n", "\n")
    if MARK in text:
        print(f"{name}: already patched, nothing to do.")
        return True
    for old, _ in edits:
        n = text.count(old)
        if n != 1:
            print(f"{name}: anchor found {n} times (need exactly 1):\n  {old[:70]!r}\nNo changes made.")
            return False
    for old, new in edits:
        text = text.replace(old, new, 1)
    if MARK not in text:
        print(f"{name}: internal error, marker missing.")
        return False
    out = text.replace("\n", "\r\n") if crlf else text
    shutil.copyfile(path, f"{name}.bak")
    path.write_bytes(out.encode("utf-8"))
    if not node_check(path):
        shutil.copyfile(f"{name}.bak", path)
        print(f"{name}: syntax check failed, original restored.")
        return False
    print(f"{name}: patched. Original saved as {name}.bak")
    return True


def main() -> int:
    ok = True
    for name, edits in EDITS.items():
        ok = patch(name, edits) and ok
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
