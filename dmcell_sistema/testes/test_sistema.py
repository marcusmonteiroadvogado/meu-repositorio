"""Rodar na pasta dmcell_sistema:  python -m unittest discover testes
Usa uma pasta temporária: nunca toca nos dados da loja."""
import io
import json
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
import zipfile
from datetime import date
from pathlib import Path

TMP = tempfile.mkdtemp(prefix="dmcell_teste_")
os.environ["DMCELL_HOME"] = TMP
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as A  # noqa: E402
import backup  # noqa: E402
import banco  # noqa: E402
import regras as R  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        for p in (banco.DADOS, banco.UPLOADS, banco.RAIZ / "backups"):
            shutil.rmtree(p, ignore_errors=True)
        A._falhas.clear()
        A.preparar()
        self.c = A.app.test_client()
        r = self.c.post("/primeiro-acesso", data={"senha": "segredo1", "senha2": "segredo1"})
        self.assertEqual(r.status_code, 302)

    def sql(self, q, *a):
        con = banco.conectar()
        try:
            return con.execute(q, a).fetchall()
        finally:
            con.close()

    def saldo(self, pid):
        return self.sql("SELECT saldo FROM estoque WHERE id=?", pid)[0][0]

    def os(self, oid):
        return self.sql("SELECT * FROM ordens_servico WHERE id=?", oid)[0]

    def post(self, url, **d):
        r = self.c.post(url, data=d, follow_redirects=True)
        self.assertEqual(r.status_code, 200, url)
        return r.get_data(as_text=True)

    def nova_os(self, **k):
        d = dict(cliente_id=1, tipo_macro="HARDWARE", subtipo="TEL", plataforma="IPHONE", tecnico="Dinei",
                 marca="Apple", modelo="iPhone 11", imei1="490154203237518")
        d.update(k)
        self.post("/os/nova", **d)
        return self.sql("SELECT MAX(id) FROM ordens_servico")[0][0]

    def item(self, oid, pid=None, preco="100", qtd=1, desc="Mão de obra", cortesia=0):
        return self.post(f"/os/{oid}/item", itens=json.dumps([dict(
            produto_id=pid, descricao=desc, quantidade=qtd, preco=preco, cortesia=cortesia)]))


class Regras(unittest.TestCase):
    def test_dinheiro(self):
        for t, v in [("1.234,56", 123456), ("1234.56", 123456), ("1.234", 123400), ("0,1", 10), ("", 0), ("R$ 19,90", 1990)]:
            self.assertEqual(R.centavos(t), v, t)
        for ruim in ("-5", "abc", "1,234", "nan"):
            self.assertRaises(R.Erro, R.centavos, ruim)
        self.assertEqual(R.reais(-123456), "-R$ 1.234,56")

    def test_documentos(self):
        self.assertEqual(R.validar_documento("PF", "529.982.247-25"), "52998224725")
        self.assertEqual(R.validar_documento("PJ", "11.222.333/0001-81"), "11222333000181")
        self.assertEqual(R.validar_documento("PJ", "12.ABC.345/01DE-35"), "12ABC34501DE35")
        for t, d in [("PF", "52998224724"), ("PF", "11111111111"), ("PJ", "11222333000180"), ("PJ", "52998224725")]:
            self.assertRaises(R.Erro, R.validar_documento, t, d)
        self.assertRaises(R.Erro, R.validar_imei, "490154203237519")

    def test_fechamento(self):
        f = R.fechamento(100000, 20000, 10000)
        self.assertEqual((f["lucro"], f["amortizacao"], f["marcus"], f["dinei"]), (70000, 21000, 24500, 24500))
        for lucro in range(0, 300):
            f = R.fechamento(lucro, 0, 0)
            self.assertEqual(f["marcus"], f["dinei"])
            self.assertEqual(f["amortizacao"] + f["marcus"] + f["dinei"], lucro)
        f = R.fechamento(100, 500, 0)
        self.assertEqual((f["lucro"], f["amortizacao"], f["marcus"]), (-400, 0, 0))

    def test_rateio_nao_perde_centavo(self):
        itens = [dict(preco=p, quantidade=1, cortesia=c) for p, c in ((333, 0), (333, 0), (334, 0), (999, 1))]
        self.assertEqual(sum(R.ratear(itens, 777)), 777)
        self.assertEqual(R.ratear(itens, 777)[3], 0)


class Fluxos(Base):
    def test_rotas(self):
        for u in ("/", "/clientes", "/clientes/novo", "/clientes/1", "/estoque", "/estoque?baixo=1", "/estoque/novo", "/estoque/1",
                  "/orcamentos", "/orcamentos/novo", "/os", "/os?q=DM-000001&status=Pronto", "/os/nova", "/os/1", "/os/1/editar",
                  "/pdv", "/financeiro", "/financeiro?modo=dia", "/configuracoes", "/saude"):
            self.assertEqual(self.c.get(u).status_code, 200, u)
        self.assertEqual(self.c.get("/os/999").status_code, 404)

    def test_acesso_exige_senha(self):
        c = A.app.test_client()
        self.assertIn("/entrar", c.get("/clientes").headers["Location"])
        self.assertEqual(c.post("/entrar", data={"senha": "segredo1", "proximo": "//mal.com"}).headers["Location"], "/")
        self.assertEqual(c.post("/sair", headers={"Origin": "http://mal.com"}).status_code, 403)
        c = A.app.test_client()
        for _ in range(5):
            c.post("/entrar", data={"senha": "x"})
        c.post("/entrar", data={"senha": "segredo1"})  # bloqueado mesmo com a senha certa
        self.assertEqual(c.get("/").status_code, 302)

    def test_primeira_senha_so_no_notebook(self):
        con = banco.conectar()
        con.execute("DELETE FROM config WHERE chave='senha_hash'")
        con.close()
        r = A.app.test_client().post("/primeiro-acesso", data={"senha": "invasor", "senha2": "invasor"},
                                     environ_base={"REMOTE_ADDR": "192.168.0.50"})
        self.assertEqual(r.status_code, 403)

    def test_orcamento_vira_os_uma_vez(self):
        itens = [dict(produto_id=1, quantidade=1, preco="380,00"),
                 dict(descricao="Mão de obra", quantidade=1, preco="120,00"),
                 dict(descricao="Limpeza interna", quantidade=1, preco="50,00", cortesia=1)]
        h = self.post("/orcamentos/novo", cliente_id=1, tipo_macro="HARDWARE", subtipo="TEL", plataforma="IPHONE",
                      tecnico="Dinei", modelo="iPhone 11", desconto_pct="10", validade_dias=10, itens=json.dumps(itens))
        self.assertIn("CORTESIA", h)
        self.assertIn("TOTAL R$ 450,00", h)
        self.assertEqual(self.saldo(1), 3)  # orçamento não baixa estoque
        self.post("/orcamentos/1/converter")
        self.post("/orcamentos/1/converter")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM ordens_servico")[0][0], 2)
        self.assertEqual(self.os(2)["numero_os"], "DM-000002")
        self.assertEqual(self.saldo(1), 2)

    def test_conversao_sem_saldo_aguarda_peca(self):
        self.post("/orcamentos/novo", cliente_id=2, tipo_macro="HARDWARE", subtipo="TEL", plataforma="IPHONE", tecnico="Dinei",
                  validade_dias=10, itens=json.dumps([dict(produto_id=1, quantidade=5, preco="280")]))
        self.post("/orcamentos/1/converter")
        self.assertEqual(self.os(2)["status"], "Aguardando Peça")
        self.assertEqual(self.saldo(1), 3)
        self.post("/os/2/status", status="Pronto")
        self.assertEqual(self.os(2)["status"], "Aguardando Peça")
        self.post("/estoque/1/movimento", tipo="ENTRADA", quantidade=4)
        self.post("/os/2/item/2/baixar")
        self.assertEqual(self.saldo(1), 2)

    def test_numero_nunca_reutilizado(self):
        with self.assertRaises(sqlite3.DatabaseError):
            self.sql("DELETE FROM ordens_servico WHERE id=1")
        self.assertEqual(self.os(self.nova_os())["numero_os"], "DM-000002")

    def test_termo_software_bloqueios(self):
        self.assertEqual(self.c.get("/os/1/imprimir").status_code, 302)
        self.post("/os/1/status", status="Em Bancada")
        self.assertEqual(self.os(1)["status"], "Aberto/Em Análise")  # IMEI pendente
        h = self.post("/os/1/emitir")  # pendente pode imprimir, com ressalva
        for t in ("DM-000001", "art. 180", "art. 299", "PayJoy", "PERMANENTE", "PENDENTE", "529.982.247-25", "490154203237518"):
            self.assertIn(t, h)
        ed = dict(cliente_id=1, tipo_macro="SOFTWARE", subtipo="FRP", plataforma="ANDROID", tecnico="Marcus", marca="Samsung",
                  modelo="Galaxy A32", imei1="490154203237518", comprovante_tipo="NOTA_FISCAL", imei_consulta_data="2027-01-02")
        self.post("/os/1/editar", imei_consulta_status="SEM_RESTRICAO", **ed)
        self.post("/os/1/status", status="Em Bancada")
        self.assertEqual(self.os(1)["status"], "Aberto/Em Análise")  # termo desatualizado
        self.post("/os/1/emitir")
        self.post("/os/1/status", status="Em Bancada")
        self.assertEqual(self.os(1)["status"], "Em Bancada")
        self.assertEqual(self.sql("SELECT COUNT(*) FROM termos_os")[0][0], 2)
        self.post("/os/1/emitir")  # reimpressão não duplica
        self.assertEqual(self.sql("SELECT COUNT(*) FROM termos_os")[0][0], 2)
        self.post("/os/1/editar", imei_consulta_status="COM_RESTRICAO", **ed)
        self.post("/os/1/status", status="Pronto")
        self.assertEqual(self.os(1)["status"], "Em Bancada")

    def test_termo_exige_dados(self):
        self.post("/clientes/novo", tipo_pessoa="PF", categoria=R.CONSUMIDOR, nome="Sem Dados", condicao_pagamento="À vista")
        oid = self.nova_os(cliente_id=3, subtipo="MDM", imei1="")
        h = self.post(f"/os/{oid}/emitir")
        for t in ("CPF do cliente", "RG", "consulta de IMEI", "comprovante"):
            self.assertIn(t, h)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM termos_os")[0][0], 0)

    def test_termo_hardware_e_lojista(self):
        h = self.post(f"/os/{self.nova_os()}/emitir")
        self.assertIn("90 dias sobre a peça", h)
        self.assertIn("APAGADO, OXIDADO", h)
        oid = self.nova_os(cliente_id=2, tipo_macro="SOFTWARE", subtipo="FRP")
        self.assertNotIn("folha termo", self.post(f"/os/{oid}/emitir"))
        self.assertIn("folha termo", self.post(f"/os/{oid}/emitir", termo=1))

    def test_termo_imutavel(self):
        self.post("/os/1/emitir")
        for q in ("UPDATE termos_os SET texto_snapshot='x'", "DELETE FROM termos_os"):
            with self.assertRaises(sqlite3.DatabaseError):
                self.sql(q)

    def test_estoque_da_os(self):
        oid = self.nova_os()
        self.item(oid, 1, "380", 2)
        self.assertEqual(self.saldo(1), 1)
        self.post(f"/os/{oid}/status", status=R.RECUSADO)
        self.assertEqual(self.saldo(1), 3)
        self.post(f"/os/{oid}/status", status="Aprovado")
        self.assertEqual(self.saldo(1), 1)
        iid = self.sql("SELECT MAX(id) FROM os_itens")[0][0]
        self.post(f"/os/{oid}/item/{iid}/remover")
        self.assertEqual(self.saldo(1), 3)
        self.assertEqual(self.sql("SELECT SUM(quantidade) FROM movimentos_estoque WHERE produto_id=1")[0][0], 3)

    def test_pdv_cancelamento_e_financeiro(self):
        self.post("/pdv", cliente_id=2, forma_pagamento="Pix", desconto_pct="10",
                  itens=json.dumps([dict(produto_id=2, quantidade=1, preco="90"),
                                    dict(descricao="Atualização", quantidade=1, preco="30", tipo_macro="SOFTWARE")]))
        self.assertEqual(self.saldo(2), 4)
        h = self.post("/pdv", forma_pagamento="Pix", itens=json.dumps([dict(produto_id=3, quantidade=9, preco="25")]))
        self.assertIn("Saldo insuficiente", h)
        self.assertEqual(self.sql("SELECT COUNT(*) FROM vendas")[0][0], 1)
        oid = self.nova_os()
        self.item(oid, 1, "380")
        self.item(oid, preco="120")
        self.post(f"/os/{oid}/pagamento", forma_pagamento="Dinheiro")
        self.assertIn("já paga", self.item(oid, preco="1"))
        self.post("/despesas", data=date.today().isoformat(), descricao="Fibra", valor="100,00")
        with A.app.test_request_context():
            for ref in (date.today().isoformat(), date.today().isoformat()[:7]):
                f, cat, tipo, forma, _ = A.apurar(ref)
                self.assertEqual(f["receita"], 50000 + 10800)
                self.assertEqual(f["custo"], 18000 + 4500)
                self.assertEqual(f["lucro"], 28300)
                self.assertEqual((f["amortizacao"], f["marcus"], f["dinei"]), (8490, 9905, 9905))
                self.assertEqual(cat, {R.CONSUMIDOR: 50000, R.LOJISTA: 10800})
                self.assertEqual(tipo, {"HARDWARE": 50000, "SOFTWARE": 2700, "HIBRIDO": 0, "PRODUTO": 8100})
                self.assertEqual(forma["Pix"], 10800)
        self.post("/pdv/1/cancelar", motivo="teste")
        self.post("/pdv/1/cancelar", motivo="de novo")
        self.assertEqual(self.saldo(2), 5)
        with A.app.test_request_context():
            self.assertEqual(A.apurar(date.today().isoformat())[0]["receita"], 50000)

    def test_entregue_sem_pagar_fica_a_receber(self):
        oid = self.nova_os(cliente_id=2)
        self.item(oid, preco="200")
        self.post(f"/os/{oid}/status", status="Entregue")
        self.assertIn("R$ 180,00", self.post(f"/os/{oid}/status", status="Entregue"))  # 10% do lojista
        self.assertIn(self.os(oid)["numero_os"], self.c.get("/financeiro").get_data(as_text=True))

    def test_erro_mantem_formulario(self):
        h = self.post("/clientes/novo", tipo_pessoa="PF", categoria=R.CONSUMIDOR, nome="Fulana <b>", documento="123",
                      condicao_pagamento="À vista")
        self.assertIn("CPF inválido", h)
        self.assertIn("Fulana &lt;b&gt;", h)

    def test_anexos_e_backup(self):
        r = self.c.post("/os/1/anexos", data={"tipo": "DOCUMENTO", "arquivos": (io.BytesIO(b"x"), "a.exe")}, follow_redirects=True)
        self.assertIn("Formato não aceito", r.get_data(as_text=True))
        self.c.post("/os/1/anexos", data={"tipo": "DOCUMENTO", "arquivos": [(io.BytesIO(b"foto"), "../../rg ç.jpg"), (io.BytesIO(b"pdf"), "t.pdf")]})
        self.assertEqual(len(list((banco.UPLOADS / "DM-000001").iterdir())), 2)
        r = self.c.get("/anexos/1")
        self.assertEqual(r.data, b"foto")
        r.close()
        self.assertEqual(A.app.test_client().get("/anexos/1").status_code, 302)
        self.assertIn("Backup criado", self.post("/configuracoes", acao="backup"))
        arq = backup.existentes(banco.RAIZ / "backups")
        with zipfile.ZipFile(arq[0]) as z:
            self.assertEqual(len([n for n in z.namelist() if n.startswith("uploads/DM-000001/")]), 2)
            z.extract("dmcell.db", TMP)
        con = sqlite3.connect(str(Path(TMP) / "dmcell.db"))
        self.assertEqual(con.execute("SELECT COUNT(*) FROM clientes").fetchone()[0], 2)
        con.close()
        self.post("/anexos/1/remover")
        self.assertEqual(self.c.get("/anexos/1").status_code, 404)

    def test_garantia_minima_legal(self):
        d = dict(loja_nome="X", garantia_dias=30, retirada_dias=90, validade_orcamento=10, amortizacao_pct=30)
        self.assertIn("ao menos 90", self.post("/configuracoes", **d))


if __name__ == "__main__":
    unittest.main()
