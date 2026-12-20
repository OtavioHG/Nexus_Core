/**
 * Exemplos funcionais do SDK JavaScript do NEXUS 2.0.
 *
 * Uso:
 *   NEXUS_API_KEY="nxs_live_..." node sdk/javascript/examples.mjs
 */

import { NexusClient } from "./nexus_client.mjs";

const apiKey = process.env.NEXUS_API_KEY || "";
const baseUrl = process.env.NEXUS_URL || "http://127.0.0.1:8765";
if (!apiKey) {
  console.error("Defina NEXUS_API_KEY com uma chave gerada na aba 'API & Chaves' do NEXUS.");
  process.exit(1);
}

const client = new NexusClient({ apiKey, baseUrl });

console.log("Health:", await client.health());
const models = await client.listModels();
console.log("Modelos:", models.data.slice(0, 5).map(m => m.id));

const completion = await client.chatCompletions({
  model: "auto",
  messages: [{ role: "user", content: "Resuma o papel do NEXUS 2.0 em uma frase." }],
});
console.log("Resposta:", completion.choices[0].message.content);

process.stdout.write("Stream: ");
for await (const chunk of client.chatCompletions({
  model: "auto",
  messages: [{ role: "user", content: "Diga apenas: NEXUS online." }],
  stream: true,
})) {
  process.stdout.write(chunk.choices?.[0]?.delta?.content || "");
}
console.log();

console.log("Uso:", (await client.usage(30)).totals);
console.log("Cotas:", (await client.quotas()).internal_quotas.global_requests);
