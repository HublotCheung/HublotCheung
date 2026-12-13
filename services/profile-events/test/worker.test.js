import { test } from "node:test";
import assert from "node:assert/strict";
import { generateKeyPairSync } from "node:crypto";
import worker, { appJwt, base64url, eventInstallation, seal, unseal, verifySignature, dispatch, recoverable, recoverDeliveries } from "../src/worker.js";

const env = {
  PROFILE_OWNER: "HublotCheung", PROFILE_REPOSITORY: "HublotCheung",
  PROFILE_REPOSITORY_ID: "1480150809", PROFILE_WORKFLOW: "update-profile.yml",
  CONFIG_KEY: base64url(crypto.getRandomValues(new Uint8Array(32))),
};
function store() {
  const entries = new Map();
  return { get: async key => entries.get(key) || null, put: async (key, value) => entries.set(key, value), delete: async key => entries.delete(key), entries };
}
function payload(name = "private-project") {
  return { installation: { id: 123 }, repository: { name, owner: { login: "HublotCheung" }, private: true } };
}
async function signature(body, secret) {
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
  return "sha256=" + Array.from(new Uint8Array(await crypto.subtle.sign("HMAC", key, new TextEncoder().encode(body))), byte => byte.toString(16).padStart(2, "0")).join("");
}
test("signed webhooks reject tampering and malformed signatures", async () => {
  const body = JSON.stringify(payload());
  const sig = await signature(body, "secret");
  assert.equal(await verifySignature(body, sig, "secret"), true);
  assert.equal(await verifySignature(body + " ", sig, "secret"), false);
  assert.equal(await verifySignature(body, "sha256=wrong", "secret"), false);
  assert.equal(await verifySignature(body, sig, "other"), false);
});
test("all new and private repositories trigger, profile commits cannot loop", () => {
  assert.equal(eventInstallation("push", payload(), env), 123);
  assert.equal(eventInstallation("push", payload("HublotCheung"), env), null);
  assert.equal(eventInstallation("repository", { ...payload("future-project"), action: "created" }, env), 123);
  assert.equal(eventInstallation("repository", { ...payload(), action: "privatized" }, env), 123);
  assert.equal(eventInstallation("installation", { action: "created", installation: { id: 123, account: { login: "HublotCheung" } } }, env), 123);
  const foreign = payload();
  foreign.repository.owner.login = "somebody-else";
  assert.equal(eventInstallation("push", foreign, env), null);
});
test("stored configuration is encrypted and authenticated", async () => {
  const app = { pem: "sensitive-key", webhook_secret: "secret" };
  const encrypted = await seal(app, env);
  assert.ok(!encrypted.includes("sensitive-key"));
  assert.deepEqual(await unseal(encrypted, env), app);
  await assert.rejects(unseal(encrypted, { ...env, CONFIG_KEY: base64url(crypto.getRandomValues(new Uint8Array(32))) }));
});
test("GitHub PKCS1 private keys produce verifiable App JWTs", async () => {
  const { privateKey, publicKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const jwt = await appJwt({ id: 42, pem: privateKey.export({ type: "pkcs1", format: "pem" }) });
  const [header, body, sig] = jwt.split(".");
  const key = await crypto.subtle.importKey("spki", publicKey.export({ type: "spki", format: "der" }), { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"]);
  assert.equal(await crypto.subtle.verify("RSASSA-PKCS1-v1_5", key, Buffer.from(sig, "base64url"), new TextEncoder().encode(`${header}.${body}`)), true);
  assert.equal(JSON.parse(Buffer.from(body, "base64url")).iss, "42");
});
test("private event contents never enter the queue and repeated deliveries deduplicate", async () => {
  const local = { ...env, CONFIG: store(), EVENTS: { send: async message => queued.push(message) } };
  const queued = [];
  await local.CONFIG.put("app", await seal({ webhook_secret: "secret" }, env));
  const body = JSON.stringify(payload());
  const request = () => new Request("https://example.com/github/events", {
    method: "POST", body, headers: { "x-github-event": "push", "x-github-delivery": "delivery-123", "x-hub-signature-256": signed },
  });
  const signed = await signature(body, "secret");
  assert.equal((await worker.fetch(request(), local)).status, 202);
  assert.deepEqual(queued, [{ installationId: 123, delivery: "delivery-123" }]);
  assert.ok(!JSON.stringify(queued).includes("private-project"));
  await local.CONFIG.put("done:delivery-123", "done");
  assert.equal((await worker.fetch(request(), local)).status, 200);
  assert.equal(queued.length, 1);
});
test("consumer restricts installation token to profile Actions and retries failures", async () => {
  const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const app = { id: 42, pem: privateKey.export({ type: "pkcs1", format: "pem" }) };
  const local = { ...env, CONFIG: store() };
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options) => {
    calls.push({ url, body: JSON.parse(options.body) });
    return calls.length === 1 ? Response.json({ token: "installation-token" }) : new Response(null, { status: 204 });
  };
  try {
    await dispatch({ installationId: 123, delivery: "delivery-456" }, local, app);
    assert.deepEqual(calls[0].body, { repository_ids: [1480150809], permissions: { actions: "write" } });
    assert.ok(calls[1].url.endsWith("/actions/workflows/update-profile.yml/dispatches"));
    await dispatch({ installationId: 123, delivery: "delivery-456" }, local, app);
    assert.equal(calls.length, 2);
    globalThis.fetch = async () => new Response(null, { status: 500 });
    await assert.rejects(dispatch({ installationId: 123, delivery: "delivery-fail" }, local, app));
    assert.equal(await local.CONFIG.get("done:delivery-fail"), null);
  } finally { globalThis.fetch = original; }
});
test("failed webhook recovery excludes old, foreign and profile events", () => {
  const delivery = { id: 123, guid: "delivery-recover", installation_id: 456, repository_id: 789, event: "push", status_code: 0, delivered_at: new Date().toISOString() };
  assert.equal(recoverable(delivery, env), true);
  assert.equal(recoverable({ ...delivery, status_code: 202 }, env), false);
  assert.equal(recoverable({ ...delivery, repository_id: 1480150809 }, env), false);
  assert.equal(recoverable({ ...delivery, installation_id: null }, env), false);
  assert.equal(recoverable({ ...delivery, delivered_at: "2020-01-01" }, env), false);
});
test("recovery queues only authenticated identifiers and accepts empty 202", async () => {
  const { privateKey } = generateKeyPairSync("rsa", { modulusLength: 2048 });
  const app = { id: 42, pem: privateKey.export({ type: "pkcs1", format: "pem" }) };
  const messages = [];
  const local = { ...env, CONFIG: store(), EVENTS: { send: async message => messages.push(message) } };
  const original = globalThis.fetch;
  globalThis.fetch = async url => {
    if (url.includes("/hook/deliveries?")) return Response.json([
      { id: 111, guid: "recover-owned", installation_id: 123, repository_id: 5, event: "push", status_code: 0, delivered_at: new Date().toISOString() },
      { id: 112, guid: "recover-foreign", installation_id: 124, repository_id: 6, event: "push", status_code: 0, delivered_at: new Date().toISOString() },
    ]);
    if (url.endsWith("/installations/123")) return Response.json({ account: { login: "HublotCheung" } });
    if (url.endsWith("/installations/124")) return Response.json({ account: { login: "foreign" } });
    return new Response(null, { status: 202 });
  };
  try {
    await recoverDeliveries(local, app);
    assert.deepEqual(messages, [{ installationId: 123, delivery: "recover-owned" }]);
    assert.equal(JSON.parse(await local.CONFIG.get("last-recovery")).queued, 1);
  } finally { globalThis.fetch = original; }
});
