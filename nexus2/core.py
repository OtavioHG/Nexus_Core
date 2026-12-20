import hmac
import json
import os
import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from uuid import uuid4

from cryptography.fernet import Fernet, InvalidToken

REQUEST_ID = ContextVar("request_id", default=None)


class Problem(Exception):
    def __init__(self, status, code, message, *, retry=None, action=None, origin=None, eligibility=None, rule=None,
                 diagnostic=None):
        super().__init__(message)
        self.status, self.code, self.retry = status, code, retry
        self.action = action
        self.origin, self.eligibility, self.rule = origin, eligibility, rule
        self.diagnostic = diagnostic
        self.request_id = REQUEST_ID.get()

    def public(self):
        result = {"code": self.code, "message": str(self), "retry_after": self.retry}
        if self.action:
            result["action"] = self.action
        for key in ("origin", "eligibility", "rule", "request_id", "upstream_status", "diagnostic"):
            if getattr(self, key, None):
                result[key] = getattr(self, key)
        return result


def uid():
    return uuid4().hex


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def field(value, size, label, empty=False):
    if (not isinstance(value, str) or len(value) > size or
            not empty and not value.strip() or any(0xD800 <= ord(char) <= 0xDFFF for char in value)):
        raise Problem(400, "input", f"Valor inválido para {label}.")
    return value


def flag(value, label):
    if type(value) is not bool:
        raise Problem(400, "input", f"Valor inválido para {label}.")
    return value


def bounded(value, minimum, maximum, label):
    if type(value) is not int or not minimum <= value <= maximum:
        raise Problem(400, "input", f"{label} deve estar entre {minimum} e {maximum}.")
    return value


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,47}", value):
        raise Problem(400, "identifier", "Use um identificador com letras minúsculas, números, _ ou -.")
    return value


class Cancel:
    def __init__(self):
        self.event = threading.Event()
        self.lock = threading.Lock()
        self.callbacks = set()

    def check(self):
        if self.event.is_set():
            raise Problem(499, "cancelled", "Execução cancelada.")

    def stop(self):
        self.event.set()
        with self.lock:
            for callback in self.callbacks:
                callback()

    @contextmanager
    def interrupt(self, callback):
        with self.lock:
            self.check()
            self.callbacks.add(callback)
        try:
            yield
        finally:
            with self.lock:
                self.callbacks.discard(callback)


SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL, base TEXT NOT NULL,
    secret BLOB, blocked INTEGER NOT NULL, enabled INTEGER NOT NULL, revision TEXT NOT NULL,
    checked REAL, status TEXT, verified INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS models (
    provider TEXT REFERENCES providers ON DELETE CASCADE, id TEXT, label TEXT NOT NULL,
    caps TEXT NOT NULL, context INTEGER, cost TEXT NOT NULL, source TEXT NOT NULL,
    updated REAL NOT NULL, available INTEGER NOT NULL,
    PRIMARY KEY (provider, id)
);
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY, label TEXT NOT NULL, settings TEXT NOT NULL, created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects ON DELETE CASCADE,
    title TEXT NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS chats_project ON chats(project, updated DESC);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY, chat TEXT NOT NULL REFERENCES chats ON DELETE CASCADE,
    role TEXT NOT NULL, content TEXT NOT NULL, meta TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat, id);
CREATE TABLE IF NOT EXISTS files (
    project TEXT REFERENCES projects ON DELETE CASCADE, path TEXT, content TEXT NOT NULL,
    updated REAL NOT NULL, PRIMARY KEY(project, path)
);
CREATE TABLE IF NOT EXISTS notes (
    project TEXT REFERENCES projects ON DELETE CASCADE, id TEXT, body TEXT NOT NULL,
    updated REAL NOT NULL, PRIMARY KEY(project, id)
);
CREATE TABLE IF NOT EXISTS agents (id TEXT PRIMARY KEY, spec TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects ON DELETE CASCADE,
    prompt TEXT NOT NULL, state TEXT NOT NULL, spec TEXT NOT NULL, result TEXT,
    error TEXT, created REAL NOT NULL, updated REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_project ON runs(project, created DESC);
CREATE TABLE IF NOT EXISTS tasks (
    run TEXT REFERENCES runs ON DELETE CASCADE, id TEXT, spec TEXT NOT NULL, state TEXT NOT NULL,
    result TEXT, error TEXT, model TEXT, attempts INTEGER NOT NULL DEFAULT 0,
    updated REAL NOT NULL, PRIMARY KEY(run, id)
);
PRAGMA user_version=1;
"""

SCHEMA_2 = """
CREATE TABLE IF NOT EXISTS requests (
    id TEXT PRIMARY KEY, chat TEXT REFERENCES chats ON DELETE CASCADE, created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS requests_age ON requests(created);
CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, task TEXT NOT NULL, tool TEXT NOT NULL,
    status TEXT NOT NULL, detail TEXT NOT NULL, created REAL NOT NULL,
    FOREIGN KEY(run,task) REFERENCES tasks(run,id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS task_events_run ON task_events(run,id);
PRAGMA user_version=2;
"""

SCHEMA_3 = """
ALTER TABLE providers ADD COLUMN account TEXT NOT NULL DEFAULT '';
ALTER TABLE providers ADD COLUMN billing TEXT;
ALTER TABLE models ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0;
ALTER TABLE chats ADD COLUMN archived REAL;
ALTER TABLE chats ADD COLUMN deleted REAL;
ALTER TABLE chats ADD COLUMN renamed INTEGER NOT NULL DEFAULT 0;
ALTER TABLE projects ADD COLUMN deleted REAL;
ALTER TABLE agents ADD COLUMN deleted REAL;
ALTER TABLE runs ADD COLUMN pruned INTEGER NOT NULL DEFAULT 0;
CREATE TABLE IF NOT EXISTS cost_overrides (
    provider TEXT NOT NULL, account TEXT NOT NULL, model TEXT NOT NULL, cost TEXT NOT NULL,
    updated REAL NOT NULL, PRIMARY KEY(provider, account, model),
    FOREIGN KEY(provider, model) REFERENCES models(provider, id) ON DELETE CASCADE
);
CREATE TABLE IF NOT EXISTS cost_evidence (
    provider TEXT NOT NULL, account TEXT NOT NULL, model TEXT NOT NULL, cost TEXT NOT NULL,
    source TEXT NOT NULL, checked REAL NOT NULL, details TEXT NOT NULL,
    PRIMARY KEY(provider, account, model),
    FOREIGN KEY(provider, model) REFERENCES models(provider, id) ON DELETE CASCADE
);
PRAGMA user_version=3;
"""

SCHEMA_4 = """
CREATE TABLE teams (
    id TEXT PRIMARY KEY, spec TEXT NOT NULL, updated REAL NOT NULL
);
CREATE TABLE project_teams (
    project TEXT NOT NULL REFERENCES projects ON DELETE CASCADE,
    team TEXT NOT NULL REFERENCES teams ON DELETE CASCADE,
    PRIMARY KEY(project,team)
);
CREATE TABLE model_trials (
    provider TEXT NOT NULL, model TEXT NOT NULL, account TEXT NOT NULL, tested REAL NOT NULL,
    PRIMARY KEY(provider,model,account),
    FOREIGN KEY(provider,model) REFERENCES models(provider,id) ON DELETE CASCADE
);
ALTER TABLE tasks ADD COLUMN started REAL;
PRAGMA user_version=4;
"""

SCHEMA_5 = """
ALTER TABLE tasks ADD COLUMN checkpoint TEXT NOT NULL DEFAULT '{}';
CREATE TABLE api_policies (
    provider TEXT NOT NULL REFERENCES providers ON DELETE CASCADE, account TEXT NOT NULL,
    model TEXT NOT NULL, spec TEXT NOT NULL, PRIMARY KEY(provider,account,model)
);
CREATE TABLE api_windows (
    provider TEXT NOT NULL REFERENCES providers ON DELETE CASCADE, account TEXT NOT NULL,
    model TEXT NOT NULL, period TEXT NOT NULL, requests INTEGER NOT NULL,
    PRIMARY KEY(provider,account,model,period)
);
CREATE TABLE model_probes (
    provider TEXT NOT NULL, model TEXT NOT NULL, account TEXT NOT NULL, revision TEXT NOT NULL,
    result TEXT NOT NULL, expires REAL NOT NULL, PRIMARY KEY(provider,model,account),
    FOREIGN KEY(provider,model) REFERENCES models(provider,id) ON DELETE CASCADE
);
CREATE TABLE agent_calls (
    id INTEGER PRIMARY KEY, run TEXT NOT NULL, task TEXT NOT NULL, agent TEXT NOT NULL,
    provider TEXT NOT NULL, model TEXT NOT NULL, started REAL NOT NULL, finished REAL,
    reserved INTEGER NOT NULL, tokens INTEGER, detail TEXT NOT NULL,
    FOREIGN KEY(run,task) REFERENCES tasks(run,id) ON DELETE CASCADE
);
CREATE INDEX agent_calls_run ON agent_calls(run,id);
CREATE TABLE agent_effects (
    run TEXT NOT NULL, task TEXT NOT NULL, fingerprint TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY(run,task,fingerprint),
    FOREIGN KEY(run,task) REFERENCES tasks(run,id) ON DELETE CASCADE
);
CREATE TABLE task_artifacts (
    run TEXT NOT NULL, task TEXT NOT NULL, path TEXT NOT NULL, content TEXT NOT NULL,
    updated REAL NOT NULL, PRIMARY KEY(run,task,path),
    FOREIGN KEY(run,task) REFERENCES tasks(run,id) ON DELETE CASCADE
);
PRAGMA user_version=5;
"""

SCHEMA_6 = """
CREATE TABLE IF NOT EXISTS global_windows (
    scope TEXT NOT NULL, period TEXT NOT NULL, requests INTEGER NOT NULL,
    PRIMARY KEY(scope, period)
);
PRAGMA user_version=6;
"""

SCHEMA_7 = """
CREATE TABLE IF NOT EXISTS api_keys (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    prefix TEXT NOT NULL,
    salt BLOB NOT NULL,
    verifier BLOB NOT NULL,
    permissions TEXT NOT NULL,
    projects TEXT NOT NULL,
    models TEXT NOT NULL,
    limits TEXT NOT NULL,
    expires REAL,
    created REAL NOT NULL,
    last_used REAL,
    revoked REAL,
    rotated_from TEXT
);
CREATE INDEX IF NOT EXISTS api_keys_prefix ON api_keys(prefix);
CREATE TABLE IF NOT EXISTS api_key_usage (
    key_id TEXT NOT NULL REFERENCES api_keys(id) ON DELETE CASCADE,
    period TEXT NOT NULL,
    requests INTEGER NOT NULL DEFAULT 0,
    tokens INTEGER NOT NULL DEFAULT 0,
    estimated_tokens INTEGER NOT NULL DEFAULT 0,
    updated REAL NOT NULL,
    PRIMARY KEY(key_id, period)
);
CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    project TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    run TEXT,
    task TEXT,
    agent TEXT,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    mime TEXT NOT NULL,
    origin TEXT NOT NULL DEFAULT 'tool_call',
    version INTEGER NOT NULL DEFAULT 1,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    UNIQUE(project, path)
);
CREATE INDEX IF NOT EXISTS artifacts_project ON artifacts(project, updated DESC);
CREATE INDEX IF NOT EXISTS artifacts_run ON artifacts(run, updated DESC);
CREATE TABLE IF NOT EXISTS artifact_history (
    id INTEGER PRIMARY KEY,
    artifact_id TEXT NOT NULL REFERENCES artifacts(id) ON DELETE CASCADE,
    project TEXT NOT NULL,
    path TEXT NOT NULL,
    run TEXT,
    task TEXT,
    agent TEXT,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    origin TEXT NOT NULL,
    content TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS artifact_history_artifact ON artifact_history(artifact_id, id DESC);
CREATE TABLE IF NOT EXISTS token_ledger (
    id INTEGER PRIMARY KEY,
    project TEXT,
    team TEXT,
    run TEXT,
    task TEXT,
    agent TEXT,
    provider TEXT,
    model TEXT,
    api_key TEXT,
    purpose TEXT NOT NULL DEFAULT 'chat',
    estimated_input INTEGER NOT NULL DEFAULT 0,
    estimated_output INTEGER NOT NULL DEFAULT 0,
    actual_input INTEGER,
    actual_output INTEGER,
    actual_total INTEGER,
    reasoning_tokens INTEGER,
    cost REAL,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS token_ledger_created ON token_ledger(created DESC);
CREATE INDEX IF NOT EXISTS token_ledger_project ON token_ledger(project, created DESC);
CREATE TABLE IF NOT EXISTS quota_events (
    id INTEGER PRIMARY KEY,
    scope TEXT NOT NULL,
    provider TEXT,
    model TEXT,
    code TEXT NOT NULL,
    retry_after REAL,
    detail TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS quota_events_created ON quota_events(created DESC);
PRAGMA user_version=7;
"""

COST_MODES = ("strict_free", "controlled", "free")
DEFAULT_COST_POLICY = {
    "mode": "controlled",
    "allow_credits": False,
    "allow_paid": False,
    "allow_unknown_cost": False,
    "daily_limit": None,
    "monthly_limit": None,
}
DEFAULTS = {"parallel": 4, "task_timeout": 180, "fallback": True, "remote": True, "strict_free": False,
            "cost_policy": dict(DEFAULT_COST_POLICY), "theme": "dark", "language": "pt-BR"}
PROJECT_DEFAULTS = {"tools": ["list_files", "read_file", "check_file", "test_project", "create_file"],
                    "remote": True, "route_transfer": False, "team": []}


def normalize_cost_policy(data, current=None):
    if not isinstance(data, dict) or data.keys() - DEFAULT_COST_POLICY.keys():
        raise Problem(400, "cost_policy", "Política de custos inválida.")
    merged = dict(DEFAULT_COST_POLICY)
    if isinstance(current, dict):
        merged.update({key: current[key] for key in DEFAULT_COST_POLICY if key in current})
    previous_mode = merged["mode"]
    if "mode" in data:
        if not isinstance(data["mode"], str) or data["mode"] not in COST_MODES:
            raise Problem(400, "cost_policy", "Modo de política de custos inválido.")
        merged["mode"] = data["mode"]
        if merged["mode"] == "free" and previous_mode != "free":
            for key in ("allow_credits", "allow_paid", "allow_unknown_cost"):
                if key not in data:
                    merged[key] = True
    for key in ("allow_credits", "allow_paid", "allow_unknown_cost"):
        if key in data:
            merged[key] = flag(data[key], key)
    for key in ("daily_limit", "monthly_limit"):
        if key in data:
            merged[key] = None if data[key] is None else bounded(data[key], 1, 100_000_000, key)
    return merged


class Store:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.path = self.root / "nexus.sqlite"
        key = self.root / "vault.key"
        if not key.exists():
            if self.path.exists():
                raise Problem(500, "vault_missing", "Restaure a chave do cofre antes de abrir a base.")
            try:
                fd = os.open(key, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            except FileExistsError:
                pass
            else:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(Fernet.generate_key())
                    handle.flush()
                    os.fsync(handle.fileno())
        if os.name == "posix" and key.stat().st_mode & 0o077:
            raise Problem(500, "vault_permissions", "Restrinja as permissões de vault.key ao proprietário.")
        try:
            self.vault_key = key.read_bytes()
            self.cipher = Fernet(self.vault_key)
        except ValueError:
            raise Problem(500, "vault_invalid", "Chave do cofre inválida.") from None
        with self.db() as db:
            if os.name == "posix":
                self.path.chmod(0o600)
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 7:
                raise Problem(409, "schema", "A base requer uma versão mais recente do NEXUS.")
            db.execute("PRAGMA journal_mode=WAL")
            if 0 < version < 7:
                self._backup_before_migration(db, version)
            if version < 7:
                schema = "".join(script for level, script in enumerate(
                    (SCHEMA, SCHEMA_2, SCHEMA_3, SCHEMA_4, SCHEMA_5, SCHEMA_6, SCHEMA_7), 1)
                                 if version < level)
                db.executescript("BEGIN IMMEDIATE;\n" + schema)
            if version < 3:
                for provider in db.execute("SELECT id,base,secret FROM providers").fetchall():
                    account = self.account(provider["base"], self.reveal(provider["secret"]))
                    db.execute("UPDATE providers SET account=? WHERE id=?", (account, provider["id"]))
                    db.execute("INSERT INTO cost_overrides(provider,account,model,cost,updated) "
                               "SELECT provider,?,id,cost,updated FROM models "
                               "WHERE provider=? AND source='manual' AND cost IN ('free','paid')",
                               (account, provider["id"]))
            if version < 4:
                for project in db.execute("SELECT id,label,settings,created FROM projects").fetchall():
                    members = json.loads(project["settings"]).get("team", [])
                    if members:
                        key = uid()
                        spec = {"id": key, "label": ("Equipe · " + project["label"])[:80], "objective": "",
                                "strategy": "auto", "members": [
                                    {"agent": agent, "route": None, "responsibility": ""}
                                    for agent in dict.fromkeys(["coordinator", *members])]}
                        db.execute("INSERT INTO teams VALUES (?,?,?)", (key, encode(spec), project["created"]))
                        db.execute("INSERT INTO project_teams VALUES (?,?)", (project["id"], key))
            if 0 < version < 6:
                existing_cp = db.execute("SELECT value FROM settings WHERE key='cost_policy'").fetchone()
                if existing_cp is None:
                    old_sf = db.execute("SELECT value FROM settings WHERE key='strict_free'").fetchone()
                    if old_sf is not None and json.loads(old_sf["value"]) is False:
                        migrated_cp = DEFAULT_COST_POLICY | {
                            "mode": "free", "allow_credits": True, "allow_paid": True, "allow_unknown_cost": True
                        }
                    else:
                        migrated_cp = dict(DEFAULT_COST_POLICY)
                    db.execute("INSERT OR REPLACE INTO settings VALUES ('cost_policy',?)", (encode(migrated_cp),))
                    db.execute("INSERT OR REPLACE INTO settings VALUES ('strict_free',?)",
                               (encode(migrated_cp["mode"] == "strict_free"),))
            if version == 0:
                db.execute("INSERT OR IGNORE INTO projects(id,label,settings,created) VALUES (?,?,?,?)",
                           ("personal", "Pessoal", encode(PROJECT_DEFAULTS), time.time()))
            db.commit()

    def _backup_before_migration(self, db, version):
        try:
            backup_dir = self.root / "migration_backups"
            backup_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
            settings_rows = {row["key"]: json.loads(row["value"]) for row in db.execute("SELECT key,value FROM settings")}
            cfg_path = backup_dir / f"settings-v{version}-{stamp}.json"
            fd = os.open(cfg_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump({"schema_version": version, "settings": settings_rows}, handle, ensure_ascii=False, indent=2)
                handle.flush()
                os.fsync(handle.fileno())
            db_backup = backup_dir / f"nexus-v{version}-{stamp}.sqlite"
            target = sqlite3.connect(db_backup)
            try:
                db.backup(target)
            finally:
                target.close()
            if os.name == "posix":
                db_backup.chmod(0o600)
        except (OSError, sqlite3.Error):
            pass

    @contextmanager
    def db(self, write=False):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        finally:
            db.close()

    def protect(self, secret):
        return self.cipher.encrypt(secret.encode()) if secret else None

    def account(self, base, secret):
        return hmac.digest(self.vault_key, (base + "\0" + secret).encode(), "sha256").hex()

    def reveal(self, token):
        try:
            return self.cipher.decrypt(token).decode() if token else ""
        except InvalidToken:
            raise Problem(500, "vault", "A credencial não pôde ser aberta pelo cofre.") from None

    def redactions(self):
        with self.db() as db:
            values = db.execute("SELECT secret FROM providers WHERE secret IS NOT NULL").fetchall()
        secrets = []
        for row in values:
            try:
                secrets.append(self.reveal(row[0]))
            except Problem:
                continue
        return sorted(secrets, key=len, reverse=True)

    def cost_policy(self, db=None):
        if db is None:
            with self.db() as connection:
                return self.cost_policy(connection)
        rows = {row["key"]: json.loads(row["value"]) for row in
                db.execute("SELECT key,value FROM settings WHERE key IN ('cost_policy','strict_free')")}
        if "cost_policy" in rows and isinstance(rows["cost_policy"], dict):
            return normalize_cost_policy(rows["cost_policy"])
        if rows.get("strict_free") is True:
            return DEFAULT_COST_POLICY | {"mode": "strict_free"}
        return dict(DEFAULT_COST_POLICY)

    def settings(self, data=None):
        with self.db(data is not None) as db:
            stored = {row["key"]: json.loads(row["value"]) for row in db.execute("SELECT * FROM settings")}
            current = DEFAULTS | stored
            current["cost_policy"] = self.cost_policy(db)
            current["strict_free"] = current["cost_policy"]["mode"] == "strict_free"
            if data is not None:
                has_cost_policy = "cost_policy" in data
                for key, value in data.items():
                    if key == "parallel":
                        bounded(value, 1, 8, "Paralelismo")
                    elif key == "task_timeout":
                        bounded(value, 10, 600, "Tempo máximo da tarefa em segundos")
                    elif key in {"fallback", "remote"}:
                        flag(value, key)
                    elif key == "strict_free":
                        flag(value, key)
                        if not has_cost_policy:
                            if value:
                                cp = current["cost_policy"] | {"mode": "strict_free"}
                            else:
                                cp = current["cost_policy"] | {
                                    "mode": "free", "allow_credits": True, "allow_paid": True,
                                    "allow_unknown_cost": True
                                }
                            db.execute("INSERT OR REPLACE INTO settings VALUES ('cost_policy',?)", (encode(cp),))
                            current["cost_policy"] = cp
                    elif key == "cost_policy":
                        value = normalize_cost_policy(value, current["cost_policy"])
                        sf = value["mode"] == "strict_free"
                        db.execute("INSERT OR REPLACE INTO settings VALUES ('strict_free',?)", (encode(sf),))
                        current["strict_free"] = sf
                    elif key == "theme" and value in ("dark", "light", "system"):
                        pass
                    elif key == "language" and value in ("pt-BR", "en", "es"):
                        pass
                    elif key == "adaptive":
                        from .adaptive import routing_config
                        value = routing_config(value, global_settings=True)
                    else:
                        raise Problem(400, "settings", "Preferência desconhecida ou inválida.")
                    db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, encode(value)))
                    current[key] = value
                current["strict_free"] = current["cost_policy"]["mode"] == "strict_free"
                db.execute("INSERT OR REPLACE INTO settings VALUES ('strict_free',?)", (encode(current["strict_free"]),))
        return current

    def project(self, project, db=None):
        if db is None:
            with self.db() as connection:
                return self.project(project, connection)
        row = db.execute("SELECT * FROM projects WHERE id=? AND deleted IS NULL", (project,)).fetchone()
        if not row:
            raise Problem(404, "project", "Projeto não encontrado.")
        return dict(row) | {"settings": PROJECT_DEFAULTS | json.loads(row["settings"])}

    def rows(self, sql, *params, decoded=()):
        with self.db() as db:
            output = []
            for row in db.execute(sql, params):
                item = dict(row)
                for name in decoded:
                    item[name] = json.loads(item[name]) if item[name] is not None else None
                output.append(item)
            return output


def redact(value, secrets):
    for secret in secrets:
        if secret:
            value = value.replace(secret, "[credencial removida]")
    return value


EXPORT_SECRET = re.compile(
    r"(?i)\bBearer [A-Za-z0-9._~+/=-]{12,}|\b(?:sk-|gsk_|nvapi-|ghp_|github_pat_|AIza|nxs_live_|nxs_test_)[A-Za-z0-9_-]{16,}"
)


def redact_export(value, secrets):
    return EXPORT_SECRET.sub("[credencial removida]", redact(value, secrets))
