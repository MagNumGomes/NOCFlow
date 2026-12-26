"""Construção visual unificada da aba Comunicar (mensagem + evidência/print)."""

import tkinter as tk
from tkinter import ttk

from ..atendimento import MODELOS
from .destinatarios_view import DestinatariosView
from .formularios import dica


def montar_comunicacao(self):
    escolhas = ttk.Frame(self.pagina_comunicar)
    escolhas.pack(fill="x", pady=(0, 6))
    escolhas.columnconfigure(3, weight=1)
    ttk.Label(escolhas, text="Canal", style="Discreto.TLabel").grid(row=0, column=0, sticky="w", padx=(0, 6))
    barra_canais = ttk.Frame(escolhas)
    barra_canais.grid(row=0, column=1, sticky="w")
    self.botoes_canal = {}
    for indice, canal in enumerate(("WhatsApp", "Teams", "E-mail")):
        botao = ttk.Button(
            barra_canais,
            text=canal,
            style="Canal.TButton",
            command=lambda c=canal: self.selecionar_canal_rapido(c),
        )
        botao.pack(side="left", padx=(0, 4 if indice < 2 else 0))
        dica(botao, f"{canal} (Alt+{indice + 1})")
        self.botoes_canal[canal] = botao
    ttk.Label(escolhas, text="Modelo", style="Discreto.TLabel").grid(row=0, column=2, sticky="w", padx=(12, 6))
    self.seletor_modelo = ttk.Combobox(escolhas, textvariable=self.modelo_comunicado, values=MODELOS, state="readonly", width=18)
    self.seletor_modelo.grid(row=0, column=3, sticky="ew")
    self.seletor_modelo.bind("<<ComboboxSelected>>", self.mudar_modelo)

    self.opcoes_canal = ttk.Frame(self.pagina_comunicar)
    self.opcoes_canal.pack(fill="x")
    self.campos_canal = {}
    for canal, campo, rotulo in (("WhatsApp", "acionamento", "Acionamento"),
                                 ("Teams", "time_resp", "Time responsável")):
        frame = ttk.Frame(self.opcoes_canal)
        if canal == "WhatsApp":
            nome_area = ttk.Frame(frame)
            nome_area.pack(fill="x", pady=(0, 4))
            self.nome_compacto = ttk.Frame(nome_area)
            ttk.Label(self.nome_compacto, textvariable=self.nome_resumo, style="Discreto.TLabel").pack(side="left")
            ttk.Button(self.nome_compacto, text="Editar nome", style="Compacto.TButton", command=self.editar_nome_operador).pack(side="right")
            self.linha_nome = ttk.Frame(nome_area)
            ttk.Label(self.linha_nome, text="Seu nome:", style="Discreto.TLabel").pack(side="left", padx=(0, 6))
            self.entrada_nome_operador = ttk.Entry(self.linha_nome, textvariable=self.nome_operador)
            self.entrada_nome_operador.pack(side="left", fill="x", expand=True)
            self.entrada_nome_operador.bind("<Return>", lambda _: self.salvar_nome_operador())
            self.btn_salvar_nome = ttk.Button(self.linha_nome, text="Salvar nome", style="Compacto.TButton", command=self.salvar_nome_operador)
            self.btn_salvar_nome.pack(side="right", padx=(8, 0))
        linha = ttk.Frame(frame)
        linha.pack(fill="x", pady=(0, 6))
        ttk.Label(linha, text=rotulo, style="Discreto.TLabel").pack(side="left", padx=(0, 6))
        self.entradas[campo] = ttk.Entry(linha, textvariable=self.vars[campo])
        self.entradas[campo].pack(side="left", fill="x", expand=True)
        self.campos_canal[canal] = frame
    email = ttk.Frame(self.opcoes_canal)
    self.campos_canal["E-mail"] = email
    self.destinatarios = DestinatariosView(email, self)
    self.destinatarios.pack(fill="x", pady=(0, 6))
    email_linha = ttk.Frame(email)
    email_linha.pack(fill="x", pady=(0, 6))
    ttk.Label(email_linha, text="Assunto", style="Discreto.TLabel").pack(side="left", padx=(0, 6))
    ttk.Entry(email_linha, textvariable=self.assunto_email, state="readonly").pack(
        side="left", fill="x", expand=True)
    self.btn_assunto = ttk.Button(email_linha, text="Copiar assunto", style="Compacto.TButton", command=self.copiar_assunto_email)
    self.btn_assunto.pack(side="right", padx=(6, 0))

    self.atualizacao_area = ttk.Frame(self.pagina_comunicar)
    relato = ttk.Frame(self.atualizacao_area)
    relato.pack(fill="x", pady=(0, 4))
    ttk.Label(relato, text="Relato", style="Discreto.TLabel").pack(side="left", padx=(0, 6))
    self.entrada_atualizacao = ttk.Entry(relato, textvariable=self.texto_atualizacao)
    self.entrada_atualizacao.pack(side="left", fill="x", expand=True)
    self.acionamento_email = ttk.Frame(self.atualizacao_area)
    ttk.Label(self.acionamento_email, text="Equipe acionada:", style="Discreto.TLabel").pack(side="left")
    self.entrada_acionamento_email = ttk.Entry(self.acionamento_email, textvariable=self.vars["acionamento"])
    self.entrada_acionamento_email.pack(side="left", fill="x", expand=True, padx=(6, 0))

    # Área principal dividida: Prévia da mensagem (esquerda) + Evidência / Print (direita)
    self.area_previa = ttk.Frame(self.pagina_comunicar)
    self.area_previa.pack(fill="both", expand=True, pady=(2, 0))
    self.area_previa.columnconfigure(0, weight=3)
    self.area_previa.columnconfigure(1, weight=2)
    self.area_previa.rowconfigure(0, weight=1)

    bloco_texto = ttk.Frame(self.area_previa)
    bloco_texto.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
    bloco_texto.rowconfigure(0, weight=1)
    bloco_texto.columnconfigure(0, weight=1)

    caixa_previa = ttk.Frame(bloco_texto)
    caixa_previa.grid(row=0, column=0, sticky="nsew")
    self.previa = tk.Text(
        caixa_previa,
        height=5,
        width=1,
        wrap="word",
        font=("Segoe UI", 10),
        relief="flat",
        highlightthickness=1,
        highlightbackground="#d0d5dd",
        highlightcolor="#215dcc",
        padx=10,
        pady=8,
        background="white",
        foreground="#182230",
        state="disabled",
    )
    barra_previa = ttk.Scrollbar(caixa_previa, orient="vertical", command=self.previa.yview)
    barra_previa.pack(side="right", fill="y")
    self.previa.configure(yscrollcommand=barra_previa.set)
    self.previa.pack(fill="both", expand=True)

    rodape_texto = ttk.Frame(bloco_texto)
    rodape_texto.grid(row=1, column=0, sticky="ew", pady=(4, 0))
    copia_label = ttk.Label(rodape_texto, textvariable=self.copias_resumo, style="Discreto.TLabel", wraplength=320)
    copia_label.pack(side="left", fill="x", expand=True)
    ttk.Button(rodape_texto, text="Ampliar prévia", style="Compacto.TButton", command=self.ampliar_previa).pack(side="right")
    rodape_texto.bind("<Configure>", lambda e: copia_label.configure(wraplength=max(120, e.width - 115)))

    # Painel unificado de Evidência / Print ao lado da mensagem
    painel_evidencia = ttk.LabelFrame(self.area_previa, text="Evidência (Print)", padding=8)
    painel_evidencia.grid(row=0, column=1, sticky="nsew")
    painel_evidencia.rowconfigure(0, weight=1)
    painel_evidencia.columnconfigure(0, weight=1)

    self.preview_imagem = ttk.Label(painel_evidencia, style="Discreto.TLabel", anchor="center", cursor="hand2")
    self.preview_imagem.grid(row=0, column=0, sticky="nsew", pady=(0, 6))
    self.preview_imagem.bind("<Button-1>", lambda _: self.ampliar_imagem())
    self.preview_imagem.bind("<Configure>", self.agendar_miniatura)
    dica(self.preview_imagem, "Clique para ampliar o print")

    acoes_copiar = ttk.Frame(painel_evidencia)
    acoes_copiar.grid(row=1, column=0, sticky="ew", pady=(0, 4))
    self.btn_print = ttk.Button(acoes_copiar, text="Copiar print", style="Compacto.TButton", command=self.copiar_print)
    self.btn_print.pack(side="left", fill="x", expand=True, padx=(0, 4))
    dica(self.btn_print, "Copia o print completo para colar (Ctrl+V) em qualquer comunicado")
    self.btn_imagem_email = ttk.Button(acoes_copiar, text="Copiar recorte", style="Compacto.TButton", command=self.copiar_imagem_email)
    self.btn_imagem_email.pack(side="left", fill="x", expand=True)
    dica(self.btn_imagem_email, "Copia a montagem recortada para colar (Ctrl+V)")

    acoes_captura = ttk.Frame(painel_evidencia)
    acoes_captura.grid(row=2, column=0, sticky="ew", pady=(0, 4))
    self.btn_adicionar_print = ttk.Button(acoes_captura, text="Colar print", style="Compacto.TButton", command=self.capturar_print)
    self.btn_adicionar_print.pack(side="left", fill="x", expand=True, padx=(0, 4))
    dica(self.btn_adicionar_print, "Usa a imagem da área de transferência (Win+Shift+S)")
    self.btn_recortar_email = ttk.Button(acoes_captura, text="Recortar", style="Compacto.TButton", command=self.recortar_imagem_email)
    self.btn_recortar_email.pack(side="left", fill="x", expand=True, padx=(0, 4))
    self.btn_ampliar = ttk.Button(acoes_captura, text="Ampliar", style="Compacto.TButton", command=self.ampliar_imagem)
    self.btn_ampliar.pack(side="left")

    linha_anexo = ttk.Frame(painel_evidencia)
    linha_anexo.grid(row=3, column=0, sticky="ew")
    ttk.Label(linha_anexo, text="Anexo:", style="Discreto.TLabel").pack(side="left", padx=(0, 4))
    self.seletor_evidencia = ttk.Combobox(
        linha_anexo,
        textvariable=self.evidencia_escolha,
        values=("Print completo", "Recorte"),
        state="readonly",
        width=14,
    )
    self.seletor_evidencia.pack(side="left", fill="x", expand=True)
    self.seletor_evidencia.bind("<<ComboboxSelected>>", self.escolher_evidencia)
    dica(self.seletor_evidencia, "Define qual imagem vai no ticket do Movidesk e no e-mail")
