// Local test of the relay with a fake Discord: node relay/test.mjs
import assert from "node:assert/strict";
import worker from "./worker.js";

const sent = [];
globalThis.fetch = async (url, init) => {
  if (typeof init.body === "string") {   // /notify: plain JSON message
    sent.push({ url, payload: JSON.parse(init.body) });
    return new Response("", { status: 200 });
  }
  const form = init.body;
  sent.push({ url, payload: JSON.parse(form.get("payload_json")), file: await form.get("files[0]").text() });
  return new Response("", { status: 200 });
};

let allowed = 10;
const store = new Map();
const env = {
  DISCORD_WEBHOOK_URL: "https://discord.example/webhook",
  REPORT_LIMITER: { limit: async () => ({ success: allowed-- > 0 }) },
  FIXER_TOKEN: "fixer-secret-123",
  REPORTS: {
    put: async (k, v) => { store.set(k, v); },
    get: async (k) => store.get(k) ?? null,
    list: async ({ prefix }) => ({ keys: [...store.keys()].filter((k) => k.startsWith(prefix)).map((name) => ({ name })) }),
  },
};
const list = (token, after = "") =>
  worker.fetch(new Request(`https://relay.example/reports${after ? `?after=${after}` : ""}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  }), env);
const post = (body, path = "/report", method = "POST") =>
  worker.fetch(new Request(`https://relay.example${path}`, {
    method, body: method === "POST" ? (typeof body === "string" ? body : JSON.stringify(body)) : undefined,
  }), env);

const report = "PugLogs error report\nVersion: 0.9.6\n== Errors this session (1) ==\nTypeError: ...";

let r = await post({ version: "0.9.6", system: "Windows-11", summary: "1 error: TypeError",
  note: "Lookup failed\non a Brewmaster @everyone", contact: "friend#1234", report });
assert.equal(r.status, 200, await r.clone().text());
assert.equal(sent.length, 1);
assert.match(sent[0].payload.content, /PugLogs 0\.9\.6/);
assert.ok(!sent[0].payload.content.includes("@everyone"), "mentions must be defused");
assert.deepEqual(sent[0].payload.allowed_mentions, { parse: [] });
assert.equal(sent[0].file, report);

assert.equal((await post({ report: "hello" })).status, 400);              // not a PugLogs report
assert.equal((await post("not json")).status, 400);
assert.equal((await post({}, "/other")).status, 404);
assert.equal((await post(null, "/report", "GET")).status, 404);
assert.equal((await post({ report: report + "x".repeat(400_000) })).status, 413);
allowed = 0;
assert.equal((await post({ report })).status, 429);                        // rate limit used up
assert.equal(sent.length, 1, "rejected requests must not reach Discord");

// Kept reports: only accepted ones, readable only with the fixer's secret.
assert.equal(store.size, 1, "only the accepted report is kept");
assert.equal((await list()).status, 404, "no secret: no reports");
assert.equal((await list("wrong-secret-12")).status, 404, "wrong secret: no reports");
let listed = await (await list("fixer-secret-123")).json();
assert.equal(listed.reports.length, 1);
assert.equal(listed.reports[0].report, report);
assert.equal(listed.reports[0].version, "0.9.6");
listed = await (await list("fixer-secret-123", listed.reports[0].key)).json();
assert.equal(listed.reports.length, 0, "nothing after the last key read");
const notifyReq = (token, body) => worker.fetch(new Request("https://relay.example/notify", {
  method: "POST", headers: token ? { Authorization: `Bearer ${token}` } : {}, body: JSON.stringify(body) }), env);
assert.equal((await notifyReq("", { text: "x" })).status, 404, "notify needs the secret");
assert.equal((await notifyReq("fixer-secret-123", { text: "" })).status, 400);
const before = sent.length;
assert.equal((await notifyReq("fixer-secret-123", { text: "Fix ready @everyone" })).status, 200);
assert.equal(sent.length, before + 1);
assert.deepEqual(sent.at(-1).payload.allowed_mentions, { parse: [] });
const noStore = { ...env, REPORTS: undefined };
assert.equal((await worker.fetch(new Request("https://relay.example/reports",
  { headers: { Authorization: "Bearer fixer-secret-123" } }), noStore)).status, 404);

const noHook = await worker.fetch(new Request("https://relay.example/report", { method: "POST", body: "{}" }), {});
assert.equal(noHook.status, 500);
console.log("relay tests passed");
