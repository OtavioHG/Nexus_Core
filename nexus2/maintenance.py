import io
import os
import shutil
import sqlite3
import tempfile
import zipfile
from contextlib import closing, contextmanager
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from .core import Problem, Store

MAGIC = b"NEXUS2-BACKUP\x01"
MAX_BACKUP = 64 * 1024 * 1024


@contextmanager
def instance_lock(root):
    root = Path(root)
    root.mkdir(mode=0o700, exist_ok=True, parents=True)
    with (root / "instance.lock").open("a+b") as handle:
        if os.name == "nt":
            import msvcrt
            if not handle.tell():
                handle.write(b"\0")
                handle.flush()
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise Problem(409, "instance", "Já há uma instância utilizando esta pasta de dados.") from None
        else:
            import fcntl
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise Problem(409, "instance", "Já há uma instância utilizando esta pasta de dados.") from None
        yield


def derive(password, salt):
    return Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(password.encode("utf-8"))


def private_write(path, data):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def backup(root, destination, password):
    if len(password) < 12:
        raise Problem(400, "password", "Use uma senha de backup com pelo menos 12 caracteres.")
    root, destination = Path(root), Path(destination)
    if not (root / "nexus.sqlite").is_file():
        raise Problem(404, "database", "Nenhuma base do NEXUS 2.0 foi encontrada.")
    if destination.exists() or not destination.parent.is_dir():
        raise Problem(409, "backup_path", "Escolha um arquivo novo em uma pasta existente.")
    snapshot = sqlite3.connect(":memory:")
    try:
        source = (root / "nexus.sqlite").resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(source, uri=True)) as db:
            pages = db.execute("PRAGMA page_count").fetchone()[0]
            size = db.execute("PRAGMA page_size").fetchone()[0]
            if pages * size > MAX_BACKUP:
                raise Problem(413, "backup_limit", "A base excede 64 MiB. Consulte o procedimento de manutenção.")
            db.backup(snapshot)
        snapshot.execute("PRAGMA journal_mode=DELETE")
        database = bytearray(snapshot.serialize())
        # A WAL-backed snapshot is self-contained after sqlite3_backup. Mark it as rollback journal for deserialize.
        if database[18:20] == b"\x02\x02":
            database[18:20] = b"\x01\x01"
    finally:
        snapshot.close()
    bundle = io.BytesIO()
    with zipfile.ZipFile(bundle, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("nexus.sqlite", database)
        archive.writestr("vault.key", (root / "vault.key").read_bytes())
    salt, nonce = os.urandom(16), os.urandom(12)
    encrypted = AESGCM(derive(password, salt)).encrypt(nonce, bundle.getvalue(), MAGIC)
    private_write(destination, MAGIC + salt + nonce + encrypted)


def restore(source, target, password):
    source, target = Path(source), Path(target)
    if target.exists() or not target.parent.is_dir():
        raise Problem(409, "restore_path", "Escolha uma pasta nova em um diretório existente.")
    if source.stat().st_size > MAX_BACKUP + 65536:
        raise Problem(413, "backup_limit", "O backup excede o limite aceito.")
    raw = source.read_bytes()
    if not raw.startswith(MAGIC) or len(raw) < len(MAGIC) + 44:
        raise Problem(400, "backup_format", "Formato de backup inválido.")
    p = len(MAGIC)
    try:
        bundle = AESGCM(derive(password, raw[p:p+16])).decrypt(raw[p+16:p+28], raw[p+28:], MAGIC)
    except InvalidTag:
        raise Problem(403, "backup_auth", "Senha incorreta ou backup alterado.") from None
    stage = Path(tempfile.mkdtemp(prefix=".nexus-restore-", dir=target.parent))
    try:
        with zipfile.ZipFile(io.BytesIO(bundle)) as archive:
            info = {item.filename: item.file_size for item in archive.infolist()}
            if set(info) != {"nexus.sqlite", "vault.key"} or not 0 < info["nexus.sqlite"] <= MAX_BACKUP or info["vault.key"] != 44:
                raise Problem(400, "backup_format", "O backup não contém a base e a chave esperadas.")
            for filename in info:
                private_write(stage / filename, archive.read(filename))
        store = Store(stage)
        with store.db() as db:
            if db.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise Problem(400, "database_integrity", "A base restaurada falhou na checagem de integridade.")
            for row in db.execute("SELECT secret FROM providers WHERE secret IS NOT NULL"):
                store.reveal(row[0])
        if target.exists():
            raise Problem(409, "restore_path", "A pasta de destino já existe.")
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)
