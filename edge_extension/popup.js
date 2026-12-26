import {assinarMensagem} from "./whatsapp.js";

const nome = document.getElementById("nome");
const status = document.getElementById("status");
const contexto = document.getElementById("contexto");
const previa = document.getElementById("previa-assinatura");
const assinar = document.getElementById("assinar");
const copiar = document.getElementById("copiar");

function formatarAssinatura(valor) {
  const limpo = String(valor || "").replace(/\s+/g, " ").trim();
  return limpo ? `${limpo} - NOC Dataside` : "NOC Dataside";
}

function atualizarPrevia() {
  if (previa) previa.textContent = formatarAssinatura(nome.value);
}

function mostrarStatus(mensagem, tipo = "ok") {
  status.textContent = mensagem;
  status.className = `status visivel status-${tipo}`;
}

const carregado = chrome.storage.local.get("nomeOperadorWhatsApp").then(dados => {
  nome.value = dados.nomeOperadorWhatsApp || "";
  atualizarPrevia();
}).catch(() => {
  mostrarStatus("Não foi possível carregar o nome salvo.", "erro");
});

chrome.tabs.query({active: true, currentWindow: true}).then(([tab]) => {
  const noWhatsApp = Boolean(tab?.url && new URL(tab.url).origin === "https://web.whatsapp.com");
  if (contexto) {
    contexto.textContent = noWhatsApp
      ? "● WhatsApp Web pronto"
      : "● Abra o WhatsApp Web para inserção automática";
    contexto.className = `badge ${noWhatsApp ? "badge-ok" : "badge-aviso"}`;
  }
}).catch(() => {
  if (contexto) {
    contexto.textContent = "● Use Copiar assinatura ou abra o WhatsApp Web";
    contexto.className = "badge badge-neutro";
  }
});

nome.addEventListener("input", atualizarPrevia);

async function salvar() {
  const valor = nome.value.replace(/\s+/g, " ").trim();
  if (!valor || valor.length > 120) throw new Error("Informe seu nome (até 120 caracteres).");
  await chrome.storage.local.set({nomeOperadorWhatsApp: valor});
  nome.value = valor;
  atualizarPrevia();
  return valor;
}

document.getElementById("salvar").addEventListener("click", async () => {
  try {
    await carregado;
    await salvar();
    mostrarStatus("Nome salvo neste navegador.", "ok");
  } catch (erro) {
    mostrarStatus(erro.message, "erro");
  }
});

copiar?.addEventListener("click", async () => {
  try {
    await carregado;
    const texto = formatarAssinatura(nome.value);
    if (nome.value.trim()) await salvar().catch(() => {});
    await navigator.clipboard.writeText(texto);
    mostrarStatus(`Assinatura copiada: ${texto}`, "ok");
  } catch {
    mostrarStatus("Não foi possível copiar automaticamente. Selecione o texto acima e pressione Ctrl+C.", "erro");
  }
});

assinar.addEventListener("click", async () => {
  assinar.disabled = true;
  try {
    await carregado;
    const valor = await salvar();
    const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
    if (!tab?.url || new URL(tab.url).origin !== "https://web.whatsapp.com") {
      throw new Error("Você não está no WhatsApp Web. Abra uma conversa ou use 'Copiar assinatura'.");
    }
    const [resposta] = await chrome.scripting.executeScript({target: {tabId: tab.id}, func: assinarMensagem, args: [valor]});
    if (resposta?.result?.erro) {
      mostrarStatus(resposta.result.erro, "erro");
    } else if (resposta?.result?.mensagem) {
      mostrarStatus(resposta.result.mensagem, "ok");
    } else {
      mostrarStatus("Não foi possível acessar o campo da mensagem. Use 'Copiar assinatura'.", "erro");
    }
  } catch (erro) {
    mostrarStatus(erro.message, "erro");
  } finally {
    assinar.disabled = false;
  }
});
