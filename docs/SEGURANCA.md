# Segurança e dependências

## Controles implementados

| Área | Controle | Evidência |
|---|---|---|
| Cofre | Credenciais cifradas com Fernet e chave separada dos dados. Em Linux, a chave e o SQLite usam modo 0600 e a nova pasta de dados usa 0700. O Windows herda as permissões do diretório do usuário | Testes de leitura do cofre, persistência e restauração |
| Credenciais nos prompts | Chaves de API são adicionadas no transporte de destino. A filtragem dos valores registrados no cofre protege prompts, resultados, arquivos, notas e fragmentos SSE que contenham a chave completa | Testes de chave dividida em dois fragmentos e ciphertext no SQLite |
| Sessão web | Escuta exclusiva em loopback, validação de `Host`, `Origin`, `Sec-Fetch-Site` e token local para a API. Respostas têm CSP, proibição de frames e de acesso de outra origem | Testes de origem, sessão e cabeçalhos |
| Provedor remoto | HTTPS público, validação TLS e conexão ao IP obtido na validação DNS. Redirecionamentos são tratados como erro da API. Endpoints, corpos e tamanho do stream são limitados | Testes de validação, propagação HTTP, DNS, timeout e protocolo |
| Isolamento | Todos os arquivos pertencem a um projeto no SQLite. Caminhos relativos são validados. Nomes de credenciais e caminhos reservados são rejeitados. O ZIP contém somente arquivos do projeto | Testes de path traversal, conflito de revisões, projeto diferente e exportação |
| Ferramentas | Uma chamada exige permissão na interseção entre o perfil e o projeto. As ferramentas leem, criam, atualizam por revisão, validam sintaxe, salvam notas ou solicitam uma subtarefa da equipe. O editor e as ferramentas não executam os arquivos | Testes de autorização, validação e criação de artefato |
| Dados não confiáveis | Instruções de sistema definem arquivos, memória e resultados como dados externos. O renderizador cria elementos DOM com texto literal, interpreta um subconjunto de Markdown e aceita links HTTP/HTTPS | Teste DOM com conteúdo HTML literal e teste de permissões |
| Backup | SQLite consistente, senha derivada com scrypt, AES-GCM autenticado e restauração em destino novo. A validação inclui integridade e abertura de credenciais. Arquivos de backup são criados com permissões restritas em Linux | Testes de backup, senha incorreta e restauração |

A fronteira de confiança é a conta local do sistema operacional. O cofre reduz a exposição da base separada da chave. Um processo com acesso à pasta de dados pode obter ambos. Conversas e artefatos ficam em SQLite sem criptografia integral. O armazenamento do sistema operacional, as permissões do diretório e o backup criptografado fazem parte da operação.

A autorização local controla ferramentas e envio de inferência. Ela não garante a interpretação de instruções naturais pelo modelo. Credenciais conhecidas são filtradas por correspondência literal. Segredos arbitrários, credenciais de outras aplicações e transformações ofuscadas permanecem fora dessa filtragem. Conteúdo autorizado para uso com modelos remotos fica sujeito ao serviço selecionado. A classificação de runtimes locais está detalhada na [matriz financeira](PROVEDORES.md).

## Inventário de runtime

| Componente | Versão ou faixa | Licença | Finalidade |
|---|---|---|---|
| CPython | 3.11–3.14, verificado em 3.14.10 | PSF-2.0 | Runtime, TCP/HTTP, TLS do sistema, concorrência, ZIP e testes |
| SQLite | Distribuição do Python, verificada em 3.55.0 | Domínio público | Persistência e snapshots |
| cryptography | 51.0.1 | Apache-2.0 OR BSD-3-Clause | Fernet, scrypt e AES-GCM |
| cffi | 2.1.1 | MIT-0 | Dependência transitiva de cryptography para CPython |
| pycparser | 3.12 | BSD-3-Clause | Dependência transitiva de cffi |
| JavaScript e CSS | Nativos no navegador | Código do NEXUS | Interface e consumo de SSE |

Os avisos publicados de cryptography, cffi e pycparser foram consultados durante a revisão. A versão fixada de cryptography incorpora correções posteriores aos avisos sobre versões até 50.0.0 consultados no changelog e em GHSA. As versões foram conferidas na instalação isolada. Este registro comprova revisão manual dos avisos consultados e não inclui um scanner contínuo de vulnerabilidades para CPython, SQLite, OpenSSL e a distribuição do sistema. [Changelog cryptography](https://cryptography.io/en/stable/changelog/) · [GHSA cryptography](https://github.com/pyca/cryptography/security/advisories) · [GHSA cffi](https://github.com/python-cffi/cffi/security/advisories) · [GHSA pycparser](https://github.com/eliben/pycparser/security/advisories)

`jsdom 26.1.0` e Playwright são ferramentas externas dos testes opcionais. O instalador utiliza pip ou uv para preparar o ambiente virtual. Nenhum pacote npm é usado em produção. As fontes consultadas e as licenças estão no [inventário de referências](REFERENCIAS.md).
