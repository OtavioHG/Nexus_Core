"""NEXUS Artifact Manager: persistent artifact registry, history, integrity verification, and manifests."""

import hashlib
import mimetypes
import time
from pathlib import PurePosixPath

from .core import Problem, encode, redact_export, uid

SUPPORTED_EXTENSIONS = {
    ".html": "text/html; charset=utf-8",
    ".htm": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".cjs": "text/javascript; charset=utf-8",
    ".ts": "text/typescript; charset=utf-8",
    ".tsx": "text/typescript; charset=utf-8",
    ".py": "text/x-python; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".md": "text/markdown; charset=utf-8",
    ".markdown": "text/markdown; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8",
}


def sha256_text(content):
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def mime_for(path):
    suffix = PurePosixPath(path).suffix.lower()
    if suffix in SUPPORTED_EXTENSIONS:
        return SUPPORTED_EXTENSIONS[suffix]
    guessed, _ = mimetypes.guess_type(path)
    return (guessed or "text/plain") + "; charset=utf-8"


class ArtifactManager:
    def __init__(self, store, workspace):
        self.store = store
        self.workspace = workspace

    def register(self, db, project, path, content, *, run=None, task=None, agent=None,
                 origin="tool_call", updated=None):
        now = time.time() if updated is None else updated
        digest = sha256_text(content)
        size = len(content.encode("utf-8"))
        mime = mime_for(path)
        existing = db.execute(
            "SELECT id,version,created,sha256 FROM artifacts WHERE project=? AND path=?",
            (project, path),
        ).fetchone()
        if existing:
            artifact_id = existing["id"]
            version = existing["version"] + (1 if existing["sha256"] != digest else 0)
            created = existing["created"]
            db.execute(
                "UPDATE artifacts SET run=COALESCE(?,run),task=COALESCE(?,task),agent=COALESCE(?,agent),"
                "sha256=?,size=?,mime=?,origin=?,version=?,updated=? WHERE id=?",
                (run, task, agent, digest, size, mime, origin, version, now, artifact_id),
            )
            record_history = existing["sha256"] != digest
        else:
            artifact_id = "art-" + uid()[:16]
            version = 1
            created = now
            db.execute(
                "INSERT INTO artifacts(id,project,run,task,agent,path,sha256,size,mime,origin,version,created,updated) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (artifact_id, project, run, task, agent, path, digest, size, mime, origin, version, created, now),
            )
            record_history = True
        if record_history:
            db.execute(
                "INSERT INTO artifact_history(artifact_id,project,path,run,task,agent,sha256,size,origin,content,created) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (artifact_id, project, path, run, task, agent, digest, size, origin, content, now),
            )
        return {
            "id": artifact_id,
            "project": project,
            "run": run,
            "task": task,
            "agent": agent,
            "path": path,
            "sha256": digest,
            "size": size,
            "mime": mime,
            "origin": origin,
            "version": version,
            "created": created,
            "updated": now,
        }

    def sync_legacy_files(self, project):
        """Ensure pre-existing SQLite project files have artifact registry entries and disk copies."""
        with self.store.db(True) as db:
            self.store.project(project, db)
            files = db.execute("SELECT path,content,updated FROM files WHERE project=? ORDER BY path", (project,)).fetchall()
            registered = {row[0] for row in db.execute("SELECT path FROM artifacts WHERE project=?", (project,))}
            for row in files:
                if row["path"] not in registered:
                    self.workspace.ensure_disk_file(project, row["path"], row["content"])
                    self.register(db, project, row["path"], row["content"], origin="manual", updated=row["updated"])

    def list_project(self, project):
        self.sync_legacy_files(project)
        rows = self.store.rows(
            "SELECT * FROM artifacts WHERE project=? ORDER BY path", project
        )
        return [self._with_verification(row) for row in rows]

    def list_run(self, run_id, project=None):
        with self.store.db() as db:
            row = db.execute("SELECT id,project FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row or (project is not None and row["project"] != project):
                raise Problem(404, "run", "Execução não encontrada.")
            owner = row["project"]
            self.store.project(owner, db)
            items = [dict(item) for item in db.execute(
                "SELECT * FROM artifacts WHERE run=? AND project=? ORDER BY path", (run_id, owner)
            )]
            if not items:
                # Backward compatibility with runs recorded in task_artifacts before schema 7.
                legacy = db.execute(
                    "SELECT ta.run,ta.task,ta.path,ta.content,ta.updated,t.spec FROM task_artifacts ta "
                    "LEFT JOIN tasks t ON (t.run,t.id)=(ta.run,ta.task) WHERE ta.run=? ORDER BY ta.path",
                    (run_id,),
                ).fetchall()
                for entry in legacy:
                    agent = None
                    if entry["spec"]:
                        import json
                        agent = json.loads(entry["spec"]).get("agent")
                    items.append({
                        "id": f"legacy-{run_id[:8]}-{hashlib.sha256(entry['path'].encode()).hexdigest()[:8]}",
                        "project": owner,
                        "run": run_id,
                        "task": entry["task"],
                        "agent": agent,
                        "path": entry["path"],
                        "sha256": sha256_text(entry["content"]),
                        "size": len(entry["content"].encode("utf-8")),
                        "mime": mime_for(entry["path"]),
                        "origin": "task_artifact",
                        "version": 1,
                        "created": entry["updated"],
                        "updated": entry["updated"],
                    })
        return [self._with_verification(item) for item in items]

    def get(self, artifact_id, *, project=None, include_content=False, include_history=False):
        with self.store.db() as db:
            row = db.execute("SELECT * FROM artifacts WHERE id=?", (artifact_id,)).fetchone()
            if not row:
                raise Problem(404, "artifact", "Artefato não encontrado.")
            item = dict(row)
            if project is not None and item["project"] != project:
                raise Problem(404, "artifact", "Artefato não encontrado neste projeto.")
            self.store.project(item["project"], db)
            result = self._with_verification(item)
            if include_content:
                file_data = self.workspace.read(item["project"], item["path"])
                result["content"] = file_data["content"]
            if include_history:
                result["history"] = [
                    dict(h) for h in db.execute(
                        "SELECT id,run,task,agent,sha256,size,origin,created FROM artifact_history "
                        "WHERE artifact_id=? ORDER BY id DESC LIMIT 50",
                        (artifact_id,),
                    )
                ]
            return result

    def download(self, artifact_id, *, project=None):
        item = self.get(artifact_id, project=project, include_content=True)
        secrets = self.store.redactions()
        safe_content = redact_export(item["content"], secrets)
        filename = PurePosixPath(item["path"]).name or "artifact.txt"
        return filename, item["mime"], safe_content.encode("utf-8"), item

    def _with_verification(self, item):
        verified = False
        disk_exists = False
        actual_sha = None
        try:
            disk = self.workspace.verify_disk_file(item["project"], item["path"])
            disk_exists = disk["exists"]
            actual_sha = disk["sha256"]
            verified = disk_exists and actual_sha == item["sha256"]
        except Problem:
            verified = False
        return item | {
            "verified": verified,
            "disk_exists": disk_exists,
            "integrity": "ok" if verified else ("unmaterialized" if not disk_exists else "mismatch"),
        }

    def manifest(self, project, run_id=None):
        items = self.list_run(run_id, project=project) if run_id else self.list_project(project)
        return {
            "format": "nexus-artifact-manifest",
            "version": 1,
            "generated_at": time.time(),
            "project": project,
            "run": run_id,
            "total_artifacts": len(items),
            "total_bytes": sum(item["size"] for item in items),
            "integrity_ok": all(item["verified"] or not item["disk_exists"] for item in items),
            "artifacts": [
                {
                    "id": item["id"],
                    "path": item["path"],
                    "agent": item["agent"],
                    "task": item["task"],
                    "size": item["size"],
                    "sha256": item["sha256"],
                    "mime": item["mime"],
                    "origin": item["origin"],
                    "version": item["version"],
                    "created": item["created"],
                    "updated": item["updated"],
                    "verified": item["verified"],
                }
                for item in items
            ],
        }
