/**
 * NEXUS 2.0 JavaScript/Node.js SDK (ESM, zero dependencies, uses native fetch).
 */

export class NexusError extends Error {
  constructor(status, code, message, payload = {}) {
    super(`[${status}] ${code}: ${message}`);
    this.status = status;
    this.code = code;
    this.payload = payload;
  }
}

export class NexusClient {
  constructor({ apiKey, baseUrl = "http://127.0.0.1:8765" }) {
    this.apiKey = apiKey;
    this.baseUrl = baseUrl.replace(/\/+$/, "");
  }

  async _request(method, path, body = undefined, { raw = false } = {}) {
    const headers = { Authorization: `Bearer ${this.apiKey}` };
    const init = { method, headers };
    if (body !== undefined) {
      headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    const resp = await fetch(this.baseUrl + path, init);
    if (!resp.ok) {
      const payload = await resp.json().catch(() => ({}));
      const err = payload.error || {};
      throw new NexusError(resp.status, err.code || "http_error", err.message || resp.statusText, payload);
    }
    return raw ? new Uint8Array(await resp.arrayBuffer()) : resp.json();
  }

  health() { return this._request("GET", "/health"); }
  listModels() { return this._request("GET", "/v1/models"); }

  chatCompletions({ messages, model = "auto", maxTokens = 4096, project = undefined, stream = false }) {
    const payload = { model, messages, max_tokens: maxTokens, stream };
    if (project) payload.project = project;
    if (!stream) return this._request("POST", "/v1/chat/completions", payload);
    return this._streamSSE("/v1/chat/completions", payload);
  }

  responses({ input, model = "auto", instructions = undefined, maxOutputTokens = 4096, project = undefined }) {
    const payload = { model, input, max_output_tokens: maxOutputTokens };
    if (instructions) payload.instructions = instructions;
    if (project) payload.project = project;
    return this._request("POST", "/v1/responses", payload);
  }

  async *_streamSSE(path, payload) {
    const resp = await fetch(this.baseUrl + path, {
      method: "POST",
      headers: { Authorization: `Bearer ${this.apiKey}`, "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) throw new NexusError(resp.status, "stream_error", await resp.text());
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() || "";
      for (const raw of lines) {
        const line = raw.trim();
        if (!line.startsWith("data:")) continue;
        const data = line.slice(5).trim();
        if (data === "[DONE]") return;
        yield JSON.parse(data);
      }
    }
  }

  listAgents() { return this._request("GET", "/api/v1/agents"); }
  listTeams(project = null) {
    return this._request("GET", "/api/v1/teams" + (project ? `?project=${encodeURIComponent(project)}` : ""));
  }
  listProjects() { return this._request("GET", "/api/v1/projects"); }

  createExecution({ prompt, project = "personal", teamId = undefined, team = undefined, strategy = "auto", tasks = undefined }) {
    const payload = { project, prompt, strategy };
    if (teamId) payload.team_id = teamId;
    if (team) payload.team = team;
    if (tasks) payload.tasks = tasks;
    return this._request("POST", "/api/v1/executions", payload);
  }

  getExecution(id) { return this._request("GET", `/api/v1/executions/${encodeURIComponent(id)}`); }
  cancelExecution(id) { return this._request("POST", `/api/v1/executions/${encodeURIComponent(id)}/cancel`, {}); }
  listExecutionArtifacts(id) { return this._request("GET", `/api/v1/executions/${encodeURIComponent(id)}/artifacts`); }
  downloadArtifact(id) { return this._request("GET", `/api/v1/artifacts/${encodeURIComponent(id)}/download`, undefined, { raw: true }); }
  exportExecutionZip(id) { return this._request("GET", `/api/v1/executions/${encodeURIComponent(id)}/export`, undefined, { raw: true }); }
  usage(days = 30) { return this._request("GET", `/api/v1/usage?days=${days}`); }
  quotas() { return this._request("GET", "/api/v1/quotas"); }
}
