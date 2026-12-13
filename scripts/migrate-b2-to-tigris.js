"use strict";
// Copies every file from Backblaze B2 to Tigris. Never deletes or changes anything in B2.
// Safe to run again: files already copied (same size, not older) are skipped.
//
//   node scripts/migrate-b2-to-tigris.js --dry-run   (lists only, shows what would copy)
//   node scripts/migrate-b2-to-tigris.js
//   add --all to include the large self-heal-backups/ zips
const { S3Client, ListObjectsV2Command, GetObjectCommand, PutObjectCommand } = require("@aws-sdk/client-s3");
try { require("dotenv").config(); } catch { /* env vars can be set in the shell instead */ }

const need = ["B2_ENDPOINT", "B2_BUCKET", "B2_KEY_ID", "B2_APP_KEY", "TIGRIS_BUCKET", "TIGRIS_KEY_ID", "TIGRIS_SECRET"];
const missing = need.filter((k) => !process.env[k]);
if (missing.length) { console.error("Missing: " + missing.join(", ")); process.exit(1); }
const env = process.env;
if (/t3\.storage\.dev|tigris/i.test(env.B2_ENDPOINT)) { console.error("B2_ENDPOINT must still point at Backblaze."); process.exit(1); }

const src = new S3Client({ endpoint: env.B2_ENDPOINT, region: "us-east-005", forcePathStyle: true,
  credentials: { accessKeyId: env.B2_KEY_ID, secretAccessKey: env.B2_APP_KEY } });
const dst = new S3Client({ endpoint: "https://t3.storage.dev", region: "auto",
  credentials: { accessKeyId: env.TIGRIS_KEY_ID, secretAccessKey: env.TIGRIS_SECRET } });

async function listAll(client, Bucket) {
  const out = new Map();
  let ContinuationToken;
  do {
    const res = await client.send(new ListObjectsV2Command({ Bucket, ContinuationToken }));
    for (const o of res.Contents || []) out.set(o.Key, { size: o.Size, at: +o.LastModified });
    ContinuationToken = res.IsTruncated ? res.NextContinuationToken : undefined;
  } while (ContinuationToken);
  return out;
}
const mb = (n) => (n / 1048576).toFixed(1) + " MB";

(async () => {
  const from = await listAll(src, env.B2_BUCKET);
  const to = await listAll(dst, env.TIGRIS_BUCKET);
  const todo = [...from].filter(([key, s]) => {
    if (!process.argv.includes("--all") && key.startsWith("self-heal-backups/")) return false;
    const d = to.get(key);
    return !d || d.size !== s.size || d.at < s.at;
  });
  console.log(`B2 has ${from.size} files. To copy: ${todo.length} (${mb(todo.reduce((n, [, s]) => n + s.size, 0))}).`);
  if (process.argv.includes("--dry-run")) return;

  let done = 0, failed = 0;
  for (const [Key] of todo) {
    try {
      const got = await src.send(new GetObjectCommand({ Bucket: env.B2_BUCKET, Key }));
      const Body = Buffer.from(await got.Body.transformToByteArray());
      await dst.send(new PutObjectCommand({ Bucket: env.TIGRIS_BUCKET, Key, Body, ContentType: got.ContentType }));
      if (++done % 25 === 0) console.log(`  ${done}/${todo.length}`);
    } catch (e) {
      if (/cap exceeded/i.test(e.message)) { console.error("Backblaze daily cap hit. Run this again after it resets."); failed = todo.length - done; break; }
      console.error(`  FAILED ${Key}: ${e.message}`); failed++;
    }
  }
  console.log(failed ? `Copied ${done}. ${failed} still to go: do NOT switch yet, run again.` : `Copied ${done}. Everything is in Tigris.`);
  if (failed) process.exitCode = 1;
})().catch((e) => { console.error("Migration stopped:", e.message); process.exit(1); });
