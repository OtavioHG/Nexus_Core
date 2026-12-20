import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import {createRequire} from "node:module";
import {readFile} from "node:fs/promises";
import readline from "node:readline";

const root = new URL("..",import.meta.url);
const require = createRequire(import.meta.url);
const origin = "http://localhost";
const runtime = process.argv.includes("--browser") ? "browser" : "dom";
const backendArgs = ["-m","tests.frontend_bridge"];
if (runtime === "browser") backendArgs.push("--serve");
const processBackend = spawn(process.env.PYTHON || "python",backendArgs,
  {cwd:root,stdio:["pipe","pipe","inherit"]});
const output = readline.createInterface({input:processBackend.stdout});
const pending = new Map();
let requestId = 0;
let resolveServer, rejectServer;
const serverReady = runtime === "browser" ? new Promise((resolve,reject) => {
  resolveServer = resolve;
  rejectServer = reject;
}) : null;
output.on("line",line => {
  const answer = JSON.parse(line);
  if (answer.origin) { resolveServer(answer.origin); return; }
  pending.get(answer.id)?.resolve(answer);
  pending.delete(answer.id);
});
processBackend.on("exit",code => {
  if (rejectServer) rejectServer(new Error("Backend de navegador encerrado: " + code));
  for (const item of pending.values()) item.reject(new Error("Backend de testes encerrado: " + code));
});

function backend(url, init = {}) {
  const address = new URL(url,origin);
  assert.equal(address.origin,origin);
  const id = ++requestId;
  return new Promise((resolve,reject) => {
    pending.set(id,{resolve,reject});
    processBackend.stdin.write(JSON.stringify({id,method:init.method || "GET",
      path:address.pathname+address.search,headers:init.headers || {},body:init.body ? JSON.parse(init.body) : undefined}) + "\n");
  });
}
async function until(predicate, description) {
  for (let count = 0; count < 170; count++) {
    if (await predicate()) return;
    await new Promise(resolve => setTimeout(resolve,20));
  }
  throw new Error("Tempo excedido: " + description);
}

async function domSuite() {
  const {JSDOM} = require(process.env.NEXUS_JSDOM || "jsdom");
  const shell = (await backend("/"));
  assert.equal(shell.status,200);
  const dom = new JSDOM(Buffer.from(shell.body,"base64").toString("utf8"),{url:origin,runScripts:"outside-only",pretendToBeVisual:true});
  const w = dom.window;
  const document = w.document;
  const $ = selector => document.querySelector(selector);
  const change = (control,value) => {
    control.value = value;
    control.dispatchEvent(new w.Event("change",{bubbles:true}));
  };
  const click = selector => $(selector).click();
  const axe = process.env.NEXUS_AXE && require(process.env.NEXUS_AXE);
  if (axe) w.eval(axe.source);
  async function accessibility(view) {
    if (!axe) return;
    const result = await w.axe.run(document,{runOnly:{type:"rule",values:[
      "aria-valid-attr","aria-valid-attr-value","aria-prohibited-attr","button-name","link-name","label",
      "document-title","html-has-lang","landmark-one-main","select-name"
    ]}});
    assert.equal(result.violations.length,0,view + " " + JSON.stringify(result.violations.map(item => [item.id,item.nodes.map(node => node.target)])));
  }
  try {
    w.fetch = async (url,init) => {
      const result = await backend(url,init);
      return new Response(Buffer.from(result.body,"base64"),{status:result.status,headers:result.headers});
    };
    w.matchMedia = query => ({matches:query.includes("color-scheme"),addEventListener(){}});
    w.confirm = () => true;
    w.TextDecoder = TextDecoder;
    w.URLSearchParams = URLSearchParams;
    w.eval(await readFile(new URL("../nexus2/web/app.js",import.meta.url),"utf8"));
    await until(() => {
      if ($("#connection").dataset.online === "false") throw new Error($("#main").textContent);
      return !!$(".core-hero");
    },"abertura do NEXUS Home");
    assert.equal($("#connection").textContent,"NEXUS conectado");
    await accessibility("Home");
    click("#menu");
    assert.equal($("#menu").getAttribute("aria-expanded"),"false");
    assert.ok(document.body.classList.contains("sidebar-collapsed"));
    click("#menu");
    assert.equal($("#menu").getAttribute("aria-expanded"),"true");
    click('a[href="#providers"][data-page]');
    await until(() => !!$('input[aria-label="Chave de API"]'),"cadastro de provedor");
    $('input[aria-label="Chave de API"]').value = "fixture-ui-credential-1234";
    document.querySelector('input[aria-label="Bloquear possíveis cobranças"]').click();
    click("form button[type=submit]");
    await until(() => $("#provider-models")?.textContent.includes("Rota gratuita"),"catálogo exibido");
    assert.match($("#provider-models").textContent,/Bloqueio de cobrança/);
    const byText = (text, root = document) => [...root.querySelectorAll("button")].find(button => button.textContent.trim() === text);
    const paid = [...document.querySelectorAll(".model-entry")].find(item => item.textContent.includes("Rota paga"));
    byText("Editar classificação de custo",paid).click();
    await until(() => !!$("dialog"),"editor de custo");
    change($('dialog select[aria-label="Classificação de custo"]'),"free");
    assert.match($("dialog").textContent,/provedor ainda pode cobrar/);
    click('dialog button[type=submit]');
    await until(() => !($("dialog")) && $("#provider-models").textContent.includes("Gratuito manual"),"classificação manual persistida");
    click("#new-chat");
    await until(() => !!$("#prompt"),"volta ao chat");
    change($('select[aria-label="Modo de seleção"]'),"manual");
    change($('select[aria-label="Provedor"]'),"openrouter");
    await until(() => $('select[aria-label="Modelo"]').options.length > 1,"seletor de modelos");
    change($('select[aria-label="Modelo"]'),"test/free:free");
    $("#prompt").value = "Olá pela interface";
    click("#send");
    await until(() => $(".message.assistant code")?.textContent.includes("print"),"resposta Markdown");
    assert.ok($(".message.assistant strong"));
    assert.equal($(".message.assistant script"),null);
    assert.equal(w.nexusUnsafe,undefined);
    assert.ok($(".syntax-string"));
    assert.ok(byText("Copiar código"));
    await accessibility("Chat");
    assert.match($(".message.assistant table").textContent,/Rota.*Ativa/);
    assert.match($(".message.assistant .message-head").textContent,/openrouter \/ test\/free:free/);
    await until(() => $("#history").textContent.includes("Olá pela interface"),"histórico atualizado");
    byText("Renomear",$("#chat-actions")).click();
    $('dialog input[aria-label="Título"]').value = "Conversa editada";
    click('dialog button[type=submit]');
    await until(() => !($("dialog")) && $("#chat-title").textContent === "Conversa editada","conversa renomeada");
    byText("Editar mensagem",$(".message.user")).click();
    $('dialog textarea').value = "Mensagem editada";
    click('dialog button[type=submit]');
    await until(() => $(".message.user .message-body").textContent === "Mensagem editada","mensagem editada");
    byText("Mover para a lixeira",$("#chat-actions")).click();
    await until(() => !$("#history").textContent.includes("Conversa editada"),"conversa na lixeira");
    click('a[href="#trash"][data-page]');
    await until(() => !!byText("Restaurar"),"conversa recuperável");
    byText("Restaurar").click();
    await until(() => $("#history").textContent.includes("Conversa editada"),"conversa recuperada");
    click('a[href="#agents"][data-page]');
    await until(() => !!byText("Montar equipe"),"tela do Agents Studio");
    byText("Agentes").click();
    await until(() => !!$('input[aria-label="Nome do agente"]'),"editor de agentes");
    change($('select[aria-label="Perfil inicial"]'),"architect");
    $('input[aria-label="Nome do agente"]').value = "Arquiteta de interface";
    byText("Salvar agente").click();
    await until(() => !!byText("Duplicar agente"),"agente salvo");
    $('input[aria-label="Especialização"]').value = "Arquitetura Python";
    byText("Salvar agente").click();
    await until(() => $(".plain-list")?.textContent.includes("Arquitetura Python"),"perfil editado");
    byText("Equipes").click();
    await until(() => !!byText("Montar equipe"),"equipes");
    byText("Montar equipe").click();
    $('input[aria-label="Nome da equipe"]').value = "Equipe de interface";
    change($('select[aria-label="Estratégia de colaboração"]'),"parallel");
    const add = $('select[aria-label="Agente para adicionar"]');
    change(add,[...add.options].find(item => item.textContent === "Arquiteta de interface").value);
    byText("Adicionar integrante").click();
    const architect = [...document.querySelectorAll("fieldset")].find(item => item.textContent.includes("Arquiteta de interface"));
    change($('select[aria-label="Rota de Arquiteta de interface"]',architect),"manual");
    change($('select[aria-label="Provedor"]',architect),"openrouter");
    await until(() => $('select[aria-label="Modelo"]',architect).options.length > 1,"rota por integrante");
    change($('select[aria-label="Modelo"]',architect),"test/free:free");
    byText("Salvar equipe").click();
    await until(() => !!byText("Editar equipe"),"composição de equipe salva");
    await accessibility("Agents Studio");
    assert.match($("#main").textContent,/OpenRouter \/ test\/free:free/);
    byText("Editar equipe").click();
    $('input[aria-label="Nome da equipe"]').value = "Equipe revisada";
    byText("Salvar equipe").click();
    await until(() => !!byText("Editar equipe") && $("#main").textContent.includes("Equipe revisada"),"equipe editada");
    $('textarea[placeholder^="Ex.: Crie"]').value = "Crie uma aplicação em Python";
    byText("Executar equipe").click();
    await until(() => $("#main h1")?.textContent === "Execution Center" && !!byText("Exportar resultados"),"central de execução");
    await until(() => $(".execution-detail").textContent.includes("Resultado consolidado"),"resultado consolidado");
    await accessibility("Execution Center");
    const task = $(".task-detail");
    task.open = true;
    assert.match(task.textContent,/Preferencial.*Utilizado/s);
    byText("Consultar diagnóstico",task).click();
    await until(() => !!$(".diagnostic-json"),"diagnóstico individual");
    assert.match($(".diagnostic-json").textContent,/"calls"/);
    byText("Fechar",$("dialog[aria-label='Diagnóstico da tarefa']")).click();
    click('a[href="#models"][data-page]');
    await until(() => $( "#main h1")?.textContent === "Biblioteca de modelos" && $(".model-entry"),"biblioteca de modelos");
    assert.match($("#main").textContent,/Testado em/);
    document.dispatchEvent(new w.KeyboardEvent("keydown",{key:"k",ctrlKey:true,bubbles:true}));
    await until(() => !!$(".command-palette"),"paleta de comandos");
    byText("Fechar",$(".command-palette")).click();
    click('a[href="#projects"][data-page]');
    await until(() => !!byText("Novo projeto"),"tela de projetos");
    byText("Novo projeto").click();
    $('input[aria-label="Nome do projeto"]').value = "App de exemplo";
    click("dialog button[type=submit]");
    await until(() => $("#project-select").selectedOptions[0]?.textContent === "App de exemplo","projeto criado");
    await until(() => !!byText("Arquivos") && !!byText("Equipes"),"abas do projeto");
    byText("Arquivos").click();
    await until(() => !!$('input[aria-label="Caminho relativo"]'),"editor de arquivos");
    $('input[aria-label="Caminho relativo"]').value = "main.py";
    $('textarea[aria-label="Conteúdo do arquivo"]').value = "print('NEXUS')";
    byText("Salvar arquivo").click();
    await until(() => $("#main").textContent.includes("main.py"),"arquivo persistido");
    byText("Equipes").click();
    await until(() => !!$('select[aria-label="Equipe para associar"]'),"associação de equipe");
    const team = $('select[aria-label="Equipe para associar"]');
    change(team,[...team.options].find(item => item.textContent === "Equipe revisada").value);
    byText("Associar equipe").click();
    await until(() => $("#main .project-team")?.textContent.includes("Equipe revisada"),"equipe vinculada");
    click('a[href="#settings"][data-page]');
    await until(() => $('select[aria-label="Aparência"]'),"tela de configurações");
    change($('select[aria-label="Aparência"]'),"light");
    $('input[aria-label="Orçamento por execução"]').value = "9000";
    click("#main form button[type=submit]");
    await until(() => document.documentElement.dataset.theme === "light","tema persistido");
    const settings = JSON.parse(Buffer.from((await backend("/api/settings",{
      headers:{"X-Nexus-Session":"fixture-session"}
    })).body,"base64"));
    assert.equal(settings.adaptive.run_budget,9000);
    console.log("PASS · Home, chat SSE, Markdown, finanças, lixeira, Agents Studio, execução, catálogo, projetos e tema no DOM");
    if (axe) console.log("PASS · regras de nomes acessíveis, rótulos, ARIA e landmarks no axe-core");

  } finally { w.close(); }
}

async function browserSuite() {
  const browserOrigin = await serverReady;
  const {chromium} = require(process.env.NEXUS_PLAYWRIGHT || "playwright");
  const shell = await fetch(browserOrigin);
  assert.equal(shell.status,200);
  assert.match(shell.headers.get("content-type"), /^text\/html\b/);
  await shell.text();
  const browser = await chromium.launch({headless:true});
  try {
    const page = await browser.newPage({viewport:{width:1280,height:820}});
    page.on("requestfailed", request => console.error("Browser request failed:", request.url(), request.failure()?.errorText));
    page.on("download", download => console.error("Unexpected browser download:", download.url()));
    await page.goto(browserOrigin,{waitUntil:"commit"});
    await page.getByRole("heading",{name:/Conecte modelos/}).waitFor();
    await page.getByRole("navigation").getByRole("link",{name:"Provedores",exact:true}).click();
    await page.getByLabel("Chave de API").fill("fixture-browser-api-credential");
    await page.getByLabel("Bloquear possíveis cobranças").check();
    await page.getByRole("button",{name:"Salvar e descobrir"}).click();
    await page.getByText("Rota gratuita",{exact:true}).first().waitFor();
    const paid = page.locator(".model-entry").filter({has:page.getByText("Rota paga",{exact:true})});
    await paid.getByRole("button",{name:"Editar classificação de custo"}).click();
    await page.getByRole("dialog").getByLabel("Classificação de custo").selectOption("free");
    await page.getByText("O Strict Free exige evidência de custo zero.", {exact:false}).waitFor();
    await page.getByRole("dialog").getByRole("button",{name:"Salvar"}).click();
    await paid.getByText("Gratuito manual",{exact:true}).waitFor();
    await paid.getByText("A classificação manual diverge",{exact:false}).waitFor();
    await paid.getByRole("button",{name:"Ocultar modelo"}).click();
    await paid.waitFor({state:"hidden"});
    await page.getByLabel("Visibilidade do catálogo").selectOption("hidden");
    await paid.getByRole("button",{name:"Restaurar modelo"}).click();
    await paid.waitFor({state:"hidden"});
    await page.getByRole("button",{name:"Nova conversa"}).click();
    await page.getByRole("textbox",{name:"Mensagem"}).fill("Validação no Chromium");
    await page.getByRole("button",{name:"Enviar"}).click();
    await page.getByText("Olá da suíte.",{exact:true}).waitFor();
    assert.equal(await page.locator(".message.assistant script").count(),0);
    await page.setViewportSize({width:390,height:760});
    await page.getByRole("button",{name:"Alternar navegação"}).click();
    await page.getByRole("link",{name:"Projetos"}).click();
    await page.getByRole("heading",{name:"Projetos",exact:true}).waitFor();
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth),true);
    if (process.env.NEXUS_SCREENSHOT) await page.screenshot({path:process.env.NEXUS_SCREENSHOT});
    console.log("PASS · fluxo no Chromium e navegação em viewport móvel");
  } finally { await browser.close(); }
}

try {
  if (runtime === "browser") await browserSuite();
  else await domSuite();
} finally {
  processBackend.stdin.end();
  output.close();
}
