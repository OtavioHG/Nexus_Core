"""NEXUS 2.0 Python SDK (zero external dependencies — uses Python standard library)."""

import json
import time
import urllib.error
import urllib.parse
import urllib.request


class NexusError(Exception):
    def __init__(self, status, code, message, payload=None):
        super().__init__(f"[{status}] {code}: {message}")
        self.status = status
        self.code = code
        self.payload = payload or {}


class NexusClient:
    """Client for the NEXUS 2.0 API Gateway (OpenAI-compatible + NEXUS native endpoints)."""

    def __init__(self, api_key, base_url="http://127.0.0.1:8765", timeout=60):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _headers(self, *, json_body=False):
        headers = {"Authorization": f"Bearer {self.api_key}"}
        if json_body:
            headers["Content-Type"] = "application/json"
        return headers

    def _request(self, method, path, body=None, *, raw=False):
        url = self.base_url + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self._headers(json_body=body is not None), method=method)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                content = resp.read()
                return content if raw else json.loads(content.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw_err = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(raw_err)
                err = payload.get("error", {})
                raise NexusError(exc.code, err.get("code", "http_error"), err.get("message", raw_err), payload) from None
            except ValueError:
                raise NexusError(exc.code, "http_error", raw_err) from None

    def health(self):
        return self._request("GET", "/health")

    def list_models(self):
        return self._request("GET", "/v1/models")

    def chat_completions(self, messages, *, model="auto", max_tokens=4096, project=None, stream=False):
        payload = {"model": model, "messages": messages, "max_tokens": max_tokens, "stream": stream}
        if project:
            payload["project"] = project
        if not stream:
            return self._request("POST", "/v1/chat/completions", payload)
        return self._stream_sse("/v1/chat/completions", payload)

    def responses(self, input_data, *, model="auto", instructions=None, max_output_tokens=4096, project=None):
        payload = {"model": model, "input": input_data, "max_output_tokens": max_output_tokens}
        if instructions:
            payload["instructions"] = instructions
        if project:
            payload["project"] = project
        return self._request("POST", "/v1/responses", payload)

    def _stream_sse(self, path, payload):
        url = self.base_url + path
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=self._headers(json_body=True), method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                chunk = line[5:].strip()
                if chunk == "[DONE]":
                    break
                yield json.loads(chunk)

    def list_agents(self):
        return self._request("GET", "/api/v1/agents")

    def list_teams(self, project=None):
        query = f"?project={urllib.parse.quote(project)}" if project else ""
        return self._request("GET", "/api/v1/teams" + query)

    def list_projects(self):
        return self._request("GET", "/api/v1/projects")

    def create_execution(self, prompt, *, project="personal", team_id=None, team=None, strategy="auto", tasks=None):
        payload = {"project": project, "prompt": prompt, "strategy": strategy}
        if team_id:
            payload["team_id"] = team_id
        if team is not None:
            payload["team"] = team
        if tasks is not None:
            payload["tasks"] = tasks
        return self._request("POST", "/api/v1/executions", payload)

    def get_execution(self, execution_id):
        return self._request("GET", f"/api/v1/executions/{urllib.parse.quote(execution_id)}")

    def wait_execution(self, execution_id, *, poll_interval=1.0, timeout=180.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.get_execution(execution_id)
            if run["state"] in {"done", "failed", "cancelled", "interrupted"}:
                return run
            time.sleep(poll_interval)
        raise TimeoutError(f"Execução {execution_id} não concluiu em {timeout}s.")

    def cancel_execution(self, execution_id):
        return self._request("POST", f"/api/v1/executions/{urllib.parse.quote(execution_id)}/cancel", {})

    def list_execution_artifacts(self, execution_id):
        return self._request("GET", f"/api/v1/executions/{urllib.parse.quote(execution_id)}/artifacts")

    def download_artifact(self, artifact_id):
        return self._request("GET", f"/api/v1/artifacts/{urllib.parse.quote(artifact_id)}/download", raw=True)

    def export_execution_zip(self, execution_id):
        return self._request("GET", f"/api/v1/executions/{urllib.parse.quote(execution_id)}/export", raw=True)

    def usage(self, *, days=30, project=None):
        params = {"days": str(days)}
        if project:
            params["project"] = project
        return self._request("GET", "/api/v1/usage?" + urllib.parse.urlencode(params))

    def quotas(self):
        return self._request("GET", "/api/v1/quotas")
