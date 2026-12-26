"""Lista recolhível de atendimentos, com filtros locais e atualização incremental."""

import tkinter as tk
from tkinter import ttk

from ..atendimento import ETAPAS, etapa_incidente, normalizar, severidade_padrao


class PainelFila(ttk.Frame):
    def __init__(self, pai, ao_selecionar, ao_arquivar, ao_remover=None, ao_limpar_tudo=None):
        super().__init__(pai, padding=(16, 0, 16, 6))
        self.ao_selecionar = ao_selecionar
        self.itens = []
        self.ativo = ""
        self.bloqueado = False
        self.filtro_after = None
        self.registros = {}
        self.ordem_coluna = None
        self.ordem_reversa = False
        self.resumo_base = ""
        self.busca = tk.StringVar(self)
        self.severidade = tk.StringVar(self, "Todas as severidades")
        self.ticket = tk.StringVar(self, "Todos os tickets")
        self.etapa = tk.StringVar(self, "Ativos")
        self.contadores = tk.StringVar(self)
        filtros = ttk.Frame(self)
        filtros.pack(fill="x", pady=(0, 4))
        ttk.Label(filtros, text="Buscar:").pack(side="left")
        ttk.Entry(filtros, textvariable=self.busca, width=18).pack(side="left", fill="x", expand=True, padx=(6, 8))
        self.btn_limpar_filtros = ttk.Button(filtros, text="Limpar filtros", style="Compacto.TButton", command=self.limpar_filtros)
        self.btn_limpar_filtros.pack(side="right")
        linha_filtros = ttk.Frame(self)
        linha_filtros.pack(fill="x", pady=(0, 4))
        for variavel, valores, largura in (
            (self.severidade, ("Todas as severidades", "Desastre", "Alta", "Média", "Aviso", "Informação", "Não classificado", "Não informado"), 20),
            (self.ticket, ("Todos os tickets", "Com ticket", "Sem ticket"), 16),
            (self.etapa, ("Ativos", "Todos", *ETAPAS), 23),
        ):
            combo = ttk.Combobox(linha_filtros, textvariable=variavel, values=valores, state="readonly", width=largura)
            combo.pack(side="left", fill="x", expand=True, padx=(0, 4))
        for variavel in (self.busca, self.severidade, self.ticket, self.etapa):
            variavel.trace_add("write", self.agendar_filtro)

        area = ttk.Frame(self)
        area.pack(fill="both", expand=True)
        colunas = ("servidor", "alerta", "severidade", "horario", "etapa", "ticket")
        self.lista = ttk.Treeview(area, columns=colunas, show="headings", height=8, selectmode="browse")
        for coluna, rotulo, largura in zip(colunas, ("Servidor", "Alerta", "Severidade", "Horário", "Etapa", "Ticket"), (160, 220, 90, 140, 170, 75), strict=True):
            self.lista.heading(coluna, text=rotulo, command=lambda c=coluna: self.ordenar_por(c))
            self.lista.column(coluna, width=largura, minwidth=60, stretch=True)
        self.lista.tag_configure("desastre", background="#fef2f2", foreground="#991b1b")
        self.lista.tag_configure("alta", background="#fff7ed", foreground="#9a3412")
        self.lista.tag_configure("media", background="#fefce8", foreground="#854d0e")
        self.lista.tag_configure("arquivado", foreground="#667085")
        vertical = ttk.Scrollbar(area, orient="vertical", command=self.lista.yview)
        horizontal = ttk.Scrollbar(area, orient="horizontal", command=self.lista.xview)
        self.lista.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.lista.grid(row=0, column=0, sticky="nsew")
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal.grid(row=1, column=0, sticky="ew")
        area.columnconfigure(0, weight=1)
        area.rowconfigure(0, weight=1)
        self.lista.bind("<<TreeviewSelect>>", self.selecionar)
        self.lista.bind("<Double-1>", self.selecionar)
        rodape = ttk.Frame(self)
        rodape.pack(fill="x", pady=(4, 0))
        ttk.Label(rodape, textvariable=self.contadores, style="Discreto.TLabel").pack(side="left", fill="x", expand=True)
        self.btn_limpar_tudo = ttk.Button(rodape, text="Limpar todos", style="Perigo.TButton", command=ao_limpar_tudo)
        if ao_limpar_tudo:
            self.btn_limpar_tudo.pack(side="right", padx=(6, 0))
        self.btn_remover = ttk.Button(rodape, text="Remover", style="Perigo.TButton", command=ao_remover)
        if ao_remover:
            self.btn_remover.pack(side="right", padx=(6, 0))
        self.btn_arquivar = ttk.Button(rodape, text="Arquivar", style="Compacto.TButton", command=ao_arquivar)
        self.btn_arquivar.pack(side="right", padx=(6, 0))
        ttk.Separator(self, orient="horizontal").pack(fill="x", pady=(6, 0))

    def ordenar_por(self, coluna):
        if self.ordem_coluna == coluna:
            self.ordem_reversa = not self.ordem_reversa
        else:
            self.ordem_coluna = coluna
            self.ordem_reversa = False
        self.filtrar()

    def limpar_filtros(self):
        self.busca.set("")
        self.severidade.set("Todas as severidades")
        self.ticket.set("Todos os tickets")
        self.etapa.set("Ativos")
        self.filtrar()

    def agendar_filtro(self, *_):
        if self.filtro_after:
            self.after_cancel(self.filtro_after)
        self.filtro_after = self.after(180, self.filtrar)

    def atualizar(self, itens, ativo):
        self.itens, self.ativo = itens, ativo
        ativos = [i for i in itens if not i["meta"].get("arquivado")]
        aguardando = sum(etapa_incidente(i) == "Aguardando ticket" for i in ativos)
        prontos = sum(etapa_incidente(i) == "Pronto para comunicar" for i in ativos)
        self.resumo_base = f"{len(ativos)} ativos · {aguardando} aguardando · {prontos} prontos"
        self.contadores.set(self.resumo_base)
        atual = next((i for i in itens if i["id"] == ativo), None)
        self.btn_arquivar.configure(text="Reabrir" if atual and atual["meta"].get("arquivado") else "Arquivar")
        self.filtrar()

    def filtrar(self):
        if self.filtro_after:
            self.after_cancel(self.filtro_after)
            self.filtro_after = None
        existentes = {i["id"] for i in self.itens}
        for identificador in self.registros.keys() - existentes:
            self.lista.delete(identificador)
            del self.registros[identificador]
        busca = normalizar(self.busca.get().strip())
        visiveis = []
        for item in self.itens:
            d, meta = item["dados"], item["meta"]
            etapa, severidade = etapa_incidente(item), severidade_padrao(d.get("severidade", ""))
            valores = (d.get("servidor") or "Novo", d.get("alerta") or "Sem alerta", severidade,
                       d.get("horario", ""), etapa, d.get("ticket", ""))
            tag = (
                "arquivado" if meta.get("arquivado")
                else "desastre" if severidade == "Desastre"
                else "alta" if severidade == "Alta"
                else "media" if severidade == "Média"
                else ""
            )
            tags = (tag,) if tag else ()
            identificador = item["id"]
            if identificador not in self.registros:
                self.lista.insert("", "end", iid=identificador, values=valores, tags=tags)
            elif self.registros[identificador] != (valores, tags):
                self.lista.item(identificador, values=valores, tags=tags)
            self.registros[identificador] = (valores, tags)
            mostrar = (not busca or busca in normalizar(" ".join(valores)))
            mostrar &= self.severidade.get() == "Todas as severidades" or severidade == self.severidade.get()
            mostrar &= self.ticket.get() == "Todos os tickets" or bool(d.get("ticket")) == (self.ticket.get() == "Com ticket")
            mostrar &= (self.etapa.get() == "Todos" or (self.etapa.get() == "Ativos" and not meta.get("arquivado")) or self.etapa.get() == etapa)
            if mostrar:
                visiveis.append((identificador, valores))
            else:
                self.lista.detach(identificador)
        if self.ordem_coluna is not None:
            colunas = ("servidor", "alerta", "severidade", "horario", "etapa", "ticket")
            idx = colunas.index(self.ordem_coluna)
            peso_sev = {"Desastre": 0, "Alta": 1, "Média": 2, "Aviso": 3, "Informação": 4, "Não classificado": 5, "Não informado": 6}
            visiveis.sort(
                key=lambda par: peso_sev.get(par[1][idx], 9) if self.ordem_coluna == "severidade" else normalizar(par[1][idx]),
                reverse=self.ordem_reversa,
            )
        ids_visiveis = [identificador for identificador, _ in visiveis]
        atuais = self.lista.get_children()
        for indice, identificador in enumerate(ids_visiveis):
            if indice >= len(atuais) or atuais[indice] != identificador:
                self.lista.move(identificador, "", indice)
        filtro_ativo = bool(self.busca.get().strip()) or self.severidade.get() != "Todas as severidades" or self.ticket.get() != "Todos os tickets" or self.etapa.get() not in ("Ativos", "Todos")
        if self.resumo_base:
            extra = f" · Exibindo {len(ids_visiveis)} de {len(self.itens)}" if filtro_ativo or len(ids_visiveis) != len(self.itens) else ""
            self.contadores.set(f"{self.resumo_base}{extra}")
        if self.ativo in ids_visiveis:
            if self.lista.selection() != (self.ativo,):
                self.lista.selection_set(self.ativo)
                self.lista.see(self.ativo)
        else:
            self.lista.selection_remove(self.lista.selection())

    def selecionar(self, _=None):
        selecao = self.lista.selection()
        if not self.bloqueado and selecao and selecao[0] != self.ativo:
            self.ao_selecionar(selecao[0])

    def bloquear(self, bloqueado):
        self.bloqueado = bloqueado
        for botao in (self.btn_arquivar, self.btn_remover, self.btn_limpar_tudo):
            botao.configure(state="disabled" if bloqueado else "normal")

    def encerrar(self):
        if self.filtro_after:
            self.after_cancel(self.filtro_after)
            self.filtro_after = None
