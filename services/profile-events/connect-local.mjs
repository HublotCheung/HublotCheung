// Optional bootstrap when the local network cannot reach workers.dev.
// All GitHub credentials remain in memory; only encrypted configuration is stored.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import { spawn } from "node:child_process";
import { appJwt, base64url, seal } from "./src/worker.js";

const account = "6e3d183f9828aef7bac5533902dc3be2";
const namespace = "4724d1803289466f92faad2e9335d2b7";
const local = "http://localhost:8989";
const remote = "https://hublot-profile-events.hublotcheung.workers.dev";
const owner = "HublotCheung";
const state = base64url(crypto.getRandomValues(new Uint8Array(32)));
const env = { CONFIG_KEY: base64url(crypto.getRandomValues(new Uint8Array(32))) };
let configured = false;
let busy = false;
const escape = value => String(value).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const manifest = {
  name: "Hublot Profile Events",
  url: `https://github.com/${owner}`,
  hook_attributes: { url: `${remote}/github/events`, active: true },
  redirect_url: `${local}/callback`,
  setup_url: `${local}/installed`,
  public: false,
  description: "Automatically refresh aggregate profile statistics for all owned repositories.",
  default_permissions: { contents: "read", actions: "write" },
  default_events: ["push", "repository", "release"],
};
function runSecret() {
  return new Promise((resolve, reject) => {
    const child = spawn("./node_modules/.bin/wrangler", ["secret", "put", "CONFIG_KEY"], {
      env: { ...process.env, XDG_CONFIG_HOME: `${process.cwd()}/.wrangler/config-home`, WRANGLER_LOG_PATH: `${process.cwd()}/.wrangler/logs`, WRANGLER_SEND_METRICS: "false" },
      stdio: ["pipe", "pipe", "pipe"],
    });
    child.stdin.end(env.CONFIG_KEY);
    child.stdout.resume();
    child.stderr.resume();
    child.on("error", reject);
    child.on("close", code => code === 0 ? resolve() : reject(new Error("Secret upload failed")));
  });
}
async function convert(code) {
  const converted = await fetch(`https://api.github.com/app-manifests/${encodeURIComponent(code)}/conversions`, {
    method: "POST", headers: { accept: "application/vnd.github+json", "user-agent": "Hublot-profile-events" },
  });
  if (!converted.ok) throw new Error(`Manifest conversion failed (${converted.status})`);
  const app = await converted.json();
  const verified = await fetch("https://api.github.com/app", {
    headers: { authorization: `Bearer ${await appJwt(app)}`, accept: "application/vnd.github+json", "user-agent": "Hublot-profile-events" },
  });
  if (!verified.ok || (await verified.json()).owner?.login?.toLowerCase() !== owner.toLowerCase()) throw new Error("App owner mismatch");
  if (!app.id || !app.pem || !app.webhook_secret || !app.slug) throw new Error("Incomplete manifest");
  const settings = await readFile(".wrangler/config-home/.wrangler/config/default.toml", "utf8");
  const token = settings.match(/^oauth_token\s*=\s*"([^"]+)"/m)?.[1];
  if (!token) throw new Error("Cloudflare login missing");
  await runSecret();
  const encrypted = await seal({ id: app.id, slug: app.slug, pem: app.pem, webhook_secret: app.webhook_secret }, env);
  const uploaded = await fetch(`https://api.cloudflare.com/client/v4/accounts/${account}/storage/kv/namespaces/${namespace}/values/app`, {
    method: "PUT", headers: { authorization: `Bearer ${token}`, "content-type": "text/plain" }, body: encrypted,
  });
  const result = await uploaded.json();
  if (!uploaded.ok || !result.success) throw new Error("Encrypted configuration upload failed");
  console.log(JSON.stringify({ configured: true, appId: app.id, slug: app.slug }));
  return app.slug;
}
const server = createServer(async (request, response) => {
  response.setHeader("content-type", "text/html; charset=utf-8");
  response.setHeader("cache-control", "no-store");
  response.setHeader("referrer-policy", "no-referrer");
  const url = new URL(request.url, local);
  if (request.method !== "GET") { response.writeHead(405); response.end(); return; }
  if (url.pathname === "/") {
    response.end(`<!doctype html><title>Connect Hublot Profile Events</title><h1>Connect GitHub App</h1><p>Register under HublotCheung and install on All repositories.</p><form method="post" action="https://github.com/settings/apps/new?state=${state}"><input type="hidden" name="manifest" value="${escape(JSON.stringify(manifest))}"><button>Connect GitHub</button></form>`);
    return;
  }
  if (url.pathname === "/installed") { response.end("<!doctype html><title>App installed</title><h1>GitHub App installed</h1><p>All repositories now send events to Cloudflare.</p>"); return; }
  if (url.pathname !== "/callback" || url.searchParams.get("state") !== state || !url.searchParams.get("code") || configured || busy) {
    response.writeHead(400); response.end("Invalid or expired setup request"); return;
  }
  busy = true;
  try {
    const slug = await convert(url.searchParams.get("code"));
    configured = true;
    response.end(`<!doctype html><title>App configured</title><h1>App configured</h1><a href="https://github.com/apps/${escape(slug)}/installations/new">Install on All repositories</a>`);
  } catch (error) {
    // Messages are fixed strings/status codes, never raw credential responses.
    console.error(error.message);
    response.writeHead(503); response.end("Setup failed. Check the local bootstrap log.");
  } finally { busy = false; }
});
server.listen(8989, "localhost", () => console.log(`Bootstrap page: ${local}`));
