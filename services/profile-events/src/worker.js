const encoder = new TextEncoder();
const decoder = new TextDecoder();
const headers = {
  "content-type": "text/html; charset=utf-8",
  "cache-control": "no-store",
  "content-security-policy": "default-src 'none'; style-src 'unsafe-inline'; form-action https://github.com; base-uri 'none'; frame-ancestors 'none'",
  "referrer-policy": "no-referrer",
  "x-content-type-options": "nosniff",
};

function page(body, status = 200) {
  return new Response(`<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Hublot Profile Events</title><style>body{font:17px/1.7 system-ui;max-width:650px;margin:12vh auto;padding:24px;color:#1f2937}button{font:inherit;padding:10px 20px}a{color:#2563eb}</style><h1>Hublot Profile Events</h1>${body}</html>`, { status, headers });
}

function escape(value) {
  return String(value).replace(/[&<>"']/g, character => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[character]);
}

export function base64url(bytes) {
  return btoa(String.fromCharCode(...new Uint8Array(bytes))).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
}

function decode64(value) {
  return Uint8Array.from(atob(value.replace(/-/g, "+").replace(/_/g, "/")), character => character.charCodeAt(0));
}

async function encryptionKey(env) {
  if (!env.CONFIG_KEY) throw new Error("Configuration encryption is not provisioned.");
  return crypto.subtle.importKey("raw", decode64(env.CONFIG_KEY), "AES-GCM", false, ["encrypt", "decrypt"]);
}

export async function seal(value, env) {
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const encrypted = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, await encryptionKey(env), encoder.encode(JSON.stringify(value)));
  return JSON.stringify({ iv: base64url(iv), value: base64url(encrypted) });
}

export async function unseal(value, env) {
  const stored = JSON.parse(value);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: decode64(stored.iv) }, await encryptionKey(env), decode64(stored.value));
  return JSON.parse(decoder.decode(plain));
}

async function config(env) {
  const value = await env.CONFIG.get("app");
  return value ? unseal(value, env) : null;
}

// GitHub manifest conversions return PKCS#1 PEM; WebCrypto accepts PKCS#8.
function derLength(length) {
  if (length < 128) return Uint8Array.of(length);
  const bytes = [];
  while (length) { bytes.unshift(length & 255); length >>>= 8; }
  return Uint8Array.of(128 | bytes.length, ...bytes);
}

function concat(...arrays) {
  const result = new Uint8Array(arrays.reduce((sum, item) => sum + item.length, 0));
  let offset = 0;
  for (const item of arrays) { result.set(item, offset); offset += item.length; }
  return result;
}

function tlv(tag, bytes) {
  return concat(Uint8Array.of(tag), derLength(bytes.length), bytes);
}

export function privateKeyBytes(pem) {
  const bytes = decode64(pem.replace(/-----[^-]+-----/g, "").replace(/\s/g, ""));
  if (!pem.includes("BEGIN RSA PRIVATE KEY")) return bytes;
  const algorithm = Uint8Array.from([0x30, 0x0d, 0x06, 0x09, 0x2a, 0x86, 0x48, 0x86, 0xf7, 0x0d, 0x01, 0x01, 0x01, 0x05, 0x00]);
  return tlv(0x30, concat(Uint8Array.of(0x02, 0x01, 0x00), algorithm, tlv(0x04, bytes)));
}

export async function appJwt(app) {
  const timestamp = Math.floor(Date.now() / 1000);
  const head = base64url(encoder.encode(JSON.stringify({ alg: "RS256", typ: "JWT" })));
  const body = base64url(encoder.encode(JSON.stringify({ iat: timestamp - 60, exp: timestamp + 540, iss: String(app.id) })));
  const key = await crypto.subtle.importKey("pkcs8", privateKeyBytes(app.pem), { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["sign"]);
  const signature = await crypto.subtle.sign("RSASSA-PKCS1-v1_5", key, encoder.encode(`${head}.${body}`));
  return `${head}.${body}.${base64url(signature)}`;
}

async function github(path, token, body) {
  const response = await fetch(`https://api.github.com${path}`, {
    method: body === undefined ? "GET" : "POST",
    headers: {
      accept: "application/vnd.github+json", authorization: `Bearer ${token}`,
      "user-agent": "Hublot-profile-events", "x-github-api-version": "2022-11-28",
      "content-type": "application/json",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  // Never include GitHub response payloads: private repository names can occur.
  if (!response.ok) throw new Error(`GitHub request failed (${response.status}).`);
  const text = await response.text();
  return text ? JSON.parse(text) : null;
}

export async function verifySignature(body, signature, secret) {
  if (!/^sha256=[a-f0-9]{64}$/.test(signature || "")) return false;
  const key = await crypto.subtle.importKey("raw", encoder.encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["verify"]);
  const bytes = Uint8Array.from(signature.slice(7).match(/../g), pair => parseInt(pair, 16));
  return crypto.subtle.verify("HMAC", key, bytes, encoder.encode(body));
}

export function eventInstallation(event, payload, env) {
  const id = payload.installation?.id;
  if (!Number.isSafeInteger(id) || id <= 0) return null;
  const owner = (payload.repository?.owner?.login || payload.installation?.account?.login || "").toLowerCase();
  if (owner !== env.PROFILE_OWNER.toLowerCase()) return null;
  if (event === "installation") return payload.action === "created" ? id : null;
  if (event === "installation_repositories") return ["added", "removed"].includes(payload.action) ? id : null;
  if (!payload.repository) return null;
  // Profile updates generate commits themselves; its own workflow handles edits.
  if (event === "push") {
    if (payload.repository.name.toLowerCase() === env.PROFILE_REPOSITORY.toLowerCase()) return null;
    return id;
  }
  if (event === "release") return ["published", "edited", "deleted"].includes(payload.action) ? id : null;
  if (event === "repository") return ["created", "deleted", "renamed", "transferred", "publicized", "privatized", "archived", "unarchived", "edited"].includes(payload.action) ? id : null;
  return null;
}

function manifest(origin, env) {
  return {
    name: "Hublot Profile Events",
    url: `https://github.com/${env.PROFILE_OWNER}`,
    hook_attributes: { url: `${origin}/github/events`, active: true },
    redirect_url: `${origin}/setup/callback`,
    setup_url: `${origin}/installed`,
    public: false,
    description: "Automatically refresh aggregate profile statistics for all owned repositories.",
    default_permissions: { contents: "read", actions: "write" },
    // Installation events are delivered automatically, not manifest selections.
    default_events: ["push", "repository", "release"],
  };
}

async function setup(url, env) {
  const app = await config(env);
  if (app) return page(`<p>GitHub App configured.</p><a href="https://github.com/apps/${escape(app.slug)}/installations/new">Install on all repositories</a>`);
  const state = base64url(crypto.getRandomValues(new Uint8Array(32)));
  await env.CONFIG.put(`setup:${state}`, "pending", { expirationTtl: 600 });
  return page(`<p>Register the private GitHub App under <strong>${escape(env.PROFILE_OWNER)}</strong>, then install it on <strong>All repositories</strong> to include future projects.</p><form method="post" action="https://github.com/settings/apps/new?state=${state}"><input type="hidden" name="manifest" value="${escape(JSON.stringify(manifest(url.origin, env)))}"><button type="submit">Connect GitHub</button></form>`);
}

async function callback(url, env) {
  const state = url.searchParams.get("state");
  const code = url.searchParams.get("code");
  if (!state || !code || !await env.CONFIG.get(`setup:${state}`)) return page("<p>Setup expired. Return to /setup to start again.</p>", 400);
  if (await config(env)) return page("<p>Already configured.</p>", 409);
  await env.CONFIG.delete(`setup:${state}`);
  const response = await fetch(`https://api.github.com/app-manifests/${encodeURIComponent(code)}/conversions`, {
    method: "POST",
    headers: { accept: "application/vnd.github+json", "user-agent": "Hublot-profile-events", "x-github-api-version": "2022-11-28" },
  });
  if (!response.ok) throw new Error(`GitHub manifest conversion failed (${response.status}).`);
  const app = await response.json();
  const verified = await github("/app", await appJwt(app));
  if (verified.owner?.login?.toLowerCase() !== env.PROFILE_OWNER.toLowerCase()) return page("<p>This service can only be configured by its profile owner.</p>", 403);
  if (!app.webhook_secret || !app.pem || !app.slug) throw new Error("Incomplete GitHub App configuration.");
  await env.CONFIG.put("app", await seal({ id: app.id, slug: app.slug, pem: app.pem, webhook_secret: app.webhook_secret }, env));
  return page(`<p>App registered. Choose <strong>All repositories</strong> on the installation screen.</p><a href="https://github.com/apps/${escape(app.slug)}/installations/new">Install GitHub App</a>`);
}

async function webhook(request, env) {
  const app = await config(env);
  if (!app) return new Response("Not configured", { status: 503 });
  if (Number(request.headers.get("content-length")) > 25 * 1024 * 1024) return new Response("Payload too large", { status: 413 });
  const body = await request.text();
  if (!await verifySignature(body, request.headers.get("x-hub-signature-256"), app.webhook_secret)) return new Response("Invalid signature", { status: 401 });
  let payload;
  try { payload = JSON.parse(body); } catch { return new Response("Invalid JSON", { status: 400 }); }
  const event = request.headers.get("x-github-event");
  if (event === "ping") return new Response("OK");
  const installationId = eventInstallation(event, payload, env);
  if (!installationId) return new Response("Ignored", { status: 200 });
  const delivery = request.headers.get("x-github-delivery");
  if (!/^[a-zA-Z0-9-]{1,100}$/.test(delivery || "")) return new Response("Invalid delivery", { status: 400 });
  if (await env.CONFIG.get(`done:${delivery}`)) return new Response("Duplicate");
  // Queue holds only identifiers; the full signed private payload is discarded.
  await env.EVENTS.send({ installationId, delivery });
  return new Response("Queued", { status: 202 });
}

export async function dispatch(message, env, app) {
  const { installationId, delivery } = message;
  if (!Number.isSafeInteger(installationId) || !/^[a-zA-Z0-9-]{1,100}$/.test(delivery || "")) throw new Error("Invalid queue message.");
  if (await env.CONFIG.get(`done:${delivery}`)) return;
  const token = await github(`/app/installations/${installationId}/access_tokens`, await appJwt(app), {
    repository_ids: [Number(env.PROFILE_REPOSITORY_ID)],
    permissions: { actions: "write" },
  });
  await github(`/repos/${env.PROFILE_OWNER}/${env.PROFILE_REPOSITORY}/actions/workflows/${env.PROFILE_WORKFLOW}/dispatches`, token.token, { ref: "main" });
  await env.CONFIG.put(`done:${delivery}`, "dispatched", { expirationTtl: 86400 });
  await env.CONFIG.put("last-dispatch", JSON.stringify({ time: new Date().toISOString(), delivery }), { expirationTtl: 604800 });
}

export function recoverable(delivery, env, now = Date.now()) {
  if (delivery.status_code >= 200 && delivery.status_code < 300) return false;
  if (!Number.isSafeInteger(delivery.installation_id) || delivery.installation_id <= 0) return false;
  if (!Number.isSafeInteger(delivery.id) || !/^[a-zA-Z0-9-]{1,100}$/.test(delivery.guid || "")) return false;
  const time = Date.parse(delivery.delivered_at);
  if (!Number.isFinite(time) || time < now - 86400000) return false;
  if (delivery.event === "push") return delivery.repository_id !== Number(env.PROFILE_REPOSITORY_ID);
  if (delivery.event === "installation") return delivery.action === "created";
  if (delivery.event === "installation_repositories") return ["added", "removed"].includes(delivery.action);
  if (delivery.event === "repository") return ["created", "deleted", "renamed", "transferred", "publicized", "privatized", "archived", "unarchived", "edited"].includes(delivery.action);
  if (delivery.event === "release") return ["published", "edited", "deleted"].includes(delivery.action);
  return false;
}

// GitHub does not retry failed webhooks automatically. Recover authenticated
// delivery identifiers even while a new workers.dev certificate is activating.
export async function recoverDeliveries(env, app) {
  const jwt = await appJwt(app);
  const deliveries = await github("/app/hook/deliveries?per_page=100", jwt);
  if (!Array.isArray(deliveries)) throw new Error("Invalid delivery list.");
  const owners = new Map();
  const seen = new Set();
  let queued = 0;
  for (const delivery of deliveries) {
    if (!recoverable(delivery, env) || seen.has(delivery.guid)) continue;
    seen.add(delivery.guid);
    if (!owners.has(delivery.installation_id)) {
      const installation = await github(`/app/installations/${delivery.installation_id}`, jwt);
      owners.set(delivery.installation_id, installation.account?.login?.toLowerCase() === env.PROFILE_OWNER.toLowerCase());
    }
    if (!owners.get(delivery.installation_id)) continue;
    if (!await env.CONFIG.get(`done:${delivery.guid}`)) {
      await env.EVENTS.send({ installationId: delivery.installation_id, delivery: delivery.guid });
      queued++;
    }
    if (!await env.CONFIG.get(`retry:${delivery.guid}`)) {
      await github(`/app/hook/deliveries/${delivery.id}/attempts`, jwt, {});
      await env.CONFIG.put(`retry:${delivery.guid}`, "requested", { expirationTtl: 300 });
    }
  }
  await env.CONFIG.put("last-recovery", JSON.stringify({ time: new Date().toISOString(), queued }), { expirationTtl: 604800 });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      if (request.method === "POST" && url.pathname === "/github/events") return await webhook(request, env);
      if (request.method !== "GET") return new Response("Method not allowed", { status: 405 });
      if (url.pathname === "/setup") return await setup(url, env);
      if (url.pathname === "/setup/callback") return await callback(url, env);
      if (url.pathname === "/installed") return page("<p>Installation completed. Repository events now trigger profile refreshes.</p>");
      if (url.pathname === "/health") {
        const app = await config(env);
        return Response.json({ service: "hublot-profile-events", configured: Boolean(app), lastDispatch: JSON.parse(await env.CONFIG.get("last-dispatch") || "null")?.time || null, lastRecovery: JSON.parse(await env.CONFIG.get("last-recovery") || "null") }, { headers: { "cache-control": "no-store" } });
      }
      return page("<p>GitHub repository events refresh your profile automatically.</p><a href='/setup'>Configure GitHub App</a>");
    } catch {
      // Do not log raw exceptions or provider responses containing credentials.
      return new Response("Service operation failed", { status: 503 });
    }
  },
  async queue(batch, env) {
    const app = await config(env);
    for (const message of batch.messages) {
      try {
        if (!app) throw new Error("App not configured.");
        await dispatch(message.body, env, app);
        message.ack();
      } catch {
        message.retry({ delaySeconds: 60 });
      }
    }
  },
  async scheduled(controller, env) {
    const app = await config(env);
    if (app) await recoverDeliveries(env, app);
  },
};
