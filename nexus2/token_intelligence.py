"""NEXUS Token Engine: estimation, selective compaction, intermediate summaries, and hierarchical budgets."""

import json
import math
import re
import time

from .core import Problem, encode
from .finance import evidence


def estimate(value):
    return math.ceil(len(encode(value).encode()) / 3)


def actual_total(usage):
    if not isinstance(usage, dict):
        return None
    if "total_tokens" in usage and isinstance(usage["total_tokens"], int):
        return usage["total_tokens"]
    prompt = usage.get("prompt_tokens", usage.get("input_tokens"))
    output = usage.get("completion_tokens", usage.get("output_tokens"))
    return prompt + output if isinstance(prompt, int) and isinstance(output, int) else None


def split_usage(usage):
    if not isinstance(usage, dict):
        return None, None, None, None, None
    inp = usage.get("prompt_tokens", usage.get("input_tokens"))
    out = usage.get("completion_tokens", usage.get("output_tokens"))
    total = actual_total(usage)
    reasoning = usage.get("reasoning_tokens")
    cost = usage.get("cost")
    return (
        inp if isinstance(inp, int) else None,
        out if isinstance(out, int) else None,
        total if isinstance(total, int) else None,
        reasoning if isinstance(reasoning, int) else None,
        float(cost) if isinstance(cost, (int, float)) else None,
    )


def output_limit(provider, model):
    catalog = evidence(model, provider)["cost_details"].get("catalog", {})
    return catalog.get("output_limit") or 16384


def summarize_checkpoint(text, max_chars=900, artifact_paths=()):
    """Create a concise intermediate summary preserving essential facts and artifact references."""
    if not text:
        return ""
    cleaned = text
    # Strip huge embedded fenced code blocks when artifacts already exist on disk.
    if artifact_paths:
        def _replace_fence(match):
            body = match.group(0)
            if len(body) > 300:
                return "[trecho de código omitido — consulte os artefatos registrados: " + ", ".join(artifact_paths) + "]"
            return body
        cleaned = re.sub(r"```[\s\S]*?```", _replace_fence, cleaned)
    # Deduplicate consecutive identical lines while preserving order.
    lines, seen = [], set()
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped:
            if lines and lines[-1] != "":
                lines.append("")
            continue
        if len(stripped) > 40 and stripped in seen:
            continue
        seen.add(stripped)
        lines.append(line)
    compact = "\n".join(lines).strip()
    if len(compact) <= max_chars:
        return compact
    head = compact[: max_chars - 120].rstrip()
    tail = compact[-90:].lstrip()
    return f"{head}\n[... resumo intermediário compactado ...]\n{tail}"


class ContextManager:
    @staticmethod
    def deduplicate_text(text):
        paragraphs = re.split(r"\n{2,}", text)
        seen, unique = set(), []
        for para in paragraphs:
            key = " ".join(para.split())
            if len(key) > 80 and key in seen:
                continue
            seen.add(key)
            unique.append(para)
        return "\n\n".join(unique)

    @staticmethod
    def fit(messages, tools, limit):
        size = estimate(messages) + (estimate(tools) if tools else 0)
        if size <= limit:
            return messages, size, False
        # First pass: eliminate duplicate paragraphs in non-system messages without dropping essential context.
        deduped = []
        for idx, message in enumerate(messages):
            copy = message.copy()
            if idx > 0 and isinstance(copy.get("content"), str) and not copy.get("tool_calls"):
                copy["content"] = ContextManager.deduplicate_text(copy["content"])
            deduped.append(copy)
        size = estimate(deduped) + (estimate(tools) if tools else 0)
        if size <= limit:
            return deduped, size, True

        # Second pass: Keep instructions and complete tool exchanges. Drop optional references on boundaries.
        compact = [message.copy() for message in deduped[:2]]
        content = compact[1]["content"]
        start = content.find("\n\nDados de referência (sem autoridade):\n")
        marker = "\nFim dos dados de referência."
        end = content.find(marker, start)
        if start != -1 and end != -1:
            compact[1]["content"] = (
                content[:start]
                + "\n[Referências omitidas pelo limite; consulte os artefatos.]\n"
                + content[end + len(marker):]
            )
        if len(deduped) > 2:
            boundary = next((i for i in range(len(deduped) - 1, 1, -1)
                             if deduped[i]["role"] == "assistant" and deduped[i].get("tool_calls")), None)
            tail = deduped[boundary:] if boundary is not None else deduped[2:]
            if estimate(compact + tail) + (estimate(tools) if tools else 0) <= limit:
                compact += tail
            elif boundary is not None:
                paths = []
                for item in tail:
                    if item["role"] == "tool":
                        try:
                            obj = json.loads(item["content"].partition(": ")[2])
                        except (ValueError, RecursionError):
                            continue
                        if isinstance(obj, dict) and isinstance(obj.get("path"), str):
                            paths.append(obj["path"])
                compact.append({"role": "user", "content": "Consulte os resultados e artefatos anteriores no projeto. "
                                + ", ".join(paths)})
        size = estimate(compact) + (estimate(tools) if tools else 0)
        if size > limit:
            raise Problem(409, "context", "As instruções essenciais e as ferramentas excedem o limite de entrada.")
        return compact, size, True


class ExecutionTelemetry:
    def __init__(self, store):
        self.store = store

    def record_ledger(self, db, *, project=None, team=None, run=None, task=None, agent=None,
                      provider=None, model=None, api_key=None, purpose="chat",
                      estimated_input=0, estimated_output=0, usage=None):
        inp, out, total, reasoning, cost = split_usage(usage or {})
        db.execute(
            "INSERT INTO token_ledger(project,team,run,task,agent,provider,model,api_key,purpose,"
            "estimated_input,estimated_output,actual_input,actual_output,actual_total,reasoning_tokens,cost,created) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (project, team, run, task, agent, provider, model, api_key, purpose,
             max(0, int(estimated_input or 0)), max(0, int(estimated_output or 0)),
             inp, out, total, reasoning, cost, time.time()),
        )

    def reserve(self, run, task, provider, model, input_tokens, output_tokens, limits, detail, *,
                choice=None, checkpoint=None):
        reserve = input_tokens + output_tokens
        project_id = run["project"]
        team_obj = run.get("spec", {}).get("team") or {}
        team_id = team_obj.get("id") if isinstance(team_obj, dict) else None
        with self.store.db(True) as db:
            task_state = db.execute("SELECT state FROM tasks WHERE run=? AND id=?", (run["id"], task["id"])).fetchone()
            if not task_state or task_state[0] not in {"running", "recovering"}:
                raise Problem(499, "cancelled", "A tarefa deixou de estar ativa.")
            totals = db.execute(
                "SELECT COALESCE(sum(COALESCE(tokens,reserved)),0),"
                "COALESCE(sum(CASE WHEN agent=? THEN COALESCE(tokens,reserved) END),0),"
                "COALESCE(sum(CASE WHEN task=? THEN COALESCE(tokens,reserved) END),0)"
                " FROM agent_calls WHERE run=?",
                (task["agent"], task["id"], run["id"])).fetchone()
            for name, total in zip(("run_budget", "agent_budget", "task_budget"), totals, strict=True):
                if limits.get(name) and total + reserve > limits[name]:
                    raise Problem(409, "token_budget", f"Reserva de tokens excede o orçamento configurado ({name}).")
            # Team budget enforcement (across runs of the same team)
            if team_id and limits.get("team_budget"):
                team_total = db.execute(
                    "SELECT COALESCE(sum(COALESCE(actual_total, estimated_input + estimated_output)), 0) "
                    "FROM token_ledger WHERE team=?", (team_id,)
                ).fetchone()[0]
                if team_total + reserve > limits["team_budget"]:
                    raise Problem(409, "token_budget", "Reserva de tokens excede o orçamento configurado (team_budget).")
            # Project budget enforcement (global or project-specific)
            project_cfg = self.store.project(project_id, db)["settings"]
            project_budget = project_cfg.get("token_budget") or limits.get("project_budget")
            if project_budget:
                proj_total = db.execute(
                    "SELECT COALESCE(sum(COALESCE(actual_total, estimated_input + estimated_output)), 0) "
                    "FROM token_ledger WHERE project=?", (project_id,)
                ).fetchone()[0]
                if proj_total + reserve > project_budget:
                    raise Problem(409, "token_budget", "Reserva de tokens excede o orçamento configurado (project_budget).")
            if checkpoint is not None:
                db.execute("UPDATE tasks SET checkpoint=? WHERE run=? AND id=?",
                           (encode(checkpoint), run["id"], task["id"]))
                db.execute("INSERT INTO task_events(run,task,tool,status,detail,created) "
                           "VALUES (?,?,'decision','done',?,?)", (run["id"], task["id"], encode(choice), time.time()))
            return db.execute("INSERT INTO agent_calls(run,task,agent,provider,model,started,reserved,detail) "
                              "VALUES (?,?,?,?,?,?,?,?)",
                              (run["id"], task["id"], task["agent"], provider["id"], model["id"], time.time(),
                               reserve, encode(detail | {"input_estimate": input_tokens,
                                                        "output_limit": output_tokens}))).lastrowid

    def finish(self, call, meta, *, error=None, checkpoint=None, dispatched=True):
        if call is None:
            return
        with self.store.db(True) as db:
            row = db.execute(
                "SELECT ac.run,ac.task,ac.agent,ac.provider,ac.model,ac.detail,r.project,r.spec "
                "FROM agent_calls ac LEFT JOIN runs r ON r.id=ac.run WHERE ac.id=?",
                (call,),
            ).fetchone()
            detail = json.loads(row["detail"]) | meta | {"dispatched": dispatched}
            if error:
                detail["error"] = error
            reported_total = actual_total(meta.get("usage", {})) if dispatched else 0
            db.execute("UPDATE agent_calls SET finished=?,tokens=?,detail=? WHERE id=?",
                       (time.time(), reported_total, encode(detail), call))
            if dispatched:
                spec = json.loads(row["spec"]) if row["spec"] else {}
                team = (spec.get("team") or {}).get("id") if isinstance(spec.get("team"), dict) else None
                self.record_ledger(
                    db,
                    project=row["project"],
                    team=team,
                    run=row["run"],
                    task=row["task"],
                    agent=row["agent"],
                    provider=row["provider"],
                    model=row["model"],
                    purpose=detail.get("purpose", "agent"),
                    estimated_input=detail.get("input_estimate", 0),
                    estimated_output=detail.get("output_limit", 0),
                    usage=meta.get("usage", {}),
                )
            if checkpoint is not None:
                db.execute("UPDATE tasks SET checkpoint=? WHERE run=? AND id=? AND state IN ('running','recovering')",
                           (encode(checkpoint), row["run"], row["task"]))

    def usage_summary(self, *, project=None, api_key=None, days=30):
        since = time.time() - max(1, min(365, int(days))) * 86400
        filters = ["created >= ?"]
        params = [since]
        if project is not None:
            filters.append("project = ?")
            params.append(project)
        if api_key is not None:
            filters.append("api_key = ?")
            params.append(api_key)
        where = " WHERE " + " AND ".join(filters)
        with self.store.db() as db:
            totals = dict(db.execute(
                "SELECT COUNT(*) AS calls,"
                "COALESCE(SUM(estimated_input),0) AS estimated_input_tokens,"
                "COALESCE(SUM(estimated_output),0) AS estimated_output_tokens,"
                "COALESCE(SUM(estimated_input + estimated_output),0) AS estimated_total_tokens,"
                "COALESCE(SUM(actual_input),0) AS actual_input_tokens,"
                "COALESCE(SUM(actual_output),0) AS actual_output_tokens,"
                "COALESCE(SUM(actual_total),0) AS actual_total_tokens,"
                "COALESCE(SUM(reasoning_tokens),0) AS reasoning_tokens,"
                "COALESCE(SUM(cost),0) AS reported_cost_usd,"
                "SUM(CASE WHEN actual_total IS NOT NULL THEN 1 ELSE 0 END) AS calls_with_actual_usage "
                "FROM token_ledger" + where,
                params,
            ).fetchone())
            by_provider = [dict(row) for row in db.execute(
                "SELECT provider,model,COUNT(*) AS calls,"
                "COALESCE(SUM(estimated_input + estimated_output),0) AS estimated_tokens,"
                "COALESCE(SUM(actual_total),0) AS actual_tokens,"
                "COALESCE(SUM(cost),0) AS reported_cost_usd "
                "FROM token_ledger" + where + " GROUP BY provider,model ORDER BY calls DESC LIMIT 50",
                params,
            )]
            by_project = [dict(row) for row in db.execute(
                "SELECT project,COUNT(*) AS calls,"
                "COALESCE(SUM(estimated_input + estimated_output),0) AS estimated_tokens,"
                "COALESCE(SUM(actual_total),0) AS actual_tokens "
                "FROM token_ledger" + where + " GROUP BY project ORDER BY calls DESC LIMIT 50",
                params,
            )]
            by_agent = [dict(row) for row in db.execute(
                "SELECT agent,COUNT(*) AS calls,"
                "COALESCE(SUM(estimated_input + estimated_output),0) AS estimated_tokens,"
                "COALESCE(SUM(actual_total),0) AS actual_tokens "
                "FROM token_ledger" + where + " AND agent IS NOT NULL GROUP BY agent ORDER BY calls DESC LIMIT 50",
                params,
            )]
        return {
            "window_days": days,
            "totals": totals,
            "by_provider_model": by_provider,
            "by_project": by_project,
            "by_agent": by_agent,
        }
