"""D&M Cell Tech Lab - sistema local de assistência técnica (Flask + SQLite)."""
import getpass
import ipaddress
import json
import os
import secrets
import shutil
import socket
import sqlite3
import sys
import threading
import time
import urllib.request
import uuid
import webbrowser
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_from_directory, session, url_for)
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash

import backup
import banco
import regras as R
from regras import Erro

PORTA = int(os.environ.get("DMCELL_PORTA", "5000"))
EXTENSOES = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".pdf"}

app = Flask(__name__)
app.config.update(MAX_CONTENT_LENGTH=80 * 1024 * 1024, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_HTTPONLY=True, PERMANENT_SESSION_LIFETIME=timedelta(hours=12))
app.jinja_env.filters.update(reais=R.reais, doc=R.fmt_documento, data=R.fmt_data,
                             datahora=lambda s: R.fmt_data(s, True))
app.jinja_env.globals.update(R=R)


# ---------- infraestrutura ----------
def chave_secreta():
    arq = banco.DADOS / "chave_sessao.txt"
    if not arq.exists():
        arq.write_text(secrets.token_hex(32), encoding="ascii")
    return arq.read_text(encoding="ascii").strip()


def db():
    if "db" not in g:
        g.db = banco.conectar()
    return g.db


def um(sql, *a):
    return db().execute(sql, a).fetchone()


def todos(sql, *a):
    return db().execute(sql, a).fetchall()


def ou404(linha):
    if linha is None:
        abort(404)
    return linha


def config():
    if "cfg" not in g:
        g.cfg = {**banco.CONFIG_PADRAO, **{r["chave"]: r["valor"] for r in todos("SELECT * FROM config")}}
    return g.cfg


def inserir(tabela, **dados):
    cols = ",".join(dados)
    return db().execute(f"INSERT INTO {tabela} ({cols}) VALUES ({','.join('?' * len(dados))})",
                        tuple(dados.values())).lastrowid


def atualizar(tabela, id_, **dados):
    db().execute(f"UPDATE {tabela} SET {','.join(k + '=?' for k in dados)} WHERE id=?", (*dados.values(), id_))


@app.before_request
def antes():
    if request.endpoint in ("static", "saude"):
        return None
    if request.method == "POST":
        origem = request.headers.get("Origin")
        if origem and urlsplit(origem).netloc != request.host:
            abort(403)
        db().execute("BEGIN IMMEDIATE")  # cada POST é uma transação única: grava tudo ou nada
    tem_senha = bool(config().get("senha_hash"))
    if not tem_senha and request.endpoint != "primeira_senha":
        return redirect(url_for("primeira_senha"))
    if tem_senha and session.get("v") != config()["senha_hash"][-12:] and request.endpoint != "entrar":
        return redirect(url_for("entrar", proximo=request.path if request.method == "GET" else None))
    return None


@app.after_request
def depois(resp):
    con = g.get("db")
    if con is not None and con.in_transaction:
        con.execute("COMMIT" if resp.status_code < 400 else "ROLLBACK")
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["X-Frame-Options"] = "DENY"
    resp.headers["Referrer-Policy"] = "same-origin"
    if request.endpoint != "static":
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.teardown_appcontext
def fechar(_):
    con = g.pop("db", None)
    if con is not None:
        con.close()  # transação aberta é desfeita


def desfazer():
    if db().in_transaction:
        db().execute("ROLLBACK")


@app.errorhandler(Erro)
def erro_regra(e):
    desfazer()
    flash(str(e), "erro")
    ref = urlsplit(request.referrer or "")
    volta = ref.path if ref.netloc == request.host and ref.path else url_for("inicio")
    if request.method == "GET" and volta == request.path:  # evita laço de redirecionamento
        volta = url_for("inicio")
    return redirect(volta)


@app.errorhandler(HTTPException)
def erro_http(e):
    if g.get("db") is not None:
        desfazer()
    msg = {404: "Página ou registro não encontrado.", 403: "Acesso não permitido.",
           413: "Arquivo grande demais (máximo de 80 MB por envio)."}.get(e.code, e.description)
    return render_template("erro.html", codigo=e.code, msg=msg), e.code


@app.context_processor
def contexto():
    return {"loja": config(), "logado": bool(session.get("v")), "hoje": date.today().isoformat()}


def texto(nome, limite=2000):
    return (request.form.get(nome) or "").strip()[:limite]


def escolha(nome, opcoes, rotulo, vazio=False):
    v = request.form.get(nome) or ""
    if v in opcoes or (vazio and not v):
        return v
    raise Erro(f"{rotulo}: selecione uma opção válida.")


# ---------- acesso ----------
_falhas = {}


@app.get("/saude")
def saude():
    return {"sistema": "dmcell"}


@app.route("/primeiro-acesso", methods=["GET", "POST"])
def primeira_senha():
    if config().get("senha_hash"):
        return redirect(url_for("entrar"))
    local = ipaddress.ip_address(request.remote_addr or "0.0.0.0").is_loopback
    if request.method == "POST":
        if not local:
            abort(403)
        gravar_senha(request.form.get("senha", ""), request.form.get("senha2", ""))
        flash("Senha criada. Use-a também no celular.", "ok")
        return redirect(url_for("inicio"))
    return render_template("login.html", primeira=True, local=local)


def gravar_senha(s1, s2):
    if len(s1) < 6:
        raise Erro("A senha precisa ter ao menos 6 caracteres.")
    if s1 != s2:
        raise Erro("As senhas não conferem.")
    h = generate_password_hash(s1)
    db().execute("INSERT OR REPLACE INTO config VALUES ('senha_hash',?)", (h,))
    session.permanent = True
    session["v"] = h[-12:]
    g.pop("cfg", None)


@app.route("/entrar", methods=["GET", "POST"])
def entrar():
    if request.method == "POST":
        ip, t = request.remote_addr, time.time()
        recentes = [x for x in _falhas.get(ip, []) if t - x < 300]
        if len(recentes) >= 5:
            raise Erro("Muitas tentativas. Aguarde 5 minutos.")
        if not check_password_hash(config()["senha_hash"], request.form.get("senha", "")):
            _falhas[ip] = recentes + [t]
            raise Erro("Senha incorreta.")
        _falhas.pop(ip, None)
        session.permanent = True
        session["v"] = config()["senha_hash"][-12:]
        destino = request.form.get("proximo") or ""
        if not destino.startswith("/") or destino.startswith("//") or "\\" in destino:
            destino = url_for("inicio")
        return redirect(destino)
    return render_template("login.html", primeira=False, proximo=request.args.get("proximo", ""))


@app.post("/sair")
def sair():
    session.clear()
    return redirect(url_for("entrar"))


# ---------- início ----------
@app.get("/")
def inicio():
    contagem = {r["status"]: r["n"] for r in todos("SELECT status, COUNT(*) n FROM ordens_servico GROUP BY status")}
    baixos = todos("SELECT * FROM estoque WHERE ativo=1 AND saldo<=minimo ORDER BY saldo, nome")
    recentes = todos("""SELECT o.*, c.nome cliente FROM ordens_servico o JOIN clientes c ON c.id=o.cliente_id
        WHERE o.status NOT IN ('Entregue','Recusado/Devolvido') ORDER BY o.id DESC LIMIT 12""")
    return render_template("inicio.html", contagem=contagem, baixos=baixos, recentes=recentes)


# ---------- clientes ----------
@app.get("/clientes")
def clientes():
    q = request.args.get("q", "").strip()
    num = "".join(c for c in q if c.isdigit())
    lista = todos("""SELECT * FROM clientes WHERE ?='' OR nome LIKE ? OR fantasia LIKE ?
        OR (?<>'' AND (documento LIKE ? OR whatsapp LIKE ?)) ORDER BY nome LIMIT 300""",
                  q, f"%{q}%", f"%{q}%", num, f"%{num}%", f"%{num}%")
    return render_template("clientes.html", lista=lista, q=q)


@app.route("/clientes/novo", methods=["GET", "POST"])
@app.route("/clientes/<int:cid>", methods=["GET", "POST"])
def cliente_form(cid=None):
    cli = ou404(um("SELECT * FROM clientes WHERE id=?", cid)) if cid else None
    if request.method == "POST":
        try:
            tipo = escolha("tipo_pessoa", ("PF", "PJ"), "Tipo de pessoa")
            d = dict(tipo_pessoa=tipo, categoria=escolha("categoria", R.CATEGORIAS, "Categoria"),
                     nome=texto("nome", 200), fantasia=texto("fantasia", 200),
                     documento=R.validar_documento(tipo, texto("documento", 30)), rg=texto("rg", 60),
                     whatsapp="".join(c for c in texto("whatsapp", 30) if c.isdigit()),
                     telefone2=texto("telefone2", 30), endereco=texto("endereco", 300),
                     condicao_pagamento=escolha("condicao_pagamento", R.CONDICOES, "Condição de pagamento"),
                     desconto_padrao=R.percentual(texto("desconto_padrao")), observacoes=texto("observacoes"))
            if not d["nome"]:
                raise Erro("Informe o nome / razão social.")
            if d["documento"]:
                ja = um("SELECT nome FROM clientes WHERE documento=? AND id<>?", d["documento"], cid or 0)
                if ja:
                    raise Erro(f"CPF/CNPJ já cadastrado para {ja['nome']}.")
            if cid:
                atualizar("clientes", cid, **d)
            else:
                cid = inserir("clientes", criado_em=banco.agora(), **d)
            flash("Cliente salvo.", "ok")
            return redirect(url_for("cliente_form", cid=cid))
        except Erro as e:
            desfazer()
            flash(str(e), "erro")
            return render_template("cliente_form.html", c=request.form, cid=cid, ordens=[])
    ordens = todos("SELECT * FROM ordens_servico WHERE cliente_id=? ORDER BY id DESC", cid) if cid else []
    return render_template("cliente_form.html", c=cli or {}, cid=cid, ordens=ordens)


# ---------- estoque ----------
def movimentar(pid, delta, tipo, ref):
    """Altera o saldo de forma atômica e registra o movimento. False se não houver saldo."""
    cur = db().execute("UPDATE estoque SET saldo=saldo+? WHERE id=? AND saldo+?>=0", (delta, pid, delta))
    if not cur.rowcount:
        return False
    inserir("movimentos_estoque", produto_id=pid, tipo=tipo, quantidade=delta,
            saldo_apos=um("SELECT saldo FROM estoque WHERE id=?", pid)["saldo"], referencia=ref, criado_em=banco.agora())
    return True


@app.get("/estoque")
def estoque():
    q, baixo = request.args.get("q", "").strip(), request.args.get("baixo") == "1"
    lista = todos("""SELECT * FROM estoque WHERE ativo=1 AND (?='' OR nome LIKE ? OR sku LIKE ? OR categoria LIKE ?)
        AND (?=0 OR saldo<=minimo) ORDER BY categoria, nome""", q, f"%{q}%", f"%{q}%", f"%{q}%", int(baixo))
    return render_template("estoque.html", lista=lista, q=q, baixo=baixo)


@app.route("/estoque/novo", methods=["GET", "POST"])
@app.route("/estoque/<int:pid>", methods=["GET", "POST"])
def produto_form(pid=None):
    prod = ou404(um("SELECT * FROM estoque WHERE id=?", pid)) if pid else None
    if request.method == "POST":
        try:
            d = dict(sku=texto("sku", 40).upper(), nome=texto("nome", 200),
                     categoria=escolha("categoria", R.CAT_ESTOQUE, "Categoria"), custo=R.centavos(texto("custo")),
                     preco_consumidor=R.centavos(texto("preco_consumidor")),
                     preco_lojista=R.centavos(texto("preco_lojista")), minimo=R.inteiro(texto("minimo"), "Estoque mínimo"),
                     ativo=1 if not pid or request.form.get("ativo") else 0)
            if not d["sku"] or not d["nome"]:
                raise Erro("Informe código e nome.")
            if um("SELECT 1 FROM estoque WHERE sku=? AND id<>?", d["sku"], pid or 0):
                raise Erro("Já existe item com esse código.")
            if pid:
                atualizar("estoque", pid, **d)
            else:
                saldo = R.inteiro(texto("saldo"), "Saldo inicial")
                pid = inserir("estoque", **d)
                if saldo:
                    movimentar(pid, saldo, "ENTRADA", "Saldo inicial")
            flash("Item salvo.", "ok")
            return redirect(url_for("produto_form", pid=pid))
        except Erro as e:
            desfazer()
            flash(str(e), "erro")
            return render_template("produto_form.html", p=request.form, pid=pid, atual=prod, movs=[])
    movs = todos("SELECT * FROM movimentos_estoque WHERE produto_id=? ORDER BY id DESC LIMIT 100", pid) if pid else []
    return render_template("produto_form.html", p=prod or {}, pid=pid, atual=prod, movs=movs)


@app.post("/estoque/<int:pid>/movimento")
def produto_movimento(pid):
    ou404(um("SELECT 1 FROM estoque WHERE id=?", pid))
    tipo = escolha("tipo", ("ENTRADA", "PERDA", "AJUSTE"), "Tipo")
    qtd = R.inteiro(texto("quantidade"), "Quantidade", minimo=-100000 if tipo == "AJUSTE" else 1)
    if not qtd:
        raise Erro("Quantidade não pode ser zero.")
    if not movimentar(pid, -qtd if tipo == "PERDA" else qtd, tipo, texto("referencia", 200)):
        raise Erro("O saldo ficaria negativo.")
    flash("Movimento registrado.", "ok")
    return redirect(url_for("produto_form", pid=pid))


# ---------- itens (orçamento e PDV) ----------
def itens_enviados():
    try:
        brutos = json.loads(request.form.get("itens") or "[]")
        assert isinstance(brutos, list) and all(isinstance(x, dict) for x in brutos)
    except (ValueError, AssertionError):
        raise Erro("Lista de itens inválida.")
    saida = []
    for x in brutos:
        prod = None
        if x.get("produto_id"):
            prod = um("SELECT * FROM estoque WHERE id=? AND ativo=1", R.inteiro(x["produto_id"], "Item"))
            if not prod:
                raise Erro("Item do estoque não encontrado.")
        desc = prod["nome"] if prod else str(x.get("descricao") or "").strip()[:200]
        if not desc:
            raise Erro("Informe a descrição do serviço.")
        macro = x.get("tipo_macro")
        saida.append(dict(produto_id=prod["id"] if prod else None, descricao=desc,
                          quantidade=R.inteiro(x.get("quantidade"), "Quantidade", 1, 9999),
                          preco=R.centavos(x.get("preco")), custo=prod["custo"] if prod else 0,
                          cortesia=1 if x.get("cortesia") else 0,
                          tipo_macro="PRODUTO" if prod else (macro if macro in R.TIPOS else "HARDWARE")))
    if not saida:
        raise Erro("Inclua ao menos um item ou serviço.")
    return saida


def dados_catalogo():
    return {"produtos": [dict(r) for r in todos("""SELECT id, sku, nome, categoria, saldo, preco_consumidor, preco_lojista
                FROM estoque WHERE ativo=1 ORDER BY nome""")],
            "clientes": [dict(r) for r in todos("""SELECT id, nome, fantasia, categoria, desconto_padrao,
                condicao_pagamento FROM clientes ORDER BY nome""")]}


def cliente_opcional():
    v = request.form.get("cliente_id")
    if not v:
        return None
    c = um("SELECT * FROM clientes WHERE id=?", R.inteiro(v, "Cliente"))
    if not c:
        raise Erro("Cliente não encontrado.")
    return c


# ---------- orçamentos ----------
@app.get("/orcamentos")
def orcamentos():
    lista = todos("""SELECT o.*, c.nome cliente, s.numero_os FROM orcamentos o LEFT JOIN clientes c ON c.id=o.cliente_id
        LEFT JOIN ordens_servico s ON s.id=o.os_id ORDER BY o.id DESC LIMIT 300""")
    tot = {o["id"]: R.totais(todos("SELECT * FROM orcamento_itens WHERE orcamento_id=?", o["id"]),
                             o["desconto_pct"], o["desconto_valor"])["total"] for o in lista}
    return render_template("orcamentos.html", lista=lista, tot=tot)


@app.route("/orcamentos/novo", methods=["GET", "POST"])
@app.route("/orcamentos/<int:oid>/editar", methods=["GET", "POST"])
def orcamento_form(oid=None):
    orc = ou404(um("SELECT * FROM orcamentos WHERE id=?", oid)) if oid else None
    if orc and orc["os_id"]:
        raise Erro("Orçamento já convertido em OS: edite a OS.")
    if request.method == "POST":
        try:
            cli = cliente_opcional()
            d = dict(cliente_id=cli["id"] if cli else None, contato=texto("contato", 200),
                     tipo_macro=escolha("tipo_macro", R.TIPOS, "Tipo"), subtipo=escolha("subtipo", R.SUBTIPOS, "Subtipo"),
                     plataforma=escolha("plataforma", R.PLATAFORMAS, "Plataforma"),
                     tecnico=escolha("tecnico", R.TECNICOS, "Técnico"), marca=texto("marca", 60),
                     modelo=texto("modelo", 80), relato=texto("relato"), desconto_pct=R.percentual(texto("desconto_pct")),
                     desconto_valor=R.centavos(texto("desconto_valor")), desconto_motivo=texto("desconto_motivo", 200),
                     validade_dias=R.inteiro(texto("validade_dias"), "Validade", 1, 365), condicoes=texto("condicoes", 200),
                     previsao_inicio=R.data_iso(texto("previsao_inicio"), "Início"),
                     previsao_termino=R.data_iso(texto("previsao_termino"), "Término"))
            if not cli and not d["contato"]:
                raise Erro("Selecione o cliente ou informe um nome para contato.")
            itens = itens_enviados()
            if oid:
                atualizar("orcamentos", oid, **d)
                db().execute("DELETE FROM orcamento_itens WHERE orcamento_id=?", (oid,))
            else:
                oid = inserir("orcamentos", criado_em=banco.agora(), **d)
            for i in itens:
                inserir("orcamento_itens", orcamento_id=oid,
                        **{k: i[k] for k in ("produto_id", "descricao", "quantidade", "preco", "cortesia")})
            return redirect(url_for("orcamento", oid=oid))
        except Erro as e:
            desfazer()
            flash(str(e), "erro")
            try:
                itens = json.loads(request.form.get("itens") or "[]")
            except ValueError:
                itens = []
            return render_template("orcamento_form.html", o=request.form, oid=oid, itens=itens, cat=dados_catalogo())
    itens = [{**dict(i), "preco": f"{i['preco'] / 100:.2f}".replace(".", ",")} for i in
             todos("SELECT * FROM orcamento_itens WHERE orcamento_id=? ORDER BY id", oid)] if oid else []
    o = {**dict(orc), "desconto_valor": f"{orc['desconto_valor'] / 100:.2f}".replace(".", ",")} if orc else {
        "cliente_id": request.args.get("cliente", type=int), "validade_dias": config()["validade_orcamento"]}
    return render_template("orcamento_form.html", o=o, oid=oid, itens=itens, cat=dados_catalogo())


@app.get("/orcamentos/<int:oid>")
def orcamento(oid):
    o = ou404(um("SELECT * FROM orcamentos WHERE id=?", oid))
    cli = um("SELECT * FROM clientes WHERE id=?", o["cliente_id"])
    itens = todos("SELECT * FROM orcamento_itens WHERE orcamento_id=? ORDER BY id", oid)
    os_ = um("SELECT * FROM ordens_servico WHERE id=?", o["os_id"])
    validade = (datetime.fromisoformat(o["criado_em"]) + timedelta(days=o["validade_dias"])).date().isoformat()
    return render_template("orcamento.html", o=o, cli=cli, itens=itens, os=os_, validade=validade,
                           t=R.totais(itens, o["desconto_pct"], o["desconto_valor"]))


@app.post("/orcamentos/<int:oid>/converter")
def orcamento_converter(oid):
    o = ou404(um("SELECT * FROM orcamentos WHERE id=?", oid))
    if o["os_id"]:
        return redirect(url_for("os_ver", oid=o["os_id"]))
    if not o["cliente_id"]:
        raise Erro("Para gerar a OS, edite o orçamento e vincule um cliente cadastrado.")
    novo = criar_os(**{k: o[k] for k in ("cliente_id", "tipo_macro", "subtipo", "plataforma", "tecnico", "marca",
                                          "modelo", "relato", "desconto_pct", "desconto_valor", "desconto_motivo")},
                    status="Aprovado")
    os_ = um("SELECT * FROM ordens_servico WHERE id=?", novo)
    falta = False
    for i in todos("SELECT * FROM orcamento_itens WHERE orcamento_id=? ORDER BY id", oid):
        falta |= not lancar_item(os_, i["produto_id"], i["descricao"], i["quantidade"], i["preco"], i["cortesia"])
    if falta:
        atualizar("ordens_servico", novo, status="Aguardando Peça")
        flash("Há peça sem saldo: a OS ficou em “Aguardando Peça”.", "aviso")
    registrar(novo, f"Gerada a partir do orçamento nº {oid}")
    atualizar("orcamentos", oid, os_id=novo)
    flash(f"{os_['numero_os']} criada. Complete IMEI, checklist e acessórios.", "ok")
    return redirect(url_for("os_form", oid=novo))


# ---------- ordens de serviço ----------
def registrar(oid, evento):
    inserir("os_historico", os_id=oid, evento=evento, criado_em=banco.agora())


def criar_os(**d):
    oid = inserir("ordens_servico", numero_os=uuid.uuid4().hex, criado_em=banco.agora(), **d)
    atualizar("ordens_servico", oid, numero_os=f"DM-{oid:06d}")
    return oid


def lancar_item(os_, pid, desc, qtd, preco, cortesia):
    """Lança na OS e baixa o estoque. Sem saldo, o item fica pendente (retorna False)."""
    custo, baixado = 0, 0
    if pid:
        custo = um("SELECT custo FROM estoque WHERE id=?", pid)["custo"]
        baixado = int(movimentar(pid, -qtd, "SAIDA_OS", os_["numero_os"]))
    inserir("os_itens", os_id=os_["id"], produto_id=pid, descricao=desc, quantidade=qtd, preco=preco, custo=custo,
            cortesia=cortesia, baixado=baixado)
    return bool(baixado or not pid)


def carregar_os(oid):
    o = ou404(um("SELECT * FROM ordens_servico WHERE id=?", oid))
    return o, um("SELECT * FROM clientes WHERE id=?", o["cliente_id"])


def termo_atual(o):
    return um("SELECT * FROM termos_os WHERE numero_os=? ORDER BY id DESC LIMIT 1", o["numero_os"])


def termo_valido(o, cli):
    t = termo_atual(o)
    return bool(t and t["dados_hash"] == R.impressao_digital(o, cli))


def exigir_editavel(o):
    if o["pago_em"]:
        raise Erro("OS já paga: estorne o pagamento antes de alterar itens ou valores.")
    if o["status"] in ("Entregue", R.RECUSADO):
        raise Erro("OS encerrada: altere o status antes de editar.")


@app.get("/os")
def os_lista():
    q, st = request.args.get("q", "").strip(), request.args.get("status", "")
    lista = todos("""SELECT o.*, c.nome cliente, c.categoria FROM ordens_servico o JOIN clientes c ON c.id=o.cliente_id
        WHERE (?='' OR o.status=?) AND (?='' OR o.numero_os LIKE ? OR c.nome LIKE ? OR o.imei1 LIKE ? OR o.modelo LIKE ?)
        ORDER BY o.id DESC LIMIT 300""", st, st, q, *[f"%{q}%"] * 4)
    return render_template("os_lista.html", lista=lista, q=q, st=st)


@app.route("/os/nova", methods=["GET", "POST"])
@app.route("/os/<int:oid>/editar", methods=["GET", "POST"])
def os_form(oid=None):
    atual = ou404(um("SELECT * FROM ordens_servico WHERE id=?", oid)) if oid else None
    if atual and atual["status"] == "Entregue":
        raise Erro("OS entregue: altere o status antes de editar.")
    if request.method == "POST":
        try:
            cli = cliente_opcional()
            if not cli:
                raise Erro("Selecione o cliente.")
            chk = {}
            for n, nome in enumerate(R.CHECKLIST):
                v = request.form.get(f"chk{n}", "Não Testado")
                if v not in R.CHECK_OPCOES:
                    raise Erro(f"Checklist inválido: {nome}.")
                chk[nome] = v
            j = lambda x: json.dumps(x, ensure_ascii=False)
            d = dict(cliente_id=cli["id"], tipo_macro=escolha("tipo_macro", R.TIPOS, "Tipo"),
                     subtipo=escolha("subtipo", R.SUBTIPOS, "Subtipo"),
                     plataforma=escolha("plataforma", R.PLATAFORMAS, "Plataforma"),
                     tecnico=escolha("tecnico", R.TECNICOS, "Técnico"), marca=texto("marca", 60), modelo=texto("modelo", 80),
                     cor=texto("cor", 40), imei1=R.validar_imei(texto("imei1", 40)), imei2=texto("imei2", 40),
                     senha=texto("senha", 100),
                     acessorios=j([a for a in R.ACESSORIOS if a in request.form.getlist("acessorios")]),
                     avarias=j([a for a in R.AVARIAS if a in request.form.getlist("avarias")]),
                     avarias_obs=texto("avarias_obs"), checklist=j(chk), relato=texto("relato"), laudo=texto("laudo"),
                     imei_consulta_status=escolha("imei_consulta_status", R.IMEI_STATUS, "Consulta de IMEI", True),
                     imei_consulta_data=R.data_iso(texto("imei_consulta_data"), "Data da consulta"),
                     imei_protocolo=texto("imei_protocolo", 100),
                     comprovante_tipo=escolha("comprovante_tipo", R.COMPROVANTES, "Comprovante", True))
            if not (d["marca"] or d["modelo"]):
                raise Erro("Informe marca ou modelo do aparelho.")
            if oid:
                if atual["pago_em"] and (atual["cliente_id"], atual["tipo_macro"]) != (d["cliente_id"], d["tipo_macro"]):
                    raise Erro("OS já paga: estorne o pagamento antes de trocar cliente ou tipo.")
                mudou = [k for k in d if str(atual[k] or "") != str(d[k])]
                atualizar("ordens_servico", oid, **d)
                if mudou:
                    registrar(oid, "Dados alterados: " + ", ".join(mudou))
            else:
                oid = criar_os(status=R.STATUS[0], desconto_pct=cli["desconto_padrao"],
                               desconto_motivo="Desconto padrão do cliente" if cli["desconto_padrao"] else "", **d)
                registrar(oid, "OS aberta")
            flash("OS salva.", "ok")
            return redirect(url_for("os_ver", oid=oid))
        except Erro as e:
            desfazer()
            flash(str(e), "erro")
            f = request.form
            return render_template("os_form.html", o=f, oid=oid, cat=dados_catalogo(),
                                   ac=f.getlist("acessorios"), av=f.getlist("avarias"),
                                   chk={n: f.get(f"chk{i}") for i, n in enumerate(R.CHECKLIST)})
    o = dict(atual) if atual else {"cliente_id": request.args.get("cliente", type=int)}
    return render_template("os_form.html", o=o, oid=oid, cat=dados_catalogo(), ac=R.jload(o.get("acessorios"), []),
                           av=R.jload(o.get("avarias"), []), chk=R.jload(o.get("checklist"), {}))


@app.get("/os/<int:oid>")
def os_ver(oid):
    o, cli = carregar_os(oid)
    itens = todos("SELECT * FROM os_itens WHERE os_id=? ORDER BY id", oid)
    anexos = todos("SELECT * FROM anexos_os WHERE numero_os=? AND removido_em IS NULL ORDER BY id", o["numero_os"])
    garantia = ""
    if o["entregue_em"]:
        garantia = (datetime.fromisoformat(o["entregue_em"]) + timedelta(days=int(config()["garantia_dias"]))).date().isoformat()
    return render_template(
        "os_ver.html", o=o, cli=cli, itens=itens, anexos=anexos, garantia=garantia,
        t=R.totais(itens, o["desconto_pct"], o["desconto_valor"]), cat=dados_catalogo(),
        termos=todos("SELECT * FROM termos_os WHERE numero_os=? ORDER BY id DESC", o["numero_os"]),
        valido=termo_valido(o, cli), pend=R.pendencias_termo(o, cli),
        obrig=R.termo_sw_obrigatorio(cli["categoria"], o["tipo_macro"], o["subtipo"]),
        assinado=any(a["tipo"] == "TERMO_ASSINADO" for a in anexos),
        hist=todos("SELECT * FROM os_historico WHERE os_id=? ORDER BY id DESC", oid))


@app.post("/os/<int:oid>/item")
def os_item(oid):
    o, _ = carregar_os(oid)
    exigir_editavel(o)
    x = itens_enviados()[0]
    ok = lancar_item(o, x["produto_id"], x["descricao"], x["quantidade"], x["preco"], x["cortesia"])
    registrar(oid, f"Item lançado: {x['quantidade']}x {x['descricao']}" + ("" if ok else " (sem saldo, baixa pendente)"))
    flash("Item lançado." if ok else "Item lançado SEM baixa: saldo insuficiente. Dê entrada no estoque e clique em “Dar baixa”.",
          "ok" if ok else "aviso")
    return redirect(url_for("os_ver", oid=oid))


@app.post("/os/<int:oid>/item/<int:iid>/<acao>")
def os_item_acao(oid, iid, acao):
    o, _ = carregar_os(oid)
    exigir_editavel(o)
    i = ou404(um("SELECT * FROM os_itens WHERE id=? AND os_id=?", iid, oid))
    if acao == "remover":
        if i["baixado"]:
            movimentar(i["produto_id"], i["quantidade"], "ESTORNO_OS", o["numero_os"])
        db().execute("DELETE FROM os_itens WHERE id=?", (iid,))
        registrar(oid, f"Item removido: {i['quantidade']}x {i['descricao']}")
    elif acao == "baixar":
        if i["produto_id"] and not i["baixado"]:
            if not movimentar(i["produto_id"], -i["quantidade"], "SAIDA_OS", o["numero_os"]):
                raise Erro("Ainda não há saldo suficiente.")
            atualizar("os_itens", iid, baixado=1,
                      custo=um("SELECT custo FROM estoque WHERE id=?", i["produto_id"])["custo"])
            registrar(oid, f"Baixa de estoque: {i['descricao']}")
    else:
        abort(404)
    return redirect(url_for("os_ver", oid=oid))


@app.post("/os/<int:oid>/desconto")
def os_desconto(oid):
    o, _ = carregar_os(oid)
    exigir_editavel(o)
    d = dict(desconto_pct=R.percentual(texto("desconto_pct")), desconto_valor=R.centavos(texto("desconto_valor")),
             desconto_motivo=texto("desconto_motivo", 200))
    atualizar("ordens_servico", oid, **d)
    registrar(oid, f"Desconto: {d['desconto_pct']:g}% + {R.reais(d['desconto_valor'])} {d['desconto_motivo']}".strip())
    return redirect(url_for("os_ver", oid=oid))


def validar_execucao(o, cli, novo):
    """Travas antes de bancada/pronto/entregue."""
    if o["imei_consulta_status"] == "COM_RESTRICAO":
        raise Erro("IMEI COM RESTRIÇÃO: a execução está bloqueada. Use “Recusado/Devolvido”.")
    if R.termo_sw_obrigatorio(cli["categoria"], o["tipo_macro"], o["subtipo"]):
        if o["imei_consulta_status"] != "SEM_RESTRICAO":
            raise Erro("Consulte o IMEI e registre o resultado antes de ir para a bancada.")
        if not termo_valido(o, cli):
            raise Erro("Emita o Termo de Responsabilidade com os dados atuais antes de ir para a bancada.")
    if novo in ("Pronto", "Entregue") and um(
            "SELECT 1 FROM os_itens WHERE os_id=? AND produto_id IS NOT NULL AND baixado=0", o["id"]):
        raise Erro("Há peça com baixa de estoque pendente nesta OS.")


@app.post("/os/<int:oid>/status")
def os_status(oid):
    o, cli = carregar_os(oid)
    novo = escolha("status", R.STATUS, "Status")
    if novo == o["status"]:
        return redirect(url_for("os_ver", oid=oid))
    d = {"status": novo}
    if novo in R.STATUS_EXECUCAO:
        validar_execucao(o, cli, novo)
    itens = todos("SELECT * FROM os_itens WHERE os_id=? AND produto_id IS NOT NULL", oid)
    if novo == R.RECUSADO:
        if o["pago_em"]:
            raise Erro("Estorne o pagamento antes de marcar como Recusado/Devolvido.")
        for i in itens:
            if i["baixado"]:
                movimentar(i["produto_id"], i["quantidade"], "ESTORNO_OS", o["numero_os"])
                atualizar("os_itens", i["id"], baixado=0)
        flash("Peças baixadas nesta OS voltaram ao estoque. Se alguma foi inutilizada, registre como PERDA.", "aviso")
    elif o["status"] == R.RECUSADO:
        pend = 0
        for i in itens:
            if movimentar(i["produto_id"], -i["quantidade"], "SAIDA_OS", o["numero_os"]):
                atualizar("os_itens", i["id"], baixado=1)
            else:
                pend += 1
        if pend and novo in ("Pronto", "Entregue"):
            raise Erro("Não há saldo para reativar as peças desta OS.")
        if pend:
            flash("OS reaberta com peça sem saldo (baixa pendente).", "aviso")
    d["entregue_em"] = banco.agora() if novo == "Entregue" else None
    atualizar("ordens_servico", oid, **d)
    registrar(oid, f"Status: {o['status']} → {novo}")
    if novo == "Entregue" and not o["pago_em"]:
        flash("Entregue sem pagamento registrado: o valor aparece em “A receber” no Financeiro.", "aviso")
    return redirect(url_for("os_ver", oid=oid))


@app.post("/os/<int:oid>/pagamento")
def os_pagamento(oid):
    o, cli = carregar_os(oid)
    if request.form.get("acao") == "estornar":
        if o["pago_em"]:
            atualizar("ordens_servico", oid, pago_em=None, forma_pagamento="", categoria_pagto=None)
            registrar(oid, f"Pagamento estornado (era {o['forma_pagamento']}, {R.fmt_data(o['pago_em'], True)})")
            flash("Pagamento estornado.", "ok")
        return redirect(url_for("os_ver", oid=oid))
    if o["pago_em"]:
        raise Erro("Esta OS já está paga.")
    if o["status"] == R.RECUSADO:
        raise Erro("OS recusada não recebe pagamento.")
    itens = todos("SELECT * FROM os_itens WHERE os_id=?", oid)
    if not itens:
        raise Erro("Lance os itens e serviços antes de receber.")
    if any(i["produto_id"] and not i["baixado"] for i in itens):
        raise Erro("Dê baixa nas peças pendentes antes de receber.")
    forma = escolha("forma_pagamento", R.PAGAMENTOS, "Forma de pagamento")
    atualizar("ordens_servico", oid, pago_em=banco.agora(), forma_pagamento=forma, categoria_pagto=cli["categoria"])
    total = R.totais(itens, o["desconto_pct"], o["desconto_valor"])["total"]
    registrar(oid, f"Pagamento de {R.reais(total)} em {forma}")
    flash("Pagamento registrado.", "ok")
    return redirect(url_for("os_ver", oid=oid))


@app.post("/os/<int:oid>/emitir")
def os_emitir(oid):
    """Emite (ou reaproveita) o termo e abre a impressão."""
    o, cli = carregar_os(oid)
    nova = request.form.get("nova") == "1"
    com_termo = cli["categoria"] == R.CONSUMIDOR or request.form.get("termo") == "1"
    if com_termo and (nova or not termo_valido(o, cli)):
        falta = R.pendencias_termo(o, cli)
        if falta:
            raise Erro("Impressão bloqueada. Falta: " + "; ".join(falta) + ".")
        emissao = banco.agora()
        tipo, txt = R.gerar_termo(o, cli, config(), emissao)
        inserir("termos_os", numero_os=o["numero_os"], tipo_termo=tipo, texto_snapshot=txt,
                imei_consulta_status=o["imei_consulta_status"], imei_consulta_data=o["imei_consulta_data"],
                imei_protocolo=o["imei_protocolo"], comprovante_tipo=o["comprovante_tipo"],
                dados_hash=R.impressao_digital(o, cli), data_hora_emissao=emissao, tecnico_responsavel=o["tecnico"])
        registrar(oid, f"Termo emitido: {tipo}")
    return redirect(url_for("os_imprimir", oid=oid, auto=1, termo=1 if com_termo else 0))


@app.get("/os/<int:oid>/imprimir")
def os_imprimir(oid):
    o, cli = carregar_os(oid)
    tid = request.args.get("versao", type=int)
    consumidor = cli["categoria"] == R.CONSUMIDOR
    termo = None
    if tid:
        termo = ou404(um("SELECT * FROM termos_os WHERE id=? AND numero_os=?", tid, o["numero_os"]))
    elif consumidor or request.args.get("termo") == "1":
        termo = termo_atual(o) if termo_valido(o, cli) else None
        if not termo:
            raise Erro("Emita o termo antes de imprimir.")
    itens = todos("SELECT * FROM os_itens WHERE os_id=? ORDER BY id", oid)
    return render_template("os_imprimir.html", o=o, cli=cli, itens=itens, termo=termo, so_termo=bool(tid),
                           t=R.totais(itens, o["desconto_pct"], o["desconto_valor"]),
                           ac=R.jload(o["acessorios"], []), av=R.jload(o["avarias"], []), chk=R.jload(o["checklist"], {}))


@app.post("/os/<int:oid>/anexos")
def os_anexar(oid):
    o, _ = carregar_os(oid)
    tipo = escolha("tipo", R.ANEXOS, "Tipo de anexo")
    arquivos = [a for a in request.files.getlist("arquivos") if a.filename]
    if not arquivos:
        raise Erro("Selecione ao menos um arquivo.")
    for a in arquivos:
        if Path(a.filename).suffix.lower() not in EXTENSOES:
            raise Erro(f"Formato não aceito: {a.filename}. Use foto (JPG, PNG, WEBP, HEIC) ou PDF.")
    pasta = banco.UPLOADS / o["numero_os"]
    pasta.mkdir(parents=True, exist_ok=True)
    for a in arquivos:
        nome = f"{tipo}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}{Path(a.filename).suffix.lower()}"
        a.save(str(pasta / nome))
        inserir("anexos_os", numero_os=o["numero_os"], tipo=tipo, arquivo=nome, nome_original=a.filename[:200],
                criado_em=banco.agora())
    registrar(oid, f"{len(arquivos)} anexo(s): {R.ANEXOS[tipo]}")
    flash("Anexo salvo.", "ok")
    return redirect(url_for("os_ver", oid=oid))


@app.get("/anexos/<int:aid>")
def anexo(aid):
    a = ou404(um("SELECT * FROM anexos_os WHERE id=? AND removido_em IS NULL", aid))
    return send_from_directory(banco.UPLOADS / a["numero_os"], a["arquivo"])


@app.post("/anexos/<int:aid>/remover")
def anexo_remover(aid):
    a = ou404(um("SELECT * FROM anexos_os WHERE id=? AND removido_em IS NULL", aid))
    oid = um("SELECT id FROM ordens_servico WHERE numero_os=?", a["numero_os"])["id"]
    atualizar("anexos_os", aid, removido_em=banco.agora())
    registrar(oid, f"Anexo removido: {R.ANEXOS[a['tipo']]} ({a['arquivo']})")
    try:
        (banco.UPLOADS / a["numero_os"] / a["arquivo"]).unlink()
    except FileNotFoundError:
        pass
    except OSError:
        raise Erro("O arquivo está em uso. Feche-o e tente de novo.")
    return redirect(url_for("os_ver", oid=oid))


# ---------- PDV ----------
@app.route("/pdv", methods=["GET", "POST"])
def pdv():
    if request.method == "POST":
        try:
            cli = cliente_opcional()
            itens = itens_enviados()
            vid = inserir("vendas", cliente_id=cli["id"] if cli else None,
                          categoria_cliente=cli["categoria"] if cli else R.CONSUMIDOR,
                          forma_pagamento=escolha("forma_pagamento", R.PAGAMENTOS, "Forma de pagamento"),
                          desconto_pct=R.percentual(texto("desconto_pct")), desconto_valor=R.centavos(texto("desconto_valor")),
                          observacao=texto("observacao", 300), criado_em=banco.agora())
            for i in itens:
                if i["produto_id"] and not movimentar(i["produto_id"], -i["quantidade"], "SAIDA_VENDA", f"Venda {vid}"):
                    raise Erro(f"Saldo insuficiente: {i['descricao']}.")
                inserir("venda_itens", venda_id=vid, **i)
            flash(f"Venda nº {vid} concluída.", "ok")
            return redirect(url_for("pdv"))
        except Erro as e:
            desfazer()
            flash(str(e), "erro")
            try:
                itens = json.loads(request.form.get("itens") or "[]")
            except ValueError:
                itens = []
            return render_template("pdv.html", cat=dados_catalogo(), v=request.form, itens=itens, vendas=[], tot={}, desc={})
    vendas = todos("""SELECT v.*, c.nome cliente FROM vendas v LEFT JOIN clientes c ON c.id=v.cliente_id
        ORDER BY v.id DESC LIMIT 40""")
    tot, desc = {}, {}
    for v in vendas:
        it = todos("SELECT * FROM venda_itens WHERE venda_id=?", v["id"])
        tot[v["id"]] = R.totais(it, v["desconto_pct"], v["desconto_valor"])["total"]
        desc[v["id"]] = ", ".join(f"{i['quantidade']}x {i['descricao']}" for i in it)
    return render_template("pdv.html", cat=dados_catalogo(), v={}, itens=[], vendas=vendas, tot=tot, desc=desc)


@app.post("/pdv/<int:vid>/cancelar")
def venda_cancelar(vid):
    v = ou404(um("SELECT * FROM vendas WHERE id=?", vid))
    if v["cancelada_em"]:
        raise Erro("Venda já cancelada.")
    for i in todos("SELECT * FROM venda_itens WHERE venda_id=? AND produto_id IS NOT NULL", vid):
        movimentar(i["produto_id"], i["quantidade"], "ESTORNO_VENDA", f"Venda {vid}")
    atualizar("vendas", vid, cancelada_em=banco.agora(), cancelamento_motivo=texto("motivo", 200))
    flash(f"Venda nº {vid} cancelada e estoque estornado.", "ok")
    return redirect(url_for("pdv"))


# ---------- financeiro ----------
def apurar(ref):
    """ref = 'AAAA-MM-DD' ou 'AAAA-MM'. Regime de caixa: conta o que foi recebido no período."""
    like = ref + "%"
    por_cat = {c: 0 for c in R.CATEGORIAS}
    por_tipo = {"HARDWARE": 0, "SOFTWARE": 0, "HIBRIDO": 0, "PRODUTO": 0}
    por_forma = {f: 0 for f in R.PAGAMENTOS}
    custo = 0
    for o in todos("SELECT * FROM ordens_servico WHERE pago_em LIKE ?", like):
        it = todos("SELECT * FROM os_itens WHERE os_id=?", o["id"])
        v = R.totais(it, o["desconto_pct"], o["desconto_valor"])["total"]
        custo += sum(i["custo"] * i["quantidade"] for i in it)
        por_cat[o["categoria_pagto"]] += v
        por_tipo[o["tipo_macro"]] += v
        por_forma[o["forma_pagamento"]] += v
    for s in todos("SELECT * FROM vendas WHERE criado_em LIKE ? AND cancelada_em IS NULL", like):
        it = todos("SELECT * FROM venda_itens WHERE venda_id=?", s["id"])
        v = R.totais(it, s["desconto_pct"], s["desconto_valor"])["total"]
        custo += sum(i["custo"] * i["quantidade"] for i in it)
        por_cat[s["categoria_cliente"]] += v
        por_forma[s["forma_pagamento"]] += v
        for i, parte in zip(it, R.ratear(it, v)):
            por_tipo[i["tipo_macro"]] += parte
    desp = todos("SELECT * FROM despesas WHERE data LIKE ? ORDER BY data, id", like)
    f = R.fechamento(sum(por_cat.values()), custo, sum(d["valor"] for d in desp), config()["amortizacao_pct"])
    return f, por_cat, por_tipo, por_forma, desp


@app.get("/financeiro")
def financeiro():
    modo = "dia" if request.args.get("modo") == "dia" else "mes"
    fmt = "%Y-%m-%d" if modo == "dia" else "%Y-%m"
    try:
        ref = datetime.strptime(request.args.get("ref", ""), fmt).strftime(fmt)
    except ValueError:
        ref = date.today().strftime(fmt)
    f, cat, tipo, forma, desp = apurar(ref)
    receber = [(o, R.totais(todos("SELECT * FROM os_itens WHERE os_id=?", o["id"]), o["desconto_pct"],
                            o["desconto_valor"])["total"])
               for o in todos("""SELECT o.*, c.nome cliente, c.condicao_pagamento FROM ordens_servico o
                   JOIN clientes c ON c.id=o.cliente_id WHERE o.status='Entregue' AND o.pago_em IS NULL ORDER BY o.entregue_em""")]
    receber = [x for x in receber if x[1]]
    return render_template("financeiro.html", modo=modo, ref=ref, f=f, cat=cat, tipo=tipo, forma=forma, desp=desp,
                           receber=receber)


@app.post("/despesas")
def despesa_nova():
    d = R.data_iso(texto("data"), "Data")
    v = R.centavos(texto("valor"))
    desc = texto("descricao", 200)
    if not (d and v and desc):
        raise Erro("Informe data, descrição e valor da despesa.")
    inserir("despesas", data=d, descricao=desc, categoria=texto("categoria", 60) or "Geral", valor=v, criado_em=banco.agora())
    flash("Despesa lançada.", "ok")
    return redirect(url_for("financeiro", modo="mes", ref=d[:7]))


@app.post("/despesas/<int:did>/excluir")
def despesa_excluir(did):
    d = ou404(um("SELECT * FROM despesas WHERE id=?", did))
    db().execute("DELETE FROM despesas WHERE id=?", (did,))
    return redirect(url_for("financeiro", modo="mes", ref=d["data"][:7]))


# ---------- configurações ----------
def enderecos():
    """IPs deste computador: rede local e Tailscale (faixa 100.64.0.0/10)."""
    ips = set()
    try:
        ips.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    for alvo in ("192.168.0.1", "10.255.255.255", "100.100.100.100"):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((alvo, 1))  # UDP: nada é enviado, só descobre a interface de saída
            ips.add(s.getsockname()[0])
        except OSError:
            pass
        finally:
            s.close()
    ts = ipaddress.ip_network("100.64.0.0/10")
    val = [ipaddress.ip_address(i) for i in ips]
    val = sorted(i for i in val if not i.is_loopback and not i.is_link_local and not i.is_unspecified)
    return [str(i) for i in val if i not in ts], [str(i) for i in val if i in ts]


@app.route("/configuracoes", methods=["GET", "POST"])
def configuracoes():
    if request.method == "POST":
        if request.form.get("acao") == "senha":
            if not check_password_hash(config()["senha_hash"], request.form.get("atual", "")):
                raise Erro("Senha atual incorreta.")
            gravar_senha(request.form.get("senha", ""), request.form.get("senha2", ""))
            flash("Senha alterada. Os outros aparelhos precisarão entrar de novo.", "ok")
        elif request.form.get("acao") == "backup":
            try:
                flash(f"Backup criado: {backup.executar()}", "ok")
            except (OSError, sqlite3.Error) as e:
                raise Erro(f"Falha no backup: {e}")
        else:
            d = {k: texto(k, 200) for k in ("loja_nome", "loja_subtitulo", "loja_documento", "loja_telefone",
                                             "loja_endereco", "loja_cidade")}
            d["garantia_dias"] = R.inteiro(texto("garantia_dias"), "Garantia (a lei exige ao menos 90 dias)", 90, 3650)
            d["retirada_dias"] = R.inteiro(texto("retirada_dias"), "Prazo de retirada", 1, 3650)
            d["validade_orcamento"] = R.inteiro(texto("validade_orcamento"), "Validade do orçamento", 1, 365)
            d["amortizacao_pct"] = f"{R.percentual(texto('amortizacao_pct')):g}"
            if not d["loja_nome"]:
                raise Erro("Informe o nome da loja.")
            for k, v in d.items():
                db().execute("INSERT OR REPLACE INTO config VALUES (?,?)", (k, str(v)))
            flash("Configurações salvas.", "ok")
        return redirect(url_for("configuracoes"))
    rede, vpn = enderecos()
    destino, _ = backup.ler_config()
    return render_template("configuracoes.html", rede=rede, vpn=vpn, porta=PORTA, destino=destino,
                           ultimo=backup.ultimo())


# ---------- execução ----------
def preparar(com_exemplos=True):
    banco.iniciar(com_exemplos)
    app.secret_key = chave_secreta()
    return app


def ja_rodando():
    try:
        abre = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with abre.open(f"http://127.0.0.1:{PORTA}/saude", timeout=2) as r:
            return json.load(r).get("sistema") == "dmcell"
    except (OSError, ValueError, AttributeError):
        return False


def abrir_navegador():
    for _ in range(60):
        if ja_rodando():
            webbrowser.open(f"http://127.0.0.1:{PORTA}/")
            return
        time.sleep(0.5)


def zerar():
    print("Isto apaga clientes, OS, estoque e financeiro, e recomeça em DM-000001.")
    print("Os dados atuais serão guardados antes em uma pasta 'antigo_...'.")
    if input("Digite ZERAR para confirmar: ").strip() != "ZERAR":
        return print("Nada foi alterado.")
    if ja_rodando():
        return print("Feche primeiro a janela do sistema e tente de novo.")
    pasta = banco.RAIZ / "antigos" / f"antigo_{datetime.now():%Y%m%d_%H%M%S}"
    pasta.mkdir(parents=True)
    senha = None
    if banco.DB.exists():
        con = banco.conectar()
        senha = con.execute("SELECT valor FROM config WHERE chave='senha_hash'").fetchone()
        con.close()
        shutil.move(str(banco.DB), str(pasta / "dmcell.db"))
    if banco.UPLOADS.exists():
        shutil.move(str(banco.UPLOADS), str(pasta / "uploads"))
    banco.iniciar(com_exemplos=False)
    if senha:
        con = banco.conectar()
        con.execute("INSERT INTO config VALUES ('senha_hash',?)", (senha[0],))
        con.close()
    print(f"Pronto: sistema vazio. Dados anteriores em {pasta}")


def redefinir_senha():
    banco.iniciar()
    s = getpass.getpass("Nova senha (não aparece ao digitar): ")
    if len(s) < 6 or s != getpass.getpass("Repita: "):
        return print("Senhas diferentes ou com menos de 6 caracteres. Nada foi alterado.")
    con = banco.conectar()
    con.execute("INSERT OR REPLACE INTO config VALUES ('senha_hash',?)", (generate_password_hash(s),))
    con.close()
    print("Senha redefinida.")


def main():
    for fluxo in (sys.stdout, sys.stderr):
        if hasattr(fluxo, "reconfigure"):
            fluxo.reconfigure(errors="replace")
    if "--zerar" in sys.argv:
        return zerar()
    if "--redefinir-senha" in sys.argv:
        return redefinir_senha()
    if ja_rodando():
        print("O sistema já está aberto. Abrindo o navegador...")
        if "--abrir" in sys.argv:
            webbrowser.open(f"http://127.0.0.1:{PORTA}/")
        return None
    preparar()
    rede, vpn = enderecos()
    print("=" * 62)
    print("  D&M Cell Tech Lab - sistema no ar. NÃO feche esta janela.")
    print(f"  Neste notebook ....... http://127.0.0.1:{PORTA}")
    for ip in rede:
        print(f"  Celular na mesma rede  http://{ip}:{PORTA}")
    for ip in vpn:
        print(f"  Pela VPN Tailscale ... http://{ip}:{PORTA}")
    print("  Para encerrar: Ctrl+C ou feche a janela.")
    print("=" * 62, flush=True)
    if "--abrir" in sys.argv:
        threading.Thread(target=abrir_navegador, daemon=True).start()
    from waitress import serve
    try:
        serve(app, host="0.0.0.0", port=PORTA, threads=8, max_request_body_size=90 * 1024 * 1024)
    except OSError as e:
        print(f"Não foi possível usar a porta {PORTA}: {e}\nOutro programa pode estar usando-a.")
        sys.exit(1)


if __name__ == "__main__":
    main()
