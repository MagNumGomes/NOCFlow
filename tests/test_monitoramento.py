import json
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from noc.configuracao import Config
from noc.edge_bridge import EdgeBridge
from noc.incidentes import FilaIncidentes, importar_eventos
from noc.interface import NOCFlow
from noc.services.monitoramento_zabbix import (
    parsear_status_evento,
    preparar_item_verificacao,
    selecionar_itens_para_verificar,
)


class MonitoramentoZabbixTests(unittest.TestCase):
    def test_parser_identifica_problem_resolved_e_sessao_expirada(self):
        html_prob = "<table><tr><th>Status</th><td>PROBLEM</td></tr><tr><th>Recovery time</th><td>-</td></tr></table>"
        self.assertEqual(parsear_status_evento(html_prob), {"status": "problem", "resolvido_em": ""})

        html_res = (
            "<table><tr><th>Estado:</th><td>RESOLVIDO</td></tr>"
            "<tr><th>Hora de recuperação:</th><td>2026-12-15 01:40:00</td></tr></table>"
        )
        self.assertEqual(
            parsear_status_evento(html_res),
            {"status": "resolved", "resolvido_em": "2026-12-15 01:40:00"},
        )

        html_login = '<form action="index.php"><input type="text" name="name"><input type="password" name="password"></form>'
        self.assertEqual(parsear_status_evento(html_login)["status"], "sessao_expirada")

    def test_parser_zabbix5_event_list_multicoluna_por_eventid(self):
        # Layout real do Zabbix 5 tr_events.php: Trigger/Event details (2 colunas sem Status) + Event list (6 colunas)
        html_zabbix5_problem = """
        <table class="list-table">
          <tr><td>Host</td><td>Firewall Fortigate FG120</td></tr>
          <tr><td>Trigger</td><td>High error rate</td></tr>
          <tr><td>Severity</td><td>Warning</td></tr>
        </table>
        <table class="list-table">
          <thead><tr><th>Time</th><th>Recovery time</th><th>Status</th><th>Duration</th><th>Ack</th><th>Actions</th></tr></thead>
          <tbody>
            <tr>
              <td><a href="tr_events.php?triggerid=839559&amp;eventid=435062754">2026-12-15 01:20:00</a></td>
              <td></td>
              <td><span class="red">PROBLEM</span></td>
              <td>5m 10s</td>
              <td>No</td>
              <td></td>
            </tr>
            <tr>
              <td><a href="tr_events.php?triggerid=839559&amp;eventid=435061000">2026-12-14 01:20:00</a></td>
              <td><a href="tr_events.php?triggerid=839559&amp;eventid=435061111">2026-12-14 01:35:00</a></td>
              <td><span class="green">RESOLVED</span></td>
              <td>15m 0s</td>
              <td>No</td>
              <td></td>
            </tr>
          </tbody>
        </table>
        """
        self.assertEqual(
            parsear_status_evento(html_zabbix5_problem, "435062754"),
            {"status": "problem", "resolvido_em": ""},
        )
        self.assertEqual(
            parsear_status_evento(html_zabbix5_problem, "435061000"),
            {"status": "resolved", "resolvido_em": "2026-12-14 01:35:00"},
        )

        html_zabbix5_ptbr = """
        <table class="list-table">
          <thead><tr><th>Hora</th><th>Tempo de recuperação</th><th>Estado</th><th>Duração</th></tr></thead>
          <tbody>
            <tr>
              <td><a href="tr_events.php?triggerid=1&amp;eventid=999">2026-12-15 01:20:00</a></td>
              <td>2026-12-15 01:42:10</td>
              <td><span class="green">RESOLVIDO</span></td>
              <td>22m 10s</td>
            </tr>
          </tbody>
        </table>
        """
        self.assertEqual(
            parsear_status_evento(html_zabbix5_ptbr, "999"),
            {"status": "resolved", "resolvido_em": "2026-12-15 01:42:10"},
        )

    def test_background_js_parser_zabbix5_real(self):
        import os
        if os.getenv("NOC_TEST_BROWSER") != "1":
            self.skipTest("Defina NOC_TEST_BROWSER=1 para validar o parser JS no navegador.")
        from playwright.sync_api import sync_playwright

        codigo = Path("edge_extension/background.js").read_text(encoding="utf-8")
        inicio = codigo.index("function limparHtmlTexto")
        fim = codigo.index("function urlEventoZabbixSegura")
        trecho = codigo[inicio:fim] + "\nwindow._extrair = extrairStatusEventoHtml;"

        html_zabbix5 = """
        <table class="list-table">
          <tr><td>Host</td><td>srv-db-01</td></tr>
          <tr><td>Trigger</td><td>CPU alta</td></tr>
        </table>
        <table class="list-table">
          <thead><tr><th>Time</th><th>Recovery time</th><th>Status</th><th>Duration</th></tr></thead>
          <tbody>
            <tr>
              <td><a href="tr_events.php?triggerid=839559&amp;eventid=435062754">2026-12-15 01:20:00</a></td>
              <td>2026-12-15 01:40:00</td>
              <td><span class="green">RESOLVED</span></td>
              <td>20m 0s</td>
            </tr>
            <tr>
              <td><a href="tr_events.php?triggerid=839559&amp;eventid=435062000">2026-12-14 01:20:00</a></td>
              <td></td>
              <td><span class="red">PROBLEM</span></td>
              <td>10m 0s</td>
            </tr>
          </tbody>
        </table>
        """
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page()
                page.add_script_tag(content=trecho)
                res_ok = page.evaluate("([h, id]) => window._extrair(h, id)", [html_zabbix5, "435062754"])
                res_prob = page.evaluate("([h, id]) => window._extrair(h, id)", [html_zabbix5, "435062000"])
                res_login = page.evaluate("h => window._extrair(h, '1')", '<form><input type="password"></form>')
            finally:
                browser.close()
        self.assertEqual(res_ok, {"status": "resolved", "resolvido_em": "2026-12-15 01:40:00"})
        self.assertEqual(res_prob, {"status": "problem", "resolvido_em": ""})
        self.assertEqual(res_login["status"], "sessao_expirada")

    def test_selecao_filtra_ativos_pendentes_e_links_https_tr_events(self):
        fila = FilaIncidentes()
        eventos = [
            {"eventid": "10", "alerta": "CPU", "servidor": "h1", "link_zabbix": "https://zabbix.test/tr_events.php?eventid=10"},
            {"eventid": "11", "alerta": "RAM", "servidor": "h2", "link_zabbix": "https://zabbix.test/tr_events.php?eventid=11"},
            {"eventid": "12", "alerta": "Disk", "servidor": "h3", "link_zabbix": "https://zabbix.test/tr_events.php?eventid=12"},
        ]
        ids = fila.importar(importar_eventos({"versao": 1, "origem": "zabbix", "eventos": eventos}))
        fila.obter(ids[1])["meta"]["status_zabbix"] = {"estado": "resolved", "resolvido_em": "10:00"}
        fila.obter(ids[2])["meta"]["arquivado"] = True
        selecionados = selecionar_itens_para_verificar(fila.itens)
        self.assertEqual([s["eventid"] for s in selecionados], ["10"])
        # Verificação individual permite consultar inclusive um alerta já marcado como resolved
        unico = preparar_item_verificacao(fila.obter(ids[1]))
        self.assertEqual(unico["eventid"], "11")

    def test_ponte_envia_verificacao_no_sinal_e_valida_resultados(self):
        ponte = EdgeBridge(porta=0)
        try:
            pedido = ponte.criar_pedido({"tipo": "conectar"}, 30)
            pedido.verificacao_pendente = [{"id": "abc", "url": "https://zabbix.test/tr_events.php?eventid=10"}]
            headers = {"Content-Type": "application/json", "X-NOC-Token": pedido.token}
            req = Request(f"{ponte.url}/api/result/{pedido.token}", data=b'{"tipo":"sinal"}', headers=headers)
            with urlopen(req, timeout=3) as resp:
                dados = json.load(resp)
            self.assertEqual(dados["verificar"][0]["id"], "abc")
            self.assertIsNone(pedido.verificacao_pendente)

            corpo_ok = json.dumps({
                "tipo": "status_zabbix",
                "resultados": [{"id": "abc", "status": "resolved", "resolvido_em": "01:40:00", "motivo": ""}],
            }).encode()
            req_res = Request(f"{ponte.url}/api/result/{pedido.token}", data=corpo_ok, headers=headers)
            with urlopen(req_res, timeout=3) as resp:
                self.assertEqual(resp.status, 200)

            corpo_invalido = json.dumps({
                "tipo": "status_zabbix",
                "resultados": [{"id": "abc", "status": "invalido"}],
            }).encode()
            with self.assertRaises(HTTPError):
                urlopen(Request(f"{ponte.url}/api/result/{pedido.token}", data=corpo_invalido, headers=headers), timeout=3)
        finally:
            ponte.fechar()

    def test_interface_aplica_status_pausa_em_sessao_expirada_e_prepara_normalizacao(self):
        pasta = tempfile.TemporaryDirectory()
        root = tk.Tk()
        root.withdraw()
        app = NOCFlow(root, Config(Path(pasta.name)))
        try:
            limite = time.monotonic() + 5
            while app.carregando and time.monotonic() < limite:
                root.update()
                time.sleep(0.01)
            ids = app.fila.importar(importar_eventos({
                "versao": 1,
                "origem": "zabbix",
                "eventid": "55",
                "alerta": "CPU alta",
                "servidor": "srv-01",
                "link_zabbix": "https://zabbix.test/tr_events.php?eventid=55",
            }))
            app.ativar_incidente(ids[0])
            app.aplicar_status_zabbix([{"id": ids[0], "status": "resolved", "resolvido_em": "01:42:00", "motivo": ""}])
            self.assertEqual(app.fila.obter(ids[0])["meta"]["status_zabbix"]["estado"], "resolved")
            self.assertIn("1 RESOLVED", app.monitoramento_resumo.get())
            self.assertEqual(app.paginas.tab(app.pagina_monitoramento, "text"), "Monitoramento (1 ✓)")
            # Sem seleção os botões de ação ficam desabilitados; ao selecionar ficam habilitados
            app.lista_monitoramento.selection_remove(app.lista_monitoramento.selection())
            app.atualizar_botoes_monitoramento()
            self.assertEqual(str(app.btn_monitor_normalizacao.cget("state")), "disabled")
            app.monitoramento_filtro.set("PROBLEM")
            app.atualizar_monitoramento()
            self.assertEqual(app.lista_monitoramento.get_children(), ())
            app.monitoramento_filtro.set("RESOLVED")
            app.atualizar_monitoramento()
            self.assertEqual(app.lista_monitoramento.get_children(), (ids[0],))
            app.lista_monitoramento.selection_set(ids[0])
            app.atualizar_botoes_monitoramento()
            self.assertEqual(str(app.btn_monitor_normalizacao.cget("state")), "normal")
            self.assertEqual(str(app.btn_verificar_um.cget("state")), "normal")
            app.estado_conexao = "conectado"
            app.verificar_selecionado_zabbix()
            self.assertTrue(app.verificando_monitoramento)
            self.assertIn("1 alerta", app.monitoramento_resumo.get())
            time.sleep(0.15)
            root.update()
            app.verificando_monitoramento = False
            app.atualizar_botoes_monitoramento()
            app.comunicar_normalizacao_monitoramento()
            self.assertEqual(app.modelo_comunicado.get(), "Normalização")
            self.assertIn("01:42:00", app.texto_atualizacao.get())
            # Resultado desconhecido é reportado explicitamente no resumo
            app.aplicar_status_zabbix([{"id": ids[0], "status": "desconhecido", "resolvido_em": "", "motivo": ""}])
            self.assertIn("não identificado(s)", app.monitoramento_resumo.get())
            # Timeout libera verificando_monitoramento se extensão não responder
            app.verificando_monitoramento = True
            app.inicio_verificacao_monitoramento = time.monotonic() - 120
            app.timeout_verificacao_monitoramento = 60
            root.update()
            time.sleep(0.15)
            root.update()
            self.assertFalse(app.verificando_monitoramento)
            self.assertIn("edge://extensions", app.monitoramento_resumo.get())
            # Circuit breaker: sessão expirada pausa monitoramento automático
            self.assertTrue(app.monitoramento_auto.get())
            app.aplicar_status_zabbix([{"id": ids[0], "status": "sessao_expirada", "resolvido_em": "", "motivo": "Sessão expirada"}])
            self.assertFalse(app.monitoramento_auto.get())
            self.assertIn("pausada", app.monitoramento_resumo.get())
        finally:
            app.fechar()
            limite = time.monotonic() + 5
            while (app.movidesk.is_alive() or app.rascunho.is_alive()) and time.monotonic() < limite:
                root.update()
                time.sleep(0.01)
            if app.poll_after:
                root.after_cancel(app.poll_after)
            if root.tk.call("info", "commands", "."):
                root.destroy()
            pasta.cleanup()


if __name__ == "__main__":
    unittest.main()
