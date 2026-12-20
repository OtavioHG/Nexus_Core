# NEXUS CORE 2.1.0

## Resultado entregue

O NEXUS CORE mantém o servidor Python e o banco SQLite da aplicação instalada. A interface oferece Início, Chat, Agents Studio, Execution Center, Projetos, Biblioteca de modelos, Provedores, Configurações e Lixeira. A barra lateral recolhe no desktop e vira menu em telas pequenas. Use **Ctrl+K** ou **⌘K** para abrir a busca.

- **Agents Studio.** Perfis editáveis com rota, especialização, instruções, ferramentas, contexto e limite de tokens. Equipes reutilizáveis com composição explícita, provedor e modelo por integrante, responsabilidades, quatro estratégias, importação e exportação. Salvar preserva a composição. Executar cria um registro com o objetivo e uma cópia da configuração usada.
- **Execution Center.** Estados e dependências por tarefa, checkpoints, resultados parciais, erros, arquivos e mapa opcional. Pausa cooperativa, cancelamento, retomada e reexecução de tarefa com falha. Exporta resultados e os arquivos registrados que ainda existirem no projeto.
- **Projetos.** Abas para visão geral, conversas, arquivos, equipes, tarefas, execuções, memória e configurações. Uma equipe pode ser vinculada a vários projetos. Execuções avulsas usam os arquivos e as permissões da área **Pessoal**.
- **Chat e catálogo.** Streaming, edição, regeneração, interrupção, movimentação de conversas sem anexos e Markdown seguro com tabelas, realce básico e cópia de código. A biblioteca é paginada e distingue a descoberta, a elegibilidade e uma inferência bem-sucedida observada com a credencial atual.
- **Política financeira.** Chat, roteador e agentes continuam consultando a mesma política e as mesmas classificações. As permissões e bloqueios continuam individuais por provedor. A classificação manual de gratuidade permanece válida conforme a política existente. As declarações e evidências de custo aparecem com sua origem.

## Falha do cenário da cobrinha

A versão 2.0.0 foi executada com o objetivo **Crie um jogo da cobrinha em Python** e uma resposta simulada contendo uma frase introdutória, um bloco Markdown JSON com uma tarefa válida e o fechamento do bloco. O código removia cercas apenas nas extremidades da resposta e entregava o restante diretamente a `json.loads`. O ensaio registrou `agent_plan`, estado `failed` e somente a tarefa `plan`. A falha reproduzida ocorria antes de delegar, agendar, escrever arquivos ou consolidar.

O código atual identifica o JSON encapsulado, valida IDs, perfis, dependências, profundidade e ciclos e faz até uma solicitação de correção com a mesma rota que respondeu. Se o coordenador não produzir um plano válido, o NEXUS registra o motivo e monta etapas locais. A consolidação pode reunir checkpoints localmente quando o coordenador está indisponível. Tarefas independentes continuam quando um agente falha. Tarefas dependentes recebem uma explicação e resultados existentes permanecem consultáveis.

A regressão `test_snake_wrapped_plan_mixed_provider_acceptance` utiliza o mesmo formato de resposta que interrompia a 2.0.0. O teste usa o servidor de produção através da ponte HTTP em memória e respostas simuladas para GPT-OSS e Qwen na Groq e Nemotron na NVIDIA. A barreira do teste confirma que arquitetura e desenho dos testes executam simultaneamente. O desenvolvedor recebe ambos os checkpoints, grava os arquivos, recebe a revisão e corrige o erro de reversão. O agente de testes grava o teste e aciona a verificação de sintaxe. A suíte exporta o ZIP e executa externamente cinco testes funcionais de lógica do jogo.

```mermaid
flowchart LR
    P[Coordenador] --> A[Arquitetura]
    P --> T[Casos de teste]
    A --> D[Implementação]
    T --> D
    D --> R[Revisão]
    R --> F[Correção]
    T --> V[Validação]
    F --> V
    V --> C[Consolidação e ZIP]
```

O projeto de aceitação está disponível nas fixtures sintéticas em `tests/fixtures_core/snake/`.

## Validação

| Área | Evidência |
|---|---|
| Instalação, atualização e rollback | Instalação isolada da 2.0.0, atualização para 2.1.0 pelo instalador existente, restauração do marcador anterior e `doctor` com a 2.0.0 em uma pasta restaurada do backup |
| Migração | Migração isolada de schema 3 para 4 com verificação de persistência e cofre. |
| Unitário, integração e HTTP | **45 testes aprovados** com `python -m unittest discover -v`. Inclui finanças, detecção de raciocínio sem resposta final, chat SSE, metadados, retry, cancelamento, checkpoints, ferramentas, importação, persistência, DAG, perfis e equipes |
| Interface | `node tests/frontend.mjs` com JSDOM e backend de produção através da ponte HTTP. Cobriu Home, barra lateral, paleta de comandos, chat SSE, Markdown, custo manual, lixeira, criação e edição de agentes e equipes, execução, biblioteca, projeto, arquivos e tema. Axe-core também passou nas regras selecionadas de nomes acessíveis, rótulos, ARIA e landmarks em Início, Chat, Agents Studio e Execution Center |
| Aceitação da cobrinha | Grafo e duas integrações simuladas. Arquivos produzidos pelo fluxo da fixture, exportados e executados pela suíte de testes. Cinco testes funcionais executados. A janela Tk depende de uma sessão gráfica |
| HTTP local em socket | Bloqueado. `bind(127.0.0.1)` e `serve` retornaram `PermissionError: [Errno 1] Operation not permitted` |
| Chromium e capturas | Bloqueados. O Chromium local encerrou em `sandbox_host_linux.cc:41` com `shutdown: Operation not permitted`. O navegador conectado procurou `/opt/google/chrome/chrome` e informou instalação ausente. Firefox headless encerrou com `SIGSEGV`. Geometria responsiva, contraste renderizado e capturas permanecem pendentes |
| Groq e NVIDIA reais | O DNS local de `api.groq.com` e `integrate.api.nvidia.com` retornou `EAI_AGAIN`. As variáveis de credenciais dos testes opt-in estavam ausentes. O backup comprovou a integridade do cofre instalado. Nenhuma inferência externa ou cobrança foi iniciada |

As evidências de catálogo e de inferência históricas registradas pelo usuário continuam válidas para a instalação em que foram observadas. A homologação visual no navegador e a execução multiagente autenticada com provedores reais são pendências desta atualização.

## Desempenho

O comparativo foi rodado em sequência na mesma máquina AMD Ryzen 3 2200G, Python 3.14.10 e SQLite 3.55.0. O benchmark usa o handler HTTP em memória e 50 amostras de catálogo e chat por versão. O ensaio de agentes usa cinco execuções por nível de concorrência, com 25 ms de espera simulada em cada chamada.

| Medida | 2.0.0 | CORE 2.1.0 |
|---|---:|---:|
| doctor em processo novo, p50 | 150,43 ms | 156,83 ms |
| Inicialização de App e SQLite | 13,26 ms | 9,70 ms |
| RSS em repouso | 42,21 MiB | 42,48 MiB |
| RSS de pico da suíte de benchmark | 46,14 MiB | 46,57 MiB |
| Consulta de catálogo, p50 | 1,42 ms | 1,74 ms |
| Criação e geração do chat SSE, p50 | 9,62 ms | 11,80 ms |
| Chats concorrentes, oito workers | 152,70 req/s | 109,10 req/s |
| Execução de oito especialistas e consolidação, p50 com paralelismo 1 | 356,85 ms | 371,14 ms |
| Execução de oito especialistas e consolidação, p50 com paralelismo 4 | 152,44 ms | 153,09 ms |
| Execução de oito especialistas e consolidação, p50 com paralelismo 8 | 120,55 ms | 124,99 ms |
| Arquivos web transferidos sem compressão | 78,10 KiB | 136,62 KiB |

O benchmark mede o processo Python, a persistência e o tratamento das requisições. Latência de rede, renderização de navegador, CPU em repouso e tempo real de resposta de provedores não foram medidos nesta sessão. Os arquivos web incluem as novas telas e o mapa de colaboração. A interface segue sem build, dependências adicionais ou download automático de modelos. [Medições completas](benchmark-core.json)

## Atualização da instalação

1. Encerre a instância do NEXUS. Confirme a versão e guarde o marcador da instalação atual em uma pasta privada.
2. Crie um backup criptografado com a versão 2.0.0 e guarde a senha em local separado. O instalador mantém o código da versão anterior.
3. Execute a atualização a partir deste diretório. Preserve `--prefix` e `--data` se você já utiliza caminhos personalizados.
4. Inicie a 2.1.0. O SQLite aplica a migração de schema 4 em uma transação. Em **Agents Studio**, confirme a equipe migrada e suas rotas. Em **Biblioteca de modelos**, confirme a classificação manual. Em **Execution Center**, confira a execução de aceitação com rotas autorizadas para a conta.

```bash
~/.local/opt/nexus2/nexus --version
cp ~/.local/opt/nexus2/nexus2-install.json ./marcador-nexus-2.0.0.json
~/.local/opt/nexus2/nexus backup /caminho/privado/nexus-antes-core.nxb
python3 install.py update
~/.local/opt/nexus2/nexus --version
~/.local/opt/nexus2/nexus serve
```

Use `py -3 install.py update` no Windows. O lançador padrão fica em `%LOCALAPPDATA%\NEXUS2\App\nexus.cmd`. Os modos `--offline` e `--system-packages` seguem disponíveis conforme o ambiente.


### Rollback

1. Encerre a 2.1.0. Faça um backup criptografado do estado atual se produziu dados após atualizar.
2. Copie o marcador salvo da 2.0.0 para um arquivo temporário no diretório de instalação. Confira que o release indicado ainda existe e substitua `nexus2-install.json` pelo marcador salvo.
3. Com a versão 2.0.0 selecionada, restaure o backup anterior à migração em uma **pasta nova**. A 2.0.0 usa schema 3 e rejeita um banco schema 4.
4. Execute `doctor` e `serve` apontando para a pasta restaurada. A pasta migrada pode permanecer guardada para recuperação de dados posteriores.

```bash
cp /caminho/privado/marcador-nexus-2.0.0.json ~/.local/opt/nexus2/nexus2-install.json.tmp
mv ~/.local/opt/nexus2/nexus2-install.json.tmp ~/.local/opt/nexus2/nexus2-install.json
~/.local/opt/nexus2/nexus --version
~/.local/opt/nexus2/nexus restore /caminho/privado/nexus-antes-core.nxb /caminho/privado/nexus-restaurado
~/.local/opt/nexus2/nexus --data /caminho/privado/nexus-restaurado doctor
~/.local/opt/nexus2/nexus --data /caminho/privado/nexus-restaurado serve
```

## Limites atuais

- As ferramentas de agentes atuam em arquivos de texto virtuais do projeto. Leitura, escrita com controle de revisão, busca literal, memória, delegação e verificação de sintaxe têm permissões por projeto e perfil. Terminal, execução genérica de testes por agentes, Git, GitHub, web, MCP e APIs externas ainda estão indisponíveis. Os testes funcionais da cobrinha foram executados pela suíte externa.
- O limite de tempo vale por tarefa. Uma chamada externa também tem um teto próprio. A pausa deixa as chamadas já iniciadas gravarem seus checkpoints. O cancelamento de uma solicitação enviada depende do provedor para interromper o processamento remoto.
- Reexecuções iniciadas a partir do histórico usam a configuração capturada. Mudanças posteriores em equipes e perfis passam a valer em novas execuções. Os arquivos exportados da execução representam o conteúdo atual dos caminhos registrados que ainda existem no projeto.
- Capacidades de visão, áudio e embeddings podem aparecer no catálogo como informação. O chat desta versão aceita texto e anexos de texto. A edição de código no projeto usa um campo de texto.
- A importação leva perfis personalizados exportados. Provedores e credenciais são configurados na instância de destino. As rotas manuais preservam seus identificadores e o Studio informa indisponibilidade.
- O mapa é uma visão das dependências persistidas. Os modelos compartilham checkpoints e arquivos autorizados e podem delegar revisões dentro dos limites do grafo. As tarefas do projeto derivam das execuções e não incluem um quadro de tarefas independentes.
- O estado visual acompanha checkpoints via consultas periódicas enquanto há tarefas ativas. Consumo aparece quando o fornecedor informa os tokens. O custo observado usa a informação retornada pelo OpenRouter quando disponível. [Contabilização de uso do OpenRouter](https://openrouter.ai/blog/insights/cost-vs-quality-tradeoff-framework-for-agent-models/)

## Arquivos alterados

| Área | Arquivos |
|---|---|
| Interface | `nexus2/web/index.html`, `nexus2/web/style.css`, `nexus2/web/app.js` |
| Execuções e equipes | `nexus2/agents.py`, `nexus2/teams.py`, `nexus2/workspace.py`, `nexus2/core.py` |
| API, chat e catálogo | `nexus2/server.py`, `nexus2/app.py`, `nexus2/gateway.py`, `nexus2/finance.py` |
| Instalação e recuperação | `install.py`, `nexus2/__init__.py`, `.gitignore` |
| Testes e fixture | `tests/test_core.py`, `tests/test_nexus.py`, `tests/frontend.mjs`, `tests/frontend_bridge.py`, `tests/fixtures_core/snake/` |
| Documentação e evidências | `README.md`, `docs/ARQUITETURA.md`, `docs/REFERENCIAS.md`, `docs/NEXUS-CORE.md`, `docs/benchmark-core.json` |
