"""Interface Tkinter e coordenação dos eventos dos workers."""

import contextlib
import gc
import logging
import queue
import subprocess
import time
import tkinter as tk
from dataclasses import replace
from tkinter import messagebox, ttk

import pyperclip
from PIL import Image, ImageGrab, ImageTk

from .atendimento import (
    MODELOS,
    MODELOS_ABERTURA,
    ROTULOS_CAMPOS,
    STATUS_PREENCHIMENTO,
    agora,
    etapa_incidente,
    link_ticket,
    normalizar,
    pendencias_incidente,
    proxima_acao,
    ticket_valido,
)
from .comunicados import (
    gerar_assunto_email,
    gerar_html_email,
    gerar_template,
    validar_dados,
)
from .concorrencia import disparar_operacao
from .configuracao import carregar_config, diretorio_aplicacao, preparar_config_apis
from .configuracao import salvar_nome_operador as gravar_nome_operador
from .domain.reconciliacao import mesclar_atendimento
from .edge_bridge import abrir_no_edge, preparar_extensao
from .extracao import extrair_dados
from .extracao_local import CacheExtracao
from .historico_atendimento import instante, pendente_operacional, registrar_evento
from .incidentes import CAMPOS_EVENTO, FilaIncidentes, importar_eventos
from .incidentes import CAMPOS_FORMULARIO as CAMPOS
from .infra.clipboard_windows import copiar_html_texto, copiar_imagem
from .infra.logging_local import configurar_logging
from .infra.persistencia import ExclusividadeDados
from .movidesk import MovideskWorker
from .rascunhos import RascunhoWorker
from .recorrencia import registrar_historico_semanal
from .regras_operacionais import avaliar_regras
from .services.evidencias import preparar_miniatura
from .services.monitoramento_zabbix import (
    preparar_item_verificacao,
    selecionar_itens_para_verificar,
)
from .services.perfis import ler_perfis
from .tokens_ia import ConsumoIA
from .ui.comunicacao_view import montar_comunicacao
from .ui.formularios import dica
from .ui.monitoramento_view import montar_monitoramento
from .ui.painel_fila import PainelFila
from .ui.recortes_email import (
    CAMPOS_RECORTE,
    EditorRecortes,
    VisualizadorImagem,
    montar_recortes,
)
from .ui.tarefas import TarefasUI
from .versao import __version__


class NOCFlow:
    def __init__(self, root, config=None):
        # Objetos Tcl de janelas anteriores devem ser coletados na thread gráfica,
        # antes de iniciar workers que poderiam disparar o coletor cíclico.
        gc.collect()
        self.root = root
        self.config = replace(config or carregar_config(diretorio_aplicacao()), confirmar_ia=self.confirmar_envio_ia)
        self.eventos = queue.Queue()
        self.imagem = None
        self.imagem_extracao = None
        self.recortes_email = {}
        self.miniatura = None
        self.miniatura_chave = None
        self.miniatura_previa = None
        self.miniatura_previa_chave = None
        self.imagem_after = None
        self.operacao = None
        self.sequencia = 0
        self.revisao = 0
        self.carregando = True
        self.fechando = False
        self.atualizando = False
        self.save_after = None
        self.poll_after = None
        self.ultimo_erro = ""
        self.anterior = None
        self.removidos = []
        self.vinculos_retorno = {}
        self.recebidos = []
        self.ids_seletor = []
        self.nome_em_edicao = not bool(self.config.nome_operador)
        self.estado_conexao = "desconectado"
        self.perfis_operacionais = []
        self.perfis_chave = None
        self.perfis_arquivo = None
        self.perfis_consulta = 0
        self.erro_perfis = ""
        self.central = None
        self.ultima_agenda = 0
        self.ultimo_monitoramento = 0
        self.ultima_solicitacao_monitoramento = 0
        self.verificando_monitoramento = False
        self.inicio_verificacao_monitoramento = 0
        self.timeout_verificacao_monitoramento = 60
        self.monitoramento_auto = tk.BooleanVar(root, True)
        self.monitoramento_filtro = tk.StringVar(root, "Todos")
        self.monitoramento_ordem = ("status", False)
        self.monitoramento_resumo = tk.StringVar(root, "Conecte o Zabbix para acompanhar status PROBLEM / RESOLVED.")
        self.fila = FilaIncidentes()
        self.cache_extracao = CacheExtracao()
        self.importacoes_pendentes = []
        self.avisos_extracao = []
        self.metricas_extracao = {}
        self.tokens_extracao = 0
        self.inicio_operacao = 0
        self.vars = {campo: tk.StringVar(root) for campo in CAMPOS}
        self.erros = {campo: tk.StringVar(root) for campo in CAMPOS}
        self.entradas = {}
        self.status = tk.StringVar(root, "Recuperando rascunho…")
        self.status_rascunho = tk.StringVar(root, "")
        self.tempo = tk.StringVar(root, "")
        self.assunto_email = tk.StringVar(root, "")
        self.canal = tk.StringVar(root, "WhatsApp")
        self.nome_operador = tk.StringVar(root, self.config.nome_operador)
        self.nome_resumo = tk.StringVar(root)
        self.modelo_comunicado = tk.StringVar(root, "Abertura normal")
        self.texto_atualizacao = tk.StringVar(root)
        self.copias_resumo = tk.StringVar(root)
        self.evidencia_escolha = tk.StringVar(root, "Print completo")
        self.evidencia_resumo = tk.StringVar(root, "Sem print")
        self.proxima_acao = tk.StringVar(root)
        self.conexao_resumo = tk.StringVar(root, "○ Zabbix: desconectado")
        self.consumo_ia = ConsumoIA()
        self.resumo_tokens = tk.StringVar(root, self.consumo_ia.resumo(self.config))

        self.root.title(f"NOCFlow {__version__}")
        altura = min(720, self.root.winfo_screenheight() - 90)
        self.root.geometry(f"900x{max(520, altura)}")
        self.root.minsize(600, 520)
        self.root.protocol("WM_DELETE_WINDOW", self.fechar)
        self.montar_interface()
        self.tarefas = TarefasUI(root, self.exibir_erro)
        self.destinatarios.carregar()
        for campo, variavel in self.vars.items():
            variavel.trace_add("write", lambda *_, c=campo: self.alterado(c))
        self.nome_operador.trace_add("write", lambda *_: self.atualizar_previews())
        self.texto_atualizacao.trace_add("write", self.comunicacao_alterada)
        self.root.bind("<Control-n>", lambda _: self.novo_incidente())
        self.root.bind("<Control-Shift-V>", lambda _: self.ler_print())
        self.root.bind("<Control-i>", lambda _: self.importar_clipboard())
        self.root.bind("<Alt-Key-1>", lambda _: self.selecionar_canal_rapido("WhatsApp"))
        self.root.bind("<Alt-Key-2>", lambda _: self.selecionar_canal_rapido("Teams"))
        self.root.bind("<Alt-Key-3>", lambda _: self.selecionar_canal_rapido("E-mail"))
        self.root.bind("<MouseWheel>", self.rolar)

        self.movidesk = MovideskWorker(self.config, self.eventos)
        self.rascunho = RascunhoWorker(self.config, self.eventos)
        self.movidesk.start()
        self.rascunho.start()
        self.atualizar_controles()
        self.atualizar_menu()
        self.poll_after = self.root.after(100, self.processar_eventos)

    # ---------- interface ----------

    def montar_interface(self):
        estilo = ttk.Style(self.root)
        with contextlib.suppress(tk.TclError):
            estilo.theme_use("clam")
        self.root.configure(background="#f6f7f9")
        estilo.configure(".", font=("Segoe UI", 10), background="#f6f7f9", foreground="#182230")
        estilo.configure("TButton", padding=(10, 6))
        estilo.configure("Compacto.TButton", padding=(7, 3))
        estilo.configure("Canal.TButton", padding=(10, 4))
        estilo.configure("CanalAtivo.TButton", padding=(10, 4), background="#215dcc", foreground="white", borderwidth=0)
        estilo.map("CanalAtivo.TButton", background=[("disabled", "#dfe5ed"), ("active", "#194ba8")],
                   foreground=[("disabled", "#667085")])
        estilo.configure("TEntry", padding=4, fieldbackground="white")
        estilo.map("TEntry", fieldbackground=[("readonly", "white"), ("disabled", "#eef1f5")])
        estilo.configure("TCombobox", padding=4, fieldbackground="white", background="white")
        estilo.map("TCombobox",
                   fieldbackground=[("readonly", "white"), ("disabled", "#eef1f5")],
                   background=[("readonly", "white"), ("disabled", "#eef1f5")],
                   foreground=[("readonly", "#182230"), ("disabled", "#667085")])
        estilo.configure("TNotebook.Tab", padding=(16, 7), background="#e4e7ec", foreground="#475467")
        estilo.map("TNotebook.Tab",
                   background=[("selected", "white"), ("active", "#eef2f6")],
                   foreground=[("selected", "#182230")])
        estilo.configure("Titulo.TLabel", font=("Segoe UI", 16, "bold"))
        estilo.configure("Discreto.TLabel", foreground="#667085", font=("Segoe UI", 9))
        estilo.configure("Conectado.TLabel", foreground="#15803d", font=("Segoe UI", 9, "bold"))
        estilo.configure("AlertaConexao.TLabel", foreground="#b45309", font=("Segoe UI", 9, "bold"))
        estilo.configure("Erro.TLabel", foreground="#b42318", font=("Segoe UI", 9))
        estilo.configure("Principal.TButton", background="#215dcc", foreground="white", borderwidth=0)
        estilo.map("Principal.TButton", background=[("disabled", "#dfe5ed"), ("active", "#194ba8")],
                   foreground=[("disabled", "#667085")])
        estilo.configure("Perigo.TButton", padding=(7, 3), foreground="#b42318")
        estilo.map("Perigo.TButton", background=[("active", "#fef2f2")],
                   foreground=[("disabled", "#98a2b3"), ("active", "#912018")])

        topo = ttk.Frame(self.root, padding=(16, 10, 16, 4))
        topo.pack(fill="x")
        ttk.Label(topo, text="NOCFlow", style="Titulo.TLabel").pack(side="left")
        self.seletor_fila = ttk.Combobox(topo, state="readonly", width=34)
        self.seletor_fila.pack(side="left", fill="x", expand=True, padx=(16, 8))
        self.seletor_fila.bind("<<ComboboxSelected>>", self.selecionar_incidente)
        self.btn_fila = ttk.Button(topo, text="Fila", command=self.alternar_fila)
        self.btn_fila.pack(side="left", padx=(0, 6))
        dica(self.btn_fila, "Abrir ou recolher o painel completo da fila de incidentes")
        self.btn_novo = ttk.Button(topo, text="+ Novo", width=8, command=self.novo_incidente)
        self.btn_novo.pack(side="left", padx=(0, 6))
        dica(self.btn_novo, "Novo incidente em branco (Ctrl+N)")
        self.btn_mais = ttk.Menubutton(topo, text="⋯", width=3)
        self.btn_mais.pack(side="left")
        dica(self.btn_mais, "Mais ações: prints, IA, extensão, configurações e fila")
        self.menu_mais = tk.Menu(self.btn_mais, tearoff=False)
        self.btn_mais.configure(menu=self.menu_mais)
        self.acoes_menu = {}
        itens = (
            ("conectar", "Conectar Zabbix", self.conectar_zabbix),
            None,
            ("capturar", "Guardar print sem extrair", self.capturar_print),
            ("reler", "Reler print guardado", lambda: self.extrair_com_ia(False)),
            ("ia", "Completar com IA", self.extrair_com_ia),
            ("copiar_print", "Copiar print", self.copiar_print),
            None,
            ("extensao", "Instalar extensão do Edge", self.configurar_extensao),
            ("config", "Configurações", self.configurar_apis),
            ("consumo", "Consumo e detalhes", self.mostrar_tokens),
            None,
            ("desfazer", "Desfazer novo incidente", self.desfazer_novo),
            ("arquivar", "Arquivar / reabrir atendimento", self.arquivar_incidente),
            ("remover", "Remover incidente da fila", self.remover_incidente),
            ("restaurar", "Desfazer remoção", self.desfazer_remocao),
            ("atendimento", "Detalhes e atualizações do atendimento", self.detalhes_atendimento),
        )
        for item in itens:
            if item is None:
                self.menu_mais.add_separator()
            else:
                chave, rotulo, comando = item
                self.menu_mais.add_command(label=rotulo, command=comando)
                self.acoes_menu[chave] = self.menu_mais.index("end")

        conexao = ttk.Frame(self.root, padding=(16, 0, 16, 8))
        conexao.pack(fill="x")
        self.label_conexao = ttk.Label(conexao, textvariable=self.conexao_resumo, style="Discreto.TLabel")
        self.label_conexao.pack(side="left")
        self.btn_conectar = ttk.Button(conexao, text="Conectar", style="Compacto.TButton", command=self.conectar_zabbix)
        self.btn_conectar.pack(side="left", padx=(8, 0))
        self.btn_operacao = ttk.Button(conexao, text="Central", style="Compacto.TButton", command=self.abrir_central)
        self.btn_operacao.pack(side="right")
        dica(self.btn_operacao, "Central operacional: acompanhamento, pendências, agenda, base e relatórios")
        self.btn_relatorio_semanal = ttk.Button(conexao, text="Relatório semanal", style="Compacto.TButton", command=self.abrir_relatorio_semanal)
        self.btn_relatorio_semanal.pack(side="right", padx=(0, 6))
        dica(self.btn_relatorio_semanal, "Gerar relatório semanal dos últimos 7 dias com pontos de atenção")
        self.btn_recebidos = ttk.Button(conexao, style="Compacto.TButton", command=self.ver_recebidos)
        self.painel_fila = PainelFila(
            self.root,
            self.selecionar_da_lista,
            self.arquivar_incidente,
            self.remover_incidente,
            self.limpar_fila,
        )

        rodape = ttk.Frame(self.root, padding=(16, 2, 16, 8))
        rodape.pack(side="bottom", fill="x")
        self.progresso = ttk.Progressbar(rodape, mode="indeterminate")
        linha_status = ttk.Frame(rodape)
        linha_status.pack(fill="x")
        self.status_label = ttk.Label(linha_status, textvariable=self.status, wraplength=600, style="Discreto.TLabel")
        self.status_label.pack(side="left", fill="x", expand=True)
        ttk.Label(linha_status, textvariable=self.status_rascunho, style="Discreto.TLabel").pack(side="right", padx=(8, 0))
        ttk.Label(linha_status, textvariable=self.tempo, style="Discreto.TLabel").pack(side="right", padx=(8, 0))
        self.btn_detalhes = ttk.Button(rodape, text="Detalhes", style="Compacto.TButton", command=self.detalhes_erro)
        rodape.bind("<Configure>", lambda e: self.status_label.configure(wraplength=max(200, e.width - 140)))

        acoes = ttk.Frame(self.root, padding=(16, 8, 16, 4))
        acoes.pack(side="bottom", fill="x")
        ttk.Separator(self.root, orient="horizontal").pack(side="bottom", fill="x", padx=16, pady=(4, 0))
        linha_acoes = ttk.Frame(acoes)
        linha_acoes.pack(fill="x")
        ticket_area = ttk.Frame(linha_acoes)
        ticket_area.pack(side="left", fill="x", expand=True)
        ttk.Label(ticket_area, text="Ticket", style="Discreto.TLabel").pack(side="left", padx=(0, 6))
        ticket_linha = ttk.Frame(ticket_area)
        ticket_linha.pack(side="left", fill="x", expand=True)
        self.entradas["ticket"] = ttk.Entry(ticket_linha, textvariable=self.vars["ticket"], width=16)
        self.entradas["ticket"].pack(side="left")
        self.entradas["ticket"].bind("<FocusIn>", lambda _: self.mostrar_campo(self.entradas["ticket"]))
        self.erro_ticket = ttk.Label(ticket_linha, textvariable=self.erros["ticket"], style="Erro.TLabel")
        self.erro_ticket.pack(side="left", padx=(8, 0))
        self.btn_movidesk = ttk.Button(linha_acoes, text="Criar ticket", style="Principal.TButton",
                                        command=self.preencher_movidesk)
        self.btn_comunicado = ttk.Button(linha_acoes, text="Copiar WhatsApp", style="Principal.TButton",
                                          command=lambda: self.copiar_comunicado(self.canal.get()))

        self.paginas = ttk.Notebook(self.root)
        self.paginas.pack(fill="both", expand=True, padx=16)
        self.pagina_incidente = ttk.Frame(self.paginas)
        self.pagina_comunicar = ttk.Frame(self.paginas, padding=(12, 8))
        self.pagina_monitoramento = ttk.Frame(self.paginas, padding=(12, 10))
        self.paginas.add(self.pagina_incidente, text="Incidente")
        self.paginas.add(self.pagina_comunicar, text="Comunicar")
        self.paginas.add(self.pagina_monitoramento, text="Monitoramento")
        self.paginas.bind("<<NotebookTabChanged>>", self.mudar_pagina)

        area = ttk.Frame(self.pagina_incidente)
        area.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(area, highlightthickness=0, background="#f6f7f9")
        barra = ttk.Scrollbar(area, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.conteudo = ttk.Frame(self.canvas, padding=(12, 12))
        janela = self.canvas.create_window((0, 0), window=self.conteudo, anchor="nw")
        self.conteudo.bind("<Configure>", lambda _: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(janela, width=e.width))

        entrada = ttk.Frame(self.conteudo)
        entrada.pack(fill="x", pady=(0, 10))
        self.btn_importar = ttk.Button(entrada, text="Importar dados", command=self.importar_clipboard)
        self.btn_importar.pack(side="left", padx=(0, 8))
        dica(self.btn_importar, "Importar JSON copiado do Zabbix (Ctrl+I)")
        self.btn_ler_print = ttk.Button(entrada, text="Ler print", command=self.ler_print)
        self.btn_ler_print.pack(side="left")
        if self.config.ia_automatica:
            self.btn_ler_print.configure(text="Ler print + IA")
        dica(self.btn_ler_print, "Ler imagem da área de transferência (Win+Shift+S / Ctrl+Shift+V)")

        campos = ttk.Frame(self.conteudo)
        campos.pack(fill="x")
        campos.columnconfigure((0, 1), weight=1, uniform="campos")
        for rotulo, campo, linha, coluna, largura in (
            ("Alerta / resumo *", "alerta", 0, 0, 2),
            ("Servidor (alertas Zabbix)", "servidor", 1, 0, 1),
            ("Severidade", "severidade", 1, 1, 1),
            ("Dados operacionais", "situacao", 2, 0, 2),
            ("Horário", "horario", 3, 0, 1),
            ("Link Zabbix", "link_zabbix", 3, 1, 1),
        ):
            self.criar_campo(campos, rotulo, campo, linha=linha, coluna=coluna, colunas=largura)

        evidencia = ttk.Frame(self.conteudo, padding=(4, 6))
        evidencia.pack(fill="x")
        ttk.Label(evidencia, textvariable=self.evidencia_resumo, style="Discreto.TLabel").pack(side="left")
        ttk.Button(evidencia, text="Comunicar & Print →", style="Compacto.TButton", command=self.mostrar_evidencias).pack(side="right")

        montar_comunicacao(self)
        montar_monitoramento(self)
        self.btns_copiar = (self.btn_comunicado, self.btn_assunto)
        self.atualizar_nome_operador()
        self.mudar_canal()
        self.mudar_pagina()
        self.atualizar_previews()
        self.atualizar_fila()

    def criar_campo(self, pai, rotulo, campo, linha=None, coluna=None, colunas=1):
        frame = ttk.Frame(pai)
        if linha is None:
            frame.pack(fill="x", pady=(0, 8))
        else:
            frame.grid(row=linha, column=coluna, columnspan=colunas, sticky="ew", padx=4, pady=(0, 8))
        ttk.Label(frame, text=rotulo, style="Discreto.TLabel").pack(anchor="w")
        if campo == "situacao":
            entrada = tk.Text(frame, height=3, wrap="word", font=("Segoe UI", 10), width=1, undo=True,
                              relief="flat", highlightthickness=1, highlightbackground="#d0d5dd",
                              highlightcolor="#215dcc", padx=8, pady=8, background="white")
            entrada.bind("<<Modified>>", self.situacao_alterada)
        elif campo == "severidade":
            entrada = ttk.Combobox(frame, textvariable=self.vars[campo], values=(
                "Não classificado", "Informação", "Aviso", "Média", "Alta", "Desastre"))
            entrada.pack(fill="x", pady=(2, 0))
        elif campo == "link_zabbix":
            linha_link = ttk.Frame(frame)
            linha_link.pack(fill="x", pady=(2, 0))
            entrada = ttk.Entry(linha_link, textvariable=self.vars[campo])
            entrada.pack(side="left", fill="x", expand=True)
            self.btn_abrir_zabbix = ttk.Button(
                linha_link,
                text="Abrir ↗",
                style="Compacto.TButton",
                command=self.abrir_link_zabbix,
            )
            self.btn_abrir_zabbix.pack(side="right", padx=(6, 0))
        else:
            entrada = ttk.Entry(frame, textvariable=self.vars[campo])
            entrada.pack(fill="x", pady=(2, 0))
        if campo == "situacao":
            entrada.pack(fill="x", pady=(2, 0))
        entrada.bind("<FocusIn>", lambda _: self.mostrar_campo(entrada))
        self.entradas[campo] = entrada
        aviso = ttk.Label(frame, textvariable=self.erros[campo], style="Erro.TLabel")

        def mostrar_erro(*_):
            if self.erros[campo].get():
                aviso.pack(anchor="w")
            else:
                aviso.pack_forget()

        self.erros[campo].trace_add("write", mostrar_erro)

    def mudar_pagina(self, _=None):
        try:
            comunicar = self.paginas.select() == str(self.pagina_comunicar)
        except tk.TclError:
            comunicar = False
        self.btn_movidesk.pack_forget()
        self.btn_comunicado.pack_forget()
        (self.btn_comunicado if comunicar else self.btn_movidesk).pack(side="right", padx=(12, 0))
        self.agendar_miniatura()

    def selecionar_canal_rapido(self, canal):
        if self.operacao or self.carregando or self.fechando:
            return
        if self.canal.get() != canal:
            self.canal.set(canal)
            self.mudar_canal()

    def atualizar_botoes_canal(self):
        if not hasattr(self, "botoes_canal"):
            return
        item = self.fila.obter()
        copias = item["meta"].get("copias", {}) if item else {}
        atual = self.canal.get()
        for canal, botao in self.botoes_canal.items():
            rotulo = f"{canal} ✓" if copias.get(canal, {}).get("em") else canal
            estilo = "CanalAtivo.TButton" if canal == atual else "Canal.TButton"
            botao.configure(text=rotulo, style=estilo)

    def mudar_canal(self, _=None):
        for frame in self.campos_canal.values():
            frame.pack_forget()
        self.campos_canal[self.canal.get()].pack(fill="x")
        rotulos_copia = {"WhatsApp": "Copiar WhatsApp", "Teams": "Copiar Teams", "E-mail": "Copiar e-mail"}
        self.btn_comunicado.configure(text=rotulos_copia.get(self.canal.get(), "Copiar mensagem"))
        self.mostrar_opcoes_modelo()
        self.atualizar_previews()

    def mostrar_opcoes_modelo(self):
        self.atualizacao_area.pack_forget()
        self.acionamento_email.pack_forget()
        if self.modelo_comunicado.get() not in MODELOS_ABERTURA:
            self.atualizacao_area.pack(fill="x", before=self.area_previa, pady=(0, 4))
            if self.modelo_comunicado.get() == "Acionamento" and self.canal.get() == "E-mail":
                self.acionamento_email.pack(fill="x", pady=(0, 4))

    def mudar_modelo(self, _=None):
        self.mostrar_opcoes_modelo()
        self.comunicacao_alterada()

    def comunicacao_alterada(self, *_):
        self.atualizar_previews()
        if not self.carregando and not self.atualizando and not self.fechando:
            self.revisao += 1
            self.agendar_salvamento()

    def mostrar_evidencias(self):
        self.recolher_fila()
        self.paginas.select(self.pagina_comunicar)

    def ampliar_previa(self):
        janela = tk.Toplevel(self.root)
        janela.title(f"Prévia · {self.canal.get()} · {self.modelo_comunicado.get()}")
        janela.transient(self.root)
        janela.geometry("700x500")
        barra = ttk.Scrollbar(janela, orient="vertical")
        barra.pack(side="right", fill="y")
        texto = tk.Text(janela, wrap="word", font=("Segoe UI", 11), padx=16, pady=16, yscrollcommand=barra.set)
        texto.insert("1.0", self.previa.get("1.0", "end-1c").rstrip("\n"))
        if self.canal.get() == "E-mail":
            imagem = self.imagem
            caixas = dict(self.recortes_email) if self.evidencia_escolha.get() == "Recorte" else None
            if imagem is not None:
                def mostrar(copia):
                    if not janela.winfo_exists():
                        return
                    janela.foto_evidencia = ImageTk.PhotoImage(copia, master=janela)
                    texto.configure(state="normal")
                    texto.insert("end", "\n\n")
                    texto.image_create("end", image=janela.foto_evidencia)
                    texto.configure(state="disabled")
                self.tarefas.enviar("ampliar_previa", lambda: preparar_miniatura(imagem, (620, 320), caixas), mostrar)
        texto.configure(state="disabled")
        texto.pack(fill="both", expand=True)
        barra.configure(command=texto.yview)
        janela.bind("<Escape>", lambda _: janela.destroy())

    def ampliar_imagem(self):
        if self.imagem is not None and not self.fechando:
            VisualizadorImagem(self.root, self.imagem)

    def escolher_evidencia(self, _=None):
        if self.evidencia_escolha.get() == "Recorte" and not all(c in self.recortes_email for c in CAMPOS_RECORTE):
            self.evidencia_escolha.set("Print completo")
            self.informar("Selecione os três recortes antes de usá-los no ticket.")
            return
        self.revisao += 1
        self.guardar_incidente()
        self.atualizar_resumo_evidencia()
        self.atualizar_previews()
        self.agendar_salvamento()

    def atualizar_resumo_evidencia(self):
        if self.imagem is None:
            self.evidencia_resumo.set("Sem print · Adicione uma evidência se necessário.")
        else:
            recortes = len(self.recortes_email)
            self.evidencia_resumo.set(f"{self.imagem.width} × {self.imagem.height}px · {recortes}/3 recortes · Ticket: {self.evidencia_escolha.get().lower()}")

    def atualizar_nome_operador(self):
        self.nome_compacto.pack_forget()
        self.linha_nome.pack_forget()
        self.nome_resumo.set(f"{self.config.nome_operador} - NOC Dataside" if self.config.nome_operador else "NOC Dataside · Nome não informado")
        (self.linha_nome if self.nome_em_edicao else self.nome_compacto).pack(fill="x")

    def editar_nome_operador(self):
        self.nome_em_edicao = True
        self.atualizar_nome_operador()
        self.entrada_nome_operador.focus_set()

    # ---------- fila ----------

    def guardar_incidente(self):
        item = self.fila.obter()
        if item is None:
            return
        dados = self.obter_dados()
        if not self.carregando:
            if dados.get("alerta") and not item["dados"].get("alerta") and not item["meta"].get("recebido_em"):
                registrar_evento(item, "Recebido", "Atendimento registrado localmente.", self.config.nome_operador)
            if ticket_valido(dados.get("ticket")) and dados["ticket"] != item["dados"].get("ticket"):
                registrar_evento(item, "Ticket vinculado", dados["ticket"], self.config.nome_operador)
        item["dados"] = dados
        item["imagem"] = self.imagem
        item["meta"]["recortes"] = dict(self.recortes_email)
        item["meta"]["evidencia_ticket"] = "recorte" if self.evidencia_escolha.get() == "Recorte" else "original"
        item["meta"]["comunicacao"] = {"modelo": self.modelo_comunicado.get(), "texto": self.texto_atualizacao.get()}

    def atualizar_fila(self):
        valores = []
        itens = [i for i in self.fila.itens if not i["meta"].get("arquivado") or i["id"] == self.fila.ativo]
        self.ids_seletor = [i["id"] for i in itens]
        for n, item in enumerate(itens, 1):
            d = item["dados"]
            base = f"{n}. {d.get('servidor') or 'Novo'} — {d.get('alerta') or 'sem alerta'}"[:90]
            if d.get("ticket"):
                base += f" · {d['ticket']}"
            valores.append(base)
        self.seletor_fila.configure(values=valores)
        try:
            indice = self.ids_seletor.index(self.fila.ativo)
        except ValueError:
            indice = 0
        if valores:
            self.seletor_fila.current(indice)
        self.btn_fila.configure(text="Voltar" if self.painel_fila.winfo_manager() else f"Fila ({len(self.fila.itens)})")
        self.painel_fila.atualizar(self.fila.itens, self.fila.ativo)
        self.atualizar_monitoramento()
        self.atualizar_fluxo()

    def ativar_incidente(self, identificador, revisar=True):
        self.fila.ativo = identificador
        item = self.fila.obter()
        if revisar and any(item["dados"].values()):
            item["meta"]["em_revisao"] = True
        self.definir_dados(item["dados"])
        self.definir_imagem(item["imagem"], restaurar=True)
        self.atualizando = True
        try:
            comunicacao = item["meta"].get("comunicacao", {})
            self.modelo_comunicado.set(comunicacao.get("modelo") if comunicacao.get("modelo") in MODELOS else "Abertura normal")
            self.texto_atualizacao.set(comunicacao.get("texto", ""))
        finally:
            self.atualizando = False
        self.mostrar_opcoes_modelo()
        self.atualizar_previews()
        self.recebidos = [i for i in self.recebidos if i != identificador]
        self.atualizar_recebidos()
        self.atualizar_fila()
        self.atualizar_menu()
        self.revisao += 1
        self.agendar_salvamento()

    def selecionar_incidente(self, _=None):
        if self.operacao or self.carregando or self.fechando:
            return
        indice = self.seletor_fila.current()
        if 0 <= indice < len(self.ids_seletor):
            self.guardar_incidente()
            self.ativar_incidente(self.ids_seletor[indice])
            self.recolher_fila()

    def selecionar_da_lista(self, identificador):
        if not self.operacao and not self.carregando and not self.fechando and self.fila.obter(identificador):
            self.guardar_incidente()
            self.ativar_incidente(identificador)
            self.recolher_fila()

    def alternar_fila(self):
        if self.painel_fila.winfo_manager():
            self.recolher_fila()
        else:
            self.guardar_incidente()
            self.atualizar_fila()
            self.paginas.pack_forget()
            self.painel_fila.pack(fill="both", expand=True)
            self.btn_fila.configure(text="Voltar")

    def recolher_fila(self):
        if self.painel_fila.winfo_manager():
            self.painel_fila.pack_forget()
            self.paginas.pack(fill="both", expand=True, padx=16)
            self.btn_fila.configure(text=f"Fila ({len(self.fila.itens)})")

    def proximo_pendente(self):
        if self.operacao or self.carregando or self.fechando:
            return
        self.guardar_incidente()
        itens = self.fila.itens
        indice = next((n for n, i in enumerate(itens) if i["id"] == self.fila.ativo), 0)
        for item in itens[indice + 1:] + itens[:indice + 1]:
            if not item["meta"].get("arquivado") and etapa_incidente(item) != "Aguardando ticket" and (
                pendente_operacional(item)
            ):
                self.ativar_incidente(item["id"])
                self.recolher_fila()
                self.paginas.select(self.pagina_comunicar if ticket_valido(item["dados"].get("ticket")) else self.pagina_incidente)
                return
        self.informar("Nenhum atendimento com comunicação pendente ou acompanhamento vencido.")

    def arquivar_incidente(self):
        if self.operacao or self.carregando or self.fechando:
            return
        self.guardar_incidente()
        meta = self.fila.obter()["meta"]
        meta["arquivado"] = not meta.get("arquivado", False)
        meta["arquivado_em"] = agora() if meta["arquivado"] else ""
        self.revisao += 1
        self.salvar_rascunho()
        self.atualizar_controles()
        self.informar("Atendimento arquivado." if meta["arquivado"] else "Atendimento reaberto.")

    def atualizar_recebidos(self):
        self.recebidos = [i for i in self.recebidos if self.fila.obter(i)]
        if self.recebidos:
            self.btn_recebidos.configure(text=f"{len(self.recebidos)} recebido(s) · Ver")
            self.btn_recebidos.pack(side="right")
        else:
            self.btn_recebidos.pack_forget()

    def ver_recebidos(self):
        if self.recebidos:
            self.selecionar_da_lista(self.recebidos[0])

    def remover_incidente(self):
        if self.operacao or self.carregando or self.fechando:
            return
        self.guardar_incidente()
        atual = self.fila.obter()
        if atual in self.fila.itens:
            registrar_historico_semanal(self.fila.operacional, [atual])
            self.removidos.append((self.fila.itens.index(atual), atual))
            self.removidos = self.removidos[-20:]
            self.fila.itens.remove(atual)
        if not self.fila.itens:
            self.fila.novo()
        self.anterior = None
        self.ativar_incidente(self.fila.itens[0]["id"])
        self.informar("Incidente removido. Use ⋯ > Desfazer remoção para recuperá-lo.")

    def limpar_fila(self):
        if self.operacao or self.carregando or self.fechando:
            return
        self.guardar_incidente()
        preenchidos = [i for i in self.fila.itens if any(i["dados"].values()) or i["imagem"] is not None]
        if not preenchidos:
            self.informar("A fila já está vazia.")
            return
        aguardando = sum(i["meta"].get("pedido", {}).get("estado") in ("abrindo", "aguardando") for i in preenchidos)
        aviso_extra = (
            f"\n\nAtenção: {aguardando} item(ns) ainda aguarda(m) retorno de ticket do Movidesk."
            if aguardando else ""
        )
        confirmado = messagebox.askyesno(
            "Limpar fila",
            f"Remover todos os {len(preenchidos)} incidente(s) da fila?\n"
            "Os metadados serão preservados no histórico do Relatório semanal (30 dias)."
            + aviso_extra,
            parent=self.root,
        )
        if not confirmado:
            return
        registrar_historico_semanal(self.fila.operacional, preenchidos)
        for indice, item in enumerate(preenchidos):
            self.removidos.append((indice, item))
        self.removidos = self.removidos[-20:]
        self.fila.itens.clear()
        self.fila.novo()
        self.recebidos.clear()
        self.atualizar_recebidos()
        self.anterior = None
        self.ativar_incidente(self.fila.itens[0]["id"], revisar=False)
        self.salvar_rascunho()
        self.informar(f"{len(preenchidos)} incidente(s) removidos da fila. Dados preservados no Relatório semanal.")

    def desfazer_remocao(self):
        if not self.removidos or self.operacao or self.carregando or self.fechando:
            return
        self.guardar_incidente()
        indice, item = self.removidos.pop()
        meta = item["meta"]
        existente = next((i for i in self.fila.itens if meta.get("eventid") and
                          (i["meta"].get("instancia"), i["meta"].get("eventid")) ==
                          (meta.get("instancia"), meta["eventid"])), None)
        if existente:
            mesclar_atendimento(existente, item, CAMPOS_EVENTO, self.config.movidesk_url)
            self.vinculos_retorno[item["id"]] = existente["id"]
            self.movidesk.comandos.put((None, {"_transferir_incidente": item["id"], "_destino": existente["id"]}))
            item = existente
        else:
            self.fila.itens.insert(min(indice, len(self.fila.itens)), item)
        self.ativar_incidente(item["id"], revisar=False)
        self.salvar_rascunho()
        self.informar("Remoção desfeita. Campos e evidência recuperados.")

    def atualizar_menu(self):
        try:
            self.menu_mais.entryconfig(self.acoes_menu["desfazer"],
                                        state="normal" if self.anterior else "disabled")
            self.menu_mais.entryconfig(self.acoes_menu["restaurar"], state="normal" if self.removidos else "disabled")
        except (tk.TclError, KeyError, AttributeError):
            pass

    # ---------- entrada ----------

    def importar_clipboard(self):
        if self.operacao or self.carregando or self.fechando:
            return
        self.executar("importacao", "Importando dados…", lambda: importar_eventos(pyperclip.paste()))

    def aplicar_importacao(self, eventos, selecionar=True):
        inicio = time.monotonic()
        self.guardar_incidente()
        atual = self.fila.obter()
        vazio = not any(atual["dados"].values()) and atual["imagem"] is None
        ids = self.fila.importar(eventos)
        for identificador in ids:
            item = self.fila.obter(identificador)
            item["meta"]["metricas"] = {"origem": "DOM", "segundos": time.monotonic() - inicio, "chamadas": 0}
        if selecionar or vazio:
            self.ativar_incidente(ids[0], revisar=False)
        else:
            # Só atualiza valores alterados da coleta. Não reinicia cursor/seleção da edição atual.
            self.atualizando = True
            try:
                for campo in CAMPOS:
                    valor = atual["dados"].get(campo, "")
                    if self.vars[campo].get() != valor:
                        self.vars[campo].set(valor)
                        if campo == "situacao":
                            self.entradas[campo].delete("1.0", "end")
                            self.entradas[campo].insert("1.0", valor)
                            self.entradas[campo].edit_modified(False)
            finally:
                self.atualizando = False
            if atual["imagem"] is not self.imagem:
                self.definir_imagem(atual["imagem"], restaurar=True)
            self.recebidos = list(dict.fromkeys([*self.recebidos, *(i for i in ids if i != self.fila.ativo)]))
            self.atualizar_recebidos()
            self.atualizar_previews()
            self.revisao += 1
        self.salvar_rascunho()
        msg = "Evento importado. Revise e crie ou informe o ticket." if len(ids) == 1 else \
            f"{len(ids)} eventos recebidos na fila."
        self.informar(msg)

    def conectar_zabbix(self):
        identificador = self.iniciar_operacao("conexao", "Conectando ao Zabbix…")
        if identificador is not None:
            self.conexao_resumo.set("◌ Zabbix: conectando…")
            if hasattr(self, "label_conexao"):
                self.label_conexao.configure(style="Discreto.TLabel")
            self.movidesk.comandos.put((identificador, {"_conectar": True}))

    def abrir_link_zabbix(self):
        if self.operacao or self.carregando or self.fechando:
            return
        link = self.vars["link_zabbix"].get().strip()
        if not link:
            self.informar("Informe o link do evento Zabbix antes de abrir.")
            return
        from .configuracao import url_valida
        if not url_valida(link):
            self.erros["link_zabbix"].set("Informe um link completo, começando com https:// ou http://.")
            self.entradas["link_zabbix"].focus_set()
            return
        self.executar("abrir_ticket", "Abrindo evento Zabbix no Edge…", lambda: abrir_no_edge(link))

    def ler_print(self):
        self.extrair_com_ia(self.config.ia_automatica, usar_clipboard=True)

    def situacao_alterada(self, _=None):
        entrada = self.entradas["situacao"]
        if entrada.edit_modified():
            entrada.edit_modified(False)
            self.vars["situacao"].set(entrada.get("1.0", "end-1c"))

    def definir_dados(self, dados):
        self.atualizando = True
        try:
            for campo in CAMPOS:
                self.vars[campo].set(dados.get(campo, ""))
                self.erros[campo].set("")
            texto = self.entradas["situacao"]
            estado = texto.cget("state")
            texto.configure(state="normal")
            texto.delete("1.0", "end")
            texto.insert("1.0", self.vars["situacao"].get())
            texto.edit_modified(False)
            texto.edit_reset()
            texto.configure(state=estado)
        finally:
            self.atualizando = False
        self.atualizar_previews()

    def obter_dados(self):
        return {campo: variavel.get().strip() for campo, variavel in self.vars.items()}

    def alterado(self, campo=None):
        if self.atualizando or self.carregando or self.fechando:
            return
        for erro in self.erros.values():
            erro.set("")
        self.revisao += 1
        item = self.fila.obter()
        if item is not None:
            item["meta"]["em_revisao"] = True
            revisados = set(item["meta"].get("campos_revisados", []))
            if campo in (*CAMPOS_EVENTO, "link_zabbix") and self.vars[campo].get().strip() != item["dados"].get(campo, ""):
                revisados.add(campo)
            item["meta"]["campos_revisados"] = sorted(revisados)
            if campo == "ticket" and self.vars["ticket"].get().strip() != item["dados"].get("ticket", ""):
                item["meta"].pop("ticket_conflito", None)
                if ticket_valido(self.vars["ticket"].get().strip()):
                    item["meta"]["pedido"] = {"estado": "concluido"}
        self.atualizar_previews()
        self.atualizar_fluxo()
        self.agendar_salvamento()

    def atualizar_previews(self):
        if not hasattr(self, "previa"):
            return
        dados = self.obter_dados()
        if hasattr(self, "destinatarios"):
            self.destinatarios.sugerir_por_contexto(dados)
        self.assunto_email.set(gerar_assunto_email(dados, self.modelo_comunicado.get()))
        self.previa.configure(state="normal")
        self.previa.delete("1.0", "end")
        self.previa.insert("1.0", gerar_template(dados, self.canal.get(), self.config.movidesk_url,
                                                self.nome_operador.get(), self.modelo_comunicado.get(),
                                                self.texto_atualizacao.get()))
        if self.canal.get() == "E-mail":
            if self.imagem is not None:
                chave = (id(self.imagem), self.evidencia_escolha.get(), tuple(sorted(self.recortes_email.items())))
                if chave != self.miniatura_previa_chave:
                    imagem = self.imagem
                    caixas = dict(self.recortes_email) if self.evidencia_escolha.get() == "Recorte" else None
                    def concluir(copia):
                        atual = (id(self.imagem), self.evidencia_escolha.get(), tuple(sorted(self.recortes_email.items())))
                        if atual == chave:
                            self.miniatura_previa = ImageTk.PhotoImage(copia, master=self.root)
                            self.miniatura_previa_chave = chave
                        self.atualizar_previews()
                    self.tarefas.enviar("miniatura_email", lambda: preparar_miniatura(imagem, (480, 180), caixas), concluir)
                if self.miniatura_previa is not None and chave == self.miniatura_previa_chave:
                    self.previa.insert("end", "\n\n")
                    self.previa.image_create("end", image=self.miniatura_previa)
            else:
                self.miniatura_previa = None
                self.miniatura_previa_chave = None
        self.previa.configure(state="disabled")
        self.atualizar_botoes_canal()
        item = self.fila.obter()
        copia = item["meta"].get("copias", {}).get(self.canal.get(), {}) if item else {}
        quando = copia.get("em", "")[:19].replace("T", " ")
        self.copias_resumo.set(f"Copiado: {quando} · {copia.get('modelo', 'Abertura')}" if quando else "Nenhuma mensagem copiada neste canal.")

    def salvar_nome_operador(self):
        if self.carregando or self.fechando:
            return
        diretorio, nome = self.config.diretorio, self.nome_operador.get()
        def concluir(nome):
            self.config = replace(self.config, nome_operador=nome)
            self.nome_operador.set(nome)
            self.nome_em_edicao = False
            self.atualizar_nome_operador()
            self.informar("Nome salvo para os próximos atendimentos.")
        self.tarefas.enviar("nome_operador", lambda: gravar_nome_operador(diretorio, nome), concluir)

    def rolar(self, evento):
        try:
            if evento.widget.winfo_toplevel() != self.root or isinstance(evento.widget, (tk.Text, ttk.Combobox)):
                return
            self.canvas.yview_scroll(-int(evento.delta / 120), "units")
        except (tk.TclError, AttributeError):
            pass

    def mostrar_campo(self, entrada):
        try:
            self.root.update_idletasks()
            y = entrada.winfo_rooty() - self.conteudo.winfo_rooty()
            topo = self.canvas.canvasy(0)
            if y < topo or y + entrada.winfo_height() > topo + self.canvas.winfo_height():
                self.canvas.yview_moveto(max(0, y - 24) / max(1, self.conteudo.winfo_height()))
        except (tk.TclError, AttributeError):
            pass

    def atualizar_controles(self):
        bloqueado = self.carregando or self.fechando
        ocupado = bloqueado or self.operacao is not None
        for botao in (self.btn_novo, self.btn_importar, self.btn_ler_print, self.btn_movidesk,
                      self.btn_comunicado, self.btn_conectar, self.btn_recebidos,
                      self.btn_adicionar_print, self.btn_operacao, self.btn_relatorio_semanal):
            with contextlib.suppress(tk.TclError):
                botao.configure(state="disabled" if ocupado else "normal")
        for combo in (self.seletor_fila, self.seletor_modelo):
            with contextlib.suppress(tk.TclError):
                combo.configure(state="disabled" if ocupado else "readonly")
        if hasattr(self, "botoes_canal"):
            for botao in self.botoes_canal.values():
                with contextlib.suppress(tk.TclError):
                    botao.configure(state="disabled" if ocupado else "normal")
        with contextlib.suppress(tk.TclError):
            self.btn_mais.configure(state="disabled" if ocupado else "normal")
        self.btn_print.configure(state="disabled" if ocupado or self.imagem is None else "normal")
        self.btn_ampliar.configure(state="disabled" if self.fechando or self.imagem is None else "normal")
        self.seletor_evidencia.configure(state="disabled" if ocupado or self.imagem is None else "readonly")
        self.btn_recortar_email.configure(state="disabled" if ocupado or self.imagem is None else "normal")
        self.btn_imagem_email.configure(
            state="normal" if not ocupado and self.imagem is not None
            and all(c in self.recortes_email for c in CAMPOS_RECORTE) else "disabled")
        edicao_bloqueada = bloqueado or (self.operacao and self.operacao[1] == "ia")
        self.entrada_nome_operador.configure(state="disabled" if edicao_bloqueada else "normal")
        self.btn_salvar_nome.configure(state="disabled" if edicao_bloqueada else "normal")
        self.entrada_atualizacao.configure(state="disabled" if edicao_bloqueada else "normal")
        self.entrada_acionamento_email.configure(state="disabled" if edicao_bloqueada else "normal")
        self.painel_fila.bloquear(ocupado)
        for entrada in self.entradas.values():
            with contextlib.suppress(tk.TclError):
                entrada.configure(state="disabled" if edicao_bloqueada else "normal")
        for botao in self.btns_copiar:
            botao.configure(state="disabled" if edicao_bloqueada else "normal")
        self.atualizar_fluxo()

    def atualizar_fluxo(self):
        if not hasattr(self, "btn_movidesk"):
            return
        item = self.fila.obter()
        if item is None:
            return
        atual = {**item, "dados": self.obter_dados()}
        self.proxima_acao.set(proxima_acao(atual))
        pedido = item["meta"].get("pedido", {}).get("estado")
        ticket = atual["dados"].get("ticket", "")
        if ticket_valido(ticket):
            rotulo = f"Abrir ticket #{ticket}"
        elif ticket:
            rotulo = "Revisar ticket"
        elif pedido in ("abrindo", "aguardando"):
            rotulo = "Voltar ao formulário"
        elif pedido in ("erro", "expirado", "interrompido"):
            rotulo = "Informar ticket"
        else:
            rotulo = "Criar ticket"
        self.btn_movidesk.configure(text=rotulo)
        bloqueado = self.carregando or self.fechando or self.operacao is not None
        self.btn_movidesk.configure(state="disabled" if bloqueado or (item["meta"].get("arquivado") and not ticket) else "normal")
        quantidade = len(pendencias_incidente(atual))
        with contextlib.suppress(tk.TclError, KeyError, AttributeError):
            self.menu_mais.entryconfig(
                self.acoes_menu["atendimento"],
                label=f"Atendimento · Pendências ({quantidade})" if quantidade else "Detalhes e atualizações do atendimento",
            )

    def detalhes_atendimento(self):
        if self.carregando or self.fechando:
            return
        self.guardar_incidente()
        identificador = self.fila.ativo
        janela = tk.Toplevel(self.root)
        janela.title("Atendimento · Pendências e atualizações")
        janela.transient(self.root)
        janela.geometry("760x560")
        conteudo = ttk.Frame(janela, padding=12)
        conteudo.pack(fill="both", expand=True)
        texto = tk.Text(conteudo, height=8, wrap="word", font=("Segoe UI", 10))
        barra = ttk.Scrollbar(conteudo, orient="vertical", command=texto.yview)
        texto.configure(yscrollcommand=barra.set)
        barra.pack(side="right", fill="y")
        texto.pack(fill="both", expand=True)
        atualizacoes = ttk.Treeview(conteudo, columns=("campo", "atual", "novo"), show="headings", height=4, selectmode="browse")
        for c, rotulo, largura in (("campo", "Campo", 120), ("atual", "Sua revisão", 270), ("novo", "Valor disponível", 270)):
            atualizacoes.heading(c, text=rotulo)
            atualizacoes.column(c, width=largura, minwidth=70)
        atualizacoes.pack(fill="x", pady=8)
        acoes = ttk.Frame(conteudo)
        acoes.pack(fill="x")

        def atualizar():
            item = self.fila.obter(identificador)
            if item is None:
                janela.destroy()
                return
            meta = item["meta"]
            linhas = [f"{item['dados'].get('servidor', '')} — {item['dados'].get('alerta', '')}",
                      proxima_acao(item), f"Origem: {meta.get('origem', 'manual')} · Última coleta: {meta.get('coletado_em', '—')}", ""]
            linhas.extend(pendencias_incidente(item) or ["Nenhuma pendência registrada."])
            if meta.get("pedido", {}).get("expira"):
                linhas.append("Prazo do retorno: " + time.strftime("%d/%m/%Y %H:%M", time.localtime(meta["pedido"]["expira"])))
            if meta.get("preenchimento"):
                linhas.append("\nResultado do preenchimento automático (antes da revisão no site):")
                linhas.extend(f"• {ROTULOS_CAMPOS.get(c, c)}: {STATUS_PREENCHIMENTO.get(s, s)}" for c, s in meta["preenchimento"].items())
            for c, valor in meta.get("atualizacoes", {}).items():
                linhas.append(f"\n{ROTULOS_CAMPOS.get(c, c)}\nSua revisão: {item['dados'].get(c, '')}\nDisponível: {valor}")
            for canal, copia in meta.get("copias", {}).items():
                linhas.append(f"\n{canal}: {copia.get('modelo', 'Abertura')} copiado em {copia.get('em', '')}.")
            texto.configure(state="normal")
            texto.delete("1.0", "end")
            texto.insert("1.0", "\n".join(linhas))
            texto.configure(state="disabled")
            atualizacoes.delete(*atualizacoes.get_children())
            for campo, valor in meta.get("atualizacoes", {}).items():
                atualizacoes.insert("", "end", iid=campo, values=(ROTULOS_CAMPOS.get(campo, campo), item["dados"].get(campo, ""), valor))

        def resolver(aplicar):
            if self.operacao or self.fechando or not atualizacoes.selection():
                return
            if self.fila.obter(identificador) is None:
                janela.destroy()
                return
            if identificador == self.fila.ativo:
                self.guardar_incidente()
            self.fila.resolver_atualizacao(identificador, atualizacoes.selection()[0], aplicar)
            if identificador == self.fila.ativo:
                self.definir_dados(self.fila.obter()["dados"])
            self.revisao += 1
            self.salvar_rascunho()
            atualizar()

        ttk.Button(acoes, text="Aplicar valor selecionado", command=lambda: resolver(True)).pack(side="left")
        ttk.Button(acoes, text="Manter minha revisão", command=lambda: resolver(False)).pack(side="left", padx=6)
        item = self.fila.obter(identificador)
        if item["meta"].get("ticket_conflito"):
            def resolver_ticket(usar_recebido):
                item = self.fila.obter(identificador)
                if self.operacao or self.fechando or item is None:
                    return
                if identificador == self.fila.ativo:
                    self.guardar_incidente()
                conflito = item["meta"].pop("ticket_conflito", None)
                if usar_recebido and conflito:
                    item["dados"]["ticket"] = conflito["ticket"]
                    item["meta"]["link_movidesk"] = conflito["url"]
                    if identificador == self.fila.ativo:
                        self.vars["ticket"].set(conflito["ticket"])
                self.revisao += 1
                self.salvar_rascunho()
                janela.destroy()
            conflito_acoes = ttk.Frame(conteudo)
            conflito_acoes.pack(fill="x", pady=6)
            ttk.Button(conflito_acoes, text="Usar ticket retornado", command=lambda: resolver_ticket(True)).pack(side="left")
            ttk.Button(conflito_acoes, text="Manter ticket informado", command=lambda: resolver_ticket(False)).pack(side="left", padx=6)
        if item["meta"].get("pedido", {}).get("estado") in ("erro", "expirado", "interrompido") and not item["dados"].get("ticket"):
            def novo_formulario():
                if self.operacao or self.fechando or self.fila.obter(identificador) is None:
                    return
                self.selecionar_da_lista(identificador)
                janela.destroy()
                self.preencher_movidesk(novo_formulario=True)
            ttk.Button(conteudo, text="Preparar novo formulário (após conferir a guia anterior)", command=novo_formulario).pack(fill="x", pady=6)
        atualizar()

    def iniciar_operacao(self, tipo, mensagem):
        if self.operacao or self.carregando or self.fechando:
            return None
        self.sequencia += 1
        self.operacao = (self.sequencia, tipo)
        self.inicio_operacao = time.monotonic()
        self.informar(mensagem)
        self.progresso.pack(fill="x", pady=(0, 3))
        self.progresso.start(12)
        self.atualizar_controles()
        return self.sequencia

    def executar(self, tipo, mensagem, funcao, mensagem_log=None):
        identificador = self.iniciar_operacao(tipo, mensagem)
        if identificador is None:
            return
        disparar_operacao(self.eventos, identificador, tipo, funcao, mensagem_log)

    @staticmethod
    def ler_clipboard():
        imagem = ImageGrab.grabclipboard()
        if not isinstance(imagem, Image.Image):
            raise ValueError("Sem imagem no clipboard. Use Win+Shift+S e tente de novo.")
        return imagem.convert("RGB")

    def capturar_print(self):
        self.executar("captura", "Guardando print…", self.ler_clipboard)

    def definir_imagem(self, imagem, restaurar=False):
        if restaurar:
            item = self.fila.obter()
            caixas = item["meta"].get("recortes", {})
            self.recortes_email = {c: tuple(v) for c, v in caixas.items() if imagem is not None and c in CAMPOS_RECORTE
                                   and isinstance(v, (tuple, list)) and len(v) == 4 and all(isinstance(n, int) for n in v)
                                   and 0 <= v[0] < v[2] <= imagem.width and 0 <= v[1] < v[3] <= imagem.height}
            recorte = item["meta"].get("evidencia_ticket") == "recorte" and len(self.recortes_email) == 3
            self.evidencia_escolha.set("Recorte" if recorte else "Print completo")
        elif imagem is not self.imagem:
            self.recortes_email = {}
            self.evidencia_escolha.set("Print completo")
        self.imagem = imagem
        self.miniatura = None
        self.miniatura_chave = None
        self.miniatura_previa = None
        self.miniatura_previa_chave = None
        self.preview_imagem.configure(image="", text="Sem print (opcional)" if imagem is None else "")
        self.agendar_miniatura()
        self.atualizar_controles()
        self.atualizar_resumo_evidencia()
        self.atualizar_previews()

    def agendar_miniatura(self, _=None):
        if self.imagem_after:
            self.root.after_cancel(self.imagem_after)
        if not self.fechando:
            self.imagem_after = self.root.after_idle(self.renderizar_miniatura)

    def renderizar_miniatura(self):
        self.imagem_after = None
        if self.imagem is None or not self.preview_imagem.winfo_viewable():
            return
        tamanho = (max(1, min(320, self.preview_imagem.winfo_width())), max(1, min(190, self.preview_imagem.winfo_height())))
        chave = (id(self.imagem), *tamanho)
        if chave != self.miniatura_chave:
            imagem = self.imagem
            def concluir(miniatura):
                if self.imagem is imagem:
                    self.miniatura = ImageTk.PhotoImage(miniatura, master=self.root)
                    self.miniatura_chave = chave
                    self.preview_imagem.configure(image=self.miniatura, text="")
                self.agendar_miniatura()
            self.tarefas.enviar("miniatura", lambda: preparar_miniatura(imagem, tamanho), concluir)

    def mostrar_tokens(self):
        self.guardar_incidente()
        janela = tk.Toplevel(self.root)
        janela.title("Consumo e detalhes")
        janela.transient(self.root)
        conteudo = ttk.Frame(janela, padding=20)
        conteudo.pack(fill="both", expand=True)
        ttk.Label(conteudo, textvariable=self.resumo_tokens, wraplength=560,
                  justify="left").pack(fill="x")
        medidas = [i["meta"].get("metricas", {}) for i in self.fila.itens if i["meta"].get("metricas")]
        locais = sum(1 for m in medidas if m.get("chamadas", 0) == 0)
        linhas = [f"Incidentes com operação local: {locais}/{len(medidas)}." if medidas
                   else "Nenhuma importação/extração registrada."]
        for n, item in enumerate(self.fila.itens, 1):
            meta = item["meta"]
            m = meta.get("metricas", {})
            linhas.append(
                f"{n}. {item['dados'].get('servidor') or 'Novo'} · {meta.get('origem', 'manual')} · "
                f"{m.get('segundos', 0):.1f}s · {m.get('chamadas', 0)} IA · "
                f"{meta.get('tokens_reportados', 0)} tokens")
        ttk.Label(conteudo, text="\n".join(linhas), wraplength=560, justify="left",
                  style="Discreto.TLabel").pack(fill="x", pady=(12, 0))
        ttk.Button(conteudo, text="Configurações", command=self.configurar_apis).pack(anchor="w", pady=(12, 0))

    def configurar_apis(self):
        diretorio = self.config.diretorio
        def preparar():
            arquivo = preparar_config_apis(diretorio)
            subprocess.Popen(["notepad.exe", str(arquivo)])
        self.tarefas.enviar("configuracao", preparar,
                            lambda _: self.informar("Ajuste o .env, salve e reinicie o NOCFlow."))

    def extrair_com_ia(self, permitir_ia=True, usar_clipboard=False):
        if self.operacao or self.carregando or self.fechando:
            return
        imagem = self.imagem
        eventos = self.eventos
        config = self.config
        conhecidos = {c: self.vars[c].get().strip() for c in CAMPOS_EVENTO} if permitir_ia and not usar_clipboard else {}

        def tarefa():
            capturada = NOCFlow.ler_clipboard() if usar_clipboard or imagem is None else imagem
            eventos.put(("imagem", identificador, capturada))
            return extrair_dados(config, capturada, lambda tipo, texto: eventos.put((tipo, identificador, texto)),
                                permitir_ia=permitir_ia, cache=self.cache_extracao, conhecidos=conhecidos)

        self.provedor_ia = "IA"
        self.imagem_extracao = None
        self.avisos_extracao = []
        self.metricas_extracao = {}
        self.tokens_extracao = 0
        identificador = self.iniciar_operacao("ia", "Lendo print…")
        if identificador is None:
            return
        disparar_operacao(self.eventos, identificador, "ia", tarefa, "Falha na extração com IA")

    def copiar_assunto_email(self):
        if self.fechando or self.carregando or not self.validar("E-mail"):
            return
        try:
            pyperclip.copy(gerar_assunto_email(self.obter_dados(), self.modelo_comunicado.get()))
            self.informar("Assunto copiado.")
        except Exception as exc:
            self.exibir_erro(f"Não foi possível copiar.\n\n{exc}")

    def recortar_imagem_email(self):
        if self.imagem is None or self.operacao or self.carregando or self.fechando:
            return
        imagem = self.imagem

        def confirmar(caixas):
            if self.imagem is not imagem or self.fechando:
                return
            self.recortes_email = caixas
            self.revisao += 1
            self.salvar_rascunho()
            self.atualizar_resumo_evidencia()
            self.atualizar_controles()
            self.atualizar_previews()
            self.informar("Recortes salvos neste incidente. Escolha Recorte para usá-los no ticket ou copie a montagem.")

        EditorRecortes(self.root, imagem, self.recortes_email, confirmar)

    def copiar_imagem_email(self):
        if self.imagem is None or not all(c in self.recortes_email for c in CAMPOS_RECORTE):
            return
        imagem, caixas = self.imagem, dict(self.recortes_email)
        hwnd = self.root.winfo_id()
        self.executar("imagem_email", "Copiando recorte…",
                      lambda: copiar_imagem(montar_recortes(imagem, caixas), hwnd))

    def copiar_print(self):
        if self.imagem is not None:
            imagem = self.imagem
            hwnd = self.root.winfo_id()
            self.executar("print", "Copiando print…", lambda: copiar_imagem(imagem, hwnd))

    def validar(self, finalidade):
        permitir_sem_ticket = False
        if self.modelo_comunicado.get() == "Acionamento inicial":
            decisao = self.avaliar_perfil(self.obter_dados())
            permitir_sem_ticket = decisao.get("estado") == "aplicada" and decisao["resultado"].get("comunicar_sem_ticket", False)
        erros = validar_dados(self.obter_dados(), finalidade, permitir_sem_ticket)
        for campo, variavel in self.erros.items():
            variavel.set(erros.get(campo, ""))
        if erros:
            self.recolher_fila()
            campo = next(iter(erros))
            with contextlib.suppress(tk.TclError):
                self.paginas.select(str(self.pagina_comunicar if campo in ("ticket", "acionamento", "time_resp")
                                        else self.pagina_incidente))
            with contextlib.suppress(tk.TclError, KeyError):
                self.entradas[campo].focus_set()
            self.informar("Revise os campos destacados.")
        if not erros and finalidade in ("WhatsApp", "Teams", "E-mail") and self.modelo_comunicado.get() not in (*MODELOS_ABERTURA, "Acionamento inicial"):
            if not self.texto_atualizacao.get().strip():
                self.paginas.select(self.pagina_comunicar)
                self.entrada_atualizacao.focus_set()
                self.informar("Descreva a atualização ou normalização antes de copiar.")
                return False
            if self.modelo_comunicado.get() == "Acionamento" and not (self.vars["acionamento"].get().strip() or self.vars["time_resp"].get().strip()):
                self.paginas.select(self.pagina_comunicar)
                self.informar("Informe a equipe acionada ou o time responsável.")
                return False
        return not erros

    def preencher_movidesk(self, novo_formulario=False):
        if self.operacao or self.carregando or self.fechando:
            return
        ticket = self.vars["ticket"].get().strip()
        if ticket:
            try:
                url = link_ticket(self.config.movidesk_url, ticket)
            except ValueError as exc:
                self.erros["ticket"].set(str(exc))
                self.entradas["ticket"].focus_set()
                return
            self.executar("abrir_ticket", f"Abrindo ticket {ticket}…", lambda: abrir_no_edge(url))
            return
        item = self.fila.obter()
        if item["meta"].get("arquivado"):
            self.informar("Reabra o atendimento antes de criar outro ticket.")
            return
        estado = item["meta"].get("pedido", {}).get("estado")
        if estado in ("abrindo", "aguardando"):
            identificador = self.iniciar_operacao("retomar", "Localizando formulário no Edge…")
            self.movidesk.comandos.put((identificador, {"_retomar": True, "_incidente_id": self.fila.ativo}))
            return
        if estado in ("erro", "expirado", "interrompido") and not novo_formulario:
            self.entradas["ticket"].focus_set()
            self.informar("Informe o ticket salvo. Para um novo formulário, abra Pendências e confira a guia anterior.")
            return
        if not self.validar("Movidesk"):
            return
        self.guardar_incidente()
        if item["dados"].get("perfil"):
            decisao = self.avaliar_perfil(item["dados"])
            if decisao["estado"] != "aplicada":
                self.informar(decisao["mensagem"])
                return
            if decisao["resultado"].get("politica_ticket") == "vincular":
                self.informar("Este perfil orienta vincular um ticket existente. Informe o número ou use Referências na Central.")
                return
            if item["meta"].get("regra", {}).get("assinatura") != decisao.get("assinatura"):
                self.informar("O perfil ou contexto precisa de revisão. Use Central operacional > Avaliar regra e aplique a orientação vigente.")
                return
            if decisao["resultado"].get("prioridade") and item["dados"].get("prioridade") != decisao["resultado"]["prioridade"]:
                self.informar("Confira e aplique a prioridade indicada em Central operacional > Avaliar regra.")
                return
        identificador = self.iniciar_operacao("movidesk", "Abrindo Movidesk…")
        imagem = self.imagem
        caixas = dict(self.recortes_email) if self.evidencia_escolha.get() == "Recorte" else None
        item["meta"]["pedido"] = {"estado": "abrindo"}
        item["meta"].pop("preenchimento", None)
        item["meta"]["em_revisao"] = True
        self.revisao += 1
        self.salvar_rascunho()
        self.movidesk.comandos.put((identificador, {
            **self.obter_dados(),
            "_incidente_id": self.fila.ativo,
            "_imagem": imagem,
            "_recortes": caixas,
            "_novo_pedido": novo_formulario,
        }))

    def configurar_extensao(self):
        diretorio = self.config.diretorio
        self.tarefas.enviar("extensao", lambda: preparar_extensao(diretorio, self.config.movidesk_url), self.mostrar_config_extensao)

    def mostrar_config_extensao(self, pasta):
        janela = tk.Toplevel(self.root)
        janela.title("Extensão do Edge")
        janela.transient(self.root)
        conteudo = ttk.Frame(janela, padding=20)
        conteudo.pack(fill="both", expand=True)
        ttk.Label(conteudo, text="Instale uma vez no perfil do Edge com Zabbix e Movidesk.",
                  wraplength=480).pack(anchor="w")
        ttk.Label(conteudo, text="1. Abra edge://extensions/ e ative o modo desenvolvedor.\n"
                  "2. Carregar sem compactação na pasta abaixo.\n3. Recarregue após atualizar.",
                  wraplength=480).pack(anchor="w", pady=12)
        caminho = ttk.Entry(conteudo, width=70)
        caminho.insert(0, str(pasta))
        caminho.configure(state="readonly")
        caminho.pack(fill="x", pady=(0, 10))

        def abrir_extensoes():
            try:
                abrir_no_edge("edge://extensions/")
            except Exception as exc:
                self.exibir_erro(str(exc))

        def copiar_caminho():
            try:
                pyperclip.copy(str(pasta))
                self.informar("Caminho copiado.")
            except Exception as exc:
                self.exibir_erro(str(exc))

        ttk.Button(conteudo, text="Abrir extensões", command=abrir_extensoes).pack(fill="x", pady=3)
        ttk.Button(conteudo, text="Copiar caminho", command=copiar_caminho).pack(fill="x", pady=3)

    def copiar_comunicado(self, canal):
        if self.fechando or self.carregando or not self.validar(canal):
            return
        texto = gerar_template(self.obter_dados(), canal, self.config.movidesk_url,
                                    self.nome_operador.get(), self.modelo_comunicado.get(),
                                    self.texto_atualizacao.get())
        imagem, caixas = self.imagem, dict(self.recortes_email)
        recortar = self.evidencia_escolha.get() == "Recorte" and all(c in caixas for c in CAMPOS_RECORTE)
        hwnd = self.root.winfo_id()
        identificador, modelo = self.fila.ativo, self.modelo_comunicado.get()
        autor = self.config.nome_operador
        def copiar():
            evidencia = (montar_recortes(imagem, caixas) if recortar else imagem) if canal == "E-mail" else None
            if canal == "E-mail":
                copiar_html_texto(texto, gerar_html_email(texto, evidencia), hwnd)
            else:
                pyperclip.copy(texto)
            return evidencia is not None
        def concluir(com_imagem):
            item = self.incidente_do_retorno(identificador)
            if item is None:
                return
            item["meta"].setdefault("copias", {})[canal] = {"em": agora(), "modelo": modelo}
            registrar_evento(item, "Mensagem copiada", modelo, autor, canal)
            self.revisao += 1
            self.salvar_rascunho()
            self.atualizar_previews()
            self.informar("E-mail + print copiados." if com_imagem else f"{canal} copiado.")
        self.tarefas.enviar("comunicado", copiar, concluir)

    def novo_incidente(self):
        if self.operacao or self.carregando or self.fechando:
            return
        self.guardar_incidente()
        self.recolher_fila()
        self.anterior = self.fila.ativo
        self.fila.novo()
        self.definir_dados({})
        self.definir_imagem(None)
        self.atualizando = True
        try:
            self.modelo_comunicado.set("Abertura normal")
            self.texto_atualizacao.set("")
        finally:
            self.atualizando = False
        self.mostrar_opcoes_modelo()
        self.atualizar_previews()
        self.atualizar_fila()
        self.atualizar_menu()
        self.revisao += 1
        self.salvar_rascunho()
        try:
            self.paginas.select(str(self.pagina_incidente))
            self.canvas.yview_moveto(0)
        except tk.TclError:
            pass
        self.entradas["alerta"].focus_set()
        self.informar("Novo incidente. Importe os dados ou preencha.")

    def desfazer_novo(self):
        if self.anterior is None or self.operacao or self.carregando or self.fechando:
            return
        self.guardar_incidente()
        if self.fila.obter(self.anterior) is None:
            return
        atual = self.fila.obter()
        if atual is not None and not any(atual["dados"].values()) and atual["imagem"] is None:
            self.fila.itens.remove(atual)
        self.ativar_incidente(self.anterior)
        self.anterior = None
        self.atualizar_menu()
        self.revisao += 1
        self.salvar_rascunho()
        self.informar("Incidente anterior restaurado.")

    def agendar_salvamento(self):
        self.status_rascunho.set("Alterações pendentes…")
        if self.save_after:
            self.root.after_cancel(self.save_after)
        self.save_after = self.root.after(750, self.salvar_rascunho)

    def salvar_rascunho(self):
        if self.save_after:
            self.root.after_cancel(self.save_after)
            self.save_after = None
        if not self.carregando:
            self.guardar_incidente()
            self.atualizar_fila()
            self.status_rascunho.set("Salvando…")
            self.rascunho.comandos.put((self.revisao, self.obter_dados(), self.imagem, self.fila.snapshot()))

    def informar(self, mensagem):
        self.status.set(mensagem)
        self.ultimo_erro = ""
        self.btn_detalhes.pack_forget()

    def exibir_erro(self, mensagem):
        self.ultimo_erro = mensagem
        self.status.set(mensagem.split("\n")[0][:350])
        self.btn_detalhes.pack(anchor="w", pady=(4, 0))

    def detalhes_erro(self):
        messagebox.showerror("Detalhes", self.ultimo_erro, parent=self.root)

    def confirmar_envio_ia(self, provedor, previa):
        resposta = queue.Queue(maxsize=1)
        self.eventos.put(("ia_previa", None, (provedor, previa, resposta)))
        try:
            return resposta.get(timeout=120) and not self.fechando
        except queue.Empty:
            return False

    def mostrar_previa_ia(self, resultado):
        provedor, previa, resposta = resultado
        if self.fechando:
            resposta.put(False)
            return
        janela = tk.Toplevel(self.root)
        janela.title(f"Confirmar envio externo · {provedor}")
        janela.transient(self.root)
        ttk.Label(janela, text="Revise todo o conteúdo abaixo. Envie apenas dados não classificados e autorizados.",
                  wraplength=720).pack(padx=16, pady=12)
        texto = tk.Text(janela, width=90, height=25, wrap="word")
        texto.insert("1.0", previa)
        texto.configure(state="disabled")
        texto.pack(padx=16, pady=8, fill="both", expand=True)

        def concluir(aceitar=False):
            janela.after_cancel(expiracao)
            resposta.put_nowait(aceitar)
            janela.destroy()

        ttk.Button(janela, text="Cancelar", command=concluir).pack(side="right", padx=16, pady=12)
        ttk.Button(janela, text="Confirmar conteúdo e enviar", command=lambda: concluir(True)).pack(side="right", pady=12)
        janela.protocol("WM_DELETE_WINDOW", concluir)
        expiracao = janela.after(120000, concluir)

    def incidente_do_retorno(self, identificador):
        # Remover é reversível nesta sessão; o retorno acompanha o item até o desfazer.
        while identificador in self.vinculos_retorno:
            identificador = self.vinculos_retorno[identificador]
        return self.fila.obter(identificador) or next((i for _, i in self.removidos if i["id"] == identificador), None)

    def processar_eventos(self):
        self.poll_after = None
        limite_ciclo = time.monotonic() + 0.015
        try:
            for _ in range(100):
                if time.monotonic() >= limite_ciclo:
                    break
                tipo, identificador, resultado = self.eventos.get_nowait()
                if tipo == "ia_previa":
                    self.mostrar_previa_ia(resultado)
                elif tipo == "rascunho_carregado":
                    if not self.fechando:
                        dados, imagem = resultado
                        self.definir_dados(dados)
                        self.definir_imagem(imagem)
                        if self.rascunho.fila_carregada:
                            self.fila.restaurar(self.rascunho.fila_carregada)
                            for item in self.fila.itens:
                                if item["meta"].get("pedido", {}).get("estado") in ("abrindo", "aguardando"):
                                    item["meta"]["pedido"] = {"estado": "interrompido",
                                        "mensagem": "A sessão anterior terminou. Informe o número do ticket salvo; o retorno precisa de uma conexão ativa."}
                            self.ativar_incidente(self.fila.ativo, revisar=False)
                        else:
                            self.guardar_incidente()
                        self.atualizar_fila()
                        self.atualizar_menu()
                        self.carregando = False
                        self.carregar_perfis_operacionais()
                        self.atualizar_controles()
                        self.informar("Pronto. Importe os dados do Zabbix." if not any(dados.values()) and not imagem
                                      else "Rascunho recuperado.")
                elif tipo == "rascunho_erro_carga":
                    self.carregando = False
                    self.atualizar_controles()
                    self.exibir_erro(f"Rascunho inválido. Veja .noc_data/rascunho.json.\n\n{resultado}")
                elif tipo == "rascunho_salvo":
                    if identificador == self.revisao:
                        self.status_rascunho.set("✓ Salvo")
                        if self.fechando:
                            self.encerrar_workers()
                elif tipo == "rascunho_erro":
                    if identificador == self.revisao:
                        self.status_rascunho.set("Não salvo — verifique espaço/permissão")
                        self.exibir_erro(f"Não foi possível salvar.\n\n{resultado}")
                        if self.fechando:
                            if messagebox.askyesno("Rascunho não salvo",
                                                  "Fechar sem salvar?", parent=self.root):
                                self.encerrar_workers()
                            else:
                                self.fechando = False
                                self.atualizar_controles()
                elif tipo == "zabbix_importado" and not self.fechando:
                    self.importacoes_pendentes.append(resultado)
                elif tipo == "conexao_status" and not self.fechando:
                    self.estado_conexao = resultado["estado"]
                    nomes = {"conectado": "conectado", "desconectado": "desconectado", "expirado": "conexão expirada",
                             "sem_resposta": "sem resposta do navegador"}
                    icone = "●" if self.estado_conexao == "conectado" else "○" if self.estado_conexao == "desconectado" else "▲"
                    texto = f"{icone} Zabbix: " + nomes.get(self.estado_conexao, self.estado_conexao)
                    if self.estado_conexao == "conectado" and resultado.get("expira"):
                        texto += " até " + time.strftime("%H:%M", time.localtime(resultado["expira"]))
                    self.conexao_resumo.set(texto)
                    if hasattr(self, "label_conexao"):
                        estilo_con = (
                            "Conectado.TLabel" if self.estado_conexao == "conectado"
                            else "AlertaConexao.TLabel" if self.estado_conexao in ("expirado", "sem_resposta")
                            else "Discreto.TLabel"
                        )
                        self.label_conexao.configure(style=estilo_con)
                    self.btn_conectar.configure(text="Reconectar" if self.estado_conexao != "desconectado" else "Conectar")
                elif tipo == "pedido_status" and not self.fechando:
                    item = self.incidente_do_retorno(identificador)
                    if item:
                        identificador = item["id"]
                        if identificador == self.fila.ativo:
                            self.guardar_incidente()
                        pedido = dict(resultado)
                        if "campos" in pedido:
                            item["meta"]["preenchimento"] = pedido.pop("campos")
                        item["meta"]["pedido"] = {"estado": "concluido"} if ticket_valido(item["dados"].get("ticket")) else pedido
                        self.revisao += 1
                        self.salvar_rascunho()
                elif tipo == "ticket_recebido" and not self.fechando:
                    item = self.incidente_do_retorno(identificador)
                    if item:
                        identificador = item["id"]
                        if identificador == self.fila.ativo:
                            self.guardar_incidente()
                        existente = item["dados"].get("ticket")
                        if existente and existente != resultado["ticket"]:
                            item["meta"]["ticket_conflito"] = resultado
                            item["meta"]["pedido"] = {"estado": "concluido"}
                            self.revisao += 1
                            self.salvar_rascunho()
                            self.exibir_erro(f"Ticket {resultado['ticket']} retornado, mas há {existente}. Revise.")
                        else:
                            item["dados"]["ticket"] = resultado["ticket"]
                            if existente != resultado["ticket"]:
                                registrar_evento(item, "Ticket vinculado", resultado["ticket"], fonte="extensao")
                            item["meta"]["link_movidesk"] = resultado["url"]
                            item["meta"]["pedido"] = {"estado": "concluido"}
                            item["meta"].pop("ticket_conflito", None)
                            if identificador == self.fila.ativo:
                                self.atualizando = True
                                try:
                                    self.vars["ticket"].set(resultado["ticket"])
                                finally:
                                    self.atualizando = False
                                self.atualizar_previews()
                            self.revisao += 1
                            self.salvar_rascunho()
                            self.informar(f"Ticket {resultado['ticket']} recebido.")
                elif tipo == "integracao_aviso" and not self.fechando:
                    if identificador in (None, self.fila.ativo):
                        self.informar(resultado)
                elif tipo == "status_zabbix_aviso" and not self.fechando:
                    self.verificando_monitoramento = False
                    self.atualizar_botoes_monitoramento()
                    self.monitoramento_resumo.set(resultado)
                    self.informar(resultado)
                elif tipo == "status_zabbix" and not self.fechando:
                    self.aplicar_status_zabbix(resultado)
                elif not self.fechando and self.operacao and identificador == self.operacao[0]:
                    if tipo == "ia_consumo":
                        self.consumo_ia.registrar(resultado)
                        self.resumo_tokens.set(self.consumo_ia.resumo(self.config))
                        self.tokens_extracao += resultado.get("total") or 0
                        continue
                    if tipo == "extracao_aviso":
                        self.avisos_extracao.append(resultado)
                        continue
                    if tipo == "extracao_metricas":
                        self.metricas_extracao = resultado
                        continue
                    if tipo == "ia_provedor":
                        self.provedor_ia = resultado
                        continue
                    if tipo == "progresso":
                        self.informar(resultado)
                        continue
                    if tipo == "imagem":
                        self.imagem_extracao = resultado
                        continue
                    self.operacao = None
                    self.progresso.stop()
                    self.progresso.pack_forget()
                    self.tempo.set("")
                    self.atualizar_controles()
                    if tipo == "erro":
                        self.exibir_erro(resultado)
                        if self.imagem_extracao is not None:
                            self.definir_imagem(self.imagem_extracao)
                            self.imagem_extracao = None
                            self.revisao += 1
                            self.salvar_rascunho()
                        if self.tokens_extracao:
                            meta = self.fila.obter()["meta"]
                            meta["tokens_reportados"] = meta.get("tokens_reportados", 0) + self.tokens_extracao
                            self.tokens_extracao = 0
                            self.revisao += 1
                            self.salvar_rascunho()
                    elif tipo == "captura_ok":
                        self.definir_imagem(resultado)
                        self.revisao += 1
                        self.salvar_rascunho()
                        self.informar("Print guardado.")
                    elif tipo == "importacao_ok":
                        self.aplicar_importacao(resultado)
                    elif tipo == "ia_ok":
                        dados = self.obter_dados()
                        mudou = any(dados[c] and resultado.get(c) and dados[c] != resultado[c]
                                    for c in ("alerta", "servidor"))
                        if mudou:
                            self.guardar_incidente()
                            self.fila.novo()
                            dados = dict.fromkeys(CAMPOS, "")
                            self.atualizando = True
                            try:
                                self.modelo_comunicado.set("Abertura normal")
                                self.texto_atualizacao.set("")
                            finally:
                                self.atualizando = False
                            self.mostrar_opcoes_modelo()
                        dados.update({c: v for c, v in resultado.items() if v or not dados.get(c)})
                        self.definir_dados(dados)
                        if self.imagem_extracao is not None:
                            self.definir_imagem(self.imagem_extracao)
                            self.imagem_extracao = None
                        meta = self.fila.obter()["meta"]
                        meta["origem"] = self.provedor_ia
                        meta["metricas"] = self.metricas_extracao
                        meta["avisos_coleta"] = list(self.avisos_extracao)
                        meta["coletado_em"] = agora()
                        meta["tokens_reportados"] = meta.get("tokens_reportados", 0) + self.tokens_extracao
                        self.tokens_extracao = 0
                        self.revisao += 1
                        self.salvar_rascunho()
                        extra = " Novo incidente criado." if mudou else ""
                        avisos = f" {' | '.join(self.avisos_extracao)}" if self.avisos_extracao else ""
                        self.informar(f"Dados prontos via {self.provedor_ia}.{extra}{avisos}")
                    elif tipo == "conexao_ok":
                        self.informar("Zabbix conectado. Use Enviar ao NOCFlow no navegador.")
                    elif tipo == "movidesk_ok":
                        campos = self.fila.obter()["meta"].get("preenchimento", {})
                        pendentes = sum(s != "preenchido" for s in campos.values())
                        self.informar(f"Título e descrição preenchidos. Confira {pendentes} pendência(s) no formulário e salve."
                                      if pendentes else "Formulário preenchido. Revise e salve; o número volta sozinho.")
                    elif tipo == "retomar_ok":
                        self.informar("Formulário localizado no Edge. Revise e salve o ticket.")
                    elif tipo == "abrir_ticket_ok":
                        self.informar("Ticket vinculado aberto no Edge.")
                    elif tipo == "print_ok":
                        self.informar("✓ Print copiado (Ctrl+V no ticket).")
                    elif tipo == "imagem_email_ok":
                        self.informar("Recorte copiado. Cole no e-mail (Ctrl+V).")
        except queue.Empty:
            pass
        if self.importacoes_pendentes and not self.operacao and not self.carregando and not self.fechando:
            self.aplicar_importacao(self.importacoes_pendentes.pop(0), selecionar=False)
        if self.operacao:
            self.tempo.set(f"{int(time.monotonic() - self.inicio_operacao)}s")
        if not self.carregando and not self.fechando and time.monotonic() - self.ultima_agenda > 5:
            self.ultima_agenda = time.monotonic()
            self.atualizar_agenda_resumo()
        if (self.verificando_monitoramento and not self.fechando
                and time.monotonic() - self.inicio_verificacao_monitoramento >= self.timeout_verificacao_monitoramento):
            self.verificando_monitoramento = False
            self.atualizar_botoes_monitoramento()
            self.monitoramento_resumo.set(
                "Sem resposta da extensão do Edge. Recarregue a extensão em edge://extensions e reconecte o Zabbix."
            )
        if (not self.carregando and not self.fechando and self.monitoramento_auto.get()
                and self.estado_conexao == "conectado" and not self.verificando_monitoramento
                and time.monotonic() - self.ultimo_monitoramento >= 300):
            self.verificar_status_zabbix(manual=False)
        if self.fechando and not self.movidesk.is_alive() and not self.rascunho.is_alive():
            self.progresso.stop()
            self.painel_fila.encerrar()
            self.root.destroy()
            return
        self.poll_after = self.root.after(100, self.processar_eventos)

    def fechar(self):
        if self.fechando:
            return
        if self.tarefas.callbacks or (self.central and not self.central.fechada and self.central.tarefas.callbacks):
            self.informar("Aguarde a conclusão das tarefas locais antes de fechar.")
            self.root.after(100, self.fechar)
            return
        self.fechando = True
        if self.central and not self.central.fechada:
            self.central.fechar()
        if self.imagem_after:
            self.root.after_cancel(self.imagem_after)
            self.imagem_after = None
        self.painel_fila.encerrar()
        self.salvar_rascunho()
        if self.carregando:
            self.encerrar_workers()
        self.atualizar_controles()
        self.informar("Salvando e encerrando…")

    def encerrar_workers(self):
        self.tarefas.fechar()
        self.rascunho.comandos.put(None)
        self.movidesk.encerrar.set()

    def carregar_perfis_operacionais(self):
        arquivo = self.fila.operacional.get("arquivo_perfis")
        if not arquivo:
            self.perfis_operacionais = []
            self.perfis_chave = None
            self.erro_perfis = ""
            return
        if arquivo == self.perfis_arquivo and time.monotonic() - self.perfis_consulta < 5:
            return
        if arquivo != self.perfis_arquivo:
            self.perfis_operacionais = []
            self.perfis_chave = None
            self.erro_perfis = "Carregando perfis operacionais…"
        anterior = self.perfis_chave
        def concluir(resultado):
            if self.fila.operacional.get("arquivo_perfis") != arquivo:
                return
            self.perfis_chave, perfis, self.erro_perfis = resultado
            if perfis is not None:
                self.perfis_operacionais = perfis
        if self.tarefas.enviar("perfis", lambda: ler_perfis(arquivo, anterior), concluir):
            self.perfis_arquivo = arquivo
            self.perfis_consulta = time.monotonic()

    def avaliar_perfil(self, dados):
        if self.fila.operacional.get("arquivo_perfis"):
            self.carregar_perfis_operacionais()
        if self.erro_perfis:
            return {"estado": "pendente", "mensagem": self.erro_perfis, "fontes": [], "resultado": {}}
        return avaliar_regras(self.perfis_operacionais, dados)

    def abrir_central(self):
        if self.carregando or self.fechando or self.operacao:
            return
        self.guardar_incidente()
        if self.central and not self.central.fechada:
            self.central.janela.lift()
            self.central.atualizar()
        else:
            from .central_operacional import CentralOperacional
            self.central = CentralOperacional(self)

    def abrir_relatorio_semanal(self):
        self.abrir_central()
        if self.central and not self.central.fechada:
            self.central.abas.select(self.central.relatorios)
            self.central.executar(self.central.gerar_semanal)

    def atualizar_monitoramento(self):
        if not hasattr(self, "lista_monitoramento"):
            return
        selecionado = self.lista_monitoramento.selection()
        self.lista_monitoramento.delete(*self.lista_monitoramento.get_children())
        ativos = [i for i in self.fila.itens if not i["meta"].get("arquivado") and any(i["dados"].values())]
        qtd_resolvidos = sum(i["meta"].get("status_zabbix", {}).get("estado") == "resolved" for i in ativos)
        with contextlib.suppress(tk.TclError):
            self.paginas.tab(
                self.pagina_monitoramento,
                text=f"Monitoramento ({qtd_resolvidos} ✓)" if qtd_resolvidos else "Monitoramento",
            )
        rotulos = {
            "problem": "🔴 PROBLEM",
            "resolved": "🟢 RESOLVED",
            "sessao_expirada": "⚠ Sessão expirada",
            "erro": "⚠ Indisponível",
            "desconhecido": "⚪ Não verificado",
        }
        filtro = self.monitoramento_filtro.get() if hasattr(self, "monitoramento_filtro") else "Todos"
        linhas = []
        for item in ativos:
            d, meta = item["dados"], item["meta"]
            st = meta.get("status_zabbix", {})
            estado = st.get("estado", "desconhecido")
            if filtro == "RESOLVED" and estado != "resolved":
                continue
            if filtro == "PROBLEM" and estado != "problem":
                continue
            if filtro == "Não verificados" and estado in ("problem", "resolved"):
                continue
            tag = estado if estado in ("problem", "resolved", "erro") else ("erro" if estado == "sessao_expirada" else "pendente")
            valores = (
                rotulos.get(estado, "⚪ Não verificado"),
                d.get("servidor") or "—",
                d.get("alerta") or "—",
                d.get("ticket") or "—",
                d.get("horario") or "—",
                st.get("resolvido_em") or "—",
            )
            linhas.append((item["id"], estado, valores, tag))
        coluna_ordem, reverso = self.monitoramento_ordem
        peso_estado = {"resolved": 0, "problem": 1, "sessao_expirada": 2, "erro": 3, "desconhecido": 4}
        colunas = ("status", "servidor", "alerta", "ticket", "horario", "resolvido")
        idx = colunas.index(coluna_ordem) if coluna_ordem in colunas else 0
        linhas.sort(
            key=lambda x: peso_estado.get(x[1], 9) if coluna_ordem == "status" else normalizar(x[2][idx]),
            reverse=reverso,
        )
        ids_inseridos = set()
        for iid, _, valores, tag in linhas:
            self.lista_monitoramento.insert("", "end", iid=iid, values=valores, tags=(tag,))
            ids_inseridos.add(iid)
        if selecionado and selecionado[0] in ids_inseridos:
            self.lista_monitoramento.selection_set(selecionado[0])
        self.atualizar_botoes_monitoramento()

    def ordenar_monitoramento(self, coluna):
        atual, reverso = self.monitoramento_ordem
        self.monitoramento_ordem = (coluna, not reverso) if atual == coluna else (coluna, False)
        self.atualizar_monitoramento()

    def atualizar_botoes_monitoramento(self):
        if not hasattr(self, "btn_verificar_status"):
            return
        item = self._selecionado_monitoramento()
        tem_sel = item is not None
        tem_link = bool(tem_sel and preparar_item_verificacao(item) is not None)
        with contextlib.suppress(tk.TclError):
            if self.verificando_monitoramento:
                self.btn_verificar_status.configure(text="Verificando…", state="disabled")
                if hasattr(self, "btn_verificar_um"):
                    self.btn_verificar_um.configure(state="disabled")
            else:
                self.btn_verificar_status.configure(
                    text="Verificar fila",
                    state="disabled" if self.carregando or self.fechando else "normal",
                )
                if hasattr(self, "btn_verificar_um"):
                    self.btn_verificar_um.configure(
                        state="normal" if tem_link and not (self.carregando or self.fechando) else "disabled"
                    )
            self.btn_monitor_normalizacao.configure(state="normal" if tem_sel else "disabled")
            self.btn_monitor_incidente.configure(state="normal" if tem_sel else "disabled")
            self.btn_monitor_zabbix.configure(state="normal" if tem_link else "disabled")

    def verificar_selecionado_zabbix(self):
        if self.carregando or self.fechando or self.verificando_monitoramento:
            return
        item = self._selecionado_monitoramento()
        alvo = preparar_item_verificacao(item)
        if not alvo:
            self.monitoramento_resumo.set("Selecione um alerta com link válido do Zabbix para verificar.")
            return
        if self.estado_conexao != "conectado":
            self.monitoramento_resumo.set("Conecte o Zabbix no topo do aplicativo antes de verificar.")
            return
        self.guardar_incidente()
        agora_m = time.monotonic()
        self.verificando_monitoramento = True
        self.inicio_verificacao_monitoramento = agora_m
        self.timeout_verificacao_monitoramento = 50
        self.atualizar_botoes_monitoramento()
        servidor = item["dados"].get("servidor") or "alerta selecionado"
        self.monitoramento_resumo.set(f"Verificando 1 alerta ({servidor}) pela extensão (em até 30s)…")
        self.movidesk.comandos.put((None, {"_verificar_status": True, "itens": [alvo]}))

    def verificar_status_zabbix(self, manual=True):
        if self.carregando or self.fechando:
            return
        agora_m = time.monotonic()
        if manual and agora_m - self.ultima_solicitacao_monitoramento < 15:
            restante = max(1, int(15 - (agora_m - self.ultima_solicitacao_monitoramento)))
            self.monitoramento_resumo.set(f"Aguarde {restante}s antes de consultar a fila novamente.")
            return
        if self.estado_conexao != "conectado":
            if manual:
                self.monitoramento_resumo.set("Conecte o Zabbix no topo do aplicativo antes de verificar.")
                self.informar("Conecte o Zabbix primeiro para verificar o status.")
            return
        self.guardar_incidente()
        alvo = selecionar_itens_para_verificar(self.fila.itens)
        if not alvo:
            self.ultimo_monitoramento = agora_m
            if manual:
                self.monitoramento_resumo.set("Nenhum alerta ativo pendente com link do Zabbix para verificar.")
            return
        self.ultima_solicitacao_monitoramento = agora_m
        self.ultimo_monitoramento = agora_m
        self.verificando_monitoramento = True
        self.inicio_verificacao_monitoramento = agora_m
        self.timeout_verificacao_monitoramento = 50 + len(alvo) * 16
        self.atualizar_botoes_monitoramento()
        self.monitoramento_resumo.set(
            f"Verificando {len(alvo)} alerta(s) da fila em segundo plano (em até 30s)…"
        )
        self.movidesk.comandos.put((None, {"_verificar_status": True, "itens": alvo}))

    def aplicar_status_zabbix(self, resultados):
        self.verificando_monitoramento = False
        self.ultimo_monitoramento = time.monotonic()
        agora_txt = time.strftime("%H:%M:%S")
        resolvidos_agora = 0
        desconhecidos = 0
        pausado_motivo = ""
        for r in resultados:
            estado = r.get("status", "desconhecido")
            if estado in ("sessao_expirada", "erro"):
                pausado_motivo = r.get("motivo") or "Sessão do Zabbix expirada ou indisponível."
            elif estado == "desconhecido":
                desconhecidos += 1
            item = self.fila.obter(r.get("id"))
            if item is None:
                continue
            anterior = item["meta"].get("status_zabbix", {}).get("estado")
            if estado in ("problem", "resolved"):
                item["meta"]["status_zabbix"] = {
                    "estado": estado,
                    "resolvido_em": r.get("resolvido_em", ""),
                    "verificado_em": agora(),
                }
                if estado == "resolved" and anterior != "resolved":
                    resolvidos_agora += 1
                    registrar_evento(
                        item,
                        "Normalização observada",
                        f"Status RESOLVED detectado no Zabbix{(' às ' + r['resolvido_em']) if r.get('resolvido_em') else ''}.",
                        fonte="zabbix",
                    )
        if pausado_motivo:
            self.monitoramento_auto.set(False)
            self.monitoramento_resumo.set(f"Verificação pausada ({agora_txt}): {pausado_motivo}")
            self.informar(f"Monitoramento pausado: {pausado_motivo}")
        else:
            ativos = [i for i in self.fila.itens if not i["meta"].get("arquivado") and any(i["dados"].values())]
            qtd_prob = sum(i["meta"].get("status_zabbix", {}).get("estado") == "problem" for i in ativos)
            qtd_res = sum(i["meta"].get("status_zabbix", {}).get("estado") == "resolved" for i in ativos)
            extra_desc = f" · {desconhecidos} não identificado(s)" if desconhecidos else ""
            self.monitoramento_resumo.set(
                f"Última verificação: {agora_txt} · {qtd_prob} PROBLEM · {qtd_res} RESOLVED{extra_desc}"
            )
            if resolvidos_agora:
                self.informar(f"{resolvidos_agora} alerta(s) mudaram para RESOLVED no Zabbix.")
        self.atualizar_monitoramento()
        self.revisao += 1
        self.salvar_rascunho()

    def _selecionado_monitoramento(self):
        if not hasattr(self, "lista_monitoramento"):
            return None
        sel = self.lista_monitoramento.selection()
        return self.fila.obter(sel[0]) if sel else None

    def abrir_incidente_monitoramento(self):
        item = self._selecionado_monitoramento()
        if item:
            self.selecionar_da_lista(item["id"])
            self.paginas.select(self.pagina_incidente)

    def abrir_zabbix_monitoramento(self):
        item = self._selecionado_monitoramento()
        if item and item["dados"].get("link_zabbix"):
            self.selecionar_da_lista(item["id"])
            self.abrir_link_zabbix()

    def comunicar_normalizacao_monitoramento(self):
        item = self._selecionado_monitoramento()
        if not item:
            self.informar("Selecione um alerta na lista de Monitoramento.")
            return
        self.selecionar_da_lista(item["id"])
        self.modelo_comunicado.set("Normalização")
        if not self.texto_atualizacao.get().strip():
            res_em = item["meta"].get("status_zabbix", {}).get("resolvido_em", "")
            self.texto_atualizacao.set(f"Alerta normalizado no Zabbix às {res_em}." if res_em else "Alerta normalizado no Zabbix.")
        self.mudar_modelo()
        self.paginas.select(self.pagina_comunicar)

    def atualizar_agenda_resumo(self):
        momento = instante()
        vencidos = sum(r.get("ativa", True) and instante(r["proxima"]) <= momento for r in self.fila.operacional.get("rotinas", []))
        vencidos += sum(bool(i["meta"].get("acompanhamento", {}).get("proxima"))
                        and not i["meta"].get("arquivado")
                        and instante(i["meta"]["acompanhamento"]["proxima"]["prazo"]) <= momento for i in self.fila.itens)
        self.btn_operacao.configure(text=f"Central · {vencidos}" if vencidos else "Central")


def main():
    root = tk.Tk()
    exclusividade = None
    try:
        config = carregar_config(diretorio_aplicacao())
        exclusividade = ExclusividadeDados(config.dados_dir)
        logger = configurar_logging(config.dados_dir)
        def falha_callback(tipo, valor, trace):
            logger.error("Falha em callback da interface", exc_info=(tipo, valor, trace))
            messagebox.showerror("Falha na operação", "Consulte o diagnóstico em .noc_data/logs/.", parent=root)
        root.report_callback_exception = falha_callback
        try:
            preparar_extensao(config.diretorio, config.movidesk_url)
        except Exception:
            # A extensão é opcional: uma configuração inválida não pode impedir o uso do aplicativo.
            logging.getLogger("noc").warning("Não foi possível atualizar a extensão do Edge.", exc_info=True)
        NOCFlow(root, config)
    except Exception as exc:
        messagebox.showerror("Não foi possível iniciar", str(exc), parent=root)
        root.destroy()
        if exclusividade:
            exclusividade.fechar()
        return
    try:
        root.mainloop()
    finally:
        exclusividade.fechar()
