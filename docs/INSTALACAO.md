# NEXUS 2.0 (v2.3.0) — Instalação, Atualização, Backup e Rollback

## Requisitos

- **Python**: CPython 3.11 a 3.14.
- **Dependências fixadas** (`requirements.txt`): `cryptography==51.0.1`, `cffi==2.1.1`, `pycparser==3.12`.
- **Armazenamento**: SQLite 3 (embutido no Python) + workspaces isolados em disco (`<data_dir>/workspaces/<projeto>/`).

---

## Instalação limpa

### Linux
```bash
cd Nexus_Core
python3 install.py
~/.local/opt/nexus2/nexus doctor
~/.local/opt/nexus2/nexus serve
```

### Windows
```powershell
py -3 install.py
%LOCALAPPDATA%\NEXUS2\App\nexus.cmd doctor
%LOCALAPPDATA%\NEXUS2\App\nexus.cmd serve
```

Modos alternativos do instalador:
- `python3 install.py --system-packages`: reutiliza as dependências fixadas do Python do sistema.
- `python3 install.py --offline`: instala usando o cache local do `uv`.
- `python3 install.py --prefix /caminho/dedicado`: define o diretório de instalação.

### Execução direta em desenvolvimento
```bash
python3 -m nexus2 doctor
python3 -m nexus2 serve --port 8765
```

---

## Atualização segura (preservando 100% dos dados)

1. Encerre a instância em execução.
2. Crie um backup criptografado antes de atualizar:
   ```bash
   ~/.local/opt/nexus2/nexus backup /caminho/privado/nexus-antes-2.3.nxb
   ```
3. Execute o atualizador com o mesmo `--prefix`:
   ```bash
   python3 install.py update
   ```
4. Valide e inicie:
   ```bash
   ~/.local/opt/nexus2/nexus doctor
   ~/.local/opt/nexus2/nexus serve
   ```

Ao iniciar pela primeira vez na versão **2.3.0**, o NEXUS cria automaticamente um backup pré-migração em `<data_dir>/migration_backups/` e aplica a migração aditiva para o **schema 7**, preservando integralmente:
- Provedores, credenciais do cofre (`vault.key`) e modelos cadastrados.
- Classificações manuais de custo e políticas financeiras (`strict_free`, `controlled`, `free`).
- Agentes, equipes, projetos, arquivos, conversas, execuções e checkpoints.

---

## Procedimento de Rollback

1. Encerre a instância atual.
2. Reverta o marcador da instalação para a versão anterior:
   ```bash
   python3 install.py rollback
   ```
3. Restaure o backup criado **antes da migração** em um diretório novo:
   ```bash
   ~/.local/opt/nexus2/nexus restore /caminho/privado/nexus-antes-2.3.nxb /caminho/dados-restaurados
   ~/.local/opt/nexus2/nexus --data /caminho/dados-restaurados doctor
   ~/.local/opt/nexus2/nexus --data /caminho/dados-restaurados serve
   ```

---

## Inicialização com acesso remoto seguro (opcional)

Por padrão, o NEXUS vincula-se exclusivamente a `127.0.0.1:8765`. Para habilitar acesso remoto pela API Gateway:

```bash
~/.local/opt/nexus2/nexus serve \
  --host 0.0.0.0 \
  --port 8765 \
  --allow-remote \
  --tls-cert /caminho/privado/cert.pem \
  --tls-key /caminho/privado/key.pem \
  --cors-origin https://meu-app.exemplo
```

Sem `--allow-remote` e sem certificado TLS válido, o servidor recusa iniciar fora de loopback.
