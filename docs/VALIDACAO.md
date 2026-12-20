# Validação da atualização financeira e de dados

Executada em Linux x86-64, CPython 3.14.10 e SQLite 3.55.0. A suíte Python exercitou o handler HTTP, o parser SSE, o gateway, o roteador, o escalonador e o SQLite reais. Os provedores usados nesses testes devolveram respostas controladas. A suíte de interface usou os arquivos reais em JSDOM ligados ao handler HTTP da aplicação por um processo de testes.

## Critérios financeiros

| Critérios solicitados | Resultado observado |
|---|---|
| 1–6. Gratuito, pago e desconhecido com as duas políticas | Passou. Com o bloqueio ativo, as chamadas pagas e desconhecidas não chegam ao transporte. Desativá-lo permite as três categorias. |
| 7–9. Gratuito manual, pago manual e retorno ao automático | Passou. A declaração altera o custo efetivo e preserva a evidência automática. |
| 10–12. Reinício, descoberta e isolamento | Passou. A declaração sobrevive à reabertura e à descoberta. Trocar de chave ou provedor não transfere a declaração. Recolocar a chave anterior recupera seu escopo. |
| 13–15. Agentes paralelos, roteamento automático e seleção manual | Passou. Dois agentes declarados gratuitos chegaram à barreira em paralelo. Alterar uma declaração afeta a próxima tarefa. O automático priorizou uma rota gratuita e o manual enviou o ID selecionado. |
| 16. Esgotamento da franquia | Passou com evidência simulada de franquia com proteção do provedor. Quatro tentativas simultâneas disputaram duas chamadas disponíveis. Duas chegaram ao transporte e duas foram bloqueadas. Desativar a política permitiu nova chamada. |
| 17. Alterações de preço | Passou. Atualizar o catálogo alterou a classificação automática e sinalizou a divergência com a declaração preservada. |
| 18–19. Integrações e incompatibilidade técnica | Passou com respostas simuladas, incluindo Groq, NVIDIA, OpenRouter, Anthropic, Gemini e modelos locais. Transcrição e bloqueio de cobrança produziram códigos distintos. |
| 20. Consultas redundantes | Passou. Três inferências consecutivas não adicionaram leituras remotas de catálogo ou faturamento. Dois refreshes usaram uma leitura da tabela pública Groq. |
| 21–22. Migração e alteração imediata de política | Passou. Bases v1 e v2 conservaram projetos, preferências, histórico e política. A alteração do bloqueio foi aplicada na próxima chamada sem reinício. |

O diagnóstico da causa original encontrou duas suposições incorretas. A regra admitia apenas rotas gratuitas específicas do OpenRouter e rotas locais reconhecidas. A descoberta também atribuía franquia a todo modelo Groq apenas pelo nome do provedor. A política atual decide pelo custo efetivo e pela opção de cada provedor.

## Dados e regressões

- Conversas e mensagens foram editadas, excluídas, arquivadas, restauradas e limpas em lote. A lixeira e o histórico persistiram após reabrir a base. Exclusão permanente removeu mensagens e registros de requisições associados.
- Perfis foram duplicados, enviados à lixeira, restaurados e excluídos permanentemente. A exclusão de um projeto cancelou suas execuções ativas e permitiu que outro projeto concluísse suas tarefas. A exclusão de tarefas e execuções preservou as referências válidas e impediu retomar um grafo alterado.
- Arquivos foram renomeados e conferidos no ZIP completo. A revisão desatualizada impediu a exclusão de um arquivo alterado. Testes de remoção, restauração e expurgo de projetos confirmaram que arquivos homônimos em outros projetos permanecem acessíveis.
- A suíte de regressão cobriu streaming SSE, Markdown e sanitização, autorização HTTP, cancelamento, checkpoint, delegação, privacidade dos modelos locais, ferramentas, cofre, backup, restauração e atualização do instalador em prefixo temporário.
- A cópia criptografada do banco real passou pela migração para schema 3, com `PRAGMA quick_check` igual a `ok` e zero resultados em `PRAGMA foreign_key_check`. A base original permaneceu intacta.

## APIs externas e navegador

**Groq e NVIDIA**. A homologação externa anterior ficou bloqueada por DNS. Nenhuma inferência foi enviada.

**Chromium**. A tentativa local foi interrompida na inicialização do navegador por restrições a operações de socket. A alternativa conectada não encontrou uma instalação utilizável de Chrome. O JSDOM passou no fluxo de bloqueio, edição de custo, chat SSE, edição de mensagem, renomeação, restauração, navegação, projeto e tema. Layout e renderização visual em navegador completo continuam pendentes.

## Reproduzir

```bash
python -m unittest -v
node --check nexus2/web/app.js
NEXUS_JSDOM=/caminho/do/jsdom node tests/frontend.mjs
NEXUS_PLAYWRIGHT=/caminho/do/playwright node tests/frontend.mjs --browser
python -m tests.benchmark --samples 100
python -m tests.live --provider groq
python -m tests.live --provider nvidia
```

`tests.live` usa `GROQ_API_KEY`, `NVIDIA_API_KEY`, `NVIDIA_NIM_API_KEY` ou `OPENROUTER_API_KEY` conforme o provedor. A execução padrão consulta apenas metadados. A opção `--infer` é explícita e seleciona apenas entradas elegíveis sob a política ativa, sem classificações manuais. Credenciais devem permanecer fora de logs, exemplos e relatórios.

O ensaio com 100 amostras e provedor simulado registrou catálogo p95 de 1,87 ms, geração SSE p95 de 12,40 ms e 130,8 gerações por segundo com oito clientes. O ensaio mede o handler em memória, SQLite e a execução local. O [benchmark anterior](benchmark.json) permanece como linha de base.

## Limitações

- Groq e NVIDIA não expõem, nas listagens usadas, saldo, plano e cobertura de uma chamada específica. Preço público e limite técnico não comprovam custo zero para a chave. O adaptador só autoriza franquia automaticamente quando possui evidência atual da cobertura e garantia de custo zero. O teste de esgotamento usa evidência simulada.
- O escopo de conta usa uma identidade derivada da chave e do endpoint no cofre. Uma chave nova da mesma organização tem um escopo novo quando o provedor não expõe um identificador de conta utilizável.
- O coordenador interno pode ser configurado ou duplicado. O motor depende desse perfil para planejar e consolidar execuções. A exportação completa é um ZIP legível. A recuperação integral da instância usa o backup criptografado.
- Operações de arquivo atingem apenas registros de projeto no SQLite. A exclusão permanente no aplicativo não remove cópias que já existam em backups, exportações ou serviços externos.

## Arquivos modificados

| Parte | Arquivos |
|---|---|
| Backend | `nexus2/core.py`, `nexus2/finance.py`, `nexus2/gateway.py`, `nexus2/router.py`, `nexus2/app.py`, `nexus2/agents.py`, `nexus2/workspace.py`, `nexus2/server.py`, `nexus2/maintenance.py` |
| Interface | `nexus2/web/app.js`, `nexus2/web/index.html`, `nexus2/web/style.css` |
| Testes | `tests/test_finance_data.py`, `tests/test_nexus.py`, `tests/frontend.mjs`, `tests/live.py` |
| Documentação | `README.md`, `docs/ARQUITETURA.md`, `docs/PROVEDORES.md`, `docs/VALIDACAO.md` |
