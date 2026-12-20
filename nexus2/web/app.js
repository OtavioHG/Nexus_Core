const $ = (selector, root = document) => root.querySelector(selector);
const main = $("#main");
const labels = {home:"Início",chat:"Chat",agents:"Agents Studio",execution:"Execution Center",projects:"Projetos",
  models:"Biblioteca de modelos",providers:"Provedores",apikeys:"API & Chaves",settings:"Configurações",trash:"Lixeira",history:"Conversas"};
const costs = {free:"Gratuito confirmado", free_tier:"Franquia gratuita", paid:"Pago", variable:"Custo variável", unknown:"Custo desconhecido", local:"Local"};
const costOptions = [["automatic","Automático"],["free","Gratuito"],["paid","Pago"],["unknown","Desconhecido"]];
const effectiveCost = model => model.manual_cost === "free" ? "Gratuito manual" : costs[model.effective_cost];
const states = {queued:"Na fila",running:"Executando",recovering:"Em recuperação",done:"Concluído",completed:"Concluído",
  recovered:"Recuperado",partially_completed:"Parcialmente concluído",pending:"Aguardando",interrupted:"Interrompido",
  failed:"Falhou",cancelled:"Cancelado",blocked:"Dependência com falha",paused:"Pausado",active:"Ativa",revoked:"Revogada",expired:"Expirada"};
const strategies = {auto:"Automática",sequential:"Sequencial",parallel:"Paralela",hybrid:"Híbrida"};
const capabilities = {chat:"Chat",tools:"Ferramentas",json:"JSON",image:"Visão",audio:"Áudio",embedding:"Embeddings",reasoning:"Raciocínio",coding:"Programação",decision:"Decisões estruturadas"};
const initialRoute = {mode:"auto", provider:"", model:""};
const state = {project:"personal", chat:null, session:"", page:"chat", version:0, route:{...initialRoute},
  active:null, runs:null, providers:[], settings:{}, attachments:[], archived:false, timer:null, historyVersion:0};
let noticeTimer;

function node(tag, attrs = {}, ...children) {
  const element = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) {
    if (value == null) continue;
    if (name === "class") element.className = value;
    else if (name.startsWith("on")) element.addEventListener(name.slice(2), value);
    else if (["checked","disabled","selected","value","hidden"].includes(name)) element[name] = value;
    else element.setAttribute(name, value);
  }
  for (const child of children.flat(Infinity)) {
    if (child != null && child !== false) element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return element;
}

const icons = {
  network:"M6 5.5 18 18.5M6 18.5 18 5.5M6 5.5v13m12-13v13M4.5 3h3v4h-3zM16.5 3h3v4h-3zM4.5 17h3v4h-3zM16.5 17h3v4h-3z",
  home:"M3 10.5 12 3l9 7.5V21h-6v-7H9v7H3z",chat:"M21 11a8 8 0 0 1-8 8H4l2-4a8 8 0 1 1 15-4Z",plus:"M12 5v14M5 12h14",
  agents:"M4 5h5v5H4zM15 14h5v5h-5zM15 5h5v5h-5zM9 7.5h6M7 10v6.5h8",
  execution:"M3 12h4l3-7 4 14 3-7h4",folder:"M3 7h7l2 2h9v11H3zM3 7V5h8l2 3",
  library:"M4 4h4v16H4zM10 4h4v16h-4zM16 5l3-1 4 15-3 1z",
  plug:"M8 3v6m8-6v6M5 9h14v2a7 7 0 0 1-7 7m-7-9v2a7 7 0 0 0 7 7v4",
  settings:"m10 3-1 3-3 1-3 4 2 2v4l4 3 3-1 3 1 4-3v-4l2-2-3-4-3-1-1-3zM15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0Z",
  trash:"M4 6h16M9 6V3h6v3M6 6l1 15h10l1-15m-8 4v7m4-7v7",
  panel:"M3 5h18v14H3zM9 5v14",search:"M16 10a6 6 0 1 1-12 0 6 6 0 0 1 12 0Zm-2 5 5 5",
  arrow:"M5 12h14m-5-5 5 5-5 5",code:"m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18",
  check:"m5 12 4 4 10-10",edit:"m4 16 12-12 4 4L8 20H4zM14 6l4 4",
  key:"M14.5 9.5a4.5 4.5 0 1 1-3.2 7.7L9 19.5H6v-3l2.3-2.3a4.5 4.5 0 0 1 6.2-4.7Zm1.5.5h.01",
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns,"svg");
  const shape = document.createElementNS(ns,"path");
  for (const [key,value] of Object.entries({viewBox:"0 0 24 24",fill:"none",stroke:"currentColor",
    "stroke-width":"1.65","stroke-linejoin":"round","stroke-linecap":"round","aria-hidden":"true",class:"glyph"})) svg.setAttribute(key,value);
  shape.setAttribute("d",icons[name] || icons.network);
  svg.append(shape);
  return svg;
}
function badge(key, caption = states[key]) {
  return node("span",{class:"state-badge","data-state":key},caption || key);
}
function link(label, target, style = "secondary", glyph = null) {
  return node("a",{class:"button " + style,href:"#" + target},glyph && icon(glyph),label);
}
function empty(text, action = null) {
  return node("div",{class:"empty-state"},node("p",{class:"muted"},text),action);
}
function download(value, name, type = "application/json") {
  const url = URL.createObjectURL(new Blob([value],{type}));
  node("a",{href:url,download:name}).click();
  setTimeout(() => URL.revokeObjectURL(url),1000);
}
async function copy(text) {
  if (navigator.clipboard) await navigator.clipboard.writeText(text);
  else {
    const area = node("textarea",{class:"sr-only",value:text});
    document.body.append(area);
    area.select();
    const success = document.execCommand?.("copy");
    area.remove();
    if (!success) throw new Error("O navegador não liberou o acesso à área de transferência.");
  }
  notify("Copiado.");
}

function button(label, action, klass = "secondary") {
  return node("button", {type:"button", class:"button "+klass, onclick:action}, label);
}
function operation(label, action, confirmation, klass = "secondary") {
  return button(label, async event => {
    const control = event.currentTarget;
    if (control.dataset.pending || confirmation && !confirm(confirmation)) return;
    control.dataset.pending = "true";
    try { await action(); } catch (error) { report(error); }
    finally { delete control.dataset.pending; }
  }, klass);
}
function select(items, value, label) {
  const element = node("select", {"aria-label":label});
  for (const [key, text] of items) element.append(node("option", {value:key}, text));
  element.value = value;
  if (element.selectedIndex < 0) element.selectedIndex = 0;
  return element;
}
function input(label, attrs = {}) {
  return node("input", {"aria-label":label, ...attrs});
}
function label(name, control) { return node("label", {}, name, control); }
function checkbox(text, checked, value = "") {
  const control = input(text, {type:"checkbox", checked, value});
  return [node("label", {class:"switch"}, control, text), control];
}
function card(title, ...children) {
  return node("section", {class:"card"}, node("h2", {}, title), ...children);
}
function page(title, subtitle, ...children) {
  return node("section", {class:"page"},
    node("div", {class:"page-head"}, node("div", {}, node("h1", {}, title), subtitle && node("p", {}, subtitle))),
    ...children);
}
function form(submit, ...children) {
  return node("form", {class:"form", onsubmit:event => {
    event.preventDefault();
    const buttons = [...event.currentTarget.querySelectorAll("button[type=submit]")];
    buttons.forEach(control => control.disabled = true);
    Promise.resolve().then(submit).catch(report).finally(() => buttons.forEach(control => control.disabled = false));
  }}, ...children);
}
function submit(label) { return node("button", {class:"button primary", type:"submit"}, label); }
function editDialog(title, control, save, ...content) {
  const heading = id();
  const dialog = node("dialog",{"aria-labelledby":heading,class:"editor-dialog"});
  const error = node("p",{class:"error fine",role:"alert",hidden:true});
  const close = () => typeof dialog.close === "function" ? dialog.close() : dialog.remove();
  dialog.append(node("h2",{id:heading},title),...content,
    form(async () => {
      error.hidden = true;
      try { await save(control.value); close(); }
      catch (failure) { error.textContent = failure.message; error.hidden = false; }
    },control,error,
      node("div",{class:"actions"},submit("Salvar"),button("Cancelar",close))));
  dialog.addEventListener("close",() => dialog.remove(),{once:true});
  document.body.append(dialog);
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open","");
  control.focus();
  return dialog;
}
function report(error) { notify(error?.message || String(error), true); }
function notify(message, error = false) {
  const element = $("#notice");
  element.hidden = false;
  element.textContent = message;
  element.classList.toggle("error", error);
  clearTimeout(noticeTimer);
  noticeTimer = setTimeout(() => element.hidden = true, error ? 8500 : 4500);
}
function id() {
  if (globalThis.crypto?.randomUUID) return crypto.randomUUID().replaceAll("-", "");
  return Date.now().toString(36) + Math.random().toString(36).slice(2);
}
const path = (project = state.project, suffix = "") => "/projects/" + encodeURIComponent(project) + suffix;
const modelPath = (provider, model) => "/providers/" + encodeURIComponent(provider) + "/models/" + encodeURIComponent(model);

async function request(endpoint, body, signal) {
  const headers = state.session ? {"X-Nexus-Session":state.session} : {};
  const init = {headers, signal};
  if (body !== undefined) {
    init.method = "POST";
    headers["Content-Type"] = "application/json";
    init.body = JSON.stringify(body);
  }
  const reply = await fetch("/api" + endpoint, init);
  if (!reply.ok) {
    const data = await reply.json().catch(() => ({}));
    throw Object.assign(new Error(data.error?.message || "Falha HTTP " + reply.status), data.error);
  }
  return reply;
}
async function api(endpoint, body, signal) {
  return (await request(endpoint, body, signal)).json();
}

function go(name) {
  if (location.hash === "#" + name) render().catch(report);
  else location.hash = name;
}
function current(version) { return version === state.version; }
function periodic(version, update, delay = 1200) {
  clearTimeout(state.timer);
  const tick = async () => {
    if (!current(version)) return;
    try { await update(); } catch (error) { if (current(version)) report(error); }
    if (current(version)) state.timer = setTimeout(tick, delay);
  };
  state.timer = setTimeout(tick, delay);
}

function formatInline(text) {
  const fragment = document.createDocumentFragment();
  const pattern = /(`[^`\n]+`|\*\*[^*\n]+\*\*|\[[^\]\n]+\]\(https?:\/\/[^\s)]+\))/g;
  let cursor = 0;
  for (const match of text.matchAll(pattern)) {
    fragment.append(text.slice(cursor, match.index));
    const token = match[0];
    if (token.startsWith("`")) fragment.append(node("code", {}, token.slice(1,-1)));
    else if (token.startsWith("**")) fragment.append(node("strong", {}, token.slice(2,-2)));
    else {
      const end = token.indexOf("](");
      fragment.append(node("a", {href:token.slice(end + 2,-1), target:"_blank", rel:"noopener noreferrer"}, token.slice(1,end)));
    }
    cursor = match.index + token.length;
  }
  fragment.append(text.slice(cursor));
  return fragment;
}

function codeBlock(text, language) {
  const code = node("code");
  const supports = /^(?:python|py|javascript|js|typescript|ts|json|bash|sh|css|sql|html|xml)$/i.test(language);
  if (supports && text.length < 45000) {
    const pattern = /("(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'|#[^\n]*|\/\/[^\n]*|\b\d+(?:\.\d+)?\b|\b(?:def|class|let|const|var|function|import|from|as|await|async|return|yield|if|else|elif|for|while|in|not|and|or|with|raise|try|except|finally|new|export|true|false|null|True|False|None|SELECT|FROM|WHERE)\b)/g;
    let cursor = 0;
    for (const match of text.matchAll(pattern)) {
      const value = match[0];
      const type = value.startsWith("//") || value.startsWith("#") ? "comment" :
        /^["']/.test(value) ? "string" : /^\d/.test(value) ? "number" : "keyword";
      code.append(text.slice(cursor,match.index),node("span",{class:"syntax-" + type},value));
      cursor = match.index + value.length;
    }
    code.append(text.slice(cursor));
  } else code.textContent = text;
  return node("div",{class:"code-frame"},node("div",{class:"code-bar"},node("span",{},language || "Código"),
    operation("Copiar código",() => copy(text),null,"subtle")),node("pre",{},code));
}

function markdown(target, text) {
  target.classList.add("markdown");
  target.replaceChildren();
  let code = null, language = "", list = null, paragraph = [];
  const flush = () => {
    if (paragraph.length) target.append(node("p",{},formatInline(paragraph.join("\n"))));
    paragraph = [];
  };
  const lines = text.split(/\r?\n/);
  const cells = line => line.trim().replace(/^\||\|$/g,"").split("|").map(item => item.trim());
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^\s{0,3}```/.test(line)) {
      flush(); list = null;
      if (code) {
        target.append(codeBlock(code.join("\n"),language));
        code = null;
      } else {
        code = [];
        language = line.trim().slice(3).trim().slice(0,30).replace(/[^\w+#.-]/g,"");
      }
    } else if (code) code.push(line);
    else if (line.includes("|") && /^\s*\|?\s*:?-{3,}/.test(lines[i + 1] || "") &&
        cells(lines[i + 1]).every(item => /^:?-{3,}:?$/.test(item))) {
      flush(); list = null;
      const header = cells(line).slice(0,20);
      const heading = node("tr",{},header.map(item => node("th",{scope:"col"},formatInline(item))));
      const body = node("tbody");
      i++;
      while (lines[i + 1]?.includes("|") && lines[i + 1].trim() && !lines[i + 1].trim().startsWith("```")) {
        const content = cells(lines[++i]);
        body.append(node("tr",{},header.map((_,j) => node("td",{},formatInline(content[j] || "")))));
      }
      target.append(node("div",{class:"table-frame",tabindex:"0",role:"region","aria-label":"Tabela"},
        node("table",{},node("thead",{},heading),body)));
    } else if (/^#{1,6} /.test(line)) {
      flush(); list = null;
      target.append(node(line.startsWith("###") ? "h3" : "h2",{},formatInline(line.replace(/^#+ /,""))));
    } else if (/^(?:[-*] |\d+\. )/.test(line)) {
      flush();
      const tag = /^\d/.test(line) ? "ol" : "ul";
      if (!list || list.localName !== tag) {
        list = node(tag);
        target.append(list);
      }
      list.append(node("li",{},formatInline(line.replace(/^(?:[-*]|\d+\.) /,""))));
    } else {
      list = null;
      if (line.startsWith("> ")) {
        flush();
        target.append(node("blockquote",{},formatInline(line.slice(2))));
      } else if (line.trim()) paragraph.push(line);
      else flush();
    }
  }
  flush();
  if (code) target.append(codeBlock(code.join("\n"),language));
}

async function refreshHistory() {
  const project = state.project, token = ++state.historyVersion;
  const chats = project ? await api(path(project, "/chats")) : [];
  if (project !== state.project || token !== state.historyVersion) return;
  $("#history").replaceChildren(...chats.map(chat => node("button", {
    type:"button", "aria-current":String(chat.id === state.chat), title:chat.title,
    onclick:() => openChat(chat.id)
  }, chat.title)));
}

async function projectsDropdown() {
  const projects = await api("/projects");
  if (!projects.some(item => item.id === state.project)) state.project = projects[0]?.id || "";
  $("#project-select").replaceChildren(...projects.map(item => node("option", {value:item.id}, item.label)));
  $("#project-select").value = state.project;
  $("#project-select").disabled = $("#new-chat").disabled = !state.project;
  state.projects = projects;
  return projects;
}
function openChat(chat) {
  state.chat = chat;
  state.archived = false;
  state.attachments = [];
  go("chat");
}
async function editCost(provider, model, changed) {
  const endpoint = modelPath(provider,model);
  const row = await api(endpoint);
  const control = select(costOptions,row.manual_cost || "automatic","Classificação de custo");
  const note = node("p",{class:"fine",hidden:control.value !== "free"},
    "A classificação manual fica registrada no catálogo. O provedor ainda pode cobrar. O Strict Free exige evidência de custo zero.");
  control.onchange = () => note.hidden = control.value !== "free";
  const dialog = editDialog("Editar classificação de custo",control,async cost => {
    const saved = await api(endpoint,{cost,revision:row.cost_revision});
    await changed?.(saved);
  },node("p",{},row.label),node("p",{class:"fine"},row.id + " · Automático — " + costs[row.automatic_cost]),note);
  return dialog;
}
function costAction(action, changed) {
  return action?.type === "edit_cost" && operation("Editar classificação de custo",
    () => editCost(action.provider,action.model,changed),null,"subtle");
}
const costModeOptions = [
  ["strict_free", "Modo 1 — Gratuito Estrito"],
  ["controlled", "Modo 2 — Controlado"],
  ["free", "Modo 3 — Livre"],
];
const costModeDescriptions = {
  strict_free: "Permite somente rotas com custo zero comprovado (local, gratuito verificado ou franquia garantida). Bloqueia custos desconhecidos e modelos pagos globalmente.",
  controlled: "Desativa a exigência global de custo zero comprovado. Respeita as permissões individuais de cada chave e exige autorização explícita para consumo de créditos, modelos pagos e custos desconhecidos.",
  free: "Remove a restrição global de custo zero e permite modelos pagos, gratuitos e de custo desconhecido conforme as autorizações configuradas, preservando limites financeiros e restrições individuais.",
};
function diagnosticBox(diagnostic, open = false) {
  if (!diagnostic) return null;
  const rows = [
    ["Provedor", diagnostic.provider],
    ["Modelo", diagnostic.model],
    ["Rota", diagnostic.route],
    ["Política responsável", diagnostic.policy],
    ["Permissão ausente", diagnostic.missing_permission],
    ["Origem da configuração", diagnostic.config_origin],
    ["Motivo específico", diagnostic.reason],
    ["Como resolver", diagnostic.resolution],
  ].filter(([, value]) => value);
  if (!rows.length) return null;
  const list = node("dl", {class:"diagnostic-grid"}, rows.flatMap(([term, value]) => [node("dt", {}, term), node("dd", {}, value)]));
  return node("details", {class:"diagnostic-box", open: open ? "" : null},
    node("summary", {}, "Diagnóstico do bloqueio (" + (diagnostic.policy || "Política") + ")"),
    list,
    node("div", {class:"actions"},
      link("Abrir política de custos", "settings", "subtle"),
      link("Abrir provedores", "providers", "subtle")));
}
function providersIn(selectControl, items, title) {
  selectControl.replaceChildren(node("option", {value:""}, title),
    ...items.map(item => node("option", {value:item.id}, item.label + (item.enabled ? "" : " · desativado"))));
}

function routeControls(container, selected, onChange, {fixedMode = false} = {}) {
  const route = {...selected};
  const mode = select([["auto","Automático"],["manual","Manual"]], route.mode, "Modo de seleção");
  mode.hidden = fixedMode;
  const prov = select([], "", "Provedor");
  const models = select([], "", "Modelo");
  const search = input("Buscar modelo", {type:"text", placeholder:"Buscar modelo"});
  const availability = node("div",{class:"route-feedback fine","aria-live":"polite"});
  let attempt = 0, timer;
  let visibleModels = [];
  const describe = () => {
    const model = visibleModels.find(item => item.id === models.value);
    availability.replaceChildren();
    if (!model) {
      if (models.value) availability.append("Modelo sem metadados na conexão atual.",link("Abrir biblioteca","models","subtle"));
      return;
    }
    const updateModel = saved => {
      visibleModels = visibleModels.map(item => item.id === saved.id ? saved : item);
      return update();
    };
    availability.append(effectiveCost(model), model.caps.length ? " · " + model.caps.map(value => capabilities[value] || value).join(", ") : "",
      model.strict_free && model.eligibility === "ALLOWED_FREE" ? " · custo zero verificado" : "",
      model.tested ? " · inferência registrada em " + dateLabel(model.tested) : "",
      model.reason ? " · " + model.reason : "",
      ...[costAction(model.action,updateModel)].filter(Boolean),
      !model.allowed && model.diagnostic ? diagnosticBox(model.diagnostic) : null);
  };
  providersIn(prov, state.providers, "Qualquer provedor");
  prov.value = route.provider;
  if (prov.selectedIndex < 0) prov.selectedIndex = 0;
  const update = async () => {
    const sequence = ++attempt;
    const manual = mode.value === "manual";
    search.hidden = models.hidden = !manual;
    prov.options[0].text = manual ? "Selecione o provedor" : "Qualquer provedor";
    if (!manual || !prov.value) {
      visibleModels = [];
      availability.replaceChildren();
      if (manual && route.provider) availability.append("O provedor selecionado não está cadastrado.",
        link("Configurar provedores","providers","subtle"));
      models.replaceChildren(node("option", {value:""}, "Selecione o modelo"));
      if (!manual) {
        route.model = "";
        const params = new URLSearchParams({provider:prov.value,cap:"chat",availability:"allowed",
          purpose:"automatic",limit:"1"});
        const result = await api("/models?" + params);
        if (attempt === sequence) availability.textContent = result.total ?
          result.total + (result.total === 1 ? " rota elegível no catálogo" : " rotas elegíveis no catálogo") :
          "Nenhuma rota automática elegível no catálogo.";
      }
      return;
    }
    const provider = prov.value;
    const params = new URLSearchParams({provider,q:search.value});
    const result = await api("/models?" + params);
    if (attempt !== sequence) return;
    const items = result.items;
    if (route.model && !items.some(item => item.id === route.model) && route.provider === provider) {
      const selected = await api(modelPath(provider,route.model)).catch(() => null);
      if (attempt !== sequence) return;
      if (selected) items.push(selected);
    }
    visibleModels = items;
    models.replaceChildren(node("option", {value:""}, "Selecione o modelo"),
      ...items.map(item => node("option", {value:item.id, title:item.reason || effectiveCost(item)}, item.label +
        (item.reason_code === "capability" ? " · incompatível com chat" :
          item.reason_code === "billing_policy" ? " · bloqueio financeiro" : item.allowed ? "" : " · bloqueado"))));
    if (route.model && !items.some(item => item.id === route.model) && route.provider === provider) {
      models.append(node("option", {value:route.model}, route.model + " · não consta no catálogo"));
    }
    models.value = route.model;
    if (models.selectedIndex < 0) models.selectedIndex = 0;
    describe();
  };
  const sync = () => onChange({...route});
  mode.addEventListener("change", () => { route.mode = mode.value; sync(); update().catch(report); });
  prov.addEventListener("change", () => { route.provider = prov.value; route.model = ""; search.value = ""; sync(); update().catch(report); });
  models.addEventListener("change", () => { route.model = models.value; sync(); describe(); });
  models.addEventListener("focus", () => update().catch(report));
  search.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(() => update().catch(report), 220); });
  container.replaceChildren(mode, prov, search, models, availability);
  update().catch(report);
  return route;
}

function lineMessage(list, role, text, meta = {}) {
  const heading = node("div", {class:"message-head"}, role === "user" ? "Você" : "NEXUS");
  const body = node("div", {class:"message-body"});
  const box = node("article", {class:"message " + role}, heading, body);
  if (meta.attachments?.length) box.append(node("p", {class:"fine"}, "Anexos · " + meta.attachments.join(", ")));
  if (role === "assistant") {
    markdown(body, text);
    if (meta.provider) {
      const model = meta.model || meta.requested;
      heading.textContent = meta.provider + " / " + (model || "");
      if (meta.requested && meta.model && meta.model !== meta.requested) heading.textContent += " · solicitado " + meta.requested;
    }
    if (meta.status && meta.status !== "done") {
      box.append(node("p", {class:"fine error"}, meta.error?.message || states[meta.status]));
      const diag = diagnosticBox(meta.error?.diagnostic, true);
      if (diag) box.append(diag);
    }
    const action = costAction(meta.error?.action,render);
    if (action) box.append(action);
    if (["length","max_tokens"].includes(meta.finish_reason)) box.append(node("p",{class:"fine"},"A geração atingiu o limite de saída do modelo."));
    if (["content_filter","refusal"].includes(meta.finish_reason)) box.append(node("p",{class:"fine"},"O provedor restringiu parte da geração."));
  } else body.textContent = text;
  list.append(box);
  return {box, heading, body};
}
function scrollTimeline() {
  const timeline = $("#timeline");
  if (timeline) timeline.scrollTop = timeline.scrollHeight;
}

function toggleChat(busy) {
  const send = $("#send");
  if (!send) return;
  send.disabled = busy || state.archived;
  $("#prompt").disabled = busy || state.archived;
  $("#chat-cancel").hidden = !busy;
  $("#regenerate").disabled = busy || state.archived;
  $("#timeline").setAttribute("aria-busy", String(busy));
}
function attachChips() {
  const target = $("#attachment-list");
  if (!target) return;
  target.replaceChildren(...state.attachments.map(file => node("button", {
    type:"button", class:"chip", "aria-label":"Remover " + file,
    onclick:() => {state.attachments = state.attachments.filter(item => item !== file); attachChips();}
  }, file + " ×")));
}
async function addAttachments(files, project) {
  const remaining = 5 - state.attachments.length;
  if (files.length > remaining) notify("Selecione até cinco anexos de texto.", true);
  for (const file of [...files].slice(0,remaining)) {
    if (project !== state.project) return;
    if (file.size > 50000) {
      notify("O anexo excede 50 KB.", true);
      continue;
    }
    const contents = await file.text();
    if (contents.includes("\0")) {
      notify("Use um arquivo de texto.", true);
      continue;
    }
    const filename = file.name.normalize("NFKD").replace(/[^A-Za-z0-9._-]/g,"_").replace(/^\.+/,"").slice(-55) || "anexo.txt";
    const key = "anexos/" + id().slice(0,8) + "-" + filename.replace(/\.+$/,"");
    await api(path(project, "/files"), {path:key,content:contents});
    if (project === state.project) state.attachments.push(key);
    attachChips();
  }
}

async function readEvents(reply, callback) {
  const reader = reply.body.getReader(), decoder = new TextDecoder();
  let buffer = "", ended = false;
  try {
    while (true) {
      const {value,done} = await reader.read();
      if (done) break;
      buffer += decoder.decode(value,{stream:true});
      let end;
      while ((end = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0,end);
        buffer = buffer.slice(end+2);
        const lines = frame.split("\n");
        const event = lines.find(line => line.startsWith("event: "))?.slice(7);
        const body = lines.find(line => line.startsWith("data: "))?.slice(6);
        if (event && body) {
          callback(event,JSON.parse(body));
          ended ||= event === "done";
        }
      }
    }
    if (!ended) throw new Error("A conexão com o NEXUS foi interrompida. Confira o histórico.");
  } finally {
    reader.releaseLock();
  }
}

async function sendChat(regenerate = false) {
  if (state.active || state.archived) return;
  const prompt = $("#prompt");
  const text = prompt.value.trim();
  if (!text && !regenerate) return;
  const project = state.project, version = state.version;
  const work = {project, chat:state.chat, abort:new AbortController(), cancelled:false};
  state.active = work;
  toggleChat(true);
  let accepted = false;
  try {
    if (!work.chat) {
      work.chat = (await api(path(project,"/chats"),{})).id;
      if (project === state.project && current(version)) state.chat = work.chat;
    }
    if (work.cancelled) return;
    const endpoint = path(project,"/chats/" + work.chat + "/generate");
    const reply = await request(endpoint,{id:id(),text,regenerate,attachments:[...state.attachments],
      route:state.route,structured:$("#structured")?.checked || false},work.abort.signal);
    accepted = true;
    let stream = null, output = "", failure = false;
    if (current(version)) {
      prompt.value = "";
      $("#welcome").hidden = true;
      if (!regenerate) lineMessage($(".messages"),"user",text,{attachments:[...state.attachments]});
      state.attachments = [];
      attachChips();
      stream = lineMessage($(".messages"),"assistant","");
      stream.heading.textContent = "Gerando…";
    }
    await readEvents(reply,(event,data) => {
      if (event === "error") {
        failure = true;
        if (current(version)) notify(data.message,true);
      }
      if (!stream || !current(version)) return;
      if (event === "route") stream.heading.textContent = data.provider + " / " + data.requested;
      if (event === "delta") {
        stream.body.classList.remove("markdown");
        output += data.text;
        stream.body.textContent = output;
        scrollTimeline();
      }
      if (event === "done") {
        if (data.provider) stream.heading.textContent = data.provider + " / " + (data.model || data.requested);
        if (data.status !== "done" && !failure) stream.box.append(node("p",{class:"fine"},states[data.status]));
        markdown(stream.body,output);
      }
    });
  } catch (error) {
    if (error.name !== "AbortError") report(error);
  } finally {
    if (state.active === work) state.active = null;
    if (current(version)) {
      toggleChat(false);
      if (accepted || state.chat) await loadChat(version).catch(report);
      await refreshHistory().catch(report);
    } else if (state.page === "chat" && state.project === project && state.chat === work.chat) {
      await render().catch(report);
    }
  }
}

async function loadChat(version, before = null) {
  if (!state.chat) return;
  const endpoint = path(state.project,"/chats/" + state.chat);
  const chat = await api(endpoint + (before ? "?before=" + before : ""));
  if (!current(version)) return;
  const list = $(".messages"), timeline = $("#timeline");
  list.querySelector(".older")?.remove();
  const target = before ? node("div") : list;
  if (!before) list.replaceChildren();
  $("#chat-title").textContent = chat.title;
  $("#welcome").hidden = chat.messages.length > 0 || !!before;
  if (chat.older) target.append(node("button",{class:"button secondary older",type:"button",
    onclick:() => loadChat(version,chat.messages[0].id).catch(report)},"Carregar anteriores"));
  for (const message of chat.messages) {
    const {box} = lineMessage(target,message.role,message.content,message.meta);
    const messageEndpoint = endpoint + "/messages/" + message.id;
    box.append(node("div",{class:"actions message-actions"},
      button("Editar mensagem",() => editDialog("Editar mensagem",
        node("textarea",{value:message.content,rows:"6",required:"",maxlength:"24000","aria-label":"Texto da mensagem"}),
        async content => { await api(messageEndpoint,{content}); await loadChat(version); }),"subtle"),
      operation("Excluir mensagem",async () => {
        await api(messageEndpoint,{action:"delete"});
        await loadChat(version);
      },"Excluir esta mensagem permanentemente?","subtle")));
  }
  if (before) {
    const old = timeline.scrollHeight;
    list.prepend(...target.children);
    timeline.scrollTop = timeline.scrollHeight - old;
  } else {
    state.archived = !!chat.archived;
    toggleChat(Boolean(state.active));
    $("#chat-actions").replaceChildren(...chatActions(chat,state.project,async removed => {
      if (removed) openChat(null);
      else await loadChat(version);
      await refreshHistory();
    }));
    $("#regenerate").hidden = !chat.messages.some(item => item.role === "user");
    scrollTimeline();
  }
}

function chatActions(chat, project, changed) {
  const endpoint = path(project,"/chats/" + chat.id);
  return [
    button("Renomear",() => editDialog("Renomear conversa",
      input("Título",{value:chat.title,required:"",maxlength:"100"}),async title => {
        await api(endpoint,{title});
        await changed(false);
      }),"subtle"),
    state.projects?.length > 1 ? button("Mover para projeto",() => editDialog("Mover conversa",
      select(state.projects.filter(item => item.id !== project).map(item => [item.id,item.label]),"","Projeto de destino"),
      async destination => {
        const moved = await api(endpoint,{action:"move",project:destination});
        state.project = destination;
        $("#project-select").value = destination;
        openChat(moved.id);
        await refreshHistory();
      }),"subtle") : null,
    operation(chat.archived ? "Restaurar do arquivo" : "Arquivar",async () => {
      await api(endpoint,{action:chat.archived ? "restore" : "archive"});
      await changed(false);
    },null,"subtle"),
    operation("Mover para a lixeira",async () => {
      await api(endpoint,{action:"delete"});
      await changed(true);
    },null,"subtle")
  ];
}

async function showHistory(version) {
  const project = state.project;
  const status = select([["active","Ativas"],["archived","Arquivadas"]],"active","Estado das conversas");
  const selected = new Set();
  const items = node("div",{class:"list"});
  let offset = 0, sequence = 0;
  const endpoint = path(project,"/chats");
  const bulk = operation("Excluir selecionadas",async () => {
    await api(endpoint,{action:"delete",ids:[...selected]});
    if (selected.has(state.chat)) state.chat = null;
    await sync();
  },"Mover as conversas selecionadas para a lixeira?");
  const previous = button("Anteriores",() => { offset = Math.max(offset-100,0); draw().catch(report); });
  const next = button("Próximas",() => { offset += 100; draw().catch(report); });
  async function sync() {
    selected.clear();
    if (current(version)) {
      await Promise.all([draw(),refreshHistory()]);
    }
  }
  async function draw() {
    const query = ++sequence;
    const rows = await api(endpoint + "?" + new URLSearchParams({archived:status.value === "archived" ? "1" : "0",offset}));
    if (!current(version) || query !== sequence) return;
    previous.disabled = !offset;
    next.disabled = rows.length < 100;
    bulk.disabled = selected.size === 0;
    items.replaceChildren(...rows.map(chat => {
      const control = input("Selecionar " + chat.title,{type:"checkbox",checked:selected.has(chat.id),
        onchange:() => {
          if (control.checked) selected.add(chat.id);
          else selected.delete(chat.id);
          bulk.disabled = selected.size === 0;
        }});
      return node("div",{class:"list-item management-row"},node("div",{class:"actions"},control,
        button(chat.title,() => openChat(chat.id),"subtle")),node("div",{class:"actions"},
        ...chatActions(chat,project,async removed => {
          if (removed && state.chat === chat.id) state.chat = null;
          await sync();
        })));
    }));
    if (!rows.length) items.append(node("p",{class:"fine"},"Nenhuma conversa nesta lista."));
  }
  status.onchange = () => { offset = 0; sync().catch(report); };
  const clear = operation("Limpar todo o histórico",async () => {
    await api(endpoint,{action:"clear"});
    state.chat = null;
    offset = 0;
    await sync();
  },"Mover todas as conversas deste projeto, inclusive as arquivadas, para a lixeira?");
  main.replaceChildren(page("Conversas","",card("Histórico",node("div",{class:"stack"},
    node("div",{class:"actions"},status,bulk,clear),items,node("div",{class:"actions"},previous,next)))));
  await draw();
}

function showChat(version) {
  main.replaceChildren($("#chat-template").content.cloneNode(true));
  $(".hero-mark",main)?.append(icon("network"));
  const msg = node("div",{class:"messages"});
  $("#timeline").append(msg);
  routeControls($("#chat-route"),state.route,route => state.route = route);
  $("#setup-link").hidden = state.providers.some(item => item.enabled && (item.has_key || ["local","ollama","lmstudio"].includes(item.kind)));
  $("#composer").addEventListener("submit",event => {event.preventDefault(); sendChat().catch(report);});
  $("#prompt").addEventListener("keydown",event => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) $("#composer").requestSubmit();
  });
  $("#regenerate").onclick = () => sendChat(true).catch(report);
  $("#chat-cancel").onclick = async () => {
    const active = state.active;
    if (!active) return;
    active.cancelled = true;
    try { if (active.chat) await api(path(active.project,"/chats/" + active.chat + "/cancel"),{}); }
    catch (error) { report(error); }
    finally { active.abort.abort(); }
  };
  $("#attach").addEventListener("change",event => {
    const control = event.target;
    addAttachments(control.files,state.project).catch(report).finally(() => { control.value = ""; });
  });
  $("#welcome").addEventListener("click",event => {
    const suggestion = event.target.closest("[data-suggestion]");
    if (suggestion) { $("#prompt").value = suggestion.dataset.suggestion; $("#prompt").focus(); }
  });
  toggleChat(Boolean(state.active));
  attachChips();
  return loadChat(version);
}

function apiPolicyFields(policy = {}) {
  const choices = [["","Não definido"],["yes","Sim"],["no","Não"]];
  const quota = [["","Desconhecido"],["yes","Sim"],["no","Não"]];
  const controls = [
    ["quota","A chave utiliza cotas?",select(quota,policy.quota || "","Uso de cotas")],
    ["credits","A chave utiliza créditos?",select(quota,policy.credits || "","Uso de créditos")],
    ["automatic","Permitir roteamento automático",select(choices,triValue(policy.automatic),"Roteamento automático")],
    ["probe","Permitir microtestes de disponibilidade",select(choices,triValue(policy.probe),"Microtestes")],
    ["free","Permitir modelos gratuitos",select(choices,triValue(policy.free),"Modelos gratuitos")],
    ["consume_credits","Permitir consumo de créditos",select(choices,triValue(policy.consume_credits),"Consumo de créditos")],
    ["paid","Permitir modelos pagos",select(choices,triValue(policy.paid),"Modelos pagos")],
    ["unknown_cost","Permitir rotas com custo desconhecido",select(choices,triValue(policy.unknown_cost),"Rotas com custo desconhecido")],
    ...[["daily","Chamadas por dia (UTC)"],["monthly","Chamadas por mês (UTC)"]].map(([key,text]) =>
      [key,text,input(text,{type:"number",min:"1",max:"100000000",value:policy[key] ?? ""})])
  ];
  return {
    panel:node("div",{class:"form-grid",tabindex:"-1"},controls.map(([,text,control]) => label(text,control))),
    read:() => Object.fromEntries(controls.filter(([, ,control]) => control.value).map(([key, ,control]) =>
      [key,["quota","credits"].includes(key) ? control.value : control.type === "number" ? Number(control.value) : control.value === "yes"]))
  };
}
function triValue(value) { return value === true ? "yes" : value === false ? "no" : ""; }
async function editModelPolicy(endpoint, changed) {
  const model = await api(endpoint);
  const policy = apiPolicyFields(model.api_policy);
  editDialog("Política de API do modelo",policy.panel,async () => {
    await api(endpoint,{action:"policy",revision:model.cost_revision,api_policy:policy.read()});
    await changed();
  },node("p",{class:"fine"},model.id));
}
const probeLabels = {available:"Disponível",unavailable:"Indisponível",quota_exhausted:"Cota esgotada",
  rate_limited:"Limite de requisições",invalid_authentication:"Autenticação inválida",model_missing:"Modelo inexistente",
  incompatible:"Modelo incompatível",temporary_error:"Erro temporário",unknown:"Estado desconhecido"};
function probeControl(endpoint) {
  const status = node("p",{class:"fine",role:"status"});
  const diagSlot = node("div");
  async function check(infer) {
    diagSlot.replaceChildren();
    try {
      const outcome = await api(endpoint + "/probe",{infer});
      status.textContent = [probeLabels[outcome.state] || outcome.state,outcome.cached ? "cache" : "",
        outcome.listed ? "identificador listado" : "",outcome.reason, dateLabel(outcome.checked)].filter(Boolean).join(" · ");
      if (outcome.diagnostic) diagSlot.append(diagnosticBox(outcome.diagnostic, true));
    } catch (error) {
      status.textContent = error.message;
      if (error.diagnostic) diagSlot.append(diagnosticBox(error.diagnostic, true));
    }
  }
  return node("details",{},node("summary",{},"Disponibilidade"),node("div",{class:"actions"},
    operation("Consultar metadados",() => check(false)),
    operation("Enviar microteste",() => check(true),"Enviar uma mensagem curta com a chave configurada? Pode consumir a cota ou os créditos autorizados.")),status,diagSlot);
}

async function showProviders(version) {
  const payload = await api("/providers");
  if (!current(version)) return;
  state.providers = payload.providers;
  const detail = node("div",{class:"stack"}), listing = node("div",{class:"list"});
  const effective = payload.effective_cost_policy;
  const policySubtitle = effective
    ? effective.mode_label + " · " + effective.summary
    : payload.strict_free
      ? "Strict Free ativo. A inferência exige evidência de custo zero para a credencial e o modelo."
      : "Conexões, credenciais e política de cobrança por integração.";
  const layout = node("div",{class:"columns"},node("div",{class:"stack"},
    card("Provedores cadastrados",listing),
    node("div",{class:"actions"},button("Adicionar provedor",() => edit(null)),link("Política de custos","settings","secondary"))),detail);
  main.replaceChildren(page("Provedores",policySubtitle,layout));
  let selected = state.providers[0]?.id || null;
  const drawList = rows => {
    listing.replaceChildren(...rows.map(provider => node("button",{type:"button",
      class:"list-item"+(provider.id === selected ? " selected" : ""),onclick:() => edit(provider)},
    node("span",{},provider.label,node("small",{},provider.refreshing ? "Descobrindo modelos…" :
      !provider.enabled ? "Desativado" : provider.status?.code === "catalog_ok" ? "Catálogo disponível" : provider.status?.message || "Aguardando teste")),
    node("span",{class:"chip"},provider.blocked ? "Proteção ativa" : "Cobrança permitida"))));
    if (!rows.length) listing.append(node("p",{class:"muted"},"Nenhum provedor cadastrado."));
  };

  function edit(provider) {
    selected = provider?.id || null;
    drawList(state.providers);
    const kind = select(Object.entries(payload.presets).map(([key,info]) => [key,info[0]]),provider?.kind || "openrouter","Tipo de provedor");
    kind.disabled = !!provider;
    const name = input("Nome",{value:provider?.label || "",maxlength:"80",placeholder:"Nome da integração"});
    const base = input("Endpoint",{value:provider?.base || "",placeholder:"https://seu-servidor/v1"});
    const key = input("Chave de API",{type:"password",autocomplete:"off",placeholder:provider?.has_key ? "•••••••• · Chave armazenada" : "Chave de API"});
    const [blocked, block] = checkbox("Bloquear possíveis cobranças",!!provider?.blocked);
    const [enabled, enabledField] = checkbox("Provedor ativo",provider ? !!provider.enabled : true);
    const billing = node("p",{class:"fine"});
    const policy = apiPolicyFields(provider?.api_policy);
    const status = node("p",{class:"fine",id:"provider-status",role:"status"},provider?.status?.message);
    const discovery = node("p",{class:"fine",id:"provider-discovery"},
      provider ? provider.model_count + " modelos · " + (provider.checked ? new Date(provider.checked * 1000).toLocaleString("pt-BR") : "Sincronização pendente") : null);
    const modelCard = node("div",{class:"stack"});
    const billingMessage = () => {
      billing.textContent = block.checked
        ? "Proteção individual ativa neste provedor: permite somente modelos gratuitos verificados, locais ou com franquia comprovada."
        : "Segue a Política de custos e consumo global e as permissões individuais definidas abaixo em 'Política da chave'.";
    };
    const update = () => {
      const info = payload.presets[kind.value];
      base.readOnly = !["compatible","local","ollama","lmstudio"].includes(kind.value);
      if (!provider) { base.value = info[1]; name.value = info[0]; }
      billingMessage();
    };
    kind.onchange = update;
    block.onchange = billingMessage;
    update();
    const saved = async () => {
      const integration = provider?.id || (state.providers.some(item => item.id === kind.value) ? kind.value + "-" + id().slice(0,8) : kind.value);
      const data = {kind:kind.value,label:name.value,base:base.value,blocked:block.checked,enabled:enabledField.checked,api_policy:policy.read()};
      if (key.value) data.secret = key.value.trim();
      await api("/providers/" + integration,data);
      key.value = "";
      notify("Provedor salvo.");
      state.providers = (await api("/providers")).providers;
      if (current(version)) edit(state.providers.find(item => item.id === integration));
    };
    const controls = node("div",{class:"actions"},submit(provider ? "Salvar alterações" : "Salvar e descobrir"));
    if (provider) {
      controls.append(button("Testar conexão",async () => {
        try { await api("/providers/" + provider.id + "/refresh",{}); status.textContent = "Descoberta agendada…"; }
        catch (error) { report(error); }
      }));
      if (provider.has_key) controls.append(button("Remover chave",async () => {
        if (!confirm("Remover a chave armazenada deste provedor?")) return;
        try {
          await api("/providers/" + provider.id,{secret:""});
          state.providers = (await api("/providers")).providers;
          if (current(version)) edit(state.providers.find(item => item.id === provider.id));
        } catch (error) { report(error); }
      },"subtle"));
      controls.append(operation("Excluir provedor",async () => {
        await api("/providers/" + provider.id,{action:"delete"});
        state.providers = (await api("/providers")).providers;
        if (current(version)) edit(state.providers[0] || null);
      },"Excluir permanentemente este provedor, sua chave e as classificações dos modelos?","subtle"));
    }
    detail.replaceChildren(card(provider ? provider.label : "Novo provedor",
      form(saved,label("Provedor",kind),label("Nome",name),label("Endpoint",base),label("Chave de API",key),
        blocked,billing,enabled,node("details",{},node("summary",{},"Política da chave"),policy.panel),controls),discovery,status),modelCard);
    if (provider) {
      const link = payload.presets[provider.kind]?.[2];
      if (link) detail.firstElementChild.append(node("p",{class:"fine"},node("a",{href:link,target:"_blank",rel:"noopener noreferrer"},"Documentação do provedor ↗")));
      modelsPanel(provider,modelCard,version).catch(report);
    }
  }
  edit(state.providers[0] || null);
  periodic(version,async () => {
    const items = (await api("/providers")).providers;
    if (!current(version)) return;
    state.providers = items;
    drawList(items);
    const active = items.find(item => item.id === selected);
    const status = $("#provider-status");
    const discovery = $("#provider-discovery");
    if (active && discovery) discovery.textContent = active.model_count + " modelos · " +
      (active.checked ? new Date(active.checked * 1000).toLocaleString("pt-BR") : "Sincronização pendente");
    if (active && status) status.textContent = active.refreshing ? "Consultando metadados…" : active.status?.message || "";
    if (active?.billing && status && !active.refreshing && active.verified) {
      const context = active.billing;
      if (context.is_free_tier !== undefined) status.append(context.is_free_tier ? " · Conta no plano gratuito" : " · Conta fora do plano gratuito");
      if (context.limit_remaining != null) status.append(" · Limite restante da chave (USD) " + context.limit_remaining);
    }
    if (active?.rate_limits && status) {
      const {requests,tokens,source} = active.rate_limits;
      const counts = [requests == null ? "" : requests + " requisições/dia",
        tokens == null ? "" : tokens + " tokens/min"].filter(Boolean);
      status.append(node("a",{href:source,target:"_blank",rel:"noopener noreferrer"},
        " · Limite técnico observado — restavam " + counts.join(", ")));
    }
    const marker = $("#provider-models");
    if (active?.checked && marker && marker.dataset.checked !== String(active.checked)) {
      marker.dataset.checked = active.checked;
      marker.dispatchEvent(new Event("refresh"));
    }
  });
}

async function modelsPanel(provider, target, version) {
  const global = !provider;
  const limit = global ? 40 : 150;
  const results = node("div",{class:"list",id:"provider-models","data-checked":String(provider?.checked)});
  const providerFilter = select([["","Todos os provedores"],...state.providers.map(item => [item.id,item.label])],
    provider?.id || "","Filtrar por provedor");
  const cap = select([["","Todas as capacidades"],...Object.entries(capabilities)],"","Filtrar por capacidade");
  const effective = select([["","Qualquer custo efetivo"],...Object.entries(costs)],"","Filtrar pelo custo efetivo");
  const manualFilter = select([["","Qualquer classificação manual"],...costOptions],"","Filtrar pela classificação manual");
  const availability = select([["","Qualquer disponibilidade"],["allowed","Elegíveis para chat"],["blocked","Indisponíveis para chat"]],"","Filtrar por disponibilidade");
  const tested = select([["","Qualquer teste"],["yes","Inferência bem-sucedida"],["no","Sem inferência registrada"]],"","Filtrar por teste");
  const search = input("Filtrar catálogo",{type:"search",placeholder:"Buscar nome ou identificador",value:global ? state.modelSearch || "" : ""});
  if (global) state.modelSearch = "";
  const visibility = select([["visible","Visíveis"],["hidden","Ocultos"],["all","Todos"]],"visible","Visibilidade do catálogo");
  let offset = 0, sequence = 0, total = 0, timer;
  const previous = button("Anterior",() => { offset = Math.max(0,offset-limit); refresh().catch(report); });
  const next = button("Próximos",() => { if (offset+limit < total) offset += limit; refresh().catch(report); });
  const info = node("p",{class:"fine",role:"status"});
  async function refresh() {
    const query = ++sequence;
    const rows = await api("/models?" + new URLSearchParams({provider:providerFilter.value,q:search.value,offset,limit,visibility:visibility.value,
      cap:cap.value,cost:effective.value,manual:manualFilter.value,availability:availability.value,tested:tested.value}));
    if (!current(version) || query !== sequence || !target.isConnected) return;
    if (offset && !rows.items.length) {
      offset = Math.max(0,offset-limit);
      return refresh();
    }
    total = rows.total;
    previous.disabled = offset === 0;
    next.disabled = offset + rows.items.length >= total;
    info.textContent = total ? (offset+1) + "–" + (offset+rows.items.length) + " de " + total : "Nenhum modelo encontrado.";
    results.replaceChildren(...rows.items.map(model => {
      const vendor = state.providers.find(item => item.id === model.provider);
      const details = model.cost_details;
      const price = Object.entries(details.developer_pricing || details.pricing || {});
      const endpoint = modelPath(model.provider,model.id);
      return node("div",{class:"list-item model-entry"},
        node("div",{},node("strong",{},model.label),node("small",{},model.id + " · " + (vendor?.label || model.provider)),
          node("small",{},[model.available ? "Catalogado e disponível" : "Indisponível no catálogo",model.hidden ? "Oculto" : "",
            vendor?.verified ? "Conexão verificada" : "Conexão não verificada",
            model.tested ? "Testado em " + dateLabel(model.tested) : "Sem teste de inferência",
            model.caps.map(key => capabilities[key] || key).join(", ") || "Sem capacidade de chat",model.context ? model.context.toLocaleString("pt-BR") + " tokens" : ""].filter(Boolean).join(" · ")),
          node("small",{}, "Automático — " + costs[model.automatic_cost] + (model.cost_stale ? " · evidência desatualizada" : ""),
            " · " + new Date(model.cost_checked*1000).toLocaleDateString("pt-BR"),
            model.cost_source.startsWith("https://") ? node("a",{href:model.cost_source,target:"_blank",rel:"noopener noreferrer"}," · Fonte ↗") : " · " + model.cost_source),
          model.manual_cost && node("small",{},"Manual — " + costOptions.find(([key]) => key === model.manual_cost)?.[1]),
          details.note && node("small",{},details.note),
          price.length ? node("small",{},price.map(([unit,value]) => unit + " USD " + value).join(" · ")) : null,
          model.cost_conflict && node("small",{class:"error"},"A classificação manual diverge da evidência oficial atual."),
          !model.allowed && node("small",{},model.reason),
          !model.allowed && model.diagnostic && diagnosticBox(model.diagnostic),
          probeControl(endpoint)),
        node("div",{class:"actions"},
          node("span",{class:"chip"},effectiveCost(model)),
          operation("Editar classificação de custo",() => editCost(model.provider,model.id,refresh),null,"subtle"),
          operation("Política de API",() => editModelPolicy(endpoint,refresh),null,"subtle"),
          operation(model.hidden ? "Restaurar modelo" : "Ocultar modelo",async () => {
            await api(endpoint,{action:model.hidden ? "restore" : "hide"});
            await refresh();
          },null,"subtle"),
          model.source === "manual" && operation("Excluir modelo",async () => {
            await api(endpoint,{action:"delete"});
            await refresh();
          },"Excluir permanentemente o cadastro manual deste modelo?","subtle")));
    }));
  }
  search.oninput = () => { clearTimeout(timer); offset = 0; timer = setTimeout(() => refresh().catch(report),220); };
  for (const control of [visibility,providerFilter,cap,effective,manualFilter,availability,tested]) {
    control.onchange = () => { offset = 0; refresh().catch(report); };
  }
  results.addEventListener("refresh",() => refresh().catch(report));
  const model = input("Identificador real do modelo",{required:"",maxlength:"240"});
  const context = input("Limite de contexto",{type:"number",min:"256",max:"100000000"});
  const cost = select(costOptions,"automatic","Custo informado");
  const capabilityFields = Object.entries(capabilities).map(([value,name]) => checkbox(name,value === "chat",value));
  const manual = !global && node("details",{},node("summary",{},"Cadastrar modelo manual"),
    form(async () => {
      await api("/providers/" + provider.id + "/models",{id:model.value,context:context.value ? Number(context.value) : null,
        cost:cost.value,caps:capabilityFields.map(([,control]) => control).filter(control => control.checked).map(control => control.value)});
      model.value = "";
      manual.open = false;
      await refresh();
    },label("Identificador real do modelo",model),label("Contexto máximo",context),label("Classificação informada",cost),
    node("div",{class:"check-grid"},capabilityFields.map(([wrap]) => wrap)),submit("Salvar modelo")));
  const filters = node("div",{class:"catalog-filters"},search,visibility,
    global && [providerFilter,cap,effective,manualFilter,availability,tested]);
  target.replaceChildren(card("Catálogo",node("div",{class:"stack"},filters,info,results,
    node("div",{class:"actions"},previous,next),manual || null)));
  await refresh();
}

async function showModels(version) {
  const providers = await api("/providers");
  if (!current(version)) return;
  state.providers = providers.providers;
  const content = node("div");
  main.replaceChildren(page("Biblioteca de modelos","Explore capacidades, evidências de custo e disponibilidade por credencial.",content));
  await modelsPanel(null,content,version);
}

function miniList(rows, render, message) {
  return rows.length ? node("div",{class:"plain-list"},rows.map(render)) : empty(message);
}

function rowLink(iconName, title, detail, onClick, tail = null) {
  return node("button",{class:"plain-row",type:"button",onclick:onClick},
    node("span",{class:"tile-icon"},icon(iconName)),
    node("span",{class:"row-text"},node("strong",{},title),detail && node("small",{},detail)),
    tail || node("span",{class:"row-arrow"},icon("arrow")));
}

function openProject(project, tab = "overview") {
  state.projectTab = tab;
  if (state.project !== project) {
    state.project = project;
    state.chat = null;
    state.archived = false;
    state.attachments = [];
    projectsDropdown().then(refreshHistory).catch(report);
  }
  go("projects");
}

function openRun(project, key) {
  state.runs = key;
  state.runProject = project;
  go("execution");
}

function openTeam(key) {
  state.team = key;
  state.studioTab = "teams";
  go("agents");
}

function orbitalArt() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 560 285");
  svg.setAttribute("aria-hidden","true");
  svg.classList.add("orbital-art");
  const points = [[276,143],[163,66],[394,79],[119,176],[418,194],[240,236],[339,32],[483,116],[350,253],[67,101],[518,224]];
  const joins = [[0,1],[0,2],[0,3],[0,4],[0,5],[0,6],[0,8],[1,3],[1,6],[1,9],[2,6],[2,4],[2,7],[3,5],[3,9],[4,7],[4,8],[4,10],[5,8],[7,10]];
  function shape(tag, attrs) {
    const item = document.createElementNS(svg.namespaceURI,tag);
    for (const [key,value] of Object.entries(attrs)) item.setAttribute(key,value);
    svg.append(item);
    return item;
  }
  for (const width of [49,85,127,168,206]) shape("ellipse",{cx:276,cy:143,rx:width,ry:width * .58,
    transform:"rotate(-16 276 143)",class:"orbit"});
  joins.forEach(([a,b],i) => shape("line",{x1:points[a][0],y1:points[a][1],x2:points[b][0],y2:points[b][1],
    class:i < 7 ? "edge primary-edge" : "edge"}));
  points.forEach(([cx,cy],i) => {
    shape("circle",{cx,cy,r:i === 0 ? 38 : i < 6 ? 12 : 6,class:"orbit-node " + (i % 3 === 0 ? "violet" : "")});
    shape("circle",{cx,cy,r:i === 0 ? 22 : i < 6 ? 3.5 : 2.6,class:"orbit-core " + (i % 3 === 0 ? "violet" : "")});
  });
  shape("path",{d:"M266 134h5v5h-5zm15 0h5v5h-5zm-15 15h5v5h-5zm15 0h5v5h-5zm-13-13 16 16m0-16-16 16",class:"orbit-symbol"});
  return svg;
}

async function showHome(version) {
  const [projects,teams,runs,models,providerInfo] = await Promise.all([
    api("/projects"),api("/teams"),api("/runs?active=1"),api("/models?availability=allowed&limit=1"),api("/providers")]);
  if (!current(version)) return;
  state.providers = providerInfo.providers;
  const connected = state.providers.filter(item => item.enabled && item.status?.code === "catalog_ok");
  const stat = (glyph, value, name, destination) => node("a",{class:"overview-stat",href:"#" + destination},
    node("span",{class:"tile-icon"},icon(glyph)),node("div",{},node("strong",{},value),node("span",{},name)),icon("arrow"));
  const hero = node("section",{class:"core-hero"},orbitalArt(),
    node("div",{class:"core-hero-copy"},node("p",{class:"eyebrow"},icon("network"),"NEXUS CORE"),
      node("h1",{},"Conecte modelos.",node("br"),node("span",{},"Coordene o trabalho.")),
      node("p",{},"Converse com um modelo ou reúna especialistas para entregar um projeto."),
      node("div",{class:"actions"},link("Abrir chat","chat","primary","chat"),link("Montar equipe","agents","secondary","agents"))));
  const group = (title, destination, content) => node("section",{class:"overview-panel"},
    node("div",{class:"section-heading"},node("h2",{},title),node("a",{class:"quiet-link",href:"#" + destination},"Ver todos",icon("arrow"))),content);
  const recents = node("div",{class:"overview-panels"},
    group("Projetos recentes","projects",miniList(projects.slice(-4).reverse(),project =>
      rowLink("folder",project.label,project.settings.remote ? "Inferência remota permitida" : "Inferência local",() => openProject(project.id)),
      "Crie um projeto para reunir conversas, arquivos e tarefas.")),
    group("Equipes recentes","agents",miniList(teams.slice(0,4),team =>
      rowLink("agents",team.label,team.members.length + " integrantes · " + strategies[team.strategy],() => openTeam(team.id)),
      "As equipes que você salvar aparecem aqui.")),
    group("Em andamento","execution",miniList(runs.slice(0,4),run =>
      rowLink("execution",run.prompt,run.team || run.project_label,() => openRun(run.project,run.id),badge(run.state)),
      "Nenhuma execução em andamento.")),
    group("Provedores conectados","providers",miniList(connected.slice(0,4),provider =>
      rowLink("plug",provider.label,provider.model_count + " modelos no catálogo",() => go("providers")),
      "Conecte um provedor para liberar Chat e Agents Studio.")));
  main.replaceChildren(node("div",{class:"page home-page"},hero,
    node("div",{class:"overview-grid"},stat("folder",projects.length,"Projetos","projects"),
      stat("agents",teams.length,"Equipes","agents"),stat("plug",connected.length,"Provedores conectados","providers"),
      stat("library",models.total,"Modelos elegíveis","models")),recents));
}

async function commandPalette() {
  const title = id();
  const dialog = node("dialog",{class:"editor-dialog command-palette","aria-labelledby":title});
  const search = input("Buscar no NEXUS",{type:"search",maxlength:"160",placeholder:"Buscar no NEXUS…"});
  const results = node("div",{class:"plain-list"});
  const close = () => typeof dialog.close === "function" ? dialog.close() : dialog.remove();
  let version = 0, timer;
  const launch = callback => () => { close(); callback(); };
  async function draw() {
    const stamp = ++version, q = search.value.trim().toLocaleLowerCase();
    const commands = Object.entries(labels).filter(([,label]) => label.toLocaleLowerCase().includes(q)).map(([key,label]) =>
      rowLink("arrow",label,"Navegação",launch(() => go(key))));
    if ("nova conversa".includes(q)) commands.unshift(rowLink("plus","Nova conversa",null,launch(() => openChat(null))));
    results.replaceChildren(...commands);
    if (!q) return;
    const [projects,teams,agents,models,chats,runs] = await Promise.all([
      api("/projects"), api("/teams"), api("/agents"), api("/models?limit=6&q=" + encodeURIComponent(q)),
      api("/search/chats?q=" + encodeURIComponent(q)), api("/runs")]);
    if (stamp !== version || !dialog.isConnected) return;
    const by = (list, title, get) => list.filter(item => title(item).toLocaleLowerCase().includes(q)).slice(0,6).map(get);
    results.append(
      ...by(projects,x => x.label,x => rowLink("folder",x.label,"Projeto",launch(() => openProject(x.id)))),
      ...by(teams,x => x.label,x => rowLink("agents",x.label,"Equipe",launch(() => openTeam(x.id)))),
      ...by(agents.profiles,x => x.label,x => rowLink("agents",x.label,"Agente",launch(() => {
        state.studioTab = "profiles"; state.profile = x.id; go("agents");
      }))),
      ...chats.slice(0,6).map(x => rowLink("chat",x.title,x.project_label + (x.archived ? " · Arquivada" : ""),launch(() => {
        state.project = x.project;
        state.chat = x.id;
        state.archived = !!x.archived;
        state.attachments = [];
        $("#project-select").value = x.project;
        refreshHistory().catch(report);
        go("chat");
      }))),
      ...by(runs,x => x.prompt,x => rowLink("execution",x.prompt,"Execução",launch(() => openRun(x.project,x.id)))),
      ...models.items.slice(0,6).map(x => rowLink("library",x.label,x.provider,launch(() => {state.modelSearch = x.id; go("models");}))));
    if (!results.childElementCount) results.append(empty("Nenhum resultado encontrado."));
  }
  search.oninput = () => { ++version; clearTimeout(timer); timer = setTimeout(() => draw().catch(report),170); };
  dialog.onkeydown = event => {
    const buttons = [...results.querySelectorAll("button")];
    const active = buttons.indexOf(document.activeElement);
    if (event.key === "Escape" && typeof dialog.close !== "function") close();
    if (!buttons.length) return;
    if (event.key === "Enter" && document.activeElement === search) buttons[0].click();
    else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const index = active + (event.key === "ArrowDown" ? 1 : -1);
      (buttons[index] || search).focus();
    }
  };
  dialog.append(node("div",{class:"section-heading"},node("h2",{id:title},"Buscar no NEXUS"),button("Fechar",close,"subtle")),search,results);
  document.body.append(dialog);
  dialog.addEventListener("close",() => { clearTimeout(timer); dialog.remove(); },{once:true});
  if (typeof dialog.showModal === "function") dialog.showModal();
  else dialog.setAttribute("open","");
  search.focus();
  await draw();
}

function routeName(route) {
  const provider = state.providers.find(item => item.id === route?.provider);
  if (route?.mode === "manual") return (provider?.label || route.provider) + " / " + route.model;
  return provider ? "Automático / " + provider.label : "Automático";
}

function verifyRoute(route, result) {
  if (route?.mode !== "manual") return;
  api(modelPath(route.provider,route.model)).then(model => {
    result.textContent = model.allowed ? "Elegível no catálogo" : model.reason;
    result.dataset.state = model.allowed ? "done" : "failed";
  }).catch(error => { result.textContent = error.message; result.dataset.state = "failed"; });
}

function memberLine(member, check = true) {
  const profile = member.profile;
  const route = member.route || profile?.route;
  const availability = badge(profile ? "queued" : "failed", profile ?
    route?.mode === "manual" ? (check ? "Verificando rota…" : "Rota manual") : "Roteamento automático" : "Perfil excluído");
  if (profile && check) verifyRoute(route,availability);
  return node("div",{class:"plain-row member-row"},
    node("span",{class:"tile-icon"},icon(profile?.avatar || "agents")),
    node("span",{class:"row-text"},node("strong",{},profile?.label || member.agent),
      node("small",{},profile?.specialization || member.agent),
      node("small",{},routeName(route)),
      member.responsibility && node("small",{},member.responsibility)),availability);
}

function studioTabs(active) {
  return node("div",{class:"tab-bar",role:"group","aria-label":"Área do Studio"},...[["teams","Equipes"],["profiles","Agentes"]].map(([key,text]) =>
    node("button",{type:"button","aria-pressed":String(active === key),onclick:() => {
      state.studioTab = key;
      render().catch(report);
    }},text)));
}

async function showAgents(version) {
  const [catalog,teams,projects] = await Promise.all([api("/agents"),api("/teams"),api("/projects")]);
  if (!current(version)) return;
  const active = state.studioTab || "teams";
  const title = page("Agents Studio","Configure agentes, monte equipes e escolha como elas colaboram.",studioTabs(active));
  main.replaceChildren(title);
  if (active === "profiles") {
    title.append(profileStudio(catalog,projects));
    return;
  }
  const team = teams.find(item => item.id === state.team) || teams[0];
  const panel = node("div",{class:"stack"});
  const uploader = input("Importar arquivo de equipe",{type:"file",accept:"application/json,.json",class:"sr-only"});
  uploader.onchange = async () => {
    try {
      const file = uploader.files[0];
      if (!file) return;
      if (file.size > 500000) throw new Error("O arquivo de equipe excede o limite de importação.");
      const parsed = JSON.parse(await file.text());
      if (!parsed || typeof parsed !== "object" || !parsed.team) throw new Error("Arquivo de equipe NEXUS inválido.");
      const saved = await api("/teams/import",parsed);
      notify("Equipe importada.");
      openTeam(saved.id);
    } catch (error) { report(error); }
    finally { uploader.value = ""; }
  };

  const sidebar = node("section",{class:"card studio-library"},node("div",{class:"section-heading"},node("h2",{},"Equipes"),
    node("span",{class:"fine"},teams.length)),
    node("div",{class:"actions"},button("Nova equipe",() => panel.replaceChildren(teamEditor(null,catalog,projects)),"primary"),
      button("Importar",() => uploader.click()),uploader),
    miniList(teams,item => rowLink("agents",item.label,item.members.length + " integrantes · " + strategies[item.strategy],
      () => openTeam(item.id),item.id === team?.id ? badge("queued","Selecionada") : null),"Nenhuma equipe salva."));
  title.append(node("div",{class:"studio-layout"},sidebar,panel));
  if (team) panel.append(teamDetails(team,panel,catalog,projects));
  else panel.append(node("section",{class:"studio-empty"},node("span",{class:"tile-icon"},icon("agents")),
    node("h2",{},"Monte sua primeira equipe"),
    node("p",{},"Escolha especialistas, configure o provedor e o modelo de cada integrante e salve a composição para reutilizá-la."),
    node("div",{class:"actions"},button("Montar equipe",() => panel.replaceChildren(teamEditor(null,catalog,projects)),"primary"),
      button("Usar modelo de desenvolvimento",() => panel.replaceChildren(teamEditor(null,catalog,projects,true))))));
}

function teamDetails(team, panel, catalog, projects) {
  const endpoint = "/teams/" + team.id;
  const initial = team.projects.includes(state.project) ? state.project : "";
  const project = select([["","Avulsa · área Pessoal"],...projects.map(item => [item.id,item.label])],initial,"Projeto da execução");
  const objective = node("textarea",{rows:"4",required:"",maxlength:"12000",placeholder:"Ex.: Crie um jogo da cobrinha em Python, com código, revisão e testes."});
  const association = select([["","Selecione um projeto"],...projects.map(item => [item.id,item.label])],"","Projeto para associar");
  const associations = node("div",{class:"chips"},team.projects.map(key => {
    const item = projects.find(project => project.id === key);
    return item && node("span",{class:"chip"},item.label);
  }));
  const associateButton = submit("Associar projeto");
  association.onchange = () => associateButton.textContent =
    team.projects.includes(association.value) ? "Remover associação" : "Associar projeto";
  const unavailable = team.members.some(member => !member.profile);
  const personal = projects.some(item => item.id === "personal");
  return node("div",{class:"stack"},
    node("section",{class:"card"},node("div",{class:"section-heading"},node("div",{},node("h2",{},team.label),
      node("p",{class:"muted"},team.objective || strategies[team.strategy] + " · " + team.members.length + " integrantes")),
      button("Editar equipe",() => panel.replaceChildren(teamEditor(team,catalog,projects)),"primary")),
      node("div",{class:"team-summary"},node("h3",{},"Integrantes"),badge("queued",strategies[team.strategy])),
      node("div",{class:"plain-list"},team.members.map(member => memberLine(member))),
      node("div",{class:"actions team-actions"},
        operation("Duplicar",async () => {const saved = await api(endpoint,{action:"duplicate"}); openTeam(saved.id);}),
        operation("Exportar",async () => download(JSON.stringify(await api(endpoint + "/export"),null,2),team.id + ".json")),
        operation("Excluir equipe",async () => {await api(endpoint,{action:"delete"}); openTeam(null);},
          "Excluir esta configuração de equipe? O histórico de execuções será preservado.","subtle"))),
    card("Executar tarefa",form(async () => {
      if (unavailable) throw new Error("Remova ou restaure os perfis excluídos antes de executar.");
      const workspace = project.value || "personal";
      if (!project.value && !personal) throw new Error("Escolha um projeto disponível para a execução.");
      const run = await api(path(workspace,"/runs"),{id:id(),team_id:team.id,prompt:objective.value,standalone:!project.value});
      openRun(workspace,run.id);
    },label("Objetivo da execução",objective),label("Projeto opcional",project),
      node("div",{class:"actions"},submit("Executar equipe")))),
    card("Projetos associados",team.projects.length ? associations : node("p",{class:"muted"},"Esta equipe pode ser executada na área Pessoal ou em um projeto."),
      form(async () => {
        if (!association.value) throw new Error("Selecione um projeto.");
        const action = team.projects.includes(association.value) ? "detach" : "attach";
        await api(endpoint,{action,project:association.value});
        notify(action === "attach" ? "Equipe associada." : "Associação removida.");
        openTeam(team.id);
      },label("Projeto",association),associateButton)));
}

function teamEditor(saved, catalog, projects, preset = false) {
  const profiles = new Map(catalog.profiles.map(profile => [profile.id,profile]));
  const endpoint = saved ? "/teams/" + saved.id : "/teams";
  const name = input("Nome da equipe",{required:"",maxlength:"80",value:saved?.label || (preset ? "Desenvolvimento de software" : "")});
  const objective = node("textarea",{rows:"3",maxlength:"2000",value:saved?.objective || ""});
  const strategy = select(Object.entries(strategies),saved?.strategy || "auto","Estratégia de colaboração");
  const explanations = {auto:"O coordenador propõe um plano com dependências.",sequential:"Cada integrante recebe o resultado da etapa anterior.",
    parallel:"Os especialistas trabalham em tarefas independentes antes da consolidação.",
    hybrid:"O fluxo organiza os especialistas em etapas de planejamento, produção e revisão."};
  const hint = node("p",{class:"fine","aria-live":"polite"},explanations[strategy.value]);
  strategy.onchange = () => hint.textContent = explanations[strategy.value];
  const list = node("div",{class:"member-editor-list"});
  const picker = select([],"","Agente para adicionar");
  const entries = new Map();
  const addButton = button("Adicionar integrante",() => {
    if (picker.value) add({agent:picker.value,route:null,responsibility:""});
  });
  function choices() {
    picker.replaceChildren(node("option",{value:""},"Selecione um agente"),
      ...catalog.profiles.filter(profile => !entries.has(profile.id) && profile.id !== "coordinator").map(profile =>
        node("option",{value:profile.id},profile.label)));
    picker.disabled = addButton.disabled = entries.size >= 9;
  }

  function add(member) {
    if (entries.has(member.agent)) return;
    const profile = profiles.get(member.agent);
    const item = {...member};
    const route = node("div",{class:"route"});
    const responsibility = input("Responsabilidade de " + (profile?.label || member.agent),
      {maxlength:"1000",placeholder:"Entrega esperada deste integrante",value:member.responsibility});
    let selected = {...(member.route || profile?.route || initialRoute)};
    const routeMode = select([["profile","Usar configuração do perfil"],["auto","Automático"],["manual","Definir provedor e modelo"]],
      member.route?.mode || "profile","Rota de " + (profile?.label || member.agent));
    const routeSummary = node("p",{class:"fine"});
    function draw() {
      const mode = routeMode.value;
      if (mode === "profile") routeSummary.textContent = routeName(profile?.route);
      else if (mode === "auto") routeSummary.textContent = "Prioriza modelos elegíveis gratuitos.";
      else routeSummary.textContent = "";
      route.hidden = mode !== "manual";
      if (mode === "manual") routeControls(route,{...selected,mode:"manual"},value => selected = value,{fixedMode:true});
      else route.replaceChildren();
    }
    routeMode.onchange = draw;
    item.read = () => ({agent:member.agent,responsibility:responsibility.value,
      route:routeMode.value === "profile" ? null : routeMode.value === "auto" ? {...initialRoute} : {...selected,mode:"manual"}});
    const editor = node("fieldset",{class:"member-editor"},
      node("legend",{},icon(profile?.avatar || "agents"),profile?.label || member.agent),
      node("div",{class:"section-heading"},node("p",{class:profile ? "fine" : "error"},profile?.specialization || (profile ? member.agent : "Perfil excluído")),
        member.agent !== "coordinator" && button("Remover",() => {entries.delete(member.agent);editor.remove();choices();picker.focus();},"subtle")),
      label("Responsabilidade",responsibility),label("Seleção de modelo",routeMode),route,routeSummary);
    entries.set(member.agent,item);
    list.append(editor);
    draw();
    choices();
  }
  const defaults = preset ? ["coordinator","architect","fullstack","reviewer","tester"] : ["coordinator"];
  (saved?.members || defaults.filter(key => profiles.has(key)).map(agent => ({agent,route:null,responsibility:""}))).forEach(add);
  const attach = select([["","Sem associação agora"],...projects.map(item => [item.id,item.label])],"","Associar ao projeto");
  return card(saved ? "Editar equipe" : "Nova equipe",form(async () => {
    const data = {label:name.value,objective:objective.value,strategy:strategy.value,
      members:[...entries.values()].map(entry => entry.read())};
    if (saved) data.revision = saved.updated;
    if (!saved && attach.value) data.project = attach.value;
    const team = await api(endpoint,data);
    notify("Equipe salva com " + team.members.length + " integrantes.");
    openTeam(team.id);
  },label("Nome da equipe",name),label("Objetivo da equipe",objective),
    label("Estratégia de colaboração",strategy),hint,list,node("div",{class:"add-member"},picker,addButton),
    !saved && label("Associar a um projeto",attach),
    node("div",{class:"actions"},submit("Salvar equipe"),button("Cancelar",() => openTeam(saved?.id || null)))));
}

function adaptiveFields(config = {}, global = false) {
  const choices = [["","Herdar ou usar padrão"],["yes","Sim"],["no","Não"]];
  const behavior = [
    ["mode","Estratégia de roteamento", [["","Herdar ou usar padrão"],["fixed","Fixo"],["fallback","Fallback"],
      ["adaptive","Adaptativo"],["auto","Automático"]],config.mode],
    ["decision_level","Nível de decisão (Decision Engine)", [["","Herdar ou usar padrão"],["LOW","LOW · Econômico local"],
      ["MEDIUM","MEDIUM · Equilibrado"],["HIGH","HIGH · Complexo"],["EXTRA_HIGH","EXTRA HIGH · Crítico"]],config.decision_level],
    ["allow_switch","Autorizar troca automática de modelo",choices,triValue(config.allow_switch)],
    ["recovery","Recuperação no mesmo modelo",[["","Herdar ou usar padrão"],["auto","Automática"],["manual","Manual"]],config.recovery],
    ["tokens","Configuração de tokens",[["","Herdar ou usar padrão"],["auto","Automática"],["manual","Manual"]],config.tokens]
  ];
  if (global) behavior.push(["restart","Recuperar após reinicialização",choices,triValue(config.restart)]);
  const controls = behavior.map(([key,text,options,value]) => [key,text,select(options,value || "",text)]);
  const limits = [
    ["input","Limite de entrada",256,262144],["output","Limite de saída",32,16384],
    ["reasoning_reserve","Reserva de raciocínio",0,8192],["task_budget","Orçamento por tarefa",256,5000000],
    ["agent_budget","Orçamento por agente",256,10000000],["attempts","Limite de tentativas sem sucesso",1,6],
    ["timeout","Tempo por tarefa (segundos)",10,600]
  ];
  if (global) {
    limits.push(["run_budget","Orçamento por execução",256,50000000]);
    limits.push(["team_budget","Orçamento por equipe",256,100000000]);
    limits.push(["project_budget","Orçamento por projeto",256,500000000]);
  }
  for (const [key,text,min,max] of limits)
    controls.push([key,text,input(text,{type:"number",min,max,value:config[key] ?? ""})]);
  const providers = input("Provedores autorizados",{value:(config.providers || []).join(", "),placeholder:"groq, nvidia"});
  const alternates = node("textarea",{rows:"3",value:(config.alternates || []).map(route => route.provider + " " + route.model).join("\n"),
    placeholder:"groq openai/gpt-oss-120b"});
  const decider = global && input("Modelo especializado de decisão",{value:config.decision_route ?
    config.decision_route.provider + " " + config.decision_route.model : "",placeholder:"openrouter perplexity/pplx-decider-flash-v1.3:free"});
  const toRoute = value => {
    const [provider,model] = value.trim().split(/\s+/,2);
    return {mode:"manual",provider,model};
  };
  return {
    panel:node("details",{},node("summary",{},"Roteamento adaptativo e tokens"),
      node("div",{class:"form-grid"},controls.map(([,text,control]) => label(text,control))),
      label("IDs dos provedores autorizados, separados por vírgulas",providers),
      label("Alternativas · ID do provedor e ID do modelo por linha",alternates),
      global && label("Modelo de decisão · ID do provedor e ID do modelo",decider)),
    read:() => {
      const data = Object.fromEntries(controls.filter(([, ,control]) => control.value).map(([key, ,control]) =>
        [key,["allow_switch","restart"].includes(key) ? control.value === "yes" :
          control.type === "number" ? Number(control.value) : control.value]));
      if (providers.value.trim() || Object.hasOwn(config,"providers"))
        data.providers = providers.value.split(",").map(text => text.trim()).filter(Boolean);
      if (alternates.value.trim() || Object.hasOwn(config,"alternates"))
        data.alternates = alternates.value.split("\n").filter(line => line.trim()).map(toRoute);
      if (decider && decider.value.trim()) data.decision_route = toRoute(decider.value);
      return data;
    }
  };
}

function profileStudio(catalog, projects) {
  const profile = catalog.profiles.find(item => item.id === state.profile);
  const template = select([["","Escolha um perfil inicial"],...catalog.templates.map(item => [item.id,item.label])],"","Perfil inicial");
  const key = input("Identificador",{pattern:"[a-z0-9][a-z0-9_-]{0,47}",maxlength:"48",required:"",value:profile?.id || ""});
  key.readOnly = !!profile;
  const name = input("Nome do agente",{required:"",maxlength:"80",value:profile?.label || ""});
  const specialty = input("Especialização",{maxlength:"80",value:profile?.specialization || ""});
  const avatar = select([["network","Rede"],["agents","Equipe"],["code","Código"],["search","Pesquisa"],["check","Revisão"],["edit","Design"]],
    profile?.avatar || "network","Ícone");
  const description = node("textarea",{rows:"2",maxlength:"1000",value:profile?.description || ""});
  const instructions = node("textarea",{rows:"5",required:"",maxlength:"8000",value:profile?.instructions || ""});
  const tools = Object.entries(catalog.tools).map(([value,text]) => checkbox(text,profile?.tools?.includes(value),value));
  const route = node("div",{class:"route"});
  let selected = {...(profile?.route || initialRoute)}, base = profile?.template || "custom";
  routeControls(route,selected,value => selected = value);
  const context = select([["project","Dependências e memória relevante do projeto"],["dependencies","Somente dependências"]],
    profile?.context || "project","Contexto");
  const adaptive = adaptiveFields(profile?.adaptive);
  const tokens = input("Limite de tokens",{type:"number",min:"256",max:"8192",required:"",value:profile?.max_tokens || 4096});
  const test = select(projects.map(item => [item.id,item.label]),state.project,"Projeto do teste");
  template.onchange = () => {
    const seed = catalog.templates.find(item => item.id === template.value);
    if (!seed) return;
    base = seed.id;
    name.value = specialty.value = seed.label;
    instructions.value = seed.instructions;
    tools.forEach(([,control]) => control.checked = seed.tools.includes(control.value));
    if (!key.value) key.value = seed.id + "-" + id().slice(0,6);
  };
  const available = profile && badge("queued",profile.route?.mode === "manual" ? "Verificando rota…" : "Roteamento automático");
  if (available) verifyRoute(profile.route,available);
  const editor = card(profile ? "Editar " + profile.label : "Criar agente",available,
    form(async () => {
      const saved = await api("/agents/" + encodeURIComponent(key.value),{
        label:name.value,specialization:specialty.value,avatar:avatar.value,description:description.value,
        instructions:instructions.value,template:base,route:selected,context:context.value,max_tokens:Number(tokens.value),adaptive:adaptive.read(),
        tools:tools.map(([,control]) => control).filter(control => control.checked).map(control => control.value)});
      state.profile = saved.id;
      notify("Agente salvo.");
      await render();
    },!profile && label("Começar com um perfil",template),node("div",{class:"form-grid"},label("Nome do agente",name),
      label("Identificador",key),label("Especialização",specialty),label("Ícone",avatar)),
      label("Descrição",description),label("Instruções",instructions),node("h3",{},"Modelo preferencial"),route,adaptive.panel,
      node("div",{class:"form-grid"},label("Contexto",context),label("Limite de tokens",tokens)),
      node("details",{},node("summary",{},"Ferramentas e permissões"),
        node("p",{class:"fine"},"Cada ferramenta também exige autorização no projeto."),
        node("div",{class:"tool-checks"},tools.map(([wrap]) => wrap))),
      node("div",{class:"actions"},submit("Salvar agente"),
        profile && operation("Duplicar agente",async () => {
          const saved = await api("/agents/" + profile.id,{action:"duplicate"});
          state.profile = saved.id; await render();
        }),
        profile && profile.id !== "coordinator" && operation("Mover para a lixeira",async () => {
          await api("/agents/" + profile.id,{action:"delete"}); state.profile = null; await render();
        },null,"subtle"))));
  return node("div",{class:"studio-layout"},
    card("Perfis de agentes",button("Novo agente",() => {state.profile = null;render().catch(report);},"primary"),
      node("div",{class:"plain-list"},catalog.profiles.map(item => rowLink(item.avatar || "agents",item.label,
        item.specialization || routeName(item.route),() => {state.profile = item.id;render().catch(report);})))),
    node("div",{class:"stack"},editor,profile && projects.length ? card("Testar perfil",form(async () => {
      const run = await api(path(test.value,"/runs"),{id:id(),test_agent:profile.id,prompt:"Apresente sua especialização e dê um exemplo curto de como ajudaria em um projeto."});
      openRun(test.value,run.id);
    },label("Projeto do teste",test),node("p",{class:"fine"},"O teste usa a rota do perfil e pode consumir a franquia do provedor."),submit("Testar agente"))) : null));
}

function dateLabel(seconds) {
  return seconds ? new Date(seconds * 1000).toLocaleString("pt-BR",{dateStyle:"short",timeStyle:"short"}) : "";
}
function elapsed(seconds) {
  const n = Math.max(0,Math.floor(seconds));
  return n >= 60 ? Math.floor(n / 60) + " min " + n % 60 + " s" : n + " s";
}
function taskLabel(task, run) {
  if (task.id === "plan") return "Planejamento";
  if (task.id === "final") return "Consolidação";
  return run.members.find(item => item.id === task.spec.agent)?.label || task.spec.agent;
}
function taskStatus(task, run) {
  if (task.state === "running" && task.id === "plan") return ["running","Planejando"];
  const member = run.members.find(item => item.id === task.spec.agent);
  if (task.state === "running" && /revisor|revisão/i.test(member?.specialization || "")) return ["running","Revisando"];
  if (task.state === "running" && /corrig/i.test(task.spec.prompt)) return ["running","Corrigindo"];
  if (task.state === "pending" && task.spec.depends.some(key => run.tasks.some(item => item.id === key && item.state !== "done"))) {
    return ["pending","Aguardando dependência"];
  }
  return [task.state,states[task.state]];
}
function mapping(run) {
  const depths = new Map();
  const tasks = new Map(run.tasks.map(task => [task.id,task]));
  const depth = (key,seen = []) => {
    if (seen.includes(key) || !tasks.has(key)) return 0;
    if (!depths.has(key)) depths.set(key,Math.max(0,...tasks.get(key).spec.depends.map(dep => 1 + depth(dep,[...seen,key]))));
    return depths.get(key);
  };
  const columns = [];
  for (const task of run.tasks) (columns[depth(task.id)] ||= []).push(task);
  const svg = document.createElementNS("http://www.w3.org/2000/svg","svg");
  const width = Math.max(1,columns.length) * 205;
  const height = Math.max(1,...columns.map(column => column.length)) * 75 + 14;
  svg.setAttribute("viewBox","0 0 " + width + " " + height);
  svg.setAttribute("width",width);
  svg.setAttribute("height",height);
  svg.setAttribute("aria-hidden","true");
  const locations = new Map();
  function shape(tag, attrs, text = "") {
    const item = document.createElementNS(svg.namespaceURI,tag);
    for (const [key,value] of Object.entries(attrs)) item.setAttribute(key,value);
    if (text) item.textContent = text;
    svg.append(item);
  }
  columns.forEach((column,x) => column.forEach((task,y) => locations.set(task.id,[x*205 + 7,y*75 + 8])));
  for (const task of run.tasks) {
    const [x,y] = locations.get(task.id);
    for (const dependency of task.spec.depends) {
      if (!locations.has(dependency)) continue;
      const [a,b] = locations.get(dependency);
      shape("path",{d:`M${a+168} ${b+25} C${a+183} ${b+25} ${x-15} ${y+25} ${x} ${y+25}`,class:"map-edge"});
      shape("path",{d:`M${x-5} ${y+21} l5 4 -5 4`,class:"map-edge"});
    }
  }
  for (const task of run.tasks) {
    const [x,y] = locations.get(task.id);
    shape("rect",{x,y,width:168,height:50,rx:8,class:"map-node","data-state":task.state});
    shape("text",{x:x+10,y:y+20,class:"map-label"},taskLabel(task,run).slice(0,23));
    shape("text",{x:x+10,y:y+38,class:"map-status"},taskStatus(task,run)[1]);
  }
  return node("div",{class:"graph-frame",role:"region","aria-label":"Mapa visual. A lista a seguir descreve as mesmas dependências.","tabindex":"0"},svg);
}

async function showExecution(version) {
  const projects = await api("/projects");
  if (!current(version)) return;
  const filter = select([["","Todas as áreas"],...projects.map(project => [project.id,project.label])],
    state.runFilter || "","Filtrar execuções por projeto");
  const listing = node("div",{class:"plain-list"});
  const detail = node("div",{class:"stack execution-detail"});
  const live = node("p",{class:"sr-only",role:"status"});
  let offset = 0, stamp = "", listStamp = "", requestSequence = 0, timer;
  const previous = button("Anterior",() => {offset = Math.max(0,offset-50); update().catch(report);});
  const next = button("Próxima",() => {offset += 50; update().catch(report);});
  filter.onchange = () => {state.runFilter = filter.value;offset = 0;update().catch(report);};
  const backlog = card("Execuções",filter,listing,node("div",{class:"actions"},previous,next));
  main.replaceChildren(page("Execution Center","Acompanhe os checkpoints, dependências e entregas de cada agente.",
    node("div",{class:"studio-layout"},backlog,detail),live));
  async function update() {
    clearTimeout(timer);
    const sequence = ++requestSequence;
    const search = new URLSearchParams({offset});
    if (filter.value) search.set("project",filter.value);
    const rows = await api("/runs?" + search);
    if (!current(version) || sequence !== requestSequence) return;
    if (!rows.length && offset) { offset = Math.max(0,offset-50); return update(); }
    previous.disabled = !offset;
    next.disabled = rows.length !== 50;
    let row = rows.find(item => item.id === state.runs);
    if (!row && !offset && state.runs && state.runProject && (!filter.value || state.runProject === filter.value)) {
      row = await api(path(state.runProject,"/runs/" + state.runs)).catch(() => null);
    }
    if (!current(version) || sequence !== requestSequence) return;
    row ||= rows[0];
    const nextList = JSON.stringify([row?.id,rows]);
    if (nextList !== listStamp) {
      const focused = listing.contains(document.activeElement) ? document.activeElement.dataset.run : null;
      listStamp = nextList;
      listing.replaceChildren(...rows.map(item => {
        const control = rowLink("execution",item.prompt,item.team || (item.standalone ? "Avulsa" : item.project_label),() => {
          state.runs = item.id; state.runProject = item.project; update().catch(report);
        },badge(item.state));
        control.dataset.run = item.id;
        control.setAttribute("aria-pressed",String(item.id === row?.id));
        return control;
      }));
      if (!rows.length) listing.append(empty("Nenhuma execução nesta seleção.",link("Montar equipe","agents")));
      if (focused) listing.querySelector('[data-run="' + focused + '"]')?.focus();
    }
    if (!row) {
      detail.replaceChildren(empty("As tarefas e os resultados aparecem quando você inicia uma execução."));
      return;
    }
    state.runs = row.id;
    state.runProject = row.project;
    const endpoint = path(row.project,"/runs/" + row.id);
    const run = row.tasks ? row : await api(endpoint);
    if (!current(version) || sequence !== requestSequence) return;
    const runStamp = JSON.stringify(run,(key,value) => key === "elapsed" ? undefined : value);
    if (runStamp !== stamp) {
      stamp = runStamp;
      drawRun(detail,run,endpoint,update);
      live.textContent = (states[run.state] || run.state) + " · " +
        run.tasks.filter(task => task.state === "done").length + " de " + run.tasks.length + " tarefas concluídas.";
    }
    const isActive = item => ["queued","running"].includes(item.state);
    if (isActive(run)) $(".execution-age",detail).textContent = elapsed(Date.now()/1000 - run.created);
    if (isActive(run) || rows.some(isActive)) timer = state.timer = setTimeout(() => {
      if (current(version)) update().catch(report);
    },document.hidden ? 5000 : 1150);
  }
  await update();
}

function drawRun(target, run, endpoint, update) {
  const expanded = new Set([...target.querySelectorAll("details[open]")].map(item => item.dataset.task));
  const focus = target.contains(document.activeElement) ? document.activeElement : null;
  const focusTask = focus?.closest("[data-task]")?.dataset.task;
  const focusText = focus?.textContent;
  const running = ["running","queued","paused"].includes(run.state);
  const command = (label, action, suffix = "", message = null) => operation(label,async () => {
    const response = await api(endpoint + suffix,{action});
    if (action === "rerun") state.runs = response.id;
    if (action === "delete" && !suffix) state.runs = state.runProject = null;
    await update();
  },message);
  const finished = run.tasks.filter(item => item.state === "done").length;
  const totalTokens = run.calls?.length ? run.calls.reduce((n,call) => n + (call.tokens ?? 0),0) :
    run.tasks.reduce((n,item) => n + tokensFor(item.model?.usage),0);
  const cost = run.tasks.reduce((n,item) => n + (Number(item.model?.usage?.cost) || 0),0);
  const knownCost = run.tasks.filter(item => typeof item.model?.usage?.cost === "number").length;
  const files = run.artifacts;
  const header = card(run.prompt,
    node("div",{class:"actions"},badge(run.state),
      run.execution_status && run.execution_status !== run.state && run.execution_status !== "completed" ? badge(run.execution_status) : null,
      node("span",{class:"fine"},
      [run.team?.label || (run.standalone ? "Execução avulsa" : "Projeto ou teste de agente"),strategies[run.strategy],dateLabel(run.created)].filter(Boolean).join(" · "))),
    node("p",{class:"run-progress"},finished + " de " + run.tasks.length + " tarefas concluídas",
      " · ",node("span",{class:"execution-age"},elapsed((running && run.state !== "paused" ? Date.now()/1000 : run.updated) - run.created)),
      totalTokens ? " · " + totalTokens.toLocaleString("pt-BR") + " tokens informados" : "",
      knownCost ? " · USD " + cost.toLocaleString("pt-BR",{maximumFractionDigits:8}) + " informados" : ""),
    run.error && node("p",{class:"error"},run.error.message),
    run.error?.diagnostic && diagnosticBox(run.error.diagnostic),
    costAction(run.error?.action,update),
    node("div",{class:"actions team-actions"},
      ["running","queued"].includes(run.state) && command("Pausar após checkpoints","pause"),
      running && command("Cancelar execução","cancel"),
      !run.pruned && ["failed","paused","cancelled","interrupted"].includes(run.state) && command("Retomar checkpoints","resume"),
      !running && run.can_rerun && command("Reexecutar execução","rerun"),
      operation("Exportar resultados",async () => {
      const archive = await (await request(endpoint + "/export")).blob();
      download(archive,"nexus-execucao-" + run.id + ".zip","application/zip");
    }),
      !running && command("Excluir histórico","delete","","Excluir permanentemente o histórico desta execução?")));
  const agents = run.members.length ? node("details",{class:"run-members","data-task":"participants",open:expanded.has("participants") ? "" : null},
    node("summary",{},"Equipe e modelos selecionados"),node("div",{class:"plain-list"},run.members.map(member => memberLine({
      agent:member.id,profile:member,route:member.route,responsibility:member.responsibility},false)))) : null;
  const rows = run.tasks.map(task => {
    const result = node("div",{class:"message-body"});
    if (task.result) markdown(result,task.result);
    const model = task.model;
    const member = run.members.find(item => item.id === task.spec.agent);
    const preferred = task.preferred || member?.route;
    const calls = (run.calls || []).filter(call => call.task === task.id);
    const last = calls.filter(call => call.detail.purpose !== "decision" && call.detail.dispatched !== false).at(-1);
    const usage = model?.usage || {};
    const metadata = [
      "Preferencial · " + routeName(preferred),
      (model || last) && "Utilizado · " + (model?.provider || last.provider) + " / " + (model?.model || last.model),
      task.spec.route && "Alterado manualmente · " + routeName(task.spec.route),
      task.elapsed != null && elapsed(task.elapsed), task.attempts + " despacho(s)", calls.length + " chamada(s)",
      "Entrada " + (usage.prompt_tokens ?? usage.input_tokens ?? "—"), "Saída " + (usage.completion_tokens ?? usage.output_tokens ?? "—"),
      usage.reasoning_tokens != null && "Raciocínio " + usage.reasoning_tokens
    ].filter(Boolean);
    const limits = task.limits || {};
    const limitsText = ["Entrada " + (limits.input ?? "automática"),
      "Saída " + (last?.detail.output_limit ?? limits.output ?? limits.output_default ?? "automática"),
      limits.task_budget && "Orçamento da tarefa " + limits.task_budget,
      limits.agent_budget && "Orçamento do agente " + limits.agent_budget,
      limits.run_budget && "Orçamento da execução " + limits.run_budget,
      "Custo " + (costs[last?.detail.financial?.effective_cost] || "—"),
      "Cotas " + ({yes:"sim",no:"não"}[last?.detail.quota] || "desconhecidas")
    ].filter(Boolean).join(" · ");
    const endpointTask = endpoint + "/tasks/" + task.id;
    const active = ["running","recovering"].includes(task.state);
    const edit = () => {
      const prompt = node("textarea",{value:task.spec.prompt,rows:"5",
        maxlength:"3500",required:"","aria-label":"Instruções da tarefa"});
      const limits = [["input","Limite de entrada",256,262144],["output","Limite de saída",32,16384],
        ["task_budget","Orçamento desta tarefa",256,5000000],["timeout","Tempo máximo desta tarefa (segundos)",10,600]];
      const controls = limits.map(([key,title,min,max]) =>
        [key,title,input(title,{type:"number",min,max,value:task.spec.limits?.[key] ?? ""})]);
      const editor = node("div",{class:"stack",tabindex:"-1"},label("Instruções da tarefa",prompt),
        ...controls.map(([,title,control]) => label(title,control)));
      editDialog("Editar tarefa",editor,async () => {
        await api(endpointTask,{action:"edit",prompt:prompt.value,limits:Object.fromEntries(
          controls.filter(([, ,control]) => control.value).map(([key, ,control]) => [key,Number(control.value)]))});
        await update();
      });
    };
    const changeRoute = () => {
      let route = {...(task.spec.route || preferred || initialRoute),mode:"manual"};
      const control = node("div",{class:"route",tabindex:"-1"});
      routeControls(control,route,value => route = value,{fixedMode:true});
      editDialog("Alterar modelo da tarefa",control,async () => {
        await api(endpointTask,{action:"change_model",route});
        await update();
      });
    };
    const diagnostics = operation("Consultar diagnóstico",async () => {
      const data = await api(endpointTask);
      const block = node("pre",{class:"diagnostic-json",tabindex:"0","aria-label":"Diagnóstico da tarefa"},
        JSON.stringify(data,null,2));
      const dialog = node("dialog",{class:"editor-dialog","aria-label":"Diagnóstico da tarefa"},block);
      const close = () => dialog.remove();
      dialog.append(button("Fechar",close));
      dialog.addEventListener("close",close,{once:true});
      document.body.append(dialog);
      if (typeof dialog.showModal === "function") dialog.showModal();
      else dialog.setAttribute("open","");
      block.focus();
    },null,"subtle");
    const timeline = (run.timeline || run.events).filter(event => event.task === task.id).slice().reverse().map(event =>
      node("li",{},node("time",{},dateLabel(event.created)),event.tool.endsWith("_fallback") ? event.detail.message :
        [event.detail.mode === "syntax" ? "Verificação de sintaxe" : event.tool,
          states[event.status] || event.status,event.detail.path,event.detail.agent,event.detail.error?.message,
          event.detail.reason,event.detail.route && routeName(event.detail.route),
          event.detail.checked != null ? event.detail.checked + " arquivo(s) · " + event.detail.invalid + " com erro" : ""
        ].filter(Boolean).join(" · ")));
    const artifacts = [...new Set((run.timeline || run.events).filter(event => event.task === task.id &&
      ["create_file","update_file"].includes(event.tool) && event.status === "done").map(event => event.detail.path).filter(Boolean))];
    const panel = node("details",{class:"task task-detail","data-task":task.id},
      node("summary",{},node("span",{class:"task-summary"},node("strong",{},taskLabel(task,run)),badge(...taskStatus(task,run)))),
      node("div",{class:"task-body"},node("p",{},task.spec.prompt),
        node("p",{class:"fine"},task.spec.depends.length ? "Depende de " + task.spec.depends.map(key => {
          const parent = run.tasks.find(item => item.id === key);
          return parent ? taskLabel(parent,run) + " (" + key + ")" : key;
        }).join(", ") : "Sem dependências"),node("p",{class:"fine"},metadata.join(" · ")),
        node("p",{class:"fine"},limitsText),
        artifacts.length ? node("p",{class:"fine"},"Artefatos · " + artifacts.join(", ")) : null,
        task.checkpoint?.retry_at && node("p",{class:"fine"},"Recuperação após " + dateLabel(task.checkpoint.retry_at)),
        task.checkpoint?.stage && node("p",{class:"fine"},task.checkpoint.stage === "validated" ?
          "Checkpoint validado" : "Checkpoint persistido" + (task.checkpoint.partial_chars ? " · texto parcial preservado" : "")),
        task.error && node("p",{class:"error"},task.error.code + " · " + task.error.message),
        task.error?.diagnostic && diagnosticBox(task.error.diagnostic),
        costAction(task.error?.action,update),result,
        timeline.length ? node("ol",{class:"event-list","aria-label":"Eventos da tarefa"},timeline) : null,
        node("div",{class:"actions"},
          task.result && operation("Copiar resultado",() => copy(task.result),null,"subtle"),
          !run.pruned && (active || task.state === "pending") && command("Pausar tarefa","pause","/tasks/" + task.id),
          !run.pruned && (active || ["pending","paused"].includes(task.state)) && command("Cancelar tarefa","cancel","/tasks/" + task.id),
          !run.pruned && ["failed","paused","interrupted","blocked","cancelled"].includes(task.state) &&
            command("Retomar tarefa","resume","/tasks/" + task.id),
          !run.pruned && ["failed","done","interrupted","cancelled"].includes(task.state) &&
            !(task.id === "plan" && task.state === "done") && command("Repetir tarefa","retry","/tasks/" + task.id),
          !active && !run.pruned && operation("Editar tarefa",edit,null,"subtle"),
          !active && !run.pruned && operation("Alterar modelo",changeRoute,null,"subtle"),
          diagnostics,operation("Exportar registros",async () => {
            const data = await api(endpointTask);
            download(JSON.stringify(data,null,2),"nexus-tarefa-" + task.id + ".json","application/json");
          },null,"subtle"),
          !running && command("Excluir tarefa","delete","/tasks/" + task.id,"Excluir permanentemente esta tarefa?"))));
    panel.open = expanded.has(task.id);
    return panel;
  });
  const summary = node("div",{class:"message-body"});
  if (run.result) markdown(summary,run.result);
  target.replaceChildren(header,agents,
    card("Tarefas",node("details",{class:"run-map","data-task":"map",open:expanded.has("map") ? "" : null},
      node("summary",{},"Mapa de colaboração"),mapping(run)),rows),
    files.length ? card("Arquivos produzidos",node("div",{class:"plain-list"},files.map(file => {
      const rec = (run.artifact_records || []).find(item => item.path === file);
      const subtitle = rec ? [rec.agent && "Agente: " + rec.agent, rec.size + " bytes", rec.verified ? "Íntegro (SHA-256)" : "Registrado"].filter(Boolean).join(" · ") : "Abrir arquivo no projeto";
      return node("div",{class:"list-item management-row"},
        rowLink("code",file,subtitle,() => {state.openFile = file;openProject(run.project,"files");}),
        rec && !rec.id.startsWith("legacy-") ? node("div",{class:"actions"},operation("Baixar",async () => {
          const blob = await (await request(path(run.project,"/artifacts/" + encodeURIComponent(rec.id) + "/download"))).blob();
          download(blob,file.split("/").pop(),rec.mime || "application/octet-stream");
        },null,"subtle")) : null);
    })),
      button("Abrir projeto",() => openProject(run.project,"overview"))) : null,
    run.result ? card(run.state === "failed" ? "Resultado parcial" : "Resultado consolidado",summary,node("div",{class:"actions"},
      operation("Copiar resultado",() => copy(run.result)),command("Excluir resultado","delete_result","","Excluir resultado consolidado?"))) : null);
  if (focus && focusText) {
    const scope = focusTask ? [...target.querySelectorAll("[data-task]")].find(item => item.dataset.task === focusTask) : target;
    [...(scope?.querySelectorAll("button,summary,a") || [])].find(item => item.textContent === focusText)?.focus({preventScroll:true});
  }
}

function tokensFor(usage) {
  return usage?.total_tokens ?? ((usage?.prompt_tokens || usage?.input_tokens || 0) + (usage?.completion_tokens || usage?.output_tokens || 0));
}

const projectTabs = {overview:"Visão geral",chats:"Conversas",files:"Arquivos",teams:"Equipes",tasks:"Tarefas",
  runs:"Execuções",notes:"Memória",settings:"Configurações"};

async function showProjects(version) {
  const project = state.project;
  const projects = await api("/projects");
  if (!current(version)) return;
  state.projects = projects;
  const config = projects.find(item => item.id === project);
  const newProject = button("Novo projeto",() => editDialog("Novo projeto",input("Nome do projeto",{required:"",maxlength:"80"}),
    async label => {
      const saved = await api("/projects",{label});
      openProject(saved.id);
    }),"primary");
  const title = page("Projetos",config ? null : "Crie uma área de trabalho para reunir suas entregas.",newProject);
  main.replaceChildren(title);
  if (!config) return;
  const tab = state.projectTab || "overview";
  const choices = select(projects.map(item => [item.id,item.label]),project,"Projeto");
  choices.onchange = () => openProject(choices.value,tab);
  title.append(node("div",{class:"project-heading"},node("span",{class:"tile-icon"},icon("folder")),
    node("h2",{},config.label),choices),
    node("div",{class:"tab-bar",role:"group","aria-label":"Seções do projeto"},Object.entries(projectTabs).map(([key,text]) =>
      node("button",{type:"button","aria-pressed":String(key === tab),onclick:() => openProject(project,key)},text))));
  let content;
  async function exportProject(full = false) {
    const zip = await (await request(path(project,"/export") + (full ? "?full=1" : ""))).blob();
    const url = URL.createObjectURL(zip);
    node("a",{href:url,download:"nexus-" + project + ".zip"}).click();
    setTimeout(() => URL.revokeObjectURL(url),1000);
  }
  const runRow = run => rowLink("execution",run.prompt,run.team || dateLabel(run.updated),() => openRun(project,run.id),badge(run.state));
  if (tab === "overview") {
    const [runs,chats,files,teams] = await Promise.all([api(path(project,"/runs")),api(path(project,"/chats")),
      api(path(project,"/files")),api("/teams?project=" + encodeURIComponent(project))]);
    if (!current(version)) return;
    const jump = (key,text) => button(text,() => openProject(project,key));
    content = node("div",{class:"overview-panels"},
      card("Objetivo do projeto",config.settings.objective ? node("p",{},config.settings.objective) : node("p",{class:"muted"},"Defina o objetivo para orientar o trabalho."),
        node("div",{class:"actions team-actions"},jump("settings","Editar objetivo"))),
      card("Atividade recente",miniList(runs.slice(0,4),runRow,"Nenhuma execução neste projeto.")),
      card("Workspace",node("div",{class:"actions"},jump("chats",chats.length + " conversas"),jump("files",files.length + " arquivos"),
        jump("teams",teams.length + " equipes"))));
  } else if (tab === "chats") {
    const chats = await api(path(project,"/chats"));
    content = card("Conversas do projeto",miniList(chats,chat =>
      rowLink("chat",chat.title,dateLabel(chat.updated),() => openChat(chat.id)),"Nenhuma conversa neste projeto."),
      node("div",{class:"actions team-actions"},button("Nova conversa",() => openChat(null),"primary"),link("Gerenciar histórico","history")));
  } else if (tab === "files") {
    const rows = await api(path(project,"/files"));
    if (!current(version)) return;
    content = projectFiles(project,rows,exportProject);
  } else if (tab === "notes") {
    content = projectMemory(project,await api(path(project,"/notes")));
  } else if (tab === "teams") {
    const [associated,all] = await Promise.all([api("/teams?project=" + encodeURIComponent(project)),api("/teams")]);
    const linked = new Set(associated.map(team => team.id));
    const picker = select([["","Selecione uma equipe"],...all.filter(team => !linked.has(team.id)).map(team => [team.id,team.label])],
      "","Equipe para associar");
    content = node("div",{class:"stack"},card("Equipes associadas",associated.length ? associated.map(team =>
      node("details",{class:"project-team"},node("summary",{},team.label + " · " + team.members.length + " integrantes"),
        node("div",{class:"plain-list"},team.members.map(member => memberLine(member))),node("div",{class:"actions team-actions"},
          button("Gerenciar equipe",() => openTeam(team.id),"primary"),
          operation("Remover associação",async () => {
            await api("/teams/" + team.id,{action:"detach",project}); await render();
          })))) : empty("Nenhuma equipe está associada a este projeto.",link("Criar equipe","agents"))),
      all.some(team => !linked.has(team.id)) ? card("Associar equipe",form(async () => {
        if (!picker.value) throw new Error("Selecione uma equipe.");
        await api("/teams/" + picker.value,{action:"attach",project});
        await render();
      },label("Equipe",picker),submit("Associar equipe"))) : null);
  } else if (tab === "tasks") {
    const tasks = await api(path(project,"/tasks"));
    const groups = [["Aguardando",["pending"]],["Executando",["running"]],["Concluídas",["done"]],
      ["Falhas e interrupções",["blocked","failed","cancelled","interrupted"]]];
    content = node("div",{class:"overview-panels"},groups.map(([title,items]) => card(title,
      miniList(tasks.filter(task => items.includes(task.state)),task => rowLink("execution",task.spec.prompt,
        task.spec.agent + " · " + task.objective,() => openRun(project,task.run),badge(task.state)),"Nenhuma tarefa neste estado."))));
  } else if (tab === "runs") {
    const runs = await api(path(project,"/runs"));
    content = card("Execuções deste projeto",miniList(runs,runRow,"Nenhuma execução neste projeto."),
      node("div",{class:"actions team-actions"},button("Abrir central",() => {state.runFilter = project;go("execution");}),
        operation("Limpar execuções encerradas",async () => {await api(path(project,"/runs"),{action:"clear"});await render();},
          "Excluir permanentemente todas as execuções encerradas deste projeto?","subtle")));
  } else {
    const catalog = await api("/agents");
    const [remoteWrap,remote] = checkbox("Permitir modelos remotos neste projeto",config.settings.remote);
    const [transferWrap,transfer] = checkbox("Permitir transferência de contexto ao trocar de provedor",config.settings.route_transfer);
    const permissions = Object.entries(catalog.tools).map(([key,text]) => checkbox(text,config.settings.tools.includes(key),key));
    const name = input("Nome do projeto",{value:config.label,required:"",maxlength:"80"});
    const objective = node("textarea",{rows:"5",maxlength:"2000",value:config.settings.objective || ""});
    content = node("div",{class:"stack"},card("Configuração do projeto",form(async () => {
      await api(path(project),{label:name.value,objective:objective.value,remote:remote.checked,route_transfer:transfer.checked,
        tools:permissions.map(([,control]) => control).filter(control => control.checked).map(control => control.value)});
      await projectsDropdown(); notify("Projeto atualizado."); await render();
    },label("Nome do projeto",name),label("Objetivo",objective),remoteWrap,transferWrap,
      node("h3",{},"Ferramentas autorizadas"),node("div",{class:"tool-checks"},permissions.map(([wrap]) => wrap)),
      node("p",{class:"fine"},"As verificações Python e JSON avaliam sintaxe. Terminal, Git/GitHub, web, MCP e APIs externas estão indisponíveis para agentes."),
      submit("Salvar configurações"))),
    card("Gerenciar dados",node("div",{class:"actions"},operation("Exportar projeto",() => exportProject(true)),
      operation("Mover para a lixeira",async () => {
        await api(path(project),{action:"delete"}); await projectsDropdown(); await switchProject(state.project);
      }))));
  }
  if (!current(version)) return;
  title.append(content);
  if (tab === "files" && state.openFile) {
    const file = state.openFile;
    state.openFile = null;
    await content.openFile(file);
  }
}

function projectFiles(project, files, exportProject) {
  const filename = input("Caminho relativo",{maxlength:"240",required:"",placeholder:"src/exemplo.py"});
  const body = node("textarea",{class:"file-editor mono",rows:"8",maxlength:"120000","aria-label":"Conteúdo do arquivo"});
  const fileItems = node("div",{class:"list artifact-tree"});
  const artifactInfo = node("div",{class:"stack"});
  const previewArea = node("div",{class:"stack"});
  let editing = null, artifactMap = new Map();
  const filesEndpoint = path(project,"/files");
  const refreshArtifacts = async () => {
    try {
      const data = await api(path(project,"/artifacts"));
      artifactMap = new Map((data.items || []).map(item => [item.path, item]));
    } catch { artifactMap = new Map(); }
  };
  const renderArtifactMeta = async name => {
    artifactInfo.replaceChildren();
    previewArea.replaceChildren();
    const rec = artifactMap.get(name);
    if (!rec) return;
    const ext = name.split(".").pop().toLowerCase();
    const metaBar = node("div",{class:"artifact-meta"},
      badge(rec.verified ? "done" : "queued", rec.verified ? "Íntegro · SHA-256" : "Verificação pendente"),
      node("span",{class:"chip"}, "v" + rec.version),
      node("span",{class:"chip"}, rec.size + " bytes"),
      rec.agent && node("span",{class:"chip"}, "Agente: " + rec.agent),
      node("span",{class:"fine"}, "Criado em " + dateLabel(rec.created) + " · SHA-256: " + rec.sha256.slice(0,12) + "…"));
    const downloadBtn = operation("Download individual", async () => {
      const blob = await (await request(path(project,"/artifacts/" + encodeURIComponent(rec.id) + "/download"))).blob();
      download(blob, name.split("/").pop(), rec.mime || "application/octet-stream");
    }, null, "subtle");
    const previewBtn = button("Pré-visualizar", () => {
      previewArea.replaceChildren();
      const content = body.value;
      if (ext === "html" || ext === "htm") {
        const frame = node("iframe",{class:"artifact-preview-frame",sandbox:"","title":"Pré-visualização segura de " + name});
        frame.srcdoc = content;
        previewArea.append(node("p",{class:"fine"},"Pré-visualização isolada em sandbox (scripts desativados por segurança)."),frame);
      } else if (ext === "md" || ext === "markdown") {
        const box = node("div",{class:"card message-body"});
        markdown(box, content);
        previewArea.append(box);
      } else {
        previewArea.append(codeBlock(content, ext));
      }
    }, "subtle");
    const historyBtn = operation("Histórico de alterações", async () => {
      const detail = await api(path(project,"/artifacts/" + encodeURIComponent(rec.id)));
      const rows = (detail.history || []).map(h => node("li",{},
        dateLabel(h.created) + " · " + (h.agent || "manual") + " · " + h.origin + " · " + h.size + " bytes · " + h.sha256.slice(0,10)));
      previewArea.replaceChildren(card("Histórico de " + name, rows.length ? node("ul",{class:"event-list"},rows) : node("p",{class:"fine"},"Sem histórico anterior.")));
    }, null, "subtle");
    artifactInfo.append(metaBar, node("div",{class:"actions"},downloadBtn,previewBtn,historyBtn));
  };
  const openFile = async name => {
    editing = await api(filesEndpoint + "?" + new URLSearchParams({path:name}));
    filename.value = editing.path;
    body.value = editing.content;
    renameFile.hidden = removeFile.hidden = false;
    await refreshArtifacts();
    await renderArtifactMeta(editing.path);
  };
  const resetFile = () => {
    editing = null; filename.value = ""; body.value = ""; filename.focus();
    renameFile.hidden = removeFile.hidden = true;
    artifactInfo.replaceChildren();
    previewArea.replaceChildren();
  };
  const renameFile = button("Renomear arquivo",() => {
    const open = editing;
    editDialog("Renomear arquivo",input("Novo caminho",{value:open.path,required:"",maxlength:"240"}),async target => {
      const moved = await api(filesEndpoint,{action:"rename",path:open.path,revision:open.updated,target});
      await openFile(moved.path);
      showFiles(await api(filesEndpoint));
    });
  },"subtle");
  const removeFile = operation("Excluir arquivo",async () => {
    await api(filesEndpoint,{action:"delete",path:editing.path,revision:editing.updated});
    resetFile();
    await refreshArtifacts();
    showFiles(await api(filesEndpoint));
  },"Excluir permanentemente este arquivo do projeto?","subtle");
  renameFile.hidden = removeFile.hidden = true;
  const newDir = button("Novo diretório",() => {
    editDialog("Criar diretório",input("Caminho do diretório",{required:"",maxlength:"240",placeholder:"src/components"}),async target => {
      await api(path(project,"/directories"),{path:target});
      notify("Diretório criado no workspace.");
    });
  },"subtle");
  const showFiles = rows => {
    const grouped = new Map();
    for (const item of rows) {
      const dir = item.path.includes("/") ? item.path.slice(0, item.path.lastIndexOf("/")) : "";
      (grouped.get(dir) || grouped.set(dir,[]).get(dir)).push(item);
    }
    const entries = [];
    for (const [dir, list] of [...grouped.entries()].sort((a,b) => a[0].localeCompare(b[0]))) {
      if (dir) entries.push(node("div",{class:"artifact-tree-dir"},"📁 " + dir + "/"));
      for (const item of list) {
        const rec = artifactMap.get(item.path);
        entries.push(node("button",{type:"button",class:"list-item",onclick:() => openFile(item.path).catch(report)},
          node("span",{},item.path, rec?.agent ? node("small",{}," · " + rec.agent) : null),
          node("span",{class:"chip"},item.size + " caracteres")));
      }
    }
    fileItems.replaceChildren(...entries);
  };
  refreshArtifacts().then(() => showFiles(files));
  showFiles(files);
  const filesCard = card("Arquivos e artefatos",fileItems,artifactInfo,previewArea,
    form(async () => {
      editing = await api(path(project,"/files"),{path:filename.value,content:body.value,
        revision:editing?.path === filename.value ? editing.updated : null});
      renameFile.hidden = removeFile.hidden = false;
      await refreshArtifacts();
      showFiles(await api(path(project,"/files")));
      await renderArtifactMeta(editing.path);
      notify("Arquivo salvo.");
    },label("Caminho relativo",filename),label("Conteúdo do arquivo",body),
    node("div",{class:"actions"},submit("Salvar arquivo"),button("Novo arquivo",resetFile),newDir,renameFile,removeFile,
      operation("Exportar ZIP",() => exportProject()))));
  filesCard.openFile = openFile;
  return filesCard;
}

function projectMemory(project, notes) {
  const noteList = node("div",{class:"list"});
  const notesEndpoint = path(project,"/notes");
  const refreshNotes = async () => drawNotes(await api(notesEndpoint));
  const drawNotes = rows => noteList.replaceChildren(...rows.map(item => {
    const output = node("div",{class:"list-item management-row"},node("div",{class:"message-body"}),
      node("div",{class:"actions"},button("Editar anotação",() => editDialog("Editar anotação",
        node("textarea",{value:item.body,rows:"5",required:"",maxlength:"4000","aria-label":"Texto da anotação"}),
        async body => { await api(notesEndpoint,{id:item.id,body}); await refreshNotes(); }),"subtle"),
      operation("Excluir anotação",async () => {
        await api(notesEndpoint,{action:"delete",id:item.id});
        await refreshNotes();
      },"Excluir permanentemente esta anotação?","subtle")));
    markdown(output.firstElementChild,item.body);
    return output;
  }));
  drawNotes(notes);
  const note = node("textarea",{rows:"3",required:"",maxlength:"4000",placeholder:"Decisão, contexto ou requisito persistente"});
  const memory = card("Memória do projeto",noteList,form(async () => {
    await api(path(project,"/notes"),{body:note.value});
    note.value = "";
    drawNotes(await api(path(project,"/notes")));
  },label("Anotação",note),node("div",{class:"actions"},submit("Salvar anotação"),
    operation("Limpar memória",async () => {
      await api(notesEndpoint,{action:"clear"});
      await refreshNotes();
    },"Excluir permanentemente todas as anotações deste projeto?"))));
  return memory;
}

async function showTrash(version) {
  const rows = await api("/trash");
  if (!current(version)) return;
  const names = {chat:"Conversa",project:"Projeto",agent:"Agente"};
  const refresh = async (action, item) => {
    await api("/trash",{action,kind:item?.kind,id:item?.id});
    await projectsDropdown();
    await Promise.all([refreshHistory(),render()]);
  };
  const list = node("div",{class:"list"},rows.map(item => node("div",{class:"list-item management-row"},
    node("span",{},item.label,node("small",{},names[item.kind] + " · " + new Date(item.deleted*1000).toLocaleDateString("pt-BR"))),
    node("div",{class:"actions"},
      operation("Restaurar",() => refresh("restore",item)),
      operation("Excluir permanentemente",() => refresh("purge",item),"Excluir permanentemente este item da lixeira?")))));
  main.replaceChildren(page("Lixeira","",rows.length ? node("div",{class:"stack"},list,node("div",{class:"actions"},
    operation("Esvaziar lixeira",() => refresh("empty"),"Excluir permanentemente todos os itens da lixeira?"))) :
    node("p",{class:"fine"},"A lixeira está vazia.")));
}

function applyTheme(settings) {
  const theme = settings.theme === "system" ? (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light") : settings.theme;
  document.documentElement.dataset.theme = theme || "dark";
}

async function showSettings(version) {
  const settings = await api("/settings");
  if (!current(version)) return;
  state.settings = settings;
  const timeout = input("Tempo máximo por tarefa",{type:"number",min:"10",max:"600",value:settings.task_timeout,required:""});
  const parallel = input("Paralelismo",{type:"number",min:"1",max:"8",value:settings.parallel,required:""});
  const adaptive = adaptiveFields(settings.adaptive,true);
  const [fallbackWrap,fallback] = checkbox("Permitir alternativas autorizadas no roteamento",settings.fallback);
  const [remoteWrap,remote] = checkbox("Permitir conexões de inferência a provedores remotos",settings.remote);
  const theme = select([["dark","Escuro"],["light","Claro"],["system","Sistema"]],settings.theme,"Aparência");
  const language = select([["pt-BR","Português"],["en","Inglês"],["es","Espanhol"]],settings.language,"Idioma preferido das respostas");

  const cp = settings.cost_policy || {mode:"controlled",allow_credits:false,allow_paid:false,allow_unknown_cost:false,daily_limit:null,monthly_limit:null};
  const modeSelect = select(costModeOptions, cp.mode || "controlled", "Modo global da política de custos");
  const modeHint = node("p", {class:"fine"}, costModeDescriptions[modeSelect.value] || "");
  const [creditsWrap, allowCredits] = checkbox("Permitir consumo de créditos", Boolean(cp.allow_credits));
  const [paidWrap, allowPaid] = checkbox("Permitir modelos pagos", Boolean(cp.allow_paid));
  const [unknownWrap, allowUnknown] = checkbox("Permitir rotas com custo desconhecido", Boolean(cp.allow_unknown_cost));
  const dailyLimit = input("Limite diário global de chamadas (UTC)", {type:"number",min:"1",max:"100000000",placeholder:"Sem limite",value:cp.daily_limit ?? ""});
  const monthlyLimit = input("Limite mensal global de chamadas (UTC)", {type:"number",min:"1",max:"100000000",placeholder:"Sem limite",value:cp.monthly_limit ?? ""});
  const effectiveBanner = node("div", {class:"policy-banner", id:"effective-cost-policy", role:"status"});
  const modeWarning = node("p", {class:"policy-warning", hidden:true});

  function drawEffectivePolicy(effective) {
    if (!effective) return;
    effectiveBanner.dataset.mode = effective.mode;
    const badgeState = effective.mode === "strict_free" ? "queued" : effective.mode === "controlled" ? "done" : "paused";
    effectiveBanner.replaceChildren(
      node("div", {class:"section-heading"},
        node("strong", {}, "Política efetivamente aplicada"),
        badge(badgeState, effective.mode_label)),
      node("p", {class:"fine"}, effective.summary),
      node("p", {class:"fine"}, "Strict Free global: " + (effective.strict_free ? "ATIVADO" : "DESATIVADO") +
        " · Créditos: " + (effective.allow_credits ? "Permitido globalmente" : "Por chave/modelo") +
        " · Pagos: " + (effective.allow_paid ? "Permitido globalmente" : "Por chave/modelo") +
        " · Custo desconhecido: " + (effective.allow_unknown_cost ? "Permitido globalmente" : "Por chave/modelo")));
  }

  function syncModeUI(fromUser = false) {
    const mode = modeSelect.value;
    modeHint.textContent = costModeDescriptions[mode] || "";
    const strict = mode === "strict_free";
    if (fromUser && mode === "free") {
      allowCredits.checked = true;
      allowPaid.checked = true;
      allowUnknown.checked = true;
    }
    allowCredits.disabled = allowPaid.disabled = allowUnknown.disabled = strict;
    if (mode === "free") {
      modeWarning.hidden = false;
      modeWarning.textContent = "Aviso de cobrança: o Modo 3 — Livre remove a restrição global de custo zero e permite modelos pagos e com custo desconhecido conforme suas autorizações. Limites diários/mensais e restrições individuais por chave continuam protegendo sua conta.";
    } else if (mode === "controlled" && (allowCredits.checked || allowPaid.checked || allowUnknown.checked)) {
      modeWarning.hidden = false;
      modeWarning.textContent = "Aviso: as permissões globais marcadas acima liberam chamadas potencialmente cobráveis em provedores sem bloqueio individual.";
    } else {
      modeWarning.hidden = true;
    }
  }

  modeSelect.onchange = () => syncModeUI(true);
  for (const control of [allowCredits, allowPaid, allowUnknown]) control.onchange = () => syncModeUI(false);
  drawEffectivePolicy(settings.effective_cost_policy);
  syncModeUI(false);

  const policyForm = form(async () => {
    const payload = {
      mode: modeSelect.value,
      allow_credits: allowCredits.checked,
      allow_paid: allowPaid.checked,
      allow_unknown_cost: allowUnknown.checked,
      daily_limit: dailyLimit.value.trim() ? Number(dailyLimit.value) : null,
      monthly_limit: monthlyLimit.value.trim() ? Number(monthlyLimit.value) : null,
    };
    const updated = await api("/settings", {cost_policy: payload});
    state.settings = updated;
    drawEffectivePolicy(updated.effective_cost_policy);
    syncModeUI(false);
    notify("Política de custos e consumo salva.");
  },
    effectiveBanner,
    label("Modo global", modeSelect),
    modeHint,
    modeWarning,
    node("div", {class:"policy-option"}, creditsWrap,
      node("p", {class:"fine"}, "Autoriza globalmente chamadas que possam consumir créditos da conta. Pode ser restringido ou liberado individualmente em cada chave.")),
    node("div", {class:"policy-option"}, paidWrap,
      node("p", {class:"fine"}, "Autoriza globalmente modelos classificados como pagos (exige também permissão de consumo de créditos).")),
    node("div", {class:"policy-option"}, unknownWrap,
      node("p", {class:"fine"}, "Autoriza globalmente provedores cujo catálogo não informa preço exato da chave (como Groq e NVIDIA). Custos desconhecidos continuam sendo tratados como potencialmente cobráveis.")),
    node("div", {class:"form-grid"},
      node("div", {}, label("Limite diário global (chamadas/UTC)", dailyLimit),
        node("p", {class:"fine"}, "Teto diário opcional para chamadas em provedores remotos.")),
      node("div", {}, label("Limite mensal global (chamadas/UTC)", monthlyLimit),
        node("p", {class:"fine"}, "Teto mensal opcional para chamadas em provedores remotos."))),
    node("div", {class:"actions"},
      submit("Salvar alterações"),
      operation("Restaurar configurações seguras", async () => {
        const updated = await api("/settings", {action: "reset_safe_cost_policy"});
        state.settings = updated;
        const next = updated.cost_policy;
        modeSelect.value = next.mode;
        allowCredits.checked = Boolean(next.allow_credits);
        allowPaid.checked = Boolean(next.allow_paid);
        allowUnknown.checked = Boolean(next.allow_unknown_cost);
        dailyLimit.value = next.daily_limit ?? "";
        monthlyLimit.value = next.monthly_limit ?? "";
        drawEffectivePolicy(updated.effective_cost_policy);
        syncModeUI(false);
        notify("Configurações seguras restauradas (Modo Controlado, sem permissões globais de cobrança).");
      }, "Restaurar a política global para o Modo Controlado sem permissões globais de cobrança? As permissões individuais de cada chave serão preservadas.")));

  main.replaceChildren(page("Configurações","Preferências da instância local e política global de custos.",node("div",{class:"settings-columns"},
    node("div",{class:"stack"},
      card("Preferências gerais",form(async () => {
        state.settings = await api("/settings",{parallel:Number(parallel.value),task_timeout:Number(timeout.value),fallback:fallback.checked,remote:remote.checked,
          theme:theme.value,language:language.value,adaptive:adaptive.read()});
        applyTheme(state.settings);
        notify("Preferências salvas.");
      },label("Tarefas de agentes simultâneas",parallel),label("Tempo máximo por tarefa (segundos)",timeout),fallbackWrap,remoteWrap,label("Tema",theme),
      label("Idioma preferido das respostas",language),adaptive.panel,submit("Salvar preferências"))),
      card("Provedores e modelos locais",node("p",{},"Configure credenciais, permissões individuais por chave, Ollama e LM Studio."),
        node("a",{href:"#providers",class:"button secondary"},"Abrir provedores")),
      card("Ferramentas e privacidade",node("p",{},"Defina permissões de ferramentas e inferência remota por projeto."),
        node("a",{href:"#projects",class:"button secondary"},"Abrir projetos"))),
    card("Política de custos e consumo", policyForm))));
}

async function showApiKeys(version) {
  const [keysData, projects, usageData, quotasData] = await Promise.all([
    api("/keys"), api("/projects"), api("/usage"), api("/quotas")
  ]);
  if (!current(version)) return;
  const secretHost = node("div");
  const keyList = node("div",{class:"list"});
  const keyName = input("Nome da chave",{required:"",maxlength:"80",placeholder:"Integração Python / Automação"});
  const permNames = [
    ["chat","Chat / Completions (/v1/chat/completions, /v1/responses)"],["models","Listar modelos (/v1/models)"],
    ["agents","Agentes (/api/v1/agents)"],["teams","Equipes (/api/v1/teams)"],["projects","Projetos (/api/v1/projects)"],
    ["executions","Execuções multiagentes (/api/v1/executions)"],["artifacts","Artefatos e downloads (/api/v1/artifacts)"],
    ["usage","Telemetria de consumo (/api/v1/usage)"],["quotas","Cotas (/api/v1/quotas)"]
  ];
  const permChecks = permNames.map(([val,text]) => checkbox(text,true,val));
  const projectScope = select([["*","Todos os projetos"],...projects.map(p => [p.id,p.label])],"*","Projetos autorizados");
  const modelScope = input("Modelos autorizados",{value:"*",placeholder:"* ou groq/*, openrouter/*:free"});
  const rpm = input("Limite por minuto (RPM)",{type:"number",min:"1",max:"10000",placeholder:"Opcional"});
  const dailyReq = input("Limite diário de requisições",{type:"number",min:"1",max:"500000000",placeholder:"Opcional"});
  const dailyTok = input("Limite diário de tokens",{type:"number",min:"1",max:"500000000",placeholder:"Opcional"});
  const expiresDays = input("Expiração em dias (opcional)",{type:"number",min:"1",max:"3650",placeholder:"Sem expiração"});

  function showRevealedKey(created) {
    secretHost.replaceChildren(node("div",{class:"key-secret-box",role:"alert"},
      node("strong",{},"Chave de API NEXUS criada: " + created.name),
      node("p",{class:"fine"},"Copie e guarde esta chave agora. Ela não será exibida novamente. Chaves NEXUS nunca expõem credenciais de provedores externos."),
      node("code",{},created.key),
      node("div",{class:"actions"},operation("Copiar chave",() => copy(created.key),null,"primary"),
        button("Ocultar",() => secretHost.replaceChildren(),"subtle"))));
  }

  function drawKeys(items) {
    if (!items.length) {
      keyList.replaceChildren(empty("Nenhuma chave de API NEXUS criada ainda."));
      return;
    }
    keyList.replaceChildren(...items.map(item => node("div",{class:"list-item management-row"},
      node("div",{},
        node("strong",{},item.name," ",badge(item.status)),
        node("small",{},item.masked + " · ID: " + item.id),
        node("small",{},"Projetos: " + item.projects.join(", ") + " · Modelos: " + item.models.join(", ")),
        node("small",{},"Permissões: " + item.permissions.join(", ")),
        node("small",{},"Criada em " + dateLabel(item.created) + (item.last_used ? " · Último uso: " + dateLabel(item.last_used) : " · Nunca usada") +
          (item.expires ? " · Expira em " + dateLabel(item.expires) : "") +
          " · Hoje: " + (item.usage?.daily?.requests || 0) + " req / " + (item.usage?.daily?.tokens || 0) + " tokens")),
      node("div",{class:"actions"},
        item.status === "active" && operation("Rotacionar",async () => {
          const rotated = await api("/keys/" + encodeURIComponent(item.id),{action:"rotate"});
          showRevealedKey(rotated);
          drawKeys((await api("/keys")).items);
        },"Rotacionar esta chave? A chave anterior será revogada imediatamente."),
        item.status === "active" && operation("Revogar",async () => {
          await api("/keys/" + encodeURIComponent(item.id),{action:"revoke"});
          notify("Chave revogada.");
          drawKeys((await api("/keys")).items);
        },"Revogar esta chave de API? Aplicações usando-a perderão acesso imediatamente.","subtle"),
        operation("Excluir",async () => {
          await api("/keys/" + encodeURIComponent(item.id),{action:"delete"});
          drawKeys((await api("/keys")).items);
        },"Excluir permanentemente o registro desta chave?","subtle")))));
  }
  drawKeys(keysData.items || []);

  const createForm = form(async () => {
    const perms = permChecks.map(([,c]) => c).filter(c => c.checked).map(c => c.value);
    const models = modelScope.value.split(",").map(s => s.trim()).filter(Boolean);
    const limits = {};
    if (rpm.value) limits.rpm = Number(rpm.value);
    if (dailyReq.value) limits.daily_requests = Number(dailyReq.value);
    if (dailyTok.value) limits.daily_tokens = Number(dailyTok.value);
    const payload = {name:keyName.value,permissions:perms,projects:[projectScope.value],models:models.length ? models : ["*"],limits};
    if (expiresDays.value) payload.expires_in_days = Number(expiresDays.value);
    const created = await api("/keys",payload);
    keyName.value = "";
    showRevealedKey(created);
    drawKeys((await api("/keys")).items);
  },
    label("Nome da chave",keyName),
    node("div",{class:"form-grid"},label("Projetos autorizados",projectScope),label("Modelos autorizados (padrões)",modelScope)),
    node("div",{class:"form-grid"},label("RPM",rpm),label("Requisições/dia",dailyReq),label("Tokens/dia",dailyTok),label("Validade (dias)",expiresDays)),
    node("details",{},node("summary",{},"Permissões da chave"),node("div",{class:"tool-checks"},permChecks.map(([w]) => w))),
    submit("Gerar chave de API NEXUS"));

  const totals = usageData.totals || {};
  const gReq = quotasData.internal_quotas?.global_requests || {};
  const telemetryCard = card("Consumo e cotas (30 dias)",
    node("div",{class:"stat-grid"},
      node("div",{class:"stat-tile"},node("strong",{},(totals.calls || 0).toLocaleString("pt-BR")),node("span",{},"Chamadas registradas")),
      node("div",{class:"stat-tile"},node("strong",{},(totals.actual_total_tokens || 0).toLocaleString("pt-BR")),node("span",{},"Tokens reais informados")),
      node("div",{class:"stat-tile"},node("strong",{},(totals.estimated_total_tokens || 0).toLocaleString("pt-BR")),node("span",{},"Tokens estimados")),
      node("div",{class:"stat-tile"},node("strong",{},(gReq.daily?.used || 0) + (gReq.daily?.limit ? " / " + gReq.daily.limit : "")),node("span",{},"Cota interna diária (UTC)"))),
    node("p",{class:"fine"},"Política ativa: " + (quotasData.internal_quotas?.cost_policy?.mode_label || "—") +
      " · Provedores monitorados: " + (quotasData.provider_quotas?.length || 0)),
    node("div",{class:"actions"},node("a",{class:"button secondary",href:"/api/v1/openapi.json",target:"_blank",rel:"noopener noreferrer"},"Especificação OpenAPI 3.1 ↗")));

  const snippet = 'curl -X POST http://127.0.0.1:8765/v1/chat/completions \\\n' +
    '  -H "Authorization: Bearer SEU_TOKEN_NEXUS" \\\n' +
    '  -H "Content-Type: application/json" \\\n' +
    '  -d \'{"model":"auto","messages":[{"role":"user","content":"Olá NEXUS!"}]}\'';

  main.replaceChildren(page("NEXUS API Gateway & Chaves","Crie chaves Bearer próprias do NEXUS para conectar Python, JavaScript, automações e clientes compatíveis com OpenAI.",
    secretHost,
    node("div",{class:"settings-columns"},
      node("div",{class:"stack"},card("Criar chave de API",createForm),card("Chaves cadastradas",keyList)),
      node("div",{class:"stack"},telemetryCard,card("Integração rápida (Bearer)",
        node("p",{class:"fine"},"Acesso local em 127.0.0.1 por padrão. Para exposição remota, inicie com --allow-remote --tls-cert --tls-key."),
        codeBlock(snippet,"bash"))))));
}

async function render() {
  const version = ++state.version;
  clearTimeout(state.timer);
  const requested = location.hash.slice(1);
  state.page = Object.hasOwn(labels,requested) ? requested : "home";
  $("#breadcrumb").textContent = labels[state.page];
  for (const nav of $("#nav").querySelectorAll("a")) {
    if (nav.dataset.page === state.page) nav.setAttribute("aria-current","page");
    else nav.removeAttribute("aria-current");
  }
  document.body.classList.remove("menu-open");
  updateMenuState();
  if (!state.project && ["chat","history"].includes(state.page)) {
    main.replaceChildren(page(labels[state.page],"",node("a",{class:"button secondary",href:"#projects"},"Criar um projeto")));
  } else if (state.page === "chat") await showChat(version);
  else {
    main.replaceChildren(node("div",{class:"page",role:"status"},"Carregando…"));
    await ({home:showHome,history:showHistory,trash:showTrash,providers:showProviders,apikeys:showApiKeys,agents:showAgents,execution:showExecution,projects:showProjects,models:showModels,settings:showSettings})[state.page](version);
  }
}

async function switchProject(project) {
  state.project = project;
  state.chat = null;
  state.archived = false;
  state.runs = null;
  state.runProject = null;
  state.attachments = [];
  $("#project-select").value = project;
  await Promise.all([refreshHistory(),render()]);
}

async function start() {
  const connection = $("#connection");
  try {
    state.session = (await api("/session")).session;
    const [providerInfo,settings] = await Promise.all([api("/providers"),api("/settings"),projectsDropdown()]);
    state.providers = providerInfo.providers;
    state.settings = settings;
    applyTheme(settings);
    connection.dataset.online = "true";
    connection.textContent = "NEXUS conectado";
    await Promise.all([refreshHistory(),render()]);
  } catch (error) {
    connection.dataset.online = "false";
    connection.textContent = "Conexão indisponível";
    main.replaceChildren(page("Conexão indisponível",error.message,button("Tentar novamente",start)));
  }
}
$("#project-select").onchange = event => switchProject(event.target.value).catch(report);
$("#new-chat").onclick = () => openChat(null);
const mobile = matchMedia("(max-width: 620px)");
function updateMenuState() {
  const expanded = mobile.matches ? document.body.classList.contains("menu-open") : !document.body.classList.contains("sidebar-collapsed");
  $("#menu").setAttribute("aria-expanded",String(expanded));
}
$("#menu").onclick = () => {
  document.body.classList.toggle(mobile.matches ? "menu-open" : "sidebar-collapsed");
  updateMenuState();
};
mobile.addEventListener("change",updateMenuState);
$("#global-search").onclick = () => commandPalette().catch(report);
document.addEventListener("keydown",event => {
  if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    if (!document.querySelector(".command-palette")) commandPalette().catch(report);
  } else if (event.key === "Escape" && document.body.classList.contains("menu-open")) {
    document.body.classList.remove("menu-open");
    updateMenuState();
    $("#menu").focus();
  }
});
for (const element of document.querySelectorAll("[data-icon]")) element.append(icon(element.dataset.icon));
window.addEventListener("hashchange",() => { if (state.session) render().catch(report); });
matchMedia("(prefers-color-scheme: dark)").addEventListener("change",() => applyTheme(state.settings));
start();
