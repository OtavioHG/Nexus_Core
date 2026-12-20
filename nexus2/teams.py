"""Persistent team definitions and project associations."""

import json
import time
from dataclasses import asdict

from .core import Problem, encode, field, identifier, redact, uid
from .router import Route

STRATEGIES = {"auto": "Automática", "sequential": "Sequencial",
              "parallel": "Paralela", "hybrid": "Híbrida"}


class Teams:
    def __init__(self, store, catalog):
        self.store = store
        self.catalog = catalog

    def list(self, project=None):
        with self.store.db() as db:
            if project:
                self.store.project(project, db)
            rows = db.execute("SELECT * FROM teams WHERE (? IS NULL OR EXISTS "
                              "(SELECT 1 FROM project_teams WHERE team=teams.id AND project=?)) "
                              "ORDER BY updated DESC,id", (project, project)).fetchall()
            return self.describe(db, rows)

    def describe(self, db, rows):
        profiles = self.catalog(db)
        links = {}
        for row in db.execute("SELECT pt.project,pt.team FROM project_teams pt "
                              "JOIN projects p ON p.id=pt.project WHERE p.deleted IS NULL ORDER BY p.label"):
            links.setdefault(row["team"], []).append(row["project"])
        items = []
        for row in rows:
            spec = json.loads(row["spec"])
            items.append(spec | {"updated": row["updated"], "projects": links.get(row["id"], []),
                                 "members": [member | {"profile": profiles.get(member["agent"])}
                                             for member in spec["members"]]})
        return items

    @staticmethod
    def load(db, key):
        row = db.execute("SELECT * FROM teams WHERE id=?", (identifier(key),)).fetchone()
        if not row:
            raise Problem(404, "team", "Equipe não encontrada.")
        return row

    def get(self, key):
        with self.store.db() as db:
            return self.describe(db, [self.load(db, key)])[0]

    def normalize(self, key, data, profiles, prior):
        secrets = self.store.redactions()
        strategy = field(data.get("strategy", "auto"), 16, "estratégia")
        if strategy not in STRATEGIES:
            raise Problem(400, "strategy", "Escolha uma estratégia de colaboração.")
        source = data.get("members")
        if not isinstance(source, list) or not 1 <= len(source) <= 9:
            raise Problem(400, "team_members", "Selecione entre um e oito especialistas e um coordenador.")
        members = {}
        for member in source:
            if not isinstance(member, dict):
                raise Problem(400, "team_member", "Integrante inválido.")
            agent = identifier(member.get("agent"))
            if agent in members or (agent not in profiles and agent not in prior):
                raise Problem(400, "team_member", "Use perfis cadastrados sem repetir integrantes.")
            route = member.get("route")
            members[agent] = {
                "agent": agent, "route": asdict(Route.read(route)) if route is not None else None,
                "responsibility": redact(field(member.get("responsibility", ""), 1000, "responsabilidade", empty=True), secrets),
            }
        coordinator = members.pop("coordinator", {"agent": "coordinator", "route": None, "responsibility": ""})
        if not 1 <= len(members) <= 8:
            raise Problem(400, "team_members", "Selecione entre um e oito especialistas.")
        return {"id": key, "label": redact(field(data.get("label"), 80, "nome da equipe"), secrets),
                "objective": redact(field(data.get("objective", ""), 2000, "objetivo da equipe", empty=True), secrets),
                "strategy": strategy, "members": [coordinator, *members.values()]}

    def save(self, data, key=None, db=None):
        if db is None:
            with self.store.db(True) as connection:
                return self.save(data, key, connection)
        row = self.load(db, key) if key else None
        prior = json.loads(row["spec"]) if row else {}
        if row and "revision" in data and row["updated"] != data["revision"]:
            raise Problem(409, "team_revision", "A equipe mudou em outra janela. Reabra a versão atual.")
        if not row and db.execute("SELECT count(*) FROM teams").fetchone()[0] >= 200:
            raise Problem(409, "team_limit", "Limite de equipes atingido.")
        key = key or uid()
        spec = self.normalize(key, prior | data, self.catalog(db),
                              {member["agent"] for member in prior.get("members", [])})
        db.execute("INSERT INTO teams VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET "
                   "spec=excluded.spec,updated=excluded.updated", (key, encode(spec), time.time()))
        if project := data.get("project"):
            self.store.project(identifier(project), db)
            db.execute("INSERT OR IGNORE INTO project_teams VALUES (?,?)", (project, key))
        return self.describe(db, [self.load(db, key)])[0]

    def manage(self, key, data):
        action = data.get("action")
        with self.store.db(True) as db:
            item = self.load(db, key)
            if action == "delete":
                db.execute("DELETE FROM teams WHERE id=?", (key,))
                return {"deleted": True}
            if action in {"attach", "detach"}:
                project = identifier(data.get("project"))
                self.store.project(project, db)
                if action == "attach":
                    db.execute("INSERT OR IGNORE INTO project_teams VALUES (?,?)", (project, key))
                else:
                    db.execute("DELETE FROM project_teams WHERE project=? AND team=?", (project, key))
                return {"attached": action == "attach"}
            if action != "duplicate":
                raise Problem(400, "team_action", "Ação de equipe inválida.")
            spec = json.loads(item["spec"])
        return self.save(spec | {"label": spec["label"][:73] + " (cópia)"})
