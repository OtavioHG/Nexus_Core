import argparse
import getpass
import json
import logging
import os
import platform
import socket
import sqlite3
import sys
from importlib.metadata import version
from pathlib import Path

from . import __version__
from .core import Problem, Store
from .maintenance import backup, instance_lock, restore


def default_data():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "NEXUS2" / "Data"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share")) / "nexus2"


def doctor(root):
    checks = {"version": __version__, "python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
              "platform": platform.system(), "cryptography": version("cryptography"), "data": str(root),
              "assets": all((Path(__file__).parent / "web" / name).is_file()
                            for name in ("index.html", "app.js", "style.css"))}
    try:
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
        checks["loopback"] = "PASS"
    except OSError:
        checks["loopback"] = "BLOCKED"
    try:
        store = Store(root)
        with store.db() as db:
            ok = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        probe = "nexus-vault-probe"
        checks.update(sqlite_integrity="PASS" if ok else "FAIL",
                      vault="PASS" if store.reveal(store.protect(probe)) == probe else "FAIL")
    except (OSError, sqlite3.Error, Problem) as error:
        checks.update(sqlite_integrity="FAIL", vault="BLOCKED", error=getattr(error, "code", type(error).__name__))
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    return 0 if checks["assets"] and checks["sqlite_integrity"] == checks["vault"] == "PASS" else 1


def main():
    parser = argparse.ArgumentParser(prog="nexus2", description="NEXUS CORE · Adaptive Intelligence")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--data", type=Path, default=default_data(), help="Diretório de dados da instância")
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve", help="Iniciar a aplicação local")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--host", default="127.0.0.1", help="Endereço de escuta (padrão local: 127.0.0.1)")
    serve.add_argument("--allow-remote", action="store_true", help="Habilitar acesso remoto explícito (requer TLS)")
    serve.add_argument("--tls-cert", type=Path, default=None, help="Certificado TLS PEM para acesso remoto")
    serve.add_argument("--tls-key", type=Path, default=None, help="Chave privada TLS PEM para acesso remoto")
    serve.add_argument("--cors-origin", default=None, help="Origem CORS explícita permitida para a API externa")
    serve.add_argument("--policy-log", action="store_true", help="Registrar decisões de política sem conteúdo das mensagens")
    commands.add_parser("doctor", help="Verificar runtime, SQLite, cofre, assets e loopback")
    save = commands.add_parser("backup", help="Criar um backup criptografado")
    save.add_argument("file", type=Path)
    recover = commands.add_parser("restore", help="Restaurar backup em uma pasta nova")
    recover.add_argument("file", type=Path)
    recover.add_argument("target", type=Path)
    args = parser.parse_args()
    root = args.data.expanduser().resolve()
    try:
        if args.command == "doctor":
            return doctor(root)
        if args.command == "backup":
            password = getpass.getpass("Senha do backup: ")
            if getpass.getpass("Repita a senha: ") != password:
                raise Problem(400, "password", "As senhas informadas divergem.")
            backup(root, args.file.expanduser().resolve(), password)
            print("Backup criptografado criado.")
        elif args.command == "restore":
            password = getpass.getpass("Senha do backup: ")
            restore(args.file.expanduser().resolve(), args.target.expanduser().resolve(), password)
            print("Backup restaurado na pasta solicitada.")
        else:
            if not 0 < args.port <= 65535:
                raise Problem(400, "port", "Informe uma porta de 1 a 65535.")
            from .app import App
            from .server import Server
            with instance_lock(root):
                app = App(Store(root))
                try:
                    if args.policy_log:
                        logging.getLogger("nexus2").setLevel(logging.INFO)
                    with Server(app, args.port, host=args.host, allow_remote=args.allow_remote,
                                tls_cert=args.tls_cert, tls_key=args.tls_key,
                                cors_origin=args.cors_origin) as server:
                        scheme = "https" if server.tls_enabled else "http"
                        print(f"NEXUS {__version__} · {scheme}://{args.host}:{args.port}", flush=True)
                        server.serve_forever()
                finally:
                    app.close()
    except KeyboardInterrupt:
        return 0
    except (Problem, OSError, sqlite3.Error) as error:
        message = str(error) if isinstance(error, Problem) else f"{type(error).__name__}: {error}"
        print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    raise SystemExit(main())
