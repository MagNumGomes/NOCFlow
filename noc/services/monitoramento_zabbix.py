"""Seleção segura e leitura textual de status (PROBLEM/RESOLVED) de eventos Zabbix."""

import re
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

from ..atendimento import normalizar
from ..configuracao import url_valida

MAX_VERIFICACOES_CICLO = 10
CHAVES_STATUS = ("status", "estado")
CHAVES_RECUPERACAO = ("recovery time", "hora de recuperacao", "horario de recuperacao", "tempo de recuperacao")
_EVENTID_RE = re.compile(r"(?:\?|&)eventid=(\d+)(?!\d)", re.IGNORECASE)


def _interpretar_status(valor_norm: str) -> str:
    if valor_norm in ("resolved", "resolvido", "ok"):
        return "resolved"
    if valor_norm in ("problem", "problema"):
        return "problem"
    return ""


class _TabelaHTML(HTMLParser):
    """Extrai tabelas HTML, linhas e eventids de links sem executar scripts."""

    def __init__(self):
        super().__init__()
        self.tem_senha = False
        self.texto_geral = []
        self.tabelas = []
        self._tabela_atual = None
        self._em_tr = False
        self._em_celula = False
        self._linha = []
        self._eventids_linha = []
        self._celula = []
        self._ignorar = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        atributos = dict(attrs)
        if tag in ("script", "style"):
            self._ignorar += 1
            return
        if tag == "input" and str(atributos.get("type", "")).lower() == "password":
            self.tem_senha = True
        if tag == "table":
            self._tabela_atual = []
            self.tabelas.append(self._tabela_atual)
        elif tag == "tr":
            if self._tabela_atual is None:
                self._tabela_atual = []
                self.tabelas.append(self._tabela_atual)
            self._em_tr = True
            self._linha = []
            self._eventids_linha = []
        elif self._em_tr and tag in ("td", "th"):
            self._em_celula = True
            self._celula = []
        elif self._em_tr and tag == "a":
            href = str(atributos.get("href", ""))
            for match in _EVENTID_RE.finditer(href):
                self._eventids_linha.append(match.group(1))

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style") and self._ignorar:
            self._ignorar -= 1
            return
        if tag in ("td", "th") and self._em_celula:
            self._em_celula = False
            self._linha.append(" ".join("".join(self._celula).split()))
        elif tag == "tr" and self._em_tr:
            self._em_tr = False
            if self._linha and self._tabela_atual is not None:
                self._tabela_atual.append((self._linha, self._eventids_linha))
        elif tag == "table":
            self._tabela_atual = None

    def handle_data(self, data):
        if not self._ignorar:
            self.texto_geral.append(data)
            if self._em_celula:
                self._celula.append(data)


def parsear_status_evento(html_texto: str, eventid: str = "") -> dict:
    """Interpreta o HTML de tr_events.php (detalhes 2 colunas e Event list multicoluna)."""
    parser = _TabelaHTML()
    parser.feed(html_texto or "")
    parser.close()
    alvo_id = str(eventid or "").strip()

    exato_status, exato_rec = "", ""
    detalhe_status, detalhe_rec = "", ""
    fallback_status, fallback_rec = "", ""

    for linhas in parser.tabelas:
        idx_status = -1
        idx_rec = -1
        achou_link_evento = False
        primeiro_status, primeiro_rec = "", ""

        for celulas, ids_linha in linhas:
            if len(celulas) == 2:
                chave = normalizar(celulas[0]).rstrip(":")
                valor = celulas[1].strip()
                valor_norm = normalizar(valor)
                if chave in CHAVES_STATUS and not detalhe_status:
                    detalhe_status = _interpretar_status(valor_norm)
                elif chave in CHAVES_RECUPERACAO and valor and valor_norm not in ("-", "—", "n/a"):
                    detalhe_rec = valor
                continue

            if len(celulas) >= 3 and idx_status < 0 and idx_rec < 0:
                normas = [normalizar(c).rstrip(":") for c in celulas]
                s_idx = next((i for i, n in enumerate(normas) if n in CHAVES_STATUS), -1)
                r_idx = next((i for i, n in enumerate(normas) if n in CHAVES_RECUPERACAO), -1)
                if s_idx >= 0 or r_idx >= 0:
                    idx_status, idx_rec = s_idx, r_idx
                    continue

            if len(celulas) >= 3 and (idx_status >= 0 or idx_rec >= 0):
                st_txt = celulas[idx_status] if 0 <= idx_status < len(celulas) else ""
                rec_txt = celulas[idx_rec].strip() if 0 <= idx_rec < len(celulas) else ""
                st = _interpretar_status(normalizar(st_txt))
                rec = rec_txt if rec_txt and normalizar(rec_txt) not in ("-", "—", "n/a") else ""
                if ids_linha:
                    achou_link_evento = True
                if alvo_id and alvo_id in ids_linha:
                    if st:
                        exato_status = st
                    if rec:
                        exato_rec = rec
                elif not primeiro_status and not primeiro_rec and (st or rec):
                    primeiro_status, primeiro_rec = st, rec

        if not exato_status and not exato_rec and not achou_link_evento and not fallback_status and (primeiro_status or primeiro_rec):
            fallback_status, fallback_rec = primeiro_status, primeiro_rec

    status = exato_status or detalhe_status or fallback_status
    resolvido_em = exato_rec if (exato_status or exato_rec) else (detalhe_rec if (detalhe_status or detalhe_rec) else fallback_rec)
    if not status and resolvido_em:
        status = "resolved"
    texto_plano = " ".join("".join(parser.texto_geral).split()).lower()
    if not status and (parser.tem_senha or any(s in texto_plano for s in ("you are not logged in", "access denied", "acesso negado"))):
        return {"status": "sessao_expirada", "resolvido_em": ""}
    return {"status": status or "desconhecido", "resolvido_em": resolvido_em}


def link_evento_zabbix_valido(link: str) -> tuple[bool, str]:
    """Valida estritamente URL HTTPS de tr_events.php com eventid numérico."""
    if not url_valida(link):
        return False, ""
    url = urlsplit(link)
    if not url.path.lower().endswith("/tr_events.php"):
        return False, ""
    eventid = parse_qs(url.query).get("eventid", [""])[0]
    if not eventid.isascii() or not eventid.isdigit():
        return False, ""
    return True, eventid


def preparar_item_verificacao(item: dict | None) -> dict | None:
    """Valida e prepara um único alerta para consulta individual no Zabbix."""
    if not isinstance(item, dict) or not item.get("id"):
        return None
    link = str(item.get("dados", {}).get("link_zabbix", "")).strip()
    valido, eventid = link_evento_zabbix_valido(link)
    if not valido:
        return None
    return {"id": item["id"], "url": link, "eventid": eventid}


def selecionar_itens_para_verificar(itens: list[dict], limite: int = MAX_VERIFICACOES_CICLO) -> list[dict]:
    """Seleciona incidentes ativos que ainda não estão confirmados como RESOLVED."""
    selecionados = []
    for item in itens:
        meta = item.get("meta", {})
        dados = item.get("dados", {})
        if meta.get("arquivado"):
            continue
        if meta.get("status_zabbix", {}).get("estado") == "resolved":
            continue
        link = dados.get("link_zabbix", "").strip()
        valido, eventid = link_evento_zabbix_valido(link)
        if not valido:
            continue
        selecionados.append({"id": item["id"], "url": link, "eventid": eventid})
        if len(selecionados) >= limite:
            break
    return selecionados
