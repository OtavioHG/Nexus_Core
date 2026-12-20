"""NEXUS API Keys: cryptographically secure key generation, salted scrypt verification, scoping, and limits."""

import fnmatch
import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from collections import defaultdict, deque

from .core import Problem, bounded, encode, field, identifier, uid

KEY_PERMISSIONS = (
    "chat",
    "models",
    "agents",
    "teams",
    "projects",
    "executions",
    "artifacts",
    "usage",
    "quotas",
)
DEFAULT_PERMISSIONS = list(KEY_PERMISSIONS)
LIMIT_KEYS = {"rpm", "daily_requests", "monthly_requests", "daily_tokens", "monthly_tokens"}


def _derive_verifier(secret, salt):
    return hashlib.scrypt(secret.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)


def _normalize_permissions(value):
    if value is None:
        return list(DEFAULT_PERMISSIONS)
    if not isinstance(value, list) or not value or not all(isinstance(p, str) and p in KEY_PERMISSIONS for p in value):
        raise Problem(400, "permissions", "Permissões inválidas para a chave de API.")
    return sorted(set(value))


def _normalize_scope_list(value, label, *, is_project=False):
    if value is None or value == ["*"]:
        return ["*"]
    if not isinstance(value, list) or not value or len(value) > 64:
        raise Problem(400, label, f"Lista de {label} autorizados inválida.")
    cleaned = []
    for item in value:
        if item == "*":
            return ["*"]
        if is_project:
            cleaned.append(identifier(item))
        else:
            cleaned.append(field(item, 240, label))
    return sorted(set(cleaned))


def _normalize_limits(value):
    if value is None:
        return {}
    if not isinstance(value, dict) or value.keys() - LIMIT_KEYS:
        raise Problem(400, "limits", "Limites de consumo da chave de API inválidos.")
    out = {}
    for k, v in value.items():
        if v is None or v == "":
            continue
        maximum = 10_000 if k == "rpm" else 500_000_000
        out[k] = bounded(v, 1, maximum, k)
    return out


class APIKeyManager:
    def __init__(self, store):
        self.store = store
        self._rpm_lock = threading.Lock()
        self._rpm_windows = defaultdict(deque)

    def create(self, data, *, rotated_from=None):
        name = field(data.get("name"), 80, "nome da chave")
        permissions = _normalize_permissions(data.get("permissions"))
        projects = _normalize_scope_list(data.get("projects"), "projetos", is_project=True)
        models = _normalize_scope_list(data.get("models"), "modelos", is_project=False)
        limits = _normalize_limits(data.get("limits"))
        expires = data.get("expires")
        if expires is not None:
            if type(expires) not in (int, float) or expires <= time.time():
                raise Problem(400, "expires", "A data de expiração deve estar no futuro.")
            expires = float(expires)
        elif data.get("expires_in_days") is not None:
            days = bounded(data["expires_in_days"], 1, 3650, "validade em dias")
            expires = time.time() + days * 86400

        key_id = "key_" + uid()[:16]
        token_prefix = "nxs_live_" + secrets.token_hex(4)
        token_body = secrets.token_urlsafe(32)
        full_secret = f"{token_prefix}_{token_body}"
        salt = os.urandom(16)
        verifier = _derive_verifier(full_secret, salt)
        now = time.time()

        with self.store.db(True) as db:
            if db.execute("SELECT count(*) FROM api_keys WHERE revoked IS NULL").fetchone()[0] >= 100:
                raise Problem(409, "key_limit", "Limite de 100 chaves de API ativas atingido.")
            if projects != ["*"]:
                for proj in projects:
                    self.store.project(proj, db)
            db.execute(
                "INSERT INTO api_keys(id,name,prefix,salt,verifier,permissions,projects,models,limits,"
                "expires,created,last_used,revoked,rotated_from) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,NULL,?)",
                (key_id, name, token_prefix, salt, verifier, encode(permissions), encode(projects),
                 encode(models), encode(limits), expires, now, None, rotated_from),
            )
            if rotated_from:
                db.execute("UPDATE api_keys SET revoked=? WHERE id=? AND revoked IS NULL", (now, rotated_from))

        record = self.get(key_id)
        return record | {"key": full_secret}

    def list(self):
        with self.store.db() as db:
            rows = db.execute(
                "SELECT id,name,prefix,permissions,projects,models,limits,expires,created,last_used,revoked,rotated_from "
                "FROM api_keys ORDER BY created DESC"
            ).fetchall()
            return [self._format_row(row, db) for row in rows]

    def get(self, key_id):
        with self.store.db() as db:
            row = db.execute(
                "SELECT id,name,prefix,permissions,projects,models,limits,expires,created,last_used,revoked,rotated_from "
                "FROM api_keys WHERE id=?",
                (key_id,),
            ).fetchone()
            if not row:
                raise Problem(404, "api_key", "Chave de API não encontrada.")
            return self._format_row(row, db)

    @staticmethod
    def _format_row(row, db):
        now = time.time()
        gm = time.gmtime(now)
        day, month = time.strftime("%Y-%m-%d", gm), time.strftime("%Y-%m", gm)
        usage_rows = {
            item["period"]: dict(item)
            for item in db.execute(
                "SELECT period,requests,tokens,estimated_tokens,updated FROM api_key_usage "
                "WHERE key_id=? AND period IN (?,?)",
                (row["id"], day, month),
            )
        }
        status = "revoked" if row["revoked"] else ("expired" if row["expires"] and row["expires"] <= now else "active")
        return {
            "id": row["id"],
            "name": row["name"],
            "prefix": row["prefix"],
            "masked": row["prefix"] + "_••••••••",
            "permissions": json.loads(row["permissions"]),
            "projects": json.loads(row["projects"]),
            "models": json.loads(row["models"]),
            "limits": json.loads(row["limits"]),
            "expires": row["expires"],
            "created": row["created"],
            "last_used": row["last_used"],
            "revoked": row["revoked"],
            "rotated_from": row["rotated_from"],
            "status": status,
            "usage": {
                "daily": usage_rows.get(day, {"period": day, "requests": 0, "tokens": 0, "estimated_tokens": 0}),
                "monthly": usage_rows.get(month, {"period": month, "requests": 0, "tokens": 0, "estimated_tokens": 0}),
            },
        }

    def revoke(self, key_id):
        now = time.time()
        with self.store.db(True) as db:
            row = db.execute("SELECT id,revoked FROM api_keys WHERE id=?", (key_id,)).fetchone()
            if not row:
                raise Problem(404, "api_key", "Chave de API não encontrada.")
            if not row["revoked"]:
                db.execute("UPDATE api_keys SET revoked=? WHERE id=?", (now, key_id))
        return self.get(key_id)

    def rotate(self, key_id):
        current = self.get(key_id)
        if current["revoked"]:
            raise Problem(409, "api_key_revoked", "Não é possível rotacionar uma chave já revogada.")
        expires = current["expires"] if current["expires"] and current["expires"] > time.time() else None
        return self.create(
            {
                "name": current["name"],
                "permissions": current["permissions"],
                "projects": current["projects"],
                "models": current["models"],
                "limits": current["limits"],
                "expires": expires,
            },
            rotated_from=key_id,
        )

    def delete(self, key_id):
        with self.store.db(True) as db:
            if not db.execute("DELETE FROM api_keys WHERE id=?", (key_id,)).rowcount:
                raise Problem(404, "api_key", "Chave de API não encontrada.")
        return {"deleted": True}

    def authenticate(self, auth_header):
        if not auth_header or not isinstance(auth_header, str):
            raise Problem(401, "api_key_missing", "Informe o cabeçalho Authorization: Bearer <chave-nexus>.")
        parts = auth_header.strip().split(" ", 1)
        if len(parts) != 2 or parts[0].lower() != "bearer":
            raise Problem(401, "api_key_invalid", "Formato de autenticação Bearer inválido.")
        token = parts[1].strip()
        # Expected prefix format: nxs_live_<8hex>_...
        segments = token.split("_", 3)
        if len(segments) < 4 or segments[0] != "nxs" or segments[1] not in {"live", "test"}:
            raise Problem(401, "api_key_invalid", "Chave de API NEXUS inválida.")
        prefix = "_".join(segments[:3])
        with self.store.db() as db:
            candidates = db.execute("SELECT * FROM api_keys WHERE prefix=?", (prefix,)).fetchall()
        matched = None
        for row in candidates:
            computed = _derive_verifier(token, bytes(row["salt"]))
            if hmac.compare_digest(computed, bytes(row["verifier"])):
                matched = row
                break
        if matched is None:
            raise Problem(401, "api_key_invalid", "Chave de API NEXUS inválida.")
        now = time.time()
        if matched["revoked"] is not None:
            raise Problem(401, "api_key_revoked", "Esta chave de API NEXUS foi revogada.")
        if matched["expires"] is not None and matched["expires"] <= now:
            raise Problem(401, "api_key_expired", "Esta chave de API NEXUS expirou.")

        limits = json.loads(matched["limits"])
        if limits.get("rpm"):
            self._enforce_rpm(matched["id"], limits["rpm"], now)

        gm = time.gmtime(now)
        day, month = time.strftime("%Y-%m-%d", gm), time.strftime("%Y-%m", gm)
        with self.store.db(True) as db:
            db.execute("UPDATE api_keys SET last_used=? WHERE id=?", (now, matched["id"]))
            for limit_key, period in (("daily_requests", day), ("monthly_requests", month)):
                if limits.get(limit_key):
                    used = db.execute(
                        "SELECT requests FROM api_key_usage WHERE key_id=? AND period=?",
                        (matched["id"], period),
                    ).fetchone()
                    if used and used["requests"] >= limits[limit_key]:
                        raise Problem(429, "api_key_quota", f"Limite {limit_key} da chave de API NEXUS atingido.",
                                      retry=60, origin="internal", rule=f"api_key.{limit_key}")
            for limit_key, period in (("daily_tokens", day), ("monthly_tokens", month)):
                if limits.get(limit_key):
                    used = db.execute(
                        "SELECT tokens,estimated_tokens FROM api_key_usage WHERE key_id=? AND period=?",
                        (matched["id"], period),
                    ).fetchone()
                    if used and max(used["tokens"], used["estimated_tokens"]) >= limits[limit_key]:
                        raise Problem(429, "api_key_token_quota", f"Limite {limit_key} da chave de API NEXUS atingido.",
                                      retry=60, origin="internal", rule=f"api_key.{limit_key}")

        return {
            "id": matched["id"],
            "name": matched["name"],
            "prefix": matched["prefix"],
            "permissions": json.loads(matched["permissions"]),
            "projects": json.loads(matched["projects"]),
            "models": json.loads(matched["models"]),
            "limits": limits,
        }

    def _enforce_rpm(self, key_id, rpm, now):
        with self._rpm_lock:
            window = self._rpm_windows[key_id]
            while window and now - window[0] >= 60:
                window.popleft()
            if len(window) >= rpm:
                retry = max(1, int(60 - (now - window[0])))
                raise Problem(429, "api_key_rate_limit", "Limite de requisições por minuto da chave de API atingido.",
                              retry=retry, origin="internal", rule="api_key.rpm")
            window.append(now)

    @staticmethod
    def authorize(ctx, permission, *, project=None, model=None):
        if permission not in ctx["permissions"]:
            raise Problem(403, "api_key_permission", f"A chave de API não possui a permissão '{permission}'.")
        if project is not None and "*" not in ctx["projects"] and project not in ctx["projects"]:
            raise Problem(403, "api_key_project", f"A chave de API não está autorizada para o projeto '{project}'.")
        if model is not None and "*" not in ctx["models"]:
            if not any(fnmatch.fnmatch(model, pattern) for pattern in ctx["models"]):
                raise Problem(403, "api_key_model", f"A chave de API não está autorizada para o modelo '{model}'.")

    def record_usage(self, key_id, *, requests=1, actual_tokens=0, estimated_tokens=0):
        now = time.time()
        gm = time.gmtime(now)
        day, month = time.strftime("%Y-%m-%d", gm), time.strftime("%Y-%m", gm)
        with self.store.db(True) as db:
            for period in (day, month):
                db.execute(
                    "INSERT INTO api_key_usage(key_id,period,requests,tokens,estimated_tokens,updated) "
                    "VALUES (?,?,?,?,?,?) ON CONFLICT(key_id,period) DO UPDATE SET "
                    "requests=requests+excluded.requests, tokens=tokens+excluded.tokens, "
                    "estimated_tokens=estimated_tokens+excluded.estimated_tokens, updated=excluded.updated",
                    (key_id, period, int(requests), max(0, int(actual_tokens or 0)),
                     max(0, int(estimated_tokens or 0)), now),
                )
