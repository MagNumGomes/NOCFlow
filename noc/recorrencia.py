"""Auditoria determinística de recorrência e relatório semanal sobre a fila local."""

import contextlib
from collections import Counter
from datetime import datetime, timedelta

from .atendimento import normalizar, severidade_padrao, ticket_valido
from .historico_atendimento import instante

_PRIORIDADE_SEVERIDADE = {
    "Não informado": 0,
    "Não classificado": 1,
    "Informação": 2,
    "Aviso": 3,
    "Média": 4,
    "Alta": 5,
    "Desastre": 6,
}

_FORMATOS_HORARIO = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%d/%m/%Y %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%d-%m-%Y %H:%M:%S",
    "%d-%m-%Y %H:%M",
)


def _rotulo(valor):
    return " ".join(str(valor or "").split())


def _recebido(meta):
    valores = [meta.get("recebido_em")]
    valores += [e.get("em") for e in meta.get("historico", []) if e.get("tipo") == "Recebido"]
    datas = []
    for valor in valores:
        if valor:
            with contextlib.suppress(ValueError):
                datas.append(instante(valor))
    return min(datas) if datas else None


def _instante_falha(horario_texto, recebido_dt, fuso_local):
    texto = _rotulo(horario_texto)
    if texto:
        with contextlib.suppress(ValueError):
            return instante(texto).astimezone(fuso_local)
        for formato in _FORMATOS_HORARIO:
            with contextlib.suppress(ValueError):
                return datetime.strptime(texto, formato).replace(tzinfo=fuso_local)
    return recebido_dt.astimezone(fuso_local) if recebido_dt is not None else None


def registrar_historico_semanal(operacional, itens, em=None, retencao_dias=30):
    """Guarda metadados leves dos itens antes de removê-los da fila, preservando o relatório semanal."""
    agora_dt = instante(em)
    limite = agora_dt - timedelta(days=retencao_dias)
    existentes = list(operacional.get("historico_semanal", []))
    por_id = {}
    for registro in existentes:
        if not isinstance(registro, dict) or not registro.get("id"):
            continue
        data_ref = None
        for campo in ("recebido_em", "salvo_em"):
            if registro.get(campo):
                with contextlib.suppress(ValueError):
                    data_ref = instante(registro[campo])
                    break
        if data_ref is not None and data_ref < limite:
            continue
        por_id[registro["id"]] = registro
    for item in itens:
        dados = item.get("dados", {})
        meta = item.get("meta", {})
        if not any(dados.get(c, "").strip() for c in ("alerta", "servidor", "ticket")):
            continue
        recebido = _recebido(meta)
        por_id[item["id"]] = {
            "id": item["id"],
            "ticket": dados.get("ticket", "").strip(),
            "alerta": _rotulo(dados.get("alerta", "")),
            "servidor": _rotulo(dados.get("servidor", "")),
            "severidade": severidade_padrao(dados.get("severidade", "")),
            "servico": _rotulo(dados.get("servico", "")),
            "perfil": _rotulo(dados.get("perfil", "")),
            "horario": _rotulo(dados.get("horario", "")),
            "recebido_em": recebido.isoformat() if recebido else agora_dt.isoformat(),
            "salvo_em": agora_dt.isoformat(),
            "arquivado": bool(meta.get("arquivado")),
        }
    operacional["historico_semanal"] = sorted(
        por_id.values(),
        key=lambda r: r.get("recebido_em") or r.get("salvo_em") or "",
    )
    return operacional["historico_semanal"]


def _detectar_horario_fixo(ocorrencias_dt, tolerancia_min=30):
    """Detecta >= 3 ocorrências em dias distintos dentro de uma janela circular de +-tolerancia_min."""
    if len(ocorrencias_dt) < 3:
        return None
    pontos = [(dt.date(), dt.hour * 60 + dt.minute, dt.strftime("%H:%M")) for dt in ocorrencias_dt]
    melhor = None
    for _, centro, _ in pontos:
        no_cluster = []
        dias = set()
        for dia, minuto, rotulo in pontos:
            diff = abs(minuto - centro)
            dist = min(diff, 1440 - diff)
            if dist <= tolerancia_min:
                no_cluster.append((dia, minuto, rotulo))
                dias.add(dia)
        if len(dias) >= 3:
            chave = (len(dias), len(no_cluster))
            if melhor is None or chave > melhor[0]:
                melhor = (chave, centro, no_cluster, dias)
    if melhor is None:
        return None
    _, centro, no_cluster, dias = melhor
    # Média circular ao redor do centro para formatar o horário típico (trata virada de meia-noite).
    deslocamentos = []
    for _, minuto, _ in no_cluster:
        d = (minuto - centro + 720) % 1440 - 720
        deslocamentos.append(d)
    minuto_medio = round(centro + sum(deslocamentos) / len(deslocamentos)) % 1440
    hora_media = f"{minuto_medio // 60:02d}:{minuto_medio % 60:02d}"
    horarios = sorted(rotulo for _, _, rotulo in no_cluster)
    return {"horario_medio": hora_media, "dias": len(dias), "ocorrencias": len(no_cluster),
            "tolerancia_min": tolerancia_min, "horarios": horarios}


def analisar_semanal(itens, historico_salvo=None, dias=7, em=None, tolerancia_min=30):
    """Analisa os últimos N dias (fila + histórico leve) e classifica Pontos de Atenção para Zabbix."""
    agora_dt = instante(em)
    fuso_local = datetime.now().astimezone().tzinfo
    fim_local = agora_dt.astimezone(fuso_local)
    inicio_local = fim_local - timedelta(days=dias)

    combinados = {}
    for reg in historico_salvo or []:
        if isinstance(reg, dict) and reg.get("id"):
            combinados[reg["id"]] = dict(reg)
    for item in itens:
        dados, meta = item.get("dados", {}), item.get("meta", {})
        if not any(dados.get(c, "").strip() for c in ("alerta", "servidor", "ticket")):
            continue
        recebido = _recebido(meta)
        combinados[item["id"]] = {
            "id": item["id"],
            "ticket": dados.get("ticket", "").strip(),
            "alerta": _rotulo(dados.get("alerta", "")),
            "servidor": _rotulo(dados.get("servidor", "")),
            "severidade": severidade_padrao(dados.get("severidade", "")),
            "servico": _rotulo(dados.get("servico", "")),
            "perfil": _rotulo(dados.get("perfil", "")),
            "horario": _rotulo(dados.get("horario", "")),
            "recebido_em": recebido.isoformat() if recebido else "",
            "arquivado": bool(meta.get("arquivado")),
        }

    grupos = {}
    tickets_totais = set()
    total_ocorrencias = fora_periodo = sem_data = 0
    for reg in combinados.values():
        recebido_dt = None
        if reg.get("recebido_em"):
            with contextlib.suppress(ValueError):
                recebido_dt = instante(reg["recebido_em"])
        momento = _instante_falha(reg.get("horario", ""), recebido_dt, fuso_local)
        if momento is None:
            sem_data += 1
            continue
        if not (inicio_local <= momento <= fim_local):
            fora_periodo += 1
            continue
        total_ocorrencias += 1
        servidor = _rotulo(reg.get("servidor", ""))
        alerta = _rotulo(reg.get("alerta", ""))
        chave = (normalizar(servidor), normalizar(alerta))
        grupo = grupos.setdefault(chave, {
            "servidor": servidor,
            "alerta": alerta,
            "servico": "",
            "perfil": "",
            "severidade": "Não informado",
            "tickets": set(),
            "datas": [],
            "registros": [],
        })
        if reg.get("servico") and not grupo["servico"]:
            grupo["servico"] = _rotulo(reg["servico"])
        if reg.get("perfil") and not grupo["perfil"]:
            grupo["perfil"] = _rotulo(reg["perfil"])
        sev = severidade_padrao(reg.get("severidade", ""))
        if _PRIORIDADE_SEVERIDADE.get(sev, 0) > _PRIORIDADE_SEVERIDADE.get(grupo["severidade"], 0):
            grupo["severidade"] = sev
        ticket = reg.get("ticket", "").strip()
        if ticket_valido(ticket):
            ticket_norm = str(int(ticket))
            grupo["tickets"].add(ticket_norm)
            tickets_totais.add(ticket_norm)
        else:
            ticket_norm = ""
        grupo["datas"].append(momento)
        grupo["registros"].append({
            "id": reg["id"],
            "ticket": ticket_norm,
            "quando": momento.isoformat(),
            "hora": momento.strftime("%H:%M"),
            "dia": momento.date().isoformat(),
            "arquivado": bool(reg.get("arquivado")),
        })

    pontos_atencao = []
    demais = []
    for grupo in grupos.values():
        datas = sorted(grupo["datas"])
        por_dia = Counter(dt.date() for dt in datas)
        dias_distintos = len(por_dia)
        max_no_mesmo_dia = max(por_dia.values()) if por_dia else 0
        tickets = sorted(grupo["tickets"], key=int)
        qtd_ocorrencias = len(datas)
        horario_fixo = _detectar_horario_fixo(datas, tolerancia_min=tolerancia_min)
        motivos = []
        peso = 0
        if horario_fixo:
            motivos.append(f"HORÁRIO FIXO ~{horario_fixo['horario_medio']} (±{tolerancia_min}m) em {horario_fixo['dias']} dias")
            peso += 40
        if dias_distintos >= 3:
            motivos.append(f"RECORRÊNCIA DIÁRIA: {dias_distintos}/{dias} dias")
            peso += 25
        if max_no_mesmo_dia >= 3:
            motivos.append(f"RAJADA / FLAPPING: {max_no_mesmo_dia}x no mesmo dia")
            peso += 20
        elif max(len(tickets), qtd_ocorrencias) >= 5:
            motivos.append(f"ALTO VOLUME: {max(len(tickets), qtd_ocorrencias)} ocorrências na semana")
            peso += 15
        if grupo["severidade"] in ("Alta", "Desastre") and qtd_ocorrencias >= 2:
            motivos.append(f"CRITICIDADE ALTA REPETIDA: {grupo['severidade']} · {qtd_ocorrencias}x")
            peso += 30
        resumo = {
            "servidor": grupo["servidor"],
            "alerta": grupo["alerta"],
            "servico": grupo["servico"],
            "perfil": grupo["perfil"],
            "severidade": grupo["severidade"],
            "ocorrencias": qtd_ocorrencias,
            "tickets": tickets,
            "dias_distintos": dias_distintos,
            "max_no_mesmo_dia": max_no_mesmo_dia,
            "horarios": [dt.strftime("%H:%M") for dt in datas],
            "horario_fixo": horario_fixo,
            "motivos": motivos,
            "peso": peso,
            "primeiro": datas[0].isoformat(),
            "ultimo": datas[-1].isoformat(),
            "registros": grupo["registros"],
        }
        if motivos:
            pontos_atencao.append(resumo)
        else:
            demais.append(resumo)

    pontos_atencao.sort(key=lambda g: (-g["peso"], -g["dias_distintos"], -g["ocorrencias"], normalizar(g["servidor"]), normalizar(g["alerta"])))
    demais.sort(key=lambda g: (-g["ocorrencias"], normalizar(g["servidor"]), normalizar(g["alerta"])))
    return {
        "gerado_em": fim_local.isoformat(),
        "inicio": inicio_local.isoformat(),
        "fim": fim_local.isoformat(),
        "dias": dias,
        "tolerancia_min": tolerancia_min,
        "total_ocorrencias": total_ocorrencias,
        "tickets_distintos": len(tickets_totais),
        "grupos_distintos": len(grupos),
        "fora_periodo": fora_periodo,
        "sem_data": sem_data,
        "pontos_atencao": pontos_atencao,
        "demais": demais,
    }


def formatar_semanal(relatorio):
    r = relatorio
    linhas = [
        f"Relatório Semanal de Alertas — últimos {r['dias']} dias",
        f"Período: {r['inicio'][:16].replace('T', ' ')} até {r['fim'][:16].replace('T', ' ')}",
        f"Gerado em: {r['gerado_em'][:19].replace('T', ' ')}",
        f"Resumo: {r['total_ocorrencias']} ocorrência(s) | {r['tickets_distintos']} ticket(s) distinto(s) | "
        f"{r['grupos_distintos']} alerta(s) distintos | {len(r['pontos_atencao'])} ponto(s) de atenção",
        "",
        "=== PONTOS DE ATENÇÃO ===",
    ]
    if not r["pontos_atencao"]:
        linhas.append("Nenhum alerta atingiu os critérios de ponto de atenção nos últimos 7 dias.")
    for n, g in enumerate(r["pontos_atencao"], 1):
        host = g["servidor"] or "(host não informado)"
        alerta = g["alerta"] or "(alerta não informado)"
        etiquetas = " | ".join(g["motivos"])
        tickets_txt = ", ".join(g["tickets"]) if g["tickets"] else "sem ticket vinculado"
        linhas.extend([
            "",
            f"{n}. [{etiquetas}]",
            f"   {host} — {alerta}",
            f"   Severidade: {g['severidade']} | Serviço: {g['servico'] or 'não informado'} | "
            f"Ocorrências: {g['ocorrencias']} ({g['dias_distintos']}/{r['dias']} dias)",
            f"   Tickets ({len(g['tickets'])}): {tickets_txt}",
            f"   Horários registrados: {', '.join(g['horarios'])}",
        ])
    if r["demais"]:
        linhas.extend(["", "=== DEMAIS ALERTAS DA SEMANA ==="])
        for g in r["demais"]:
            host = g["servidor"] or "(host não informado)"
            alerta = g["alerta"] or "(alerta não informado)"
            tickets_txt = f" · Tickets: {', '.join(g['tickets'])}" if g["tickets"] else ""
            linhas.append(f"• {host} — {alerta} ({g['severidade']}, {g['ocorrencias']}x{tickets_txt})")
    linhas.extend([
        "",
        "Critérios de Ponto de Atenção (Zabbix 5): Horário fixo (>=3 dias na mesma faixa de "
        f"±{r['tolerancia_min']}m), Recorrência diária (>=3 dias distintos), Rajada/Flapping (>=3x no mesmo dia ou >=5x na semana) "
        "ou Criticidade Alta/Desastre repetida (>=2x).",
    ])
    return "\n".join(linhas)


def analisar_recorrencia(itens, inicio=None, fim=None, incluir_arquivados=False, por_ativo=False, em=None):
    if (inicio is None) != (fim is None):
        raise ValueError("Informe início e fim do período.")
    a, b = (instante(inicio), instante(fim)) if inicio is not None else (None, None)
    if a is not None and a >= b:
        raise ValueError("O fim deve ser posterior ao início.")
    grupos, tickets = {}, set()
    sem_ticket = sem_data = fora_periodo = arquivados = registros = 0
    for item in itens:
        dados, meta = item["dados"], item["meta"]
        if not any(dados.values()):
            continue
        if meta.get("arquivado") and not incluir_arquivados:
            arquivados += 1
            continue
        ticket = dados.get("ticket", "").strip()
        if not ticket_valido(ticket):
            sem_ticket += 1
            continue
        recebido = _recebido(meta)
        if recebido is None:
            sem_data += 1
            if a is not None:
                continue
        if a is not None and not a <= recebido < b:
            fora_periodo += 1
            continue
        registros += 1
        # Números com zeros iniciais representam o mesmo ticket Movidesk.
        ticket = str(int(ticket))
        tickets.add(ticket)
        campos = ("perfil", "servico", "alerta") + (("servidor",) if por_ativo else ())
        rotulos = {c: _rotulo(dados.get(c, "")) for c in campos}
        chave = tuple(normalizar(rotulos[c]) for c in campos)
        grupo = grupos.setdefault(chave, {"campos": rotulos, "tickets": set(), "registros": [], "datas": []})
        grupo["tickets"].add(ticket)
        if recebido is not None:
            grupo["datas"].append(recebido)
        grupo["registros"].append({"id": item["id"], "ticket": ticket,
            "servidor": dados.get("servidor", ""), "recebido": recebido.isoformat() if recebido else "",
            "arquivado": bool(meta.get("arquivado"))})
    ranking = []
    for grupo in grupos.values():
        ids = sorted(grupo["tickets"], key=int)
        ranking.append({"campos": grupo["campos"], "tickets": ids, "quantidade": len(ids),
            "percentual": 100 * len(ids) / len(tickets), "registros": grupo["registros"],
            "primeiro": min(grupo["datas"]).isoformat() if grupo["datas"] else "",
            "ultimo": max(grupo["datas"]).isoformat() if grupo["datas"] else ""})
    ranking.sort(key=lambda g: (-g["quantidade"], tuple(normalizar(v) for v in g["campos"].values())))
    return {"gerado_em": instante(em).isoformat(), "inicio": a.isoformat() if a else "",
        "fim": b.isoformat() if b else "", "incluir_arquivados": incluir_arquivados, "por_ativo": por_ativo,
        "tickets_distintos": len(tickets), "registros_analisados": registros, "sem_ticket": sem_ticket,
        "sem_data": sem_data, "fora_periodo": fora_periodo, "arquivados_excluidos": arquivados,
        "grupos_recorrentes": sum(g["quantidade"] >= 2 for g in ranking), "ranking": ranking}


def formatar_recorrencia(relatorio):
    r = relatorio
    linhas = ["Auditoria de recorrência — tickets da fila", f"Gerado em: {r['gerado_em']}",
        "Escopo: fila local completa, independentemente dos filtros visuais; não consulta o histórico remoto.",
        "Arquivados: " + ("incluídos" if r["incluir_arquivados"] else "excluídos"),
        (f"Recebimento local: [{r['inicio']}, {r['fim']})" if r["inicio"] else "Período: todos os registros disponíveis"),
        "Agrupamento: perfil + serviço + resumo" + (" + ativo" if r["por_ativo"] else ""),
        "Comparação ignora caixa, acentos e espaços repetidos; números e demais diferenças são preservados.",
        "Um ticket conta uma vez por grupo. Um mesmo ticket em grupos diferentes pode elevar a soma dos percentuais acima de 100%.",
        "Recorrência indica dois ou mais tickets distintos com o mesmo agrupamento; não comprova causa comum.", "",
        f"Tickets distintos: {r['tickets_distintos']} | Registros analisados: {r['registros_analisados']}",
        f"Grupos recorrentes: {r['grupos_recorrentes']}",
        f"Sem ticket válido (excluídos): {r['sem_ticket']} | Arquivados excluídos: {r['arquivados_excluidos']}",
        f"Sem data de recebimento: {r['sem_data']} ({'excluídos pelo filtro' if r['inicio'] else 'incluídos'})",
        f"Fora do período: {r['fora_periodo']}", "", "Ranking de problemas"]
    if not r["ranking"]:
        linhas.append("Nenhum ticket encontrado para os critérios selecionados.")
    for n, grupo in enumerate(r["ranking"], 1):
        campos = grupo["campos"]
        linhas.extend(["", f"{n}. {campos['alerta'] or '(resumo não informado)'}",
            f"Perfil: {campos['perfil'] or 'não informado'} | Serviço: {campos['servico'] or 'não informado'}"])
        if r["por_ativo"]:
            linhas.append(f"Ativo: {campos['servidor'] or 'não informado'}")
        linhas.extend([f"Frequência: {grupo['quantidade']} ticket(s) distinto(s) — {grupo['percentual']:.1f}% dos tickets analisados",
            "Tickets: " + ", ".join(grupo["tickets"]),
            f"Primeiro / último recebimento local: {grupo['primeiro'] or 'sem data'} / {grupo['ultimo'] or 'sem data'}",
            "Referências da fila:"])
        for registro in grupo["registros"]:
            linhas.append(f"  Ticket {registro['ticket']} | Ativo: {_rotulo(registro['servidor']) or 'não informado'} | "
                          f"Recebido: {registro['recebido'] or 'sem data'} | Atendimento {registro['id']}"
                          + (" | Arquivado" if registro["arquivado"] else ""))
    return "\n".join(linhas)
