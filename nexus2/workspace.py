"""NEXUS Workspace: isolated per-project persistent filesystem + SQLite sync, tools, validation, and exports."""

import csv
import hashlib
import io
import json
import os
import re
import time
import uuid
import zipfile
from html.parser import HTMLParser
from pathlib import Path, PurePosixPath

from .artifacts import ArtifactManager, sha256_text
from .core import PROJECT_DEFAULTS, Problem, encode, field, flag, identifier, redact, redact_export, uid

MAX_FILE = 120_000
MAX_PROJECT_FILES = 200
MAX_PROJECT_CHARS = 4_000_000
RESERVED = {"con", "prn", "aux", "nul", "conin$", "conout$"} | {
    f"{name}{index}" for name in ("com", "lpt") for index in range(10)
}
SENSITIVE = {".git", ".aws", ".ssh", ".npmrc", ".pypirc", ".netrc", "vault.key", "id_rsa", "id_ed25519"}
SENSITIVE_EXTENSIONS = (".key", ".pem", ".pfx", ".p12", ".jks", ".kdbx")
CODE_CHECK_EXTENSIONS = {".py", ".json", ".html", ".htm", ".css", ".js", ".mjs", ".cjs", ".ts", ".tsx", ".csv"}
TEXT_CHECK_EXTENSIONS = {".md", ".markdown", ".txt"}


def file_path(value):
    field(value, 240, "caminho")
    if value.startswith("/") or value.endswith("/") or "\\" in value or "\x00" in value:
        raise Problem(400, "path", "Caminho relativo inválido ou reservado para credenciais.")
    parts = value.split("/")
    for part in parts:
        lower = part.lower()
        if (not re.fullmatch(r"[A-Za-z0-9._-]{1,80}", part) or part in {".", ".."} or part.endswith(".") or
                lower.split(".")[0] in RESERVED or lower in SENSITIVE or
                lower.startswith(".env") or lower.endswith(SENSITIVE_EXTENSIONS)):
            raise Problem(400, "path", "Caminho relativo inválido ou reservado para credenciais.")
    return value


def directory_path(value):
    field(value, 240, "diretório")
    cleaned = value.strip("/")
    if not cleaned or "\\" in value or "\x00" in value:
        raise Problem(400, "path", "Caminho de diretório relativo inválido.")
    return file_path(cleaned)


class _HTMLValidator(HTMLParser):
    VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__()
        self.stack = []
        self.errors = []

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag not in self.VOID:
            self.stack.append((tag, self.getpos()[0]))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in self.VOID:
            return
        if not self.stack:
            self.errors.append((self.getpos()[0], f"Tag de fechamento </{tag}> sem abertura."))
            return
        if self.stack[-1][0] == tag:
            self.stack.pop()
            return
        self.errors.append((self.getpos()[0], f"Tag </{tag}> não corresponde a <{self.stack[-1][0]}>."))
        if any(open_tag == tag for open_tag, _ in self.stack):
            while self.stack and self.stack[-1][0] != tag:
                self.stack.pop()
            if self.stack:
                self.stack.pop()


def _check_balanced_braces(content, *, allow_slash_comments=True, allow_backtick=False):
    pairs = {"(": ")", "[": "]", "{": "}"}
    closing = set(pairs.values())
    stack = []
    i, n = 0, len(content)
    line = 1
    in_string = None
    while i < n:
        ch = content[i]
        nxt = content[i + 1] if i + 1 < n else ""
        if ch == "\n":
            line += 1
        if in_string:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == in_string:
                in_string = None
            i += 1
            continue
        if allow_slash_comments and ch == "/" and nxt == "/":
            nl = content.find("\n", i)
            i = n if nl == -1 else nl
            continue
        if ch == "/" and nxt == "*":
            end = content.find("*/", i + 2)
            if end == -1:
                return line, "Comentário de bloco /* não fechado."
            line += content[i:end + 2].count("\n")
            i = end + 2
            continue
        if ch in ("'", '"') or (allow_backtick and ch == "`"):
            in_string = ch
            i += 1
            continue
        if ch in pairs:
            stack.append((pairs[ch], line))
        elif ch in closing:
            if not stack or stack[-1][0] != ch:
                return line, f"Delimitador '{ch}' sem abertura correspondente."
            stack.pop()
        i += 1
    if in_string:
        return line, f"String iniciada com {in_string} não fechada."
    if stack:
        expected, opened = stack[-1]
        return opened, f"Delimitador esperando '{expected}' não fechado."
    return None, None


DEFINITIONS = {
    "list_files": ("Liste caminhos, tamanhos e estrutura de arquivos no projeto atual.", {}),
    "search_files": ("Pesquise texto literal em até 200 arquivos do projeto.", {"query": {"type": "string"}}),
    "read_file": ("Leia um arquivo de texto do projeto atual.", {"path": {"type": "string"}}),
    "create_file": ("Crie um arquivo de texto real e persistente no workspace do projeto. Arquivos existentes são preservados.", {
        "path": {"type": "string"}, "content": {"type": "string"}}),
    "update_file": ("Atualize um arquivo existente no workspace. Use a revisão devolvida por read_file.", {
        "path": {"type": "string"}, "content": {"type": "string"}, "revision": {"type": "number"}}),
    "create_directory": ("Crie um diretório relativo dentro do workspace isolado do projeto.", {
        "path": {"type": "string"}}),
    "check_file": ("Verifique a sintaxe de um arquivo suportado (Python, JSON, HTML, CSS, JS, TS, CSV, MD, TXT), sem executá-lo.",
                   {"path": {"type": "string"}}),
    "test_project": ("Verifique a sintaxe de até 200 arquivos de código e dados no projeto.", {}),
    "save_note": ("Salve uma decisão ou anotação no projeto.", {"body": {"type": "string"}}),
    "delegate_task": ("Agende uma subtarefa para um agente da equipe depois da tarefa atual. "
                      "A execução ocorre antes da consolidação e o resultado será compartilhado.",
                      {"agent": {"type": "string"}, "prompt": {"type": "string"}}),
}


class Workspace:
    def __init__(self, store):
        self.store = store
        self.workspaces_root = (self.store.root / "workspaces").resolve()
        self.workspaces_root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.artifacts = ArtifactManager(store, self)

    def project_dir(self, project):
        project = identifier(project)
        root = self.workspaces_root
        root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if root.is_symlink():
            raise Problem(403, "unsafe_symlink", "O diretório raiz de workspaces não pode ser um link simbólico.")
        target = root / project
        if target.is_symlink():
            raise Problem(403, "unsafe_symlink", "O workspace do projeto não pode ser um link simbólico.")
        target.mkdir(mode=0o700, exist_ok=True)
        resolved = target.resolve()
        if not resolved.is_relative_to(root):
            raise Problem(403, "path_traversal", "Acesso fora do workspace isolado do projeto bloqueado.")
        return resolved

    def safe_disk_path(self, project, rel_path, *, is_dir=False):
        rel = directory_path(rel_path) if is_dir else file_path(rel_path)
        base = self.project_dir(project)
        cursor = base
        for segment in rel.split("/"):
            cursor = cursor / segment
            if cursor.is_symlink():
                raise Problem(403, "unsafe_symlink", "Links simbólicos não são permitidos no workspace do projeto.")
        resolved_parent = cursor.parent.resolve() if cursor.parent.exists() else base
        if not resolved_parent.is_relative_to(base):
            raise Problem(403, "path_traversal", "Tentativa de acesso fora do workspace do projeto bloqueada.")
        return base, cursor, rel

    def _write_disk(self, project, rel_path, content):
        base, target, rel = self.safe_disk_path(project, rel_path)
        # Walk and safely create parent dirs without following symlinks.
        cursor = base
        for segment in rel.split("/")[:-1]:
            cursor = cursor / segment
            if cursor.is_symlink():
                raise Problem(403, "unsafe_symlink", "Links simbólicos não são permitidos no workspace.")
            if cursor.exists() and not cursor.is_dir():
                raise Problem(409, "file_conflict", f"O caminho {rel} conflita com um arquivo existente.")
            cursor.mkdir(mode=0o700, exist_ok=True)
        if target.is_symlink():
            raise Problem(403, "unsafe_symlink", "Links simbólicos não são permitidos no workspace.")
        if target.exists() and target.is_dir():
            raise Problem(409, "file_conflict", f"O caminho {rel} conflita com um diretório existente.")
        raw = content.encode("utf-8")
        tmp = target.with_name(f".{target.name}.{uuid.uuid4().hex[:10]}.tmp")
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_NOFOLLOW"):
            flags |= os.O_NOFOLLOW
        try:
            fd = os.open(tmp, flags, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            if target.is_symlink():
                raise Problem(403, "unsafe_symlink", "Links simbólicos não são permitidos no workspace.")
            os.replace(tmp, target)
        finally:
            if tmp.exists():
                tmp.unlink(missing_ok=True)
        # Verify real file existence and digest after write.
        if not target.is_file() or target.is_symlink():
            raise Problem(500, "write_verification", f"Falha na confirmação de escrita em disco para {rel}.")
        written = target.read_bytes()
        digest = hashlib.sha256(written).hexdigest()
        expected = hashlib.sha256(raw).hexdigest()
        if digest != expected:
            raise Problem(500, "write_verification", f"Falha de integridade após escrita de {rel}.")
        return {"path": rel, "sha256": digest, "bytes": len(written), "verified": True}

    def ensure_disk_file(self, project, rel_path, content):
        try:
            _, target, _ = self.safe_disk_path(project, rel_path)
            if not target.exists():
                return self._write_disk(project, rel_path, content)
            return self.verify_disk_file(project, rel_path)
        except Problem:
            return {"exists": False, "sha256": None, "bytes": 0}

    def verify_disk_file(self, project, rel_path):
        _, target, _ = self.safe_disk_path(project, rel_path)
        if not target.exists():
            return {"exists": False, "sha256": None, "bytes": 0}
        if target.is_symlink() or not target.is_file():
            raise Problem(403, "unsafe_symlink", "Arquivo inválido ou link simbólico no workspace.")
        raw = target.read_bytes()
        return {"exists": True, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)}

    def _delete_disk(self, project, rel_path):
        try:
            base, target, _ = self.safe_disk_path(project, rel_path)
            if target.is_file() and not target.is_symlink():
                target.unlink()
                parent = target.parent
                while parent != base and parent.is_dir():
                    try:
                        parent.rmdir()
                    except OSError:
                        break
                    parent = parent.parent
        except (Problem, OSError):
            pass

    def create_directory(self, project, rel_path, *, cancel=None):
        if cancel is not None:
            cancel.check()
        self.store.project(project)
        base, target, rel = self.safe_disk_path(project, rel_path, is_dir=True)
        with self.store.db() as db:
            folded = rel.lower()
            for row in db.execute("SELECT path FROM files WHERE project=?", (project,)):
                other = row["path"].lower()
                if other == folded or folded.startswith(other + "/"):
                    raise Problem(409, "file_conflict", f"O diretório {rel} conflita com um arquivo existente.")
        cursor = base
        for segment in rel.split("/"):
            cursor = cursor / segment
            if cursor.is_symlink():
                raise Problem(403, "unsafe_symlink", "Links simbólicos não são permitidos no workspace.")
            if cursor.exists() and not cursor.is_dir():
                raise Problem(409, "file_conflict", f"O caminho {rel} conflita com um arquivo existente.")
            cursor.mkdir(mode=0o700, exist_ok=True)
        return {"path": rel, "type": "directory", "created": True}

    def projects(self):
        return self.store.rows("SELECT * FROM projects WHERE deleted IS NULL ORDER BY created", decoded=("settings",))

    def add_project(self, data):
        label = field(data.get("label"), 80, "nome do projeto")
        key = identifier(data.get("id", uid()))
        with self.store.db(True) as db:
            if db.execute("SELECT 1 FROM projects WHERE id=?", (key,)).fetchone():
                raise Problem(409, "project", "Já existe um projeto com esse identificador.")
            db.execute("INSERT INTO projects(id,label,settings,created) VALUES(?,?,?,?)",
                       (key, label, encode(PROJECT_DEFAULTS), time.time()))
        self.project_dir(key)
        return self.store.project(key)

    def configure(self, project, data):
        secrets = self.store.redactions()
        with self.store.db(True) as db:
            current = self.store.project(project, db)
            terms = self.project_settings(current["settings"], data)
            if "team" in data:
                from .agents import ROLES
                members = set(ROLES) - {"coordinator"}
                for row in db.execute("SELECT id,deleted FROM agents WHERE id!='coordinator'"):
                    if row["deleted"] is None:
                        members.add(row["id"])
                    else:
                        members.discard(row["id"])
                if not set(terms["team"]) <= members:
                    raise Problem(400, "team", "Selecione agentes cadastrados para o projeto.")
            label = redact(field(data.get("label", current["label"]), 80, "nome do projeto"), secrets)
            if "objective" in data:
                terms["objective"] = redact(field(data["objective"], 2000, "objetivo do projeto", empty=True), secrets)
            db.execute("UPDATE projects SET settings=?,label=? WHERE id=?", (encode(terms), label, project))
        return terms

    @staticmethod
    def project_settings(terms, data):
        if "remote" in data:
            terms["remote"] = flag(data["remote"], "acesso a modelos remotos")
        if "route_transfer" in data:
            terms["route_transfer"] = flag(data["route_transfer"], "transferência entre provedores")
        if "tools" in data:
            items = data["tools"]
            if not isinstance(items, list) or not all(isinstance(item, str) and item in DEFINITIONS for item in items):
                raise Problem(400, "tools", "Ferramentas desconhecidas.")
            terms["tools"] = sorted(set(items))
        if "team" in data:
            group = data["team"]
            if not isinstance(group, list) or len(group) > 80:
                raise Problem(400, "team", "Equipe do projeto inválida.")
            terms["team"] = sorted({identifier(person) for person in group})
        if "token_budget" in data:
            from .core import bounded
            terms["token_budget"] = None if data["token_budget"] is None else bounded(
                data["token_budget"], 256, 500_000_000, "Orçamento de tokens do projeto")
        return terms

    def files(self, project):
        self.store.project(project)
        return self.store.rows("SELECT path,LENGTH(content) AS size,updated FROM files WHERE project=? ORDER BY path", project)

    def tree(self, project):
        self.store.project(project)
        artifacts = {item["path"]: item for item in self.artifacts.list_project(project)}
        dirs = set()
        base = self.project_dir(project)
        for root, dirnames, _ in os.walk(base, followlinks=False):
            rel_root = Path(root).relative_to(base)
            safe_dirs = []
            for d in dirnames:
                candidate = Path(root) / d
                if not candidate.is_symlink():
                    safe_dirs.append(d)
                    rel_d = (rel_root / d).as_posix() if rel_root != Path(".") else d
                    dirs.add(rel_d)
            dirnames[:] = safe_dirs
        for path in artifacts:
            parts = path.split("/")
            for i in range(1, len(parts)):
                dirs.add("/".join(parts[:i]))
        root_node = {"name": project, "path": "", "type": "directory", "children": []}
        dir_nodes = {"": root_node}
        for d in sorted(dirs):
            parts = d.split("/")
            parent = "/".join(parts[:-1])
            node = {"name": parts[-1], "path": d, "type": "directory", "children": []}
            dir_nodes[d] = node
            dir_nodes.get(parent, root_node)["children"].append(node)
        for path, item in sorted(artifacts.items()):
            parts = path.split("/")
            parent = "/".join(parts[:-1])
            dir_nodes.get(parent, root_node)["children"].append({
                "name": parts[-1],
                "path": path,
                "type": "file",
                "id": item["id"],
                "size": item["size"],
                "sha256": item["sha256"],
                "mime": item["mime"],
                "agent": item["agent"],
                "origin": item["origin"],
                "version": item["version"],
                "created": item["created"],
                "updated": item["updated"],
                "verified": item["verified"],
            })
        return {"project": project, "directories": sorted(dirs), "total_files": len(artifacts), "tree": root_node}

    def read(self, project, path):
        self.store.project(project)
        rel = file_path(path)
        rows = self.store.rows("SELECT path,content,updated FROM files WHERE project=? AND path=?", project, rel)
        if not rows:
            raise Problem(404, "file", "Arquivo não encontrado neste projeto.")
        self.ensure_disk_file(project, rel, rows[0]["content"])
        return rows[0]

    def write(self, project, path, content, revision=None, *, cancel=None, origin="manual", agent=None, run=None, task=None):
        path = file_path(path)
        content = redact(field(content, MAX_FILE, "conteúdo", empty=True), self.store.redactions())
        with self.store.db(True) as db:
            if cancel is not None:
                cancel.check()
            self.store.project(project, db)
            result = self.write_file(db, project, path, content, revision)
            disk = self._write_disk(project, path, content)
            art = self.artifacts.register(db, project, path, content, run=run, task=task, agent=agent,
                                          origin=origin, updated=result["updated"])
            return result | {"sha256": disk["sha256"], "verified": disk["verified"], "artifact_id": art["id"]}

    @staticmethod
    def write_file(db, project, path, content, revision=None, *, idempotent=False):
        paths = db.execute("SELECT path,LENGTH(content) AS size,updated FROM files WHERE project=?", (project,)).fetchall()
        folded = path.lower()
        current = None
        for row in paths:
            other = row["path"].lower()
            if row["path"] == path:
                current = row
            elif other == folded or other.startswith(folded + "/") or folded.startswith(other + "/"):
                raise Problem(409, "file_conflict", f"O caminho {path} conflita com um arquivo existente.")
        if current and idempotent:
            previous = db.execute("SELECT content FROM files WHERE project=? AND path=?", (project, path)).fetchone()[0]
            if previous == content:
                return {"path": path, "updated": current["updated"], "size": len(content)}
        if current is None and revision is not None or current is not None and current["updated"] != revision:
            raise Problem(409, "file_revision", f"O arquivo {path} já existe ou foi alterado. Consulte a versão atual.")
        if (current is None and len(paths) >= MAX_PROJECT_FILES or
                sum(row["size"] for row in paths) - (current["size"] if current else 0) + len(content) > MAX_PROJECT_CHARS):
            raise Problem(409, "file_limit", "O projeto atingiu o limite de armazenamento de arquivos.")
        updated = time.time()
        db.execute("INSERT OR REPLACE INTO files VALUES (?,?,?,?)", (project, path, content, updated))
        return {"path": path, "updated": updated, "size": len(content)}

    def create_batch(self, project, files, requested, cancel, *, effect=None, agent=None, origin="nexus_files"):
        prepared = {}
        secrets = self.store.redactions()
        for file in files:
            if not isinstance(file, dict) or set(file) != {"path", "content"}:
                raise Problem(422, "artifact_format", "Cada arquivo precisa de caminho e conteúdo integral.")
            path = file_path(file["path"])
            if path in prepared:
                raise Problem(422, "artifact_format", "O bloco repete o caminho de um arquivo.")
            prepared[path] = redact(field(file["content"], MAX_FILE, "conteúdo", empty=True), secrets)
        with self.store.db(True) as db:
            enabled = self.store.project(project, db)["settings"]["tools"]
            if "create_file" not in requested or "create_file" not in enabled:
                raise Problem(403, "tool_permission", "Criação de arquivos sem permissão neste projeto e agente.")
            for path, content in prepared.items():
                cancel.check()
                result = self.write_file(db, project, path, content, idempotent=True)
                self._write_disk(project, path, content)
                run_id = effect[0] if effect else None
                task_id = effect[1] if effect else None
                self.artifacts.register(db, project, path, content, run=run_id, task=task_id, agent=agent,
                                        origin=origin, updated=result["updated"])
                if effect:
                    self.record_artifact(db, effect, result, content, "create_file")
        return list(prepared)

    def manage_file(self, project, data):
        path = file_path(data.get("path"))
        action = data.get("action")
        with self.store.db(True) as db:
            self.store.project(project, db)
            row = db.execute("SELECT content,updated FROM files WHERE project=? AND path=?", (project, path)).fetchone()
            if not row:
                raise Problem(404, "file", "Arquivo não encontrado neste projeto.")
            if row["updated"] != data.get("revision"):
                raise Problem(409, "file_revision", "O arquivo mudou. Abra a versão atual.")
            target = None
            if action == "delete":
                db.execute("DELETE FROM files WHERE project=? AND path=?", (project, path))
                db.execute("DELETE FROM artifacts WHERE project=? AND path=?", (project, path))
                self._delete_disk(project, path)
            elif action == "rename":
                target = file_path(data.get("target"))
                folded = target.lower()
                others = [item[0].lower() for item in db.execute(
                    "SELECT path FROM files WHERE project=? AND path!=?", (project, path))]
                if any(other == folded or other.startswith(folded + "/") or folded.startswith(other + "/")
                       for other in others):
                    raise Problem(409, "file_conflict", "O caminho conflita com um arquivo existente.")
                now = time.time()
                db.execute("UPDATE files SET path=?,updated=? WHERE project=? AND path=?",
                           (target, now, project, path))
                db.execute("UPDATE artifacts SET path=?,updated=? WHERE project=? AND path=?",
                           (target, now, project, path))
                self._write_disk(project, target, row["content"])
                self._delete_disk(project, path)
            else:
                raise Problem(400, "file_action", "Ação de arquivo inválida.")
            messages = db.execute("SELECT m.id,m.meta FROM messages m JOIN chats c ON c.id=m.chat "
                                  "WHERE c.project=? AND EXISTS (SELECT 1 FROM json_each(m.meta,'$.attachments') "
                                  "WHERE value=?)", (project, path)).fetchall()
            for message in messages:
                meta = json.loads(message["meta"])
                meta["attachments"] = [item if item != path else target for item in meta["attachments"]
                                       if item != path or target is not None]
                db.execute("UPDATE messages SET meta=? WHERE id=?", (encode(meta), message["id"]))
        return {"path": target}

    def notes(self, project):
        self.store.project(project)
        return self.store.rows("SELECT id,body,updated FROM notes WHERE project=? ORDER BY updated DESC LIMIT 100", project)

    def save_note(self, project, data, *, cancel=None):
        body = redact(field(data.get("body"), 4000, "anotação"), self.store.redactions())
        note = {"id": identifier(data.get("id", uid())), "body": body, "updated": time.time()}
        with self.store.db(True) as db:
            if cancel is not None:
                cancel.check()
            self.store.project(project, db)
            if "id" in data:
                if not db.execute("UPDATE notes SET body=?,updated=? WHERE project=? AND id=?",
                                  (body, note["updated"], project, note["id"])).rowcount:
                    raise Problem(404, "note", "Anotação não encontrada neste projeto.")
            else:
                db.execute("INSERT INTO notes VALUES (?,?,?,?)", (project, note["id"], body, note["updated"]))
        return note

    def delete_notes(self, project, key=None):
        with self.store.db(True) as db:
            self.store.project(project, db)
            removed = db.execute("DELETE FROM notes WHERE project=? AND (? IS NULL OR id=?)", (project, key, key)).rowcount
        return {"deleted": removed}

    def context(self, project, prompt):
        terms = {word.lower() for word in re.findall(r"\w{4,}", prompt)}
        notes = self.notes(project)[:40]
        scored = [(len(terms.intersection(re.findall(r"\w{4,}", note["body"].lower()))), note["body"]) for note in notes]
        selected = [body[:800] for score, body in sorted(scored, reverse=True)[:3] if score]
        return "\n".join(selected)[:1800]

    def export(self, project, full=False):
        secrets = self.store.redactions()
        manifest = self.artifacts.manifest(project)
        with self.store.db() as db:
            db.execute("BEGIN")
            current = self.store.project(project, db)
            files = db.execute("SELECT path,content FROM files WHERE project=? ORDER BY path", (project,)).fetchall()
            if full:
                data = {"project": current, "teams": [
                    json.loads(row["spec"]) for row in db.execute("SELECT t.spec FROM teams t JOIN project_teams pt "
                                                                   "ON t.id=pt.team WHERE pt.project=?", (project,))]}
                for table, condition in (
                    ("chats", "project=?"), ("notes", "project=?"), ("runs", "project=?"),
                    ("messages", "chat IN (SELECT id FROM chats WHERE project=?)"),
                    ("tasks", "run IN (SELECT id FROM runs WHERE project=?)"),
                    ("task_events", "run IN (SELECT id FROM runs WHERE project=?)"),
                ):
                    data[table] = [dict(row) for row in db.execute(f"SELECT * FROM {table} WHERE {condition}", (project,))]
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            for row in files:
                name = file_path(row["path"])
                safe = redact_export(row["content"], secrets)
                archive.writestr("arquivos/" + name if full else name, safe)
            if full:
                archive.writestr("projeto.json", redact_export(encode(data), secrets))
                archive.writestr("manifesto.json", redact_export(encode(manifest), secrets))
        return output.getvalue()

    def export_delivery(self, project, run, paths):
        self.store.project(project)
        secrets = self.store.redactions()
        output = io.BytesIO()
        snapshots = {}
        for row in self.store.rows("SELECT path,content FROM task_artifacts WHERE run=? ORDER BY updated", run["id"]):
            snapshots[row["path"]] = row["content"]
        for row in self.store.rows("SELECT path,content FROM files WHERE project=? ORDER BY path", project):
            if row["path"] in paths and row["path"] not in snapshots:
                snapshots[row["path"]] = row["content"]
        for art in self.artifacts.list_run(run["id"], project=project):
            if art["path"] not in snapshots:
                try:
                    snapshots[art["path"]] = self.read(project, art["path"])["content"]
                except Problem:
                    pass
        manifest = self.artifacts.manifest(project, run["id"])
        checkpoints = {
            "run_id": run["id"],
            "project": project,
            "state": run["state"],
            "execution_status": run.get("execution_status", run["state"]),
            "tasks": [
                {
                    "id": task["id"],
                    "agent": task["spec"].get("agent"),
                    "state": task["state"],
                    "attempts": task["attempts"],
                    "model": task.get("model"),
                    "checkpoint": task.get("checkpoint"),
                    "error": task.get("error"),
                }
                for task in run.get("tasks", [])
            ],
        }
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("execucao.json", redact_export(encode(run), secrets))
            archive.writestr("manifesto.json", redact_export(encode(manifest), secrets))
            archive.writestr("checkpoints.json", redact_export(encode(checkpoints), secrets))
            for path, content in sorted(snapshots.items()):
                archive.writestr("arquivos/" + file_path(path), redact_export(content, secrets))
        return output.getvalue()

    def schemas(self, project, requested):
        enabled = self.store.project(project)["settings"]["tools"]
        return [{"name": name, "description": description,
                 "parameters": {"type": "object", "properties": params, "required": list(params),
                                "additionalProperties": False}}
                for name, (description, params) in DEFINITIONS.items() if name in requested and name in enabled]

    def invoke(self, project, name, args, requested, cancel, *, effect=None, agent=None):
        cancel.check()
        schemas = self.schemas(project, requested)
        schema = next((item for item in schemas if item["name"] == name), None)
        if not schema:
            raise Problem(403, "tool_permission", "Ferramenta sem permissão neste projeto e agente.")
        if not isinstance(args, dict) or set(args) != set(schema["parameters"]["required"]):
            raise Problem(400, "tool_arguments", "Argumentos da ferramenta inválidos.")
        if effect and name in {"create_file", "update_file", "save_note", "create_directory"}:
            return self.invoke_effect(project, name, args, cancel, effect, agent=agent)
        if name == "list_files":
            return self.files(project)
        if name == "create_directory":
            return self.create_directory(project, args["path"], cancel=cancel)
        if name == "read_file":
            file = self.read(project, args["path"])
            if len(file["content"]) > 18000:
                file["content"] = file["content"][:18000] + "\n[arquivo truncado]"
            return file
        if name == "search_files":
            query = field(args["query"], 160, "termo de busca").casefold()
            results = []
            for file in self.store.rows("SELECT path,content FROM files WHERE project=? ORDER BY path", project):
                cancel.check()
                for number, line in enumerate(file["content"].splitlines(), 1):
                    if query in line.casefold():
                        results.append({"path": file["path"], "line": number, "text": line[:500]})
                        if len(results) == 30:
                            return {"matches": results, "limited": True}
            return {"matches": results, "limited": False}
        if name == "create_file":
            path = file_path(args["path"])
            content = redact(field(args["content"], MAX_FILE, "conteúdo", empty=True), self.store.redactions())
            with self.store.db(True) as db:
                cancel.check()
                if "create_file" not in self.store.project(project, db)["settings"]["tools"]:
                    raise Problem(403, "tool_permission", "Criação de arquivos sem permissão neste projeto.")
                result = self.write_file(db, project, path, content, idempotent=True)
                disk = self._write_disk(project, path, content)
                art = self.artifacts.register(db, project, path, content, agent=agent, origin="tool_call", updated=result["updated"])
                return result | {"sha256": disk["sha256"], "verified": True, "artifact_id": art["id"]}
        if name == "update_file":
            if type(args["revision"]) not in (float, int):
                raise Problem(400, "file_revision", "Revisão do arquivo inválida.")
            return self.write(project, args["path"], args["content"], args["revision"], cancel=cancel, origin="tool_call", agent=agent)
        if name == "save_note":
            return self.save_note(project, args, cancel=cancel)
        if name == "check_file":
            return self.check(self.read(project, args["path"]))
        if name == "test_project":
            files = self.store.rows("SELECT path,content FROM files WHERE project=? ORDER BY path", project)
            results = []
            for file in files:
                cancel.check()
                if PurePosixPath(file["path"]).suffix.lower() in CODE_CHECK_EXTENSIONS:
                    results.append(self.check(file))
            return {"checks": results, "mode": "syntax", "checked": len(results)}

    @staticmethod
    def record_artifact(db, effect, result, content, name):
        prior = db.execute("SELECT updated FROM task_artifacts WHERE run=? AND task=? AND path=?",
                           (*effect, result["path"])).fetchone()
        if prior and prior[0] == result["updated"]:
            return
        db.execute("INSERT OR REPLACE INTO task_artifacts VALUES (?,?,?,?,?)",
                   (*effect, result["path"], content, result["updated"]))
        db.execute("INSERT INTO task_events(run,task,tool,status,detail,created) VALUES (?,?,?,'done',?,?)",
                   (*effect, name, encode({"path": result["path"], "sha256": sha256_text(content), "verified": True}), time.time()))

    def invoke_effect(self, project, name, args, cancel, effect, *, agent=None):
        secrets = self.store.redactions()
        clean = {key: redact(value, secrets) if isinstance(value, str) else value for key, value in args.items()}
        fingerprint = hashlib.sha256(encode([name, sorted(clean.items())]).encode()).hexdigest()
        with self.store.db(True) as db:
            cancel.check()
            project_settings = self.store.project(project, db)["settings"]
            if name not in project_settings["tools"]:
                raise Problem(403, "tool_permission", "A permissão da ferramenta foi revogada.")
            existing = db.execute("SELECT result FROM agent_effects WHERE run=? AND task=? AND fingerprint=?",
                                  (*effect, fingerprint)).fetchone()
            if existing:
                return json.loads(existing[0])
            if name == "save_note":
                note = field(clean["body"], 4000, "anotação")
                result = {"id": uid(), "body": note, "updated": time.time()}
                db.execute("INSERT INTO notes VALUES (?,?,?,?)",
                           (project, result["id"], result["body"], result["updated"]))
            elif name == "create_directory":
                result = self.create_directory(project, clean["path"], cancel=cancel)
            else:
                path = file_path(clean["path"])
                content = field(clean["content"], MAX_FILE, "conteúdo", empty=True)
                revision = clean.get("revision")
                if name == "update_file" and type(revision) not in (float, int):
                    raise Problem(400, "file_revision", "Revisão do arquivo inválida.")
                result = self.write_file(db, project, path, content, revision, idempotent=name == "create_file")
                disk = self._write_disk(project, path, content)
                art = self.artifacts.register(db, project, path, content, run=effect[0], task=effect[1],
                                              agent=agent, origin="tool_call", updated=result["updated"])
                self.record_artifact(db, effect, result, content, name)
                result = result | {"sha256": disk["sha256"], "verified": disk["verified"], "artifact_id": art["id"]}
            db.execute("INSERT INTO agent_effects VALUES (?,?,?,?)", (*effect, fingerprint, encode(result)))
            return result

    @staticmethod
    def check(file):
        suffix = PurePosixPath(file["path"]).suffix.lower()
        content = file["content"]
        try:
            if suffix == ".py":
                compile(content, file["path"], "exec", dont_inherit=True)
            elif suffix == ".json":
                json.loads(content)
            elif suffix in {".html", ".htm"}:
                parser = _HTMLValidator()
                parser.feed(content)
                parser.close()
                if parser.errors:
                    return {"path": file["path"], "status": "invalid", "line": parser.errors[0][0],
                            "message": parser.errors[0][1]}
            elif suffix == ".css":
                line, msg = _check_balanced_braces(content, allow_slash_comments=False)
                if msg:
                    return {"path": file["path"], "status": "invalid", "line": line, "message": msg}
            elif suffix in {".js", ".mjs", ".cjs", ".ts", ".tsx"}:
                line, msg = _check_balanced_braces(content, allow_slash_comments=True, allow_backtick=True)
                if msg:
                    return {"path": file["path"], "status": "invalid", "line": line, "message": msg}
            elif suffix == ".csv":
                rows = list(csv.reader(io.StringIO(content)))
                if rows:
                    widths = {len(row) for row in rows if row}
                    if len(widths) > 1:
                        return {"path": file["path"], "status": "invalid", "line": 1,
                                "message": "Colunas inconsistentes no CSV."}
            elif suffix in TEXT_CHECK_EXTENSIONS:
                content.encode("utf-8")
            else:
                return {"path": file["path"], "status": "skipped", "message": "Extensão sem validador."}
        except (SyntaxError, ValueError, RecursionError, csv.Error) as error:
            return {"path": file["path"], "status": "invalid", "line": getattr(error, "lineno", None)}
        return {"path": file["path"], "status": "valid"}
