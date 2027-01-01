"""Esquema SQLite, conexão e dados iniciais. Valores monetários em centavos (INTEGER)."""
import json
import os
import sqlite3
from datetime import datetime
from pathlib import Path

RAIZ = Path(os.environ.get("DMCELL_HOME") or Path(__file__).resolve().parent)
DADOS = RAIZ / "dados"
DB = DADOS / "dmcell.db"
UPLOADS = RAIZ / "uploads"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS config (chave TEXT PRIMARY KEY, valor TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS clientes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  tipo_pessoa TEXT NOT NULL CHECK (tipo_pessoa IN ('PF','PJ')),
  categoria TEXT NOT NULL CHECK (categoria IN ('Consumidor Final','Lojista / Parceiro')),
  nome TEXT NOT NULL, fantasia TEXT NOT NULL DEFAULT '',
  documento TEXT NOT NULL DEFAULT '', rg TEXT NOT NULL DEFAULT '',
  whatsapp TEXT NOT NULL DEFAULT '', telefone2 TEXT NOT NULL DEFAULT '',
  endereco TEXT NOT NULL DEFAULT '',
  condicao_pagamento TEXT NOT NULL DEFAULT 'À vista'
    CHECK (condicao_pagamento IN ('À vista','Semanal','Quinzenal')),
  desconto_padrao REAL NOT NULL DEFAULT 0 CHECK (desconto_padrao BETWEEN 0 AND 100),
  observacoes TEXT NOT NULL DEFAULT '', criado_em TEXT NOT NULL);
CREATE UNIQUE INDEX IF NOT EXISTS ux_cliente_doc ON clientes(documento) WHERE documento <> '';

CREATE TABLE IF NOT EXISTS estoque (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  sku TEXT NOT NULL UNIQUE COLLATE NOCASE, nome TEXT NOT NULL,
  categoria TEXT NOT NULL CHECK (categoria IN ('Tela','Bateria','Conector','Placa','Acessório','Aparelho')),
  custo INTEGER NOT NULL DEFAULT 0 CHECK (custo >= 0),
  preco_consumidor INTEGER NOT NULL DEFAULT 0 CHECK (preco_consumidor >= 0),
  preco_lojista INTEGER NOT NULL DEFAULT 0 CHECK (preco_lojista >= 0),
  saldo INTEGER NOT NULL DEFAULT 0 CHECK (saldo >= 0),
  minimo INTEGER NOT NULL DEFAULT 0 CHECK (minimo >= 0),
  ativo INTEGER NOT NULL DEFAULT 1);

CREATE TABLE IF NOT EXISTS movimentos_estoque (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  produto_id INTEGER NOT NULL REFERENCES estoque(id),
  tipo TEXT NOT NULL, quantidade INTEGER NOT NULL, saldo_apos INTEGER NOT NULL,
  referencia TEXT NOT NULL DEFAULT '', criado_em TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS orcamentos (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cliente_id INTEGER REFERENCES clientes(id), contato TEXT NOT NULL DEFAULT '',
  tipo_macro TEXT NOT NULL, subtipo TEXT NOT NULL, plataforma TEXT NOT NULL,
  tecnico TEXT NOT NULL, marca TEXT NOT NULL DEFAULT '', modelo TEXT NOT NULL DEFAULT '',
  relato TEXT NOT NULL DEFAULT '',
  desconto_pct REAL NOT NULL DEFAULT 0, desconto_valor INTEGER NOT NULL DEFAULT 0,
  desconto_motivo TEXT NOT NULL DEFAULT '',
  validade_dias INTEGER NOT NULL DEFAULT 10,
  condicoes TEXT NOT NULL DEFAULT '', previsao_inicio TEXT NOT NULL DEFAULT '',
  previsao_termino TEXT NOT NULL DEFAULT '',
  os_id INTEGER REFERENCES ordens_servico(id), criado_em TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS orcamento_itens (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  orcamento_id INTEGER NOT NULL REFERENCES orcamentos(id),
  produto_id INTEGER REFERENCES estoque(id), descricao TEXT NOT NULL,
  quantidade INTEGER NOT NULL CHECK (quantidade > 0),
  preco INTEGER NOT NULL CHECK (preco >= 0), cortesia INTEGER NOT NULL DEFAULT 0);

-- AUTOINCREMENT garante que o número jamais seja reaproveitado.
CREATE TABLE IF NOT EXISTS ordens_servico (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numero_os TEXT NOT NULL UNIQUE,
  cliente_id INTEGER NOT NULL REFERENCES clientes(id),
  tipo_macro TEXT NOT NULL CHECK (tipo_macro IN ('HARDWARE','SOFTWARE','HIBRIDO')),
  subtipo TEXT NOT NULL CHECK (subtipo IN ('PLC','RED','TEL','BAT','AUD','PER','FRP','MDM','SIS')),
  plataforma TEXT NOT NULL CHECK (plataforma IN ('IPHONE','ANDROID','TABLET','OUTRO')),
  status TEXT NOT NULL CHECK (status IN ('Aberto/Em Análise','Orçamento Enviado','Aprovado',
    'Aguardando Peça','Em Bancada','Pronto','Entregue','Recusado/Devolvido')),
  tecnico TEXT NOT NULL CHECK (tecnico IN ('Marcus','Dinei')),
  marca TEXT NOT NULL DEFAULT '', modelo TEXT NOT NULL DEFAULT '', cor TEXT NOT NULL DEFAULT '',
  imei1 TEXT NOT NULL DEFAULT '', imei2 TEXT NOT NULL DEFAULT '', senha TEXT NOT NULL DEFAULT '',
  acessorios TEXT NOT NULL DEFAULT '[]', avarias TEXT NOT NULL DEFAULT '[]',
  avarias_obs TEXT NOT NULL DEFAULT '', checklist TEXT NOT NULL DEFAULT '{}',
  relato TEXT NOT NULL DEFAULT '', laudo TEXT NOT NULL DEFAULT '',
  imei_consulta_status TEXT NOT NULL DEFAULT '' CHECK (imei_consulta_status IN ('','SEM_RESTRICAO','COM_RESTRICAO','PENDENTE')),
  imei_consulta_data TEXT NOT NULL DEFAULT '', imei_protocolo TEXT NOT NULL DEFAULT '',
  comprovante_tipo TEXT NOT NULL DEFAULT '' CHECK (comprovante_tipo IN ('','NOTA_FISCAL','RECIBO','CAIXA','OUTRO')),
  desconto_pct REAL NOT NULL DEFAULT 0, desconto_valor INTEGER NOT NULL DEFAULT 0,
  desconto_motivo TEXT NOT NULL DEFAULT '',
  forma_pagamento TEXT NOT NULL DEFAULT '' CHECK (forma_pagamento IN ('','Pix','Cartão','Dinheiro')),
  pago_em TEXT, categoria_pagto TEXT, entregue_em TEXT, criado_em TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS os_itens (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  os_id INTEGER NOT NULL REFERENCES ordens_servico(id),
  produto_id INTEGER REFERENCES estoque(id), descricao TEXT NOT NULL,
  quantidade INTEGER NOT NULL CHECK (quantidade > 0),
  preco INTEGER NOT NULL CHECK (preco >= 0), custo INTEGER NOT NULL DEFAULT 0,
  cortesia INTEGER NOT NULL DEFAULT 0,
  baixado INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS os_historico (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  os_id INTEGER NOT NULL REFERENCES ordens_servico(id),
  evento TEXT NOT NULL, criado_em TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS termos_os (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numero_os TEXT NOT NULL REFERENCES ordens_servico(numero_os),
  tipo_termo TEXT NOT NULL CHECK (tipo_termo IN ('SOFTWARE_FRP_MDM','HARDWARE_PADRAO')),
  texto_snapshot TEXT NOT NULL,
  imei_consulta_status TEXT NOT NULL DEFAULT '', imei_consulta_data TEXT NOT NULL DEFAULT '',
  imei_protocolo TEXT NOT NULL DEFAULT '', comprovante_tipo TEXT NOT NULL DEFAULT '',
  dados_hash TEXT NOT NULL,
  data_hora_emissao TEXT NOT NULL, tecnico_responsavel TEXT NOT NULL);
-- Auditoria: termo emitido é imutável. Correção = nova emissão.
CREATE TRIGGER IF NOT EXISTS termo_sem_update BEFORE UPDATE ON termos_os
  BEGIN SELECT RAISE(ABORT, 'Termo emitido não pode ser alterado'); END;
CREATE TRIGGER IF NOT EXISTS termo_sem_delete BEFORE DELETE ON termos_os
  BEGIN SELECT RAISE(ABORT, 'Termo emitido não pode ser excluído'); END;
CREATE TRIGGER IF NOT EXISTS os_sem_delete BEFORE DELETE ON ordens_servico
  BEGIN SELECT RAISE(ABORT, 'OS não pode ser excluída'); END;

CREATE TABLE IF NOT EXISTS anexos_os (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  numero_os TEXT NOT NULL REFERENCES ordens_servico(numero_os),
  tipo TEXT NOT NULL, arquivo TEXT NOT NULL, nome_original TEXT NOT NULL,
  criado_em TEXT NOT NULL, removido_em TEXT);

CREATE TABLE IF NOT EXISTS vendas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  cliente_id INTEGER REFERENCES clientes(id), categoria_cliente TEXT NOT NULL,
  forma_pagamento TEXT NOT NULL CHECK (forma_pagamento IN ('Pix','Cartão','Dinheiro')),
  desconto_pct REAL NOT NULL DEFAULT 0, desconto_valor INTEGER NOT NULL DEFAULT 0,
  observacao TEXT NOT NULL DEFAULT '', criado_em TEXT NOT NULL,
  cancelada_em TEXT, cancelamento_motivo TEXT NOT NULL DEFAULT '');

CREATE TABLE IF NOT EXISTS venda_itens (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  venda_id INTEGER NOT NULL REFERENCES vendas(id),
  produto_id INTEGER REFERENCES estoque(id), descricao TEXT NOT NULL,
  tipo_macro TEXT NOT NULL DEFAULT 'PRODUTO',
  quantidade INTEGER NOT NULL CHECK (quantidade > 0),
  preco INTEGER NOT NULL CHECK (preco >= 0), custo INTEGER NOT NULL DEFAULT 0,
  cortesia INTEGER NOT NULL DEFAULT 0);

CREATE TABLE IF NOT EXISTS despesas (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  data TEXT NOT NULL, descricao TEXT NOT NULL, categoria TEXT NOT NULL,
  valor INTEGER NOT NULL CHECK (valor > 0), criado_em TEXT NOT NULL);

CREATE INDEX IF NOT EXISTS ix_os_status ON ordens_servico(status);
CREATE INDEX IF NOT EXISTS ix_os_pago ON ordens_servico(pago_em);
CREATE INDEX IF NOT EXISTS ix_os_cliente ON ordens_servico(cliente_id);
CREATE INDEX IF NOT EXISTS ix_os_itens ON os_itens(os_id);
CREATE INDEX IF NOT EXISTS ix_venda_itens ON venda_itens(venda_id);
CREATE INDEX IF NOT EXISTS ix_vendas_data ON vendas(criado_em);
CREATE INDEX IF NOT EXISTS ix_mov_prod ON movimentos_estoque(produto_id);
"""

CONFIG_PADRAO = {
    "loja_nome": "D&M Cell Tech Lab",
    "loja_subtitulo": "Parceria Marcus e Dinei (Dinei Reparos)",
    "loja_documento": "", "loja_telefone": "", "loja_endereco": "",
    "loja_cidade": "Aparecida de Goiânia - GO",
    "garantia_dias": "90", "retirada_dias": "90", "validade_orcamento": "10",
    "amortizacao_pct": "30",
}


def agora():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def conectar():
    con = sqlite3.connect(str(DB), timeout=15, isolation_level=None)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


def iniciar(com_exemplos=True):
    """Cria o banco se não existir. Exemplos só entram em banco recém-criado."""
    DADOS.mkdir(parents=True, exist_ok=True)
    UPLOADS.mkdir(parents=True, exist_ok=True)
    novo = not DB.exists()
    con = conectar()
    try:
        con.executescript(ESQUEMA)
        for k, v in CONFIG_PADRAO.items():
            con.execute("INSERT OR IGNORE INTO config VALUES (?,?)", (k, v))
        if novo and com_exemplos:
            con.execute("BEGIN IMMEDIATE")
            _exemplos(con)
            con.execute("COMMIT")
    finally:
        con.close()
    return novo


def _exemplos(con):
    """Dados FICTÍCIOS para teste (documentos e IMEI são números públicos de exemplo)."""
    t = agora()
    con.executemany(
        """INSERT INTO clientes (tipo_pessoa,categoria,nome,fantasia,documento,rg,whatsapp,
           endereco,condicao_pagamento,desconto_padrao,observacoes,criado_em)
           VALUES ('PF',?,?,?,?,?,?,?,?,?,'Cadastro fictício de teste',?)""",
        [("Consumidor Final", "TESTE Consumidor da Silva", "", "52998224725", "0000000 SSP/GO",
          "62900000001", "Rua Exemplo, 1, Aparecida de Goiânia - GO", "À vista", 0, t),
         ("Lojista / Parceiro", "TESTE Lojista de Souza", "TESTE Cell Parceiro", "11144477735", "",
          "62900000002", "Av. Exemplo, 2, Aparecida de Goiânia - GO", "Semanal", 10, t)])
    for p in [("TEL-IP11", "Tela iPhone 11 (compatível)", "Tela", 18000, 38000, 28000, 3, 2),
              ("BAT-A32", "Bateria Samsung A32", "Bateria", 4500, 13000, 9000, 5, 2),
              ("ACE-CABOC", "Cabo USB-C 1 m", "Acessório", 800, 2500, 1500, 1, 5)]:
        pid = con.execute("""INSERT INTO estoque (sku,nome,categoria,custo,preco_consumidor,
            preco_lojista,saldo,minimo) VALUES (?,?,?,?,?,?,?,?)""", p).lastrowid
        con.execute("""INSERT INTO movimentos_estoque (produto_id,tipo,quantidade,saldo_apos,referencia,criado_em)
            VALUES (?,'ENTRADA',?,?,'Saldo inicial (teste)',?)""", (pid, p[6], p[6], t))
    from regras import CHECKLIST
    chk = {k: "OK" for k in CHECKLIST}
    chk["eSIM"] = "Ausente"
    chk["Biometria"] = "Não Testado"
    oid = con.execute("""INSERT INTO ordens_servico (numero_os,cliente_id,tipo_macro,subtipo,plataforma,
        status,tecnico,marca,modelo,cor,imei1,acessorios,avarias,checklist,relato,laudo,
        imei_consulta_status,comprovante_tipo,criado_em)
        VALUES ('DM-000001',1,'SOFTWARE','FRP','ANDROID','Aberto/Em Análise','Marcus','Samsung',
        'Galaxy A32','Preto','490154203237518',?,?,?,?,?,'PENDENTE','NOTA_FISCAL',?)""",
        (json.dumps(["Capinha", "Película"], ensure_ascii=False),
         json.dumps(["Arranhões leves"], ensure_ascii=False),
         json.dumps(chk, ensure_ascii=False),
         "[TESTE] Cliente restaurou o aparelho e não lembra a conta Google.",
         "[TESTE] Aparelho liga e para na verificação de conta (FRP). Hardware sem defeito aparente.",
         t)).lastrowid
    con.execute("""INSERT INTO os_itens (os_id,descricao,quantidade,preco) VALUES
        (?,'Serviço de software - recuperação de acesso (FRP)',1,12000)""", (oid,))
    con.execute("INSERT INTO os_historico (os_id,evento,criado_em) VALUES (?,'OS de teste criada',?)", (oid, t))
