import assert from "node:assert/strict";
import { NexusClient, NexusError } from "../sdk/javascript/nexus_client.mjs";

const client = new NexusClient({ apiKey: "fixture-sdk-key" });
const messages = [{ role: "user", content: "SDK fixture" }];

globalThis.fetch = async (url, request) => {
  const path = new URL(url).pathname;
  assert.equal(request.headers.Authorization, "Bearer fixture-sdk-key");
  if (path === "/health") return Response.json({ version: "2.3.0" });
  if (path === "/v1/models") return Response.json({ data: [{ id: "fixture/model" }] });
  if (path === "/v1/chat/completions") {
    assert.equal(request.method, "POST");
    const body = JSON.parse(request.body);
    assert.deepEqual(body.messages, messages);
    if (body.stream) return new Response('data: {"choices":[{"delta":{"content":"hello"}}]}\n\ndata: [DONE]\n\n');
    return Response.json({ choices: [{ message: { content: "hello" } }] });
  }
  return Response.json({ error: { code: "denied", message: "Denied" } }, { status: 403 });
};

assert.equal((await client.health()).version, "2.3.0");
assert.equal((await client.listModels()).data[0].id, "fixture/model");
assert.equal((await client.chatCompletions({ messages })).choices[0].message.content, "hello");
const chunks = [];
for await (const chunk of client.chatCompletions({ messages, stream: true })) chunks.push(chunk);
assert.equal(chunks[0].choices[0].delta.content, "hello");
await assert.rejects(client.listProjects(), error => error instanceof NexusError && error.status === 403);
console.log("PASS · JavaScript SDK request, response, SSE and error handling");
