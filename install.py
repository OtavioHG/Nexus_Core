#!/usr/bin/env python3
"""Installer and updater for Linux and Windows with a user-owned prefix."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

MARKER = "nexus2-install.json"
SOURCE = Path(__file__).resolve().parent
RELEASE = "2.3.0"

LAUNCHER = '''import json
import os
import re
import sys
from pathlib import Path
root = Path(__file__).resolve().parent
config = json.loads((root / "nexus2-install.json").read_text(encoding="utf-8"))
name = config["release"]
if not re.fullmatch(r"release-[0-9a-f]{12}", name):
    raise SystemExit("Instalação do NEXUS inválida.")
release = root / name
venv = release / ".venv"
exe = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
load = "import runpy,sys; sys.path.insert(0,sys.argv.pop(1)); runpy.run_module('nexus2',run_name='__main__')"
command = [str(exe), "-I", "-c", load, str(release), *(sys.argv[1:] or ["serve"])]
if os.name == "nt":
    import subprocess
    raise SystemExit(subprocess.call(command))
os.execv(exe, command)
'''

CHECK = """import sqlite3
from importlib.metadata import version
from pathlib import Path
from cryptography.fernet import Fernet
for row in Path('requirements.txt').read_text().splitlines():
    name, pinned = row.split('==')
    if version(name) != pinned:
        raise SystemExit(name + ' precisa da versão ' + pinned)
assert sqlite3.connect(':memory:').execute('select 1').fetchone() == (1,)
Fernet.generate_key()
"""


def prefix_path():
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "NEXUS2" / "App"
    return Path.home() / ".local" / "opt" / "nexus2"


def python_for(release):
    base = release / ".venv"
    return base / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def atomic_text(path, contents):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(contents, encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["install", "update", "rollback", "uninstall"], nargs="?", default="install")
    parser.add_argument("--prefix", type=Path, default=prefix_path())
    parser.add_argument("--offline", action="store_true", help="Instalar por meio do cache do uv")
    parser.add_argument("--system-packages", action="store_true", help="Reutilizar as três dependências fixadas do Python do sistema")
    parser.add_argument("--yes", action="store_true", help="Confirmar remoção do diretório de instalação")
    args = parser.parse_args()
    root = args.prefix.expanduser().resolve()
    if root in (Path(root.anchor), Path.home(), SOURCE) or root in SOURCE.parents or SOURCE in root.parents:
        parser.error("Escolha um diretório de instalação dedicado fora da árvore de origem.")
    if sys.version_info[:2] not in {(3, 11), (3, 12), (3, 13), (3, 14)} or sys.implementation.name != "cpython":
        parser.error("Utilize CPython 3.11 a 3.14.")
    marker = root / MARKER
    if root.exists() and not marker.is_file() and any(root.iterdir()):
        parser.error("O destino contém arquivos de outra instalação.")
    if args.action == "uninstall":
        if not marker.is_file() or not args.yes:
            parser.error("Use --yes com o caminho de uma instalação válida.")
        if json.loads(marker.read_text(encoding="utf-8")).get("product") != "nexus2":
            parser.error("O destino não é uma instalação do NEXUS 2.0.")
        known = {"launch.py", "nexus", "nexus.cmd", MARKER}
        for item in root.iterdir():
            if item.name not in known and not re.fullmatch(r"release-[0-9a-f]{12}", item.name):
                parser.error("O destino contém arquivos que não pertencem ao instalador.")
        # Keep releases that contain paths outside their own managed structure.
        for item in root.glob("release-*"):
            if item.is_symlink() or set(p.name for p in item.iterdir()) - {"nexus2", ".venv", "requirements.txt", "README.md", "docs", "sdk"}:
                parser.error("Há arquivos adicionais dentro de uma versão instalada.")
        shutil.rmtree(root)
        print("NEXUS 2.0 desinstalado. Dados na pasta de dados são preservados.")
        return
    if args.action == "update" and not marker.is_file():
        parser.error("Nenhuma instalação encontrada no destino.")
    if marker.is_file() and json.loads(marker.read_text(encoding="utf-8")).get("product") != "nexus2":
        parser.error("Marcador de instalação inválido.")
    previous = json.loads(marker.read_text(encoding="utf-8")) if marker.is_file() else None
    if args.action == "rollback":
        target = previous.get("previous") if previous else None
        release_name = target.get("release") if isinstance(target, dict) else None
        if (not isinstance(release_name, str) or not re.fullmatch(r"release-[0-9a-f]{12}", release_name)
                or target.get("product") != "nexus2" or not python_for(root / release_name).is_file()):
            parser.error("Nenhuma versão anterior válida. Selecione um marcador salvo ou reinstale a versão desejada.")
        subprocess.run([str(python_for(root / release_name)), "-E", "-m", "nexus2", "--version"],
                       cwd=root / release_name, check=True)
        atomic_text(marker, json.dumps(target))
        print("Versão anterior selecionada. Use um diretório de dados compatível ou restaure o backup anterior.")
        return
    root.mkdir(parents=True, mode=0o700, exist_ok=True)
    release = root / ("release-" + uuid.uuid4().hex[:12])
    release.mkdir(mode=0o700)
    try:
        shutil.copytree(SOURCE / "nexus2", release / "nexus2", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(SOURCE / "docs", release / "docs")
        if (SOURCE / "sdk").is_dir():
            shutil.copytree(SOURCE / "sdk", release / "sdk", ignore=shutil.ignore_patterns("__pycache__"))
        for item in ("requirements.txt", "README.md"):
            shutil.copy2(SOURCE / item, release / item)
        creation = [sys.executable, "-m", "venv"]
        if args.system_packages:
            creation += ["--system-site-packages", "--without-pip"]
        elif args.offline:
            creation += ["--without-pip"]
        subprocess.run(creation + [str(release / ".venv")], check=True)
        runtime = python_for(release)
        if not args.system_packages:
            if args.offline:
                uv = shutil.which("uv")
                if not uv:
                    parser.error("O modo offline requer uv com as dependências em cache.")
                subprocess.run([uv, "pip", "install", "--offline", "--python", str(runtime), "-r", "requirements.txt"],
                               cwd=release, check=True)
            else:
                subprocess.run([str(runtime), "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:",
                                "-r", "requirements.txt"], cwd=release, check=True)
        subprocess.run([str(runtime), "-E", "-c", CHECK], cwd=release, check=True)
        subprocess.run([str(runtime), "-E", "-m", "nexus2", "--version"], cwd=release, check=True)
        atomic_text(root / "launch.py", LAUNCHER)
        if os.name == "nt":
            atomic_text(root / "nexus.cmd", '@echo off\npy -3 "%~dp0launch.py" %*\n')
            command = root / "nexus.cmd"
        else:
            atomic_text(root / "nexus", '#!/bin/sh\nexec python3 "$(dirname "$0")/launch.py" "$@"\n')
            command = root / "nexus"
            command.chmod(0o700)
        record = {"product": "nexus2", "version": RELEASE, "release": release.name}
        if previous:
            record["previous"] = {name: previous[name] for name in ("product", "version", "release")}
        atomic_text(marker, json.dumps(record))
    except BaseException:
        shutil.rmtree(release, ignore_errors=True)
        raise
    print(f"Comando de inicialização: {command}")


if __name__ == "__main__":
    main()
