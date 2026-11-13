// PugLogs report relay (Cloudflare Worker).
//
// The PugLogs app sends error reports here; this forwards each one to a private Discord
// channel as a message with the report attached. The Discord webhook address is stored as a
// Worker secret (DISCORD_WEBHOOK_URL), so it never appears in the public app.
//
// Abuse limits: POST /report only, JSON only, at most MAX_BYTES, and a per-address rate limit
// (REPORT_LIMITER binding, see wrangler.toml). Discord mentions are disabled, so a report
// can't ping @everyone.
//
// Reports are also kept for 30 days in a private KV namespace (REPORTS binding), so the developer's
// automatic fixer can read them: GET /reports?after=<key> with "Authorization: Bearer <FIXER_TOKEN>"
// (a Worker secret). Without the binding or the secret, that endpoint doesn't exist.
// POST /notify with the same secret and {"text": "..."} posts a plain message to the same channel
// (the fixer saying a fix is ready).

const MAX_BYTES = 300_000;
const MAX_FIELD = 300;
const KEEP_SECONDS = 30 * 86400;
const LIST_LIMIT = 50;

// Same length and every character compared, so the check takes the same time either way.
const sameSecret = (a, b) => {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
};

const fixerAllowed = (request, env) => {
  const token = (request.headers.get("Authorization") || "").replace(/^Bearer /, "");
  return Boolean(env.FIXER_TOKEN) && sameSecret(token, env.FIXER_TOKEN);
};

async function notify(request, env) {
  if (!fixerAllowed(request, env) || !env.DISCORD_WEBHOOK_URL) return reply(404, "Not found");
  let data;
  try {
    data = JSON.parse(await request.text());
  } catch {
    return reply(400, "Not JSON");
  }
  const content = String(data.text ?? "").slice(0, 1900);
  if (!content) return reply(400, "No text");
  const sent = await fetch(env.DISCORD_WEBHOOK_URL, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ content, allowed_mentions: { parse: [] } }),
  });
  return sent.ok ? reply(200, "Sent") : reply(502, `Discord refused the message (${sent.status})`);
}

async function listReports(request, env, url) {
  if (!env.REPORTS || !fixerAllowed(request, env)) {
    return reply(404, "Not found");
  }
  const after = url.searchParams.get("after") || "";
  // Keys sort by time ("r:<ms, 13 digits>:<random>"), so start after the last one already read.
  const listed = await env.REPORTS.list({ prefix: "r:", limit: 1000 });
  const keys = listed.keys.map((k) => k.name).filter((k) => k > after).sort().slice(0, LIST_LIMIT);
  const reports = [];
  for (const key of keys) {
    const value = await env.REPORTS.get(key);
    if (value) reports.push({ key, ...JSON.parse(value) });
  }
  return new Response(JSON.stringify({ ok: true, reports, more: listed.keys.length > keys.length }), {
    headers: { "Content-Type": "application/json" },
  });
}

const reply = (status, message) =>
  new Response(JSON.stringify({ ok: status === 200, message }), {
    status,
    headers: { "Content-Type": "application/json" },
  });

// One-line field from the app: no line breaks, limited length, no Discord markdown links.
const clean = (value, max = MAX_FIELD) =>
  String(value ?? "").replace(/[\r\n]+/g, " ").replace(/[`@]/g, "'").slice(0, max).trim();

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "GET" && url.pathname === "/reports") {
      return listReports(request, env, url);
    }
    if (request.method === "POST" && url.pathname === "/notify") {
      return notify(request, env);
    }
    if (request.method !== "POST" || url.pathname !== "/report") {
      return reply(404, "Not found");
    }
    if (!env.DISCORD_WEBHOOK_URL) {
      return reply(500, "Relay not configured");
    }

    const address = request.headers.get("CF-Connecting-IP") || "unknown";
    if (env.REPORT_LIMITER) {
      const { success } = await env.REPORT_LIMITER.limit({ key: address });
      if (!success) return reply(429, "Too many reports - please wait a minute and try again.");
    }

    const length = Number(request.headers.get("Content-Length") || 0);
    if (length > MAX_BYTES) return reply(413, "Report too large");
    const raw = await request.text();
    if (raw.length > MAX_BYTES) return reply(413, "Report too large");

    let data;
    try {
      data = JSON.parse(raw);
    } catch {
      return reply(400, "Not JSON");
    }
    if (typeof data.report !== "string" || !data.report.startsWith("PugLogs error report")) {
      return reply(400, "Not a PugLogs report");
    }

    const version = clean(data.version, 40) || "?";
    const system = clean(data.system, 120) || "?";
    const summary = clean(data.summary, 300) || "no errors recorded";
    const note = clean(data.note, 1000);
    const contact = clean(data.contact, 100);
    const content = [
      `**PugLogs ${version}** on ${system}`,
      `Errors: ${summary}`,
      note && `What happened: ${note}`,
      contact && `Contact: ${contact}`,
    ].filter(Boolean).join("\n").slice(0, 1900);

    const form = new FormData();
    form.append("payload_json", JSON.stringify({
      content,
      allowed_mentions: { parse: [] },
      attachments: [{ id: 0, filename: "error-report.txt" }],
    }));
    form.append("files[0]", new Blob([data.report], { type: "text/plain" }), "error-report.txt");

    const sent = await fetch(env.DISCORD_WEBHOOK_URL, { method: "POST", body: form });
    if (!sent.ok) return reply(502, `Discord refused the report (${sent.status})`);
    if (env.REPORTS) {
      const key = `r:${String(Date.now()).padStart(13, "0")}:${crypto.randomUUID().slice(0, 8)}`;
      const kept = JSON.stringify({ at: new Date().toISOString(), version, system, summary, note, report: data.report });
      await env.REPORTS.put(key, kept, { expirationTtl: KEEP_SECONDS });
    }
    return reply(200, "Report sent - thank you!");
  },
};
