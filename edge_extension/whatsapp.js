// Função autocontida, injetada somente após o clique na extensão.
export function assinarMensagem(nome) {
  if (location.origin !== "https://web.whatsapp.com") return {erro: "Abra uma conversa no WhatsApp Web para inserir automaticamente."};
  nome = String(nome || "").replace(/\s+/g, " ").trim();
  if (!nome || nome.length > 120) return {erro: "Informe seu nome (até 120 caracteres)."};
  const editores = Array.from(document.querySelectorAll('footer [contenteditable="true"][role="textbox"]'))
    .filter(el => el.getClientRects().length && el.getAttribute("aria-disabled") !== "true");
  if (editores.length !== 1) return {erro: "Abra uma conversa no WhatsApp Web e escreva a mensagem antes de assinar."};
  const editor = editores[0];
  const texto = editor.innerText.replace(/\u00a0/g, " ");
  if (!texto.trim()) return {erro: "Escreva a mensagem no WhatsApp antes de clicar em assinar."};
  const assinatura = `${nome} - NOC Dataside`;
  if (texto.trimStart().startsWith(assinatura + "\n") || texto.trim() === assinatura) return {mensagem: "Esta mensagem já está assinada."};
  if (/^.+ - (?:NOC Dataside|Equipe NOC)\s*$/m.test(texto.split("\n")[0])) return {erro: "A mensagem já possui outra assinatura. Revise o nome no texto antes de assinar."};

  const focarInicio = () => {
    editor.focus();
    const selecao = window.getSelection();
    const intervalo = document.createRange();
    intervalo.selectNodeContents(editor);
    intervalo.collapse(true);
    selecao.removeAllRanges();
    selecao.addRange(intervalo);
  };

  const confirmou = () => editor.innerText.replace(/\u00a0/g, " ").trimStart().startsWith(assinatura);

  focarInicio();
  // Tentativa 1: inserção nativa (preserva formatação e desfazer).
  document.execCommand("insertText", false, assinatura + "\n\n");

  // Tentativa 2: fallback para o editor Lexical do WhatsApp Web via evento de paste sintético.
  if (!confirmou()) {
    try {
      focarInicio();
      const dt = new DataTransfer();
      dt.setData("text/plain", assinatura + "\n\n");
      editor.dispatchEvent(new ClipboardEvent("paste", {bubbles: true, cancelable: true, clipboardData: dt}));
    } catch {}
  }

  if (!confirmou()) {
    return {erro: "O WhatsApp Web bloqueou a inserção automática. Use o botão Copiar assinatura e cole com Ctrl+V."};
  }

  const selecao = window.getSelection();
  const intervalo = document.createRange();
  intervalo.selectNodeContents(editor);
  intervalo.collapse(false);
  selecao.removeAllRanges();
  selecao.addRange(intervalo);
  return {mensagem: "Assinatura inserida! Revise e envie pelo WhatsApp."};
}
