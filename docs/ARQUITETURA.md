# Arquitetura do NEXUS 2.0

O NEXUS é um monólito modular de usuário único. A interface web, a API, a descoberta de modelos e a fila de agentes rodam no mesmo processo. O servidor escuta em `127.0.0.1` e a aplicação usa um SQLite em modo WAL.

```mermaid
flowchart LR
    UI[Workspace web] --> API[API local e SSE]
    API --> CHAT[Chat e memória]
    API --> AG[Coordenador e fila de agentes]
    API --> PC[Cadastro e descoberta]
    CHAT --> RT[Roteador]
    AG --> RT
    AG --> TO[Ferramentas do projeto]
    PC --> GW[Gateway]
    RT --> GW
    GW --> AI[Provedores e runtimes locais]
    PC --> DB[(SQLite)]
    CHAT --> DB
    AG --> DB
    TO --> DB
```

## Módulos

| Arquivo | Responsabilidade |
|---|---|
| `nexus2/core.py` | Schema e migrações, transações, configuração, cofre, validação e cancelamento |
| `nexus2/gateway.py` | Adaptadores, descoberta e cache de metadados, autenticação, pool HTTP, protocolos de streaming e despacho |
| `nexus2/finance.py` | Normalização de evidências de custo, classificação efetiva e política financeira compartilhada |
| `nexus2/router.py` | Seleção e ordenação, saúde observada, fallback, retry limitado e filtragem de credenciais |
| `nexus2/app.py` | Orquestração dos serviços, sessões de chat, histórico, deduplicação e contexto |
| `nexus2/agents.py` | Perfis, coordenador, grafo acíclico, filas, paralelismo, checkpoints e eventos de ferramenta |
| `nexus2/teams.py` | Cadastro independente de equipes, rotas e responsabilidades por integrante, associações e revisões |
| `nexus2/workspace.py` | Projetos, arquivos versionados por revisão, permissões, notas, seleção de memória e exportação |
| `nexus2/server.py` | HTTP local, proteção de origem, endpoints e SSE |
| `nexus2/maintenance.py` | Bloqueio de instância, backup criptografado e restauração |

## Escolhas

- **Python e SQLite.** A biblioteca padrão oferece TLS, HTTP, filas de threads, testes e persistência transacional. FastAPI com um cliente assíncrono e Node.js com uma SPA compilada seriam alternativas extensíveis. Os limites desta instalação local cabem em um único processo Python e em HTML, CSS e JavaScript nativos, sem build. A criptografia usa uma biblioteca especializada.
- **I/O concorrente com limites.** O servidor usa até 40 conexões simultâneas. A descoberta usa até três threads. O roteador admite até 16 inferências concorrentes e o chat até 12 gerações. Uma fila persistida admite até 24 execuções em espera, pausadas ou ativas. O escalonador coordena tarefas independentes com grupos de trabalho de 1 a 8 tarefas.
- **Descoberta com procedência.** O catálogo preserva IDs durante falhas de descoberta, marca ausências após uma listagem válida e guarda fonte e data da verificação de custo. A revisão do provedor impede que uma atualização anterior publique dados após uma troca de credencial. O ciclo em segundo plano atualiza metadados e compartilha o cache da tabela de preços da Groq entre cadastros.
- **Uma decisão financeira.** O catálogo, o roteador e o despacho usam `finance.decision`. A classificação efetiva usa a declaração da conta ou a evidência automática. O despacho reavalia a decisão com o estado persistido e verifica a validade da evidência antes de chamar o provedor. Franquias comprovadas com limite de requisições e garantia de custo zero usam reserva transacional. Chamadas já enviadas podem continuar no provedor após cancelamento local.
- **Lixeira e integridade.** Conversas, perfis e projetos têm exclusão reversível. Arquivar uma conversa é um estado independente. A exclusão permanente usa chaves estrangeiras com cascata para mensagens, execuções, eventos, arquivos e memória associados. A exclusão de projeto cancela suas execuções. Equipes são independentes, com associações opcionais a projetos. Execuções preservam os perfis históricos usados. Se um perfil de uma equipe for excluído, a interface mantém o integrante visível para recuperação ou substituição.
- **Roteamento.** No automático, custo, compatibilidade com ferramentas, contexto estimado, falhas, latência e sucessos observados participam da seleção. O usuário pode limitar a escolha a um provedor. No manual, a API envia o ID pedido e mostra o ID retornado pelo fornecedor. Aliases resolvidos pelo próprio fornecedor aparecem no histórico. A recuperação respeita `Retry-After`, pausa destinos com falhas repetidas, permite até três destinos automáticos e limita o retry na mesma rota aos casos conservadores. Uma resposta parcial encerra o fallback daquela geração.
- **Memória seletiva.** O histórico fica no projeto, com paginação no chat. Cada prompt leva uma janela curta de mensagens recentes e até três notas relevantes por correspondência textual. Agentes recebem a solicitação, a tarefa e os resultados resumidos pelo limite de caracteres das dependências diretas. O projeto mantém seus artefatos e todas as tarefas concluídas.
- **Execução de equipes.** O modo automático valida até oito subtarefas e cinco níveis de dependência, tenta reparar o plano uma vez e admite planejamento local quando necessário. Os modos sequencial, paralelo e híbrido montam a sequência, os nós independentes ou as fases de colaboração a partir da equipe salva. A API também aceita um grafo explícito. A execução copia os perfis e as rotas. Os resultados circulam por checkpoints. Uma tarefa usa até quatro rodadas de ferramentas, com até quatro chamadas por rodada. A delegação acrescenta até duas subtarefas por tarefa em até dois níveis, com deduplicação e proteção contra ciclos. Os novos nós e as dependências são registrados na mesma transação.
- **Recuperação.** Tarefas independentes continuam em caso de falha e as dependentes recebem o motivo do bloqueio. Pausar suspende o despacho das próximas tarefas e deixa as chamadas em curso concluírem seus checkpoints. Cancelar sinaliza as chamadas ativas. Após reiniciar, chamadas que estavam em curso ficam interrompidas para retomada explícita. Retomar preserva as tarefas concluídas e repete as necessárias. Arquivos já escritos permanecem no projeto. Chamadas já enviadas podem continuar no fornecedor.
- **Arquivos.** O projeto mantém arquivos de texto em SQLite, com exportação ZIP e revisão para atualizações concorrentes. Os agentes podem ler, criar, editar conforme permissões, validar sintaxe Python/JSON e salvar notas. Cada chamada autorizada registra um evento com estado e metadados operacionais.

## Limites da versão

O produto tem escopo local de usuário único. A aplicação disponibiliza chat textual, Markdown com um subconjunto de recursos e anexos de texto. Imagem de entrada, áudio, embeddings operacionais e editor binário ficam fora deste escopo. Algumas capacidades podem aparecer no catálogo para indicar o que os modelos anunciam.

O motor admite delegação e compartilhamento pelo DAG. Agentes trocam contexto por resultados estruturados entre dependências. Conversas livres entre agentes, execução interativa de shell, pesquisa on-line, navegador, Git, GitHub, MCP e runtimes arbitrários de código ainda estão pendentes. A ferramenta `test_project` verifica sintaxe e relata seu modo de operação. A suíte comprova a execução de um artefato gerado por um fornecedor simulado fora do processo dos agentes.

Contadores de tokens vêm do fornecedor quando presentes. A análise de ajuste de contexto usa estimativa em bytes. A qualidade é representada por sucessos observados, sem avaliação semântica automática. Cotas são observadas pelos erros e por `Retry-After`, conforme a API. Capacidade, custo de conta, cotas e latência externa devem ser validados com o provedor escolhido.

A migração de schema 3 para 4 preserva as credenciais, conversas, projetos, perfis e evidências financeiras. As equipes legadas dos projetos passam a aparecer como equipes cadastradas e associadas. A instalação conserva o release anterior para rollback com uma restauração do backup pré-migração. [Procedimento e evidências](NEXUS-CORE.md)
