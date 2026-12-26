"""Construção das abas operacionais; callbacks são fornecidos pelo controlador."""

import tkinter as tk
from datetime import timedelta
from tkinter import ttk

import pyperclip

from ..historico_atendimento import instante
from .formularios import texto_area


def montar_acompanhamento(self):
    linha = ttk.Frame(self.painel)
    linha.pack(fill="x")
    for texto, funcao in (("Registrar ação", self.registrar_acao), ("Próxima ação", self.proxima_acao),
                          ("Avaliar regra", self.ver_regra), ("Referências", self.vincular_referencia),
                          ("Relacionar", self.relacionar), ("Concluir / reabrir", self.concluir)):
        ttk.Button(linha, text=texto, command=lambda f=funcao: self.executar(f)).pack(side="left", padx=2)
    linha2 = ttk.Frame(self.painel)
    linha2.pack(fill="x", pady=4)
    for texto, funcao in (("Carregar perfis privados", self.abrir_perfis), ("Exportar perfil de exemplo", self.exemplo_perfil),
                          ("Organizar relato com IA", self.ia_relato), ("Coordenação / pós-incidente", self.coordenacao)):
        ttk.Button(linha2, text=texto, command=lambda f=funcao: self.executar(f)).pack(side="left", padx=2)
    self.historico = texto_area(self.painel)


def montar_pendencias(self):
    ttk.Label(self.pendencias, text="Atendimentos ativos, ordenados pela próxima ação. Dê dois cliques para abrir.").pack(anchor="w", pady=6)
    area = ttk.Frame(self.pendencias)
    area.pack(fill="both", expand=True)
    self.lista_pendencias = ttk.Treeview(area, columns=("resumo", "estado", "acao", "prazo"), show="headings")
    for coluna, titulo, largura in (("resumo", "Atendimento", 260), ("estado", "Estado local", 150), ("acao", "Próxima ação", 220), ("prazo", "Prazo", 140)):
        self.lista_pendencias.heading(coluna, text=titulo)
        self.lista_pendencias.column(coluna, width=largura, minwidth=80, stretch=True)
    self.lista_pendencias.tag_configure("vencida", background="#fef2f2", foreground="#991b1b")
    vertical = ttk.Scrollbar(area, orient="vertical", command=self.lista_pendencias.yview)
    horizontal = ttk.Scrollbar(area, orient="horizontal", command=self.lista_pendencias.xview)
    self.lista_pendencias.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
    self.lista_pendencias.grid(row=0, column=0, sticky="nsew")
    vertical.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")
    area.columnconfigure(0, weight=1)
    area.rowconfigure(0, weight=1)
    self.lista_pendencias.bind("<Double-1>", lambda _: self.executar(self.abrir_pendencia))


def montar_agenda(self):
    botoes = ttk.Frame(self.agenda)
    botoes.pack(fill="x")
    for texto, funcao in (("Nova rotina", self.nova_rotina), ("Registrar execução", self.execucao),
                          ("Abrir dashboard", self.abrir_dashboard), ("Pausar / retomar", self.pausar_rotina)):
        ttk.Button(botoes, text=texto, command=lambda f=funcao: self.executar(f)).pack(side="left", padx=3)
    area = ttk.Frame(self.agenda)
    area.pack(fill="both", expand=True, pady=8)
    self.lista_agenda = ttk.Treeview(area, columns=("titulo", "prazo", "estado", "responsavel"), show="headings", height=8)
    for c, titulo, largura in (("titulo", "Rotina", 240), ("prazo", "Próxima execução", 160), ("estado", "Estado", 130), ("responsavel", "Responsável", 150)):
        self.lista_agenda.heading(c, text=titulo)
        self.lista_agenda.column(c, width=largura, minwidth=80, stretch=True)
    self.lista_agenda.tag_configure("vencida", background="#fef2f2", foreground="#991b1b")
    self.lista_agenda.tag_configure("pausada", foreground="#667085")
    vertical = ttk.Scrollbar(area, orient="vertical", command=self.lista_agenda.yview)
    horizontal = ttk.Scrollbar(area, orient="horizontal", command=self.lista_agenda.xview)
    self.lista_agenda.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
    self.lista_agenda.grid(row=0, column=0, sticky="nsew")
    vertical.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")
    area.columnconfigure(0, weight=1)
    area.rowconfigure(0, weight=1)
    self.lista_agenda.bind("<<TreeviewSelect>>", lambda _: self.detalhar_rotina())
    self.detalhe_rotina = texto_area(self.agenda, altura=5)


def montar_conhecimento(self):
    topo = ttk.Frame(self.conhecimento)
    topo.pack(fill="x")
    ttk.Button(topo, text="Selecionar base privada", command=lambda: self.executar(self.abrir_base)).pack(side="left")
    ttk.Button(topo, text="Exportar índice modelo", command=lambda: self.executar(self.exemplo_base)).pack(side="left", padx=4)
    self.consulta = tk.StringVar(self.janela)
    ttk.Entry(topo, textvariable=self.consulta).pack(side="left", fill="x", expand=True, padx=6)
    ttk.Button(topo, text="Buscar localmente", command=lambda: self.executar(self.buscar_base)).pack(side="left")
    linha = ttk.Frame(self.conhecimento)
    linha.pack(fill="x", pady=4)
    ttk.Button(linha, text="Explicar fontes com IA", command=lambda: self.executar(self.ia_procedimentos)).pack(side="left")
    ttk.Button(linha, text="Revisar lacunas com IA", command=lambda: self.executar(lambda: self.ia_procedimentos(True))).pack(side="left", padx=6)
    ttk.Label(self.conhecimento, text="A busca usa o perfil e serviço do atendimento. A IA recebe apenas os trechos exibidos abaixo.", wraplength=850).pack(anchor="w")
    self.resultado_busca = texto_area(self.conhecimento)


def montar_relatorios(self):
    linha = ttk.Frame(self.relatorios)
    linha.pack(fill="x")
    self.inicio = tk.StringVar(self.janela, (instante() - timedelta(hours=12)).astimezone().isoformat(timespec="seconds"))
    self.fim = tk.StringVar(self.janela, instante().astimezone().isoformat(timespec="seconds"))
    for rotulo, var in (("De (inclusivo)", self.inicio), ("Até (exclusivo)", self.fim)):
        ttk.Label(linha, text=rotulo).pack(side="left")
        ttk.Entry(linha, textvariable=var, width=27).pack(side="left", padx=5)
    botoes = ttk.Frame(self.relatorios)
    botoes.pack(fill="x", pady=(6, 2))
    ttk.Button(botoes, text="Relatório semanal (7 dias)", style="Principal.TButton",
               command=lambda: self.executar(self.gerar_semanal)).pack(side="left", padx=(0, 4))
    for texto, funcao in (("Diário", self.gerar_diario), ("Passagem", self.gerar_passagem), ("Indicadores", self.gerar_indicadores)):
        ttk.Button(botoes, text=texto, command=lambda f=funcao: self.executar(f)).pack(side="left", padx=2)
    acoes_rel = ttk.Frame(self.relatorios)
    acoes_rel.pack(fill="x", pady=(2, 4))
    for texto, funcao in (("Resumo executivo IA", self.ia_resumo), ("Exportar CSV", self.exportar), ("Registrar recebimento", self.receber_turno)):
        ttk.Button(acoes_rel, text=texto, command=lambda f=funcao: self.executar(f)).pack(side="left", padx=(0, 4))
    filtros = ttk.Frame(self.relatorios)
    filtros.pack(fill="x", pady=4)
    self.recorrencia_periodo = tk.BooleanVar(self.janela, False)
    self.recorrencia_arquivados = tk.BooleanVar(self.janela, False)
    self.recorrencia_ativo = tk.BooleanVar(self.janela, False)
    ttk.Button(filtros, text="Recorrência de tickets", command=lambda: self.executar(self.gerar_recorrencia)).pack(side="left")
    for rotulo, var in (("Usar período acima", self.recorrencia_periodo),
                        ("Incluir arquivados", self.recorrencia_arquivados), ("Separar por ativo", self.recorrencia_ativo)):
        ttk.Checkbutton(filtros, text=rotulo, variable=var).pack(side="left", padx=4)
    ttk.Label(self.relatorios, text="Recorrência: tickets distintos por perfil, serviço e resumo. Gere novamente após mudar os filtros.",
              wraplength=850).pack(anchor="w")
    self.relatorio = texto_area(self.relatorios)
    rodape_rel = ttk.Frame(self.relatorios)
    rodape_rel.pack(fill="x", pady=(4, 0))
    ttk.Button(rodape_rel, text="Copiar texto exibido", command=lambda: self.executar(lambda: pyperclip.copy(self.relatorio.get("1.0", "end-1c")))).pack(side="right")
    ttk.Button(rodape_rel, text="Exportar PDF do texto exibido", command=lambda: self.executar(self.exportar_relatorio_pdf)).pack(side="right", padx=(0, 6))
