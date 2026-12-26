"""Aba Monitoramento: acompanha status PROBLEM/RESOLVED dos alertas ativos no Zabbix."""

from tkinter import ttk

from .formularios import dica


def montar_monitoramento(self):
    topo = ttk.Frame(self.pagina_monitoramento)
    topo.pack(fill="x", pady=(0, 6))
    ttk.Label(topo, text="Filtro:", style="Discreto.TLabel").pack(side="left", padx=(0, 4))
    self.seletor_filtro_monitoramento = ttk.Combobox(
        topo,
        textvariable=self.monitoramento_filtro,
        values=("Todos", "RESOLVED", "PROBLEM", "Não verificados"),
        state="readonly",
        width=15,
    )
    self.seletor_filtro_monitoramento.pack(side="left")
    self.seletor_filtro_monitoramento.bind("<<ComboboxSelected>>", lambda _: self.atualizar_monitoramento())
    chk_auto = ttk.Checkbutton(
        topo,
        text="Auto (5 min)",
        variable=self.monitoramento_auto,
    )
    chk_auto.pack(side="left", padx=(12, 0))
    dica(chk_auto, "Consulta automaticamente até 10 alertas pendentes a cada 5 minutos")

    self.btn_verificar_status = ttk.Button(
        topo,
        text="Verificar fila",
        style="Compacto.TButton",
        command=lambda: self.verificar_status_zabbix(manual=True),
    )
    self.btn_verificar_status.pack(side="right")
    dica(self.btn_verificar_status, "Consulta em lote até 10 alertas pendentes (1 por vez, com pausa de 1,2s)")

    self.btn_verificar_um = ttk.Button(
        topo,
        text="Verificar selecionado",
        style="Compacto.TButton",
        command=self.verificar_selecionado_zabbix,
    )
    self.btn_verificar_um.pack(side="right", padx=(0, 6))
    dica(self.btn_verificar_um, "Consulta apenas o alerta selecionado na lista abaixo")

    ttk.Label(
        self.pagina_monitoramento,
        textvariable=self.monitoramento_resumo,
        style="Discreto.TLabel",
        wraplength=680,
    ).pack(anchor="w", pady=(0, 6))

    area = ttk.Frame(self.pagina_monitoramento)
    area.pack(fill="both", expand=True)
    colunas = ("status", "servidor", "alerta", "ticket", "horario", "resolvido")
    self.lista_monitoramento = ttk.Treeview(area, columns=colunas, show="headings", height=8, selectmode="browse")
    for coluna, rotulo, largura in zip(
        colunas,
        ("Status", "Servidor", "Alerta", "Ticket", "Falha", "Resolvido em"),
        (110, 165, 220, 75, 125, 125),
        strict=True,
    ):
        self.lista_monitoramento.heading(coluna, text=rotulo, command=lambda c=coluna: self.ordenar_monitoramento(c))
        self.lista_monitoramento.column(coluna, width=largura, minwidth=65, stretch=True)
    self.lista_monitoramento.tag_configure("problem", background="#fef2f2", foreground="#991b1b")
    self.lista_monitoramento.tag_configure("resolved", background="#ecfdf3", foreground="#15803d")
    self.lista_monitoramento.tag_configure("erro", background="#fffbeb", foreground="#b45309")
    self.lista_monitoramento.tag_configure("pendente", foreground="#667085")
    vertical = ttk.Scrollbar(area, orient="vertical", command=self.lista_monitoramento.yview)
    horizontal = ttk.Scrollbar(area, orient="horizontal", command=self.lista_monitoramento.xview)
    self.lista_monitoramento.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
    self.lista_monitoramento.grid(row=0, column=0, sticky="nsew")
    vertical.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")
    area.columnconfigure(0, weight=1)
    area.rowconfigure(0, weight=1)
    self.lista_monitoramento.bind("<Double-1>", lambda _: self.abrir_incidente_monitoramento())
    self.lista_monitoramento.bind("<<TreeviewSelect>>", lambda _: self.atualizar_botoes_monitoramento())

    rodape = ttk.Frame(self.pagina_monitoramento)
    rodape.pack(fill="x", pady=(8, 0))
    self.btn_monitor_incidente = ttk.Button(
        rodape,
        text="Abrir incidente",
        style="Compacto.TButton",
        command=self.abrir_incidente_monitoramento,
    )
    self.btn_monitor_incidente.pack(side="left")
    self.btn_monitor_zabbix = ttk.Button(
        rodape,
        text="Abrir no Zabbix ↗",
        style="Compacto.TButton",
        command=self.abrir_zabbix_monitoramento,
    )
    self.btn_monitor_zabbix.pack(side="left", padx=(6, 0))
    self.btn_monitor_normalizacao = ttk.Button(
        rodape,
        text="Comunicar normalização",
        style="Principal.TButton",
        command=self.comunicar_normalizacao_monitoramento,
    )
    self.btn_monitor_normalizacao.pack(side="right")
    dica(self.btn_monitor_normalizacao, "Abre a aba Comunicar já preenchida no modelo Normalização")
