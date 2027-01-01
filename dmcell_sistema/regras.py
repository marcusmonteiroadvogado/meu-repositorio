"""Regras de negócio sem dependência de Flask: validações, dinheiro, termos e fechamento."""
import hashlib
import json
import re
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

CONSUMIDOR, LOJISTA = "Consumidor Final", "Lojista / Parceiro"
CATEGORIAS = [CONSUMIDOR, LOJISTA]
CONDICOES = ["À vista", "Semanal", "Quinzenal"]
CAT_ESTOQUE = ["Tela", "Bateria", "Conector", "Placa", "Acessório", "Aparelho"]
TECNICOS = ["Marcus", "Dinei"]
TIPOS = {"HARDWARE": "HW", "SOFTWARE": "SW", "HIBRIDO": "HB"}
TIPO_NOME = {"HARDWARE": "HARDWARE", "SOFTWARE": "SOFTWARE", "HIBRIDO": "HÍBRIDO"}
SUBTIPOS = {"PLC": "Placa", "RED": "Rede / conectividade", "TEL": "Tela", "BAT": "Bateria / carga",
            "AUD": "Áudio", "PER": "Periféricos / botões", "FRP": "FRP / conta Google ou Apple",
            "MDM": "MDM / bloqueio remoto", "SIS": "Sistema"}
PLATAFORMAS = ["IPHONE", "ANDROID", "TABLET", "OUTRO"]
STATUS = ["Aberto/Em Análise", "Orçamento Enviado", "Aprovado", "Aguardando Peça",
          "Em Bancada", "Pronto", "Entregue", "Recusado/Devolvido"]
RECUSADO = "Recusado/Devolvido"
STATUS_EXECUCAO = ("Em Bancada", "Pronto", "Entregue")
PAGAMENTOS = ["Pix", "Cartão", "Dinheiro"]
ACESSORIOS = ["Carregador", "Cabo", "Capinha", "Película", "Chip físico", "Cartão de memória", "Bandeja de chip"]
AVARIAS = ["Arranhões leves", "Arranhões profundos", "Amassados", "Tampa trincada", "Tela quebrada",
           "Display manchado", "Oxidação / líquido"]
CHECKLIST = ["Liga/desliga", "Tela/touch", "Botões (Power/Vol/Mute)", "Carregamento", "Wi-Fi", "Bluetooth",
             "Rede/chip físico", "eSIM", "Câmera frontal", "Câmera traseira/flash", "Alto-falante", "Auricular",
             "Microfone", "Biometria", "Sensor de proximidade"]
CHECK_OPCOES = ["OK", "Defeito", "Não Testado", "Ausente"]
IMEI_STATUS = {"SEM_RESTRICAO": "Sem restrição", "COM_RESTRICAO": "COM RESTRIÇÃO", "PENDENTE": "Pendente"}
COMPROVANTES = {"NOTA_FISCAL": "Nota fiscal", "RECIBO": "Recibo", "CAIXA": "Caixa do aparelho", "OUTRO": "Outro"}
ANEXOS = {"DOCUMENTO": "RG / CNH", "IMEI": "Consulta de IMEI", "ESTADO_FISICO": "Estado físico",
          "COMPROVANTE": "Comprovante de origem", "TERMO_ASSINADO": "Termo assinado", "OUTRO": "Outro"}
SW, HW = "SOFTWARE_FRP_MDM", "HARDWARE_PADRAO"


class Erro(Exception):
    """Erro de regra, com mensagem própria para o usuário."""


# ---------- dinheiro ----------
def centavos(texto):
    """Aceita '1.234,56', '1234,56' e '1234.56'."""
    s = str(texto if texto is not None else "").replace("R$", "").replace("\xa0", "").replace(" ", "")
    if not s:
        return 0
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", s):  # 1.234 = mil duzentos e trinta e quatro
        s = s.replace(".", "")
    if not re.fullmatch(r"\d{1,9}(\.\d{1,2})?", s):
        raise Erro(f"Valor inválido: {texto}")
    return int(Decimal(s) * 100)


def reais(c):
    c = int(c or 0)
    s = f"{abs(c) / 100:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return ("-" if c < 0 else "") + "R$ " + s


def percentual(texto):
    try:
        v = Decimal(str(texto or "0").replace("%", "").replace(",", ".").strip() or "0")
    except InvalidOperation:
        raise Erro("Percentual inválido.")
    if not v.is_finite() or not 0 <= v <= 100:
        raise Erro("Percentual deve ficar entre 0 e 100.")
    return float(v)


def inteiro(texto, nome, minimo=0, maximo=1_000_000):
    try:
        v = int(str(texto).strip() or "0")
    except ValueError:
        raise Erro(f"{nome}: informe um número inteiro.")
    if not minimo <= v <= maximo:
        raise Erro(f"{nome}: valor fora do intervalo permitido (mínimo {minimo}).")
    return v


def _arred(d):
    return int(Decimal(d).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def totais(itens, pct, fixo):
    """Cortesia aparece pelo preço cheio e é abatida explicitamente."""
    bruto = sum(i["preco"] * i["quantidade"] for i in itens)
    cortesia = sum(i["preco"] * i["quantidade"] for i in itens if i["cortesia"])
    sub = bruto - cortesia
    desc_pct = _arred(Decimal(sub) * Decimal(str(pct or 0)) / 100)
    desconto = min(sub, desc_pct + (fixo or 0))
    return {"bruto": bruto, "cortesia": cortesia, "subtotal": sub, "desconto": desconto, "total": sub - desconto}


def ratear(itens, total):
    """Distribui o total líquido entre os itens cobrados, sem perder centavos."""
    pesos = [0 if i["cortesia"] else i["preco"] * i["quantidade"] for i in itens]
    soma, saida, usado, acumulado = sum(pesos), [], 0, 0
    for p in pesos:
        acumulado += p
        ate = total * acumulado // soma if soma else 0
        saida.append(ate - usado)
        usado = ate
    return saida


def fechamento(receita, custo, despesas, pct=30):
    """Lucro -> amortização -> 50/50. Sem lucro não há amortização nem divisão."""
    lucro = receita - custo - despesas
    base = max(lucro, 0)
    amort = _arred(Decimal(base) * Decimal(str(pct)) / 100)
    amort += (base - amort) % 2  # centavo ímpar fica na amortização: divisão sempre idêntica
    parte = (base - amort) // 2
    return {"receita": receita, "custo": custo, "despesas": despesas, "lucro": lucro,
            "amortizacao": amort, "marcus": parte, "dinei": parte}


# ---------- documentos ----------
def _dv(base, pesos):
    r = sum((ord(c) - 48) * p for c, p in zip(base, pesos)) % 11
    return "0" if r < 2 else str(11 - r)


def validar_documento(tipo, bruto):
    d = re.sub(r"[^0-9A-Z]", "", (bruto or "").upper())
    if not d:
        return ""
    if tipo == "PF":
        ok = bool(re.fullmatch(r"\d{11}", d)) and len(set(d)) > 1
        if ok:
            a = _dv(d[:9], range(10, 1, -1))
            ok = d[9:] == a + _dv(d[:9] + a, range(11, 1, -1))
        if not ok:
            raise Erro("CPF inválido: confira os dígitos.")
    else:  # aceita também o CNPJ alfanumérico
        ok = bool(re.fullmatch(r"[0-9A-Z]{12}\d{2}", d)) and len(set(d)) > 1
        if ok:
            a = _dv(d[:12], [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
            ok = d[12:] == a + _dv(d[:12] + a, [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2])
        if not ok:
            raise Erro("CNPJ inválido: confira os dígitos.")
    return d


def fmt_documento(d):
    d = d or ""
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    return d


def validar_imei(bruto, nome="IMEI 1"):
    d = re.sub(r"[\s\-./]", "", bruto or "")
    if not d:
        return ""
    soma = 0
    if re.fullmatch(r"\d{15}", d):
        for i, c in enumerate(d):
            n = int(c) * (2 if i % 2 else 1)
            soma += n - 9 if n > 9 else n
    if soma == 0 or soma % 10:
        raise Erro(f"{nome} inválido: são 15 dígitos com verificador. Digite *#06# no aparelho para conferir.")
    return d


def fmt_data(s, hora=False):
    if not s:
        return ""
    try:
        return datetime.fromisoformat(s).strftime("%d/%m/%Y às %H:%M" if hora else "%d/%m/%Y")
    except ValueError:
        return s


def data_iso(s, nome):
    if not s:
        return ""
    try:
        return datetime.strptime(s, "%Y-%m-%d").strftime("%Y-%m-%d")
    except ValueError:
        raise Erro(f"{nome}: data inválida.")


# ---------- termo ----------
def envolve_software(macro, subtipo):
    return macro in ("SOFTWARE", "HIBRIDO") or subtipo in ("FRP", "MDM")


def termo_sw_obrigatorio(categoria, macro, subtipo):
    return categoria == CONSUMIDOR and envolve_software(macro, subtipo)


def tipo_termo(macro, subtipo):
    return SW if envolve_software(macro, subtipo) else HW


def pendencias_termo(os, cli):
    """O que falta para emitir o termo de software do consumidor final."""
    if not termo_sw_obrigatorio(cli["categoria"], os["tipo_macro"], os["subtipo"]):
        return []
    falta = []
    if not cli["documento"]:
        falta.append("CPF do cliente" if cli["tipo_pessoa"] == "PF" else "CNPJ do cliente")
    if not cli["rg"]:
        falta.append("RG / órgão expedidor do cliente" if cli["tipo_pessoa"] == "PF" else "RG do representante")
    if not (os["imei1"] or os["imei2"]):
        falta.append("IMEI 1 (ou nº de série, se o aparelho não tiver IMEI)")
    if not os["imei_consulta_status"]:
        falta.append("status da consulta de IMEI")
    elif os["imei_consulta_status"] != "PENDENTE" and not os["imei_consulta_data"]:
        falta.append("data da consulta de IMEI")
    if not os["comprovante_tipo"]:
        falta.append("tipo de comprovante de origem")
    return falta


def impressao_digital(os, cli):
    """Muda quando muda um dado essencial do termo: nesse caso é preciso emitir nova versão."""
    campos = [str(os[k] or "") for k in ("tipo_macro", "subtipo", "marca", "modelo", "imei1", "imei2",
                                         "imei_consulta_status", "comprovante_tipo")]
    campos += [str(cli[k] or "") for k in ("id", "nome", "documento", "rg")]
    return hashlib.sha256("|".join(campos).encode("utf-8")).hexdigest()


def gerar_termo(os, cli, loja, emissao):
    """Texto integral. Linhas '## ' são títulos. É este texto que fica gravado em texto_snapshot."""
    tipo = tipo_termo(os["tipo_macro"], os["subtipo"])
    tem_sw = tipo == SW
    tem_hw = os["tipo_macro"] in ("HARDWARE", "HIBRIDO")
    gar, ret = loja["garantia_dias"], loja["retirada_dias"]
    ident = [loja["loja_nome"]]
    if loja["loja_documento"]:
        ident.append("CPF/CNPJ " + loja["loja_documento"])
    ident.append(loja["loja_endereco"] or loja["loja_cidade"])
    rotulo = "CPF" if cli["tipo_pessoa"] == "PF" else "CNPJ"
    cliente = f"{cli['nome']}, {rotulo} {fmt_documento(cli['documento']) or 'não informado'}, RG {cli['rg'] or 'não informado'}"
    if cli["endereco"]:
        cliente += f", endereço: {cli['endereco']}"
    if cli["whatsapp"]:
        cliente += f", WhatsApp {cli['whatsapp']}"
    aparelho = " ".join(x for x in (os["marca"], os["modelo"], os["cor"]) if x) or "não informado"
    aparelho += f"; IMEI 1: {os['imei1'] or 'não informado'}"
    if os["imei2"]:
        aparelho += f"; IMEI 2/série: {os['imei2']}"

    c = []
    if tem_sw:
        comp = COMPROVANTES.get(os["comprovante_tipo"], "não apresentado")
        c.append(("Titularidade e origem lícita",
            "O CLIENTE declara ser proprietário ou possuidor legítimo do aparelho, de origem lícita, ou estar "
            f"autorizado por quem o seja. Comprovante apresentado: {comp}. Declara-se ciente de que a receptação "
            "(art. 180) e a falsidade ideológica (art. 299), inclusive por declaração falsa neste termo, são crimes "
            "previstos no Código Penal, e responde civil e criminalmente pela veracidade do que declara."))
        st = os["imei_consulta_status"]
        if st == "SEM_RESTRICAO":
            t = f"Consulta realizada em {fmt_data(os['imei_consulta_data'])}, sem restrição"
        elif st == "COM_RESTRICAO":
            t = f"Consulta realizada em {fmt_data(os['imei_consulta_data'])}, COM RESTRIÇÃO; o serviço não será executado"
        else:
            t = "Consulta PENDENTE na emissão; o serviço só será iniciado após resultado sem restrição"
        if os["imei_protocolo"]:
            t += f" (protocolo/referência: {os['imei_protocolo']})"
        c.append(("Consulta de IMEI", t + ". O resultado retrata apenas o momento da consulta. Havendo restrição por "
            "roubo, furto ou extravio, a loja poderá recusar o serviço e prestar informações às autoridades competentes."))
        c.append(("Conta, MDM e PayJoy",
            "Há conta vinculada, gerenciamento remoto (MDM) ou bloqueio por financiamento (PayJoy ou similar)? "
            "(   ) não   (   ) sim: ______________________. O CLIENTE declara que o aparelho não é bem corporativo nem garantia de financiamento em aberto ou, se "
            "for, que tem autorização do titular ou do credor. O serviço não quita dívida nem extingue direito de "
            "terceiro. O bloqueio pode voltar após atualização, restauração ou conexão à internet, por ato do "
            "fabricante, da administradora ou do credor."))
        c.append(("Perda de dados",
            "O CLIENTE está ciente de que o serviço pode apagar de forma PERMANENTE fotos, contatos, conversas, "
            "aplicativos e demais dados, e de que a cópia de segurança prévia, quando possível, é de sua responsabilidade. "
            "Autoriza a execução nessas condições."))
        c.append(("Riscos técnicos",
            "Intervenções em software podem afetar a garantia do fabricante, atualizações, aplicativos bancários ou "
            "funções já comprometidas. O resultado depende do modelo, da versão do sistema e dos servidores do fabricante. "
            "Não sendo possível concluir, só será cobrado o que tiver sido previamente orçado e aprovado."))
    if tem_hw:
        c.append(("Estado de entrada",
            "O CLIENTE confere e confirma o checklist, as avarias e os acessórios descritos nesta OS. Itens marcados como "
            "\"Não Testado\" não puderam ser verificados no recebimento."))
        c.append(("Aparelho apagado, oxidado ou com contato com líquido",
            "Nesses casos não é possível testar todas as funções na entrada. Defeitos preexistentes ou ocultos podem "
            "aparecer durante ou após o reparo, e a oxidação pode evoluir ou levar à parada total mesmo com a técnica "
            "correta. Tais defeitos não são cobertos pela garantia do serviço, salvo se causados por falha da loja."))
        if not tem_sw:
            c.append(("Dados", "Recomenda-se cópia de segurança antes do reparo. O conserto pode exigir restauração, "
                "com perda de dados."))
        c.append(("Peças",
            "A natureza da peça (original, compatível ou recondicionada) é a descrita nesta OS. Uso de peça compatível "
            "ou recondicionada: (   ) autorizo   (   ) não autorizo   (   ) não se aplica."))
    c.append(("Orçamento", "Nenhum serviço será executado sem aprovação prévia do CLIENTE, e acréscimos dependem de nova "
        "autorização (art. 40 do Código de Defesa do Consumidor - CDC)."))
    c.append(("Garantia",
        f"{gar} dias sobre a peça aplicada e o serviço executado, contados da entrega do aparelho (art. 26, II, do CDC), "
        "sem prejuízo dos direitos legais quanto a vício oculto. Não cobre dano posterior causado por queda, líquido, mau "
        "uso ou intervenção de terceiros, nem defeito sem relação com o serviço prestado."))
    c.append(("Retirada",
        f"O aparelho deve ser retirado em até {ret} dias após o aviso de conclusão ou de recusa do orçamento. Vencido o "
        "prazo, a loja notificará o CLIENTE e poderá adotar as medidas legais para a cobrança do valor devido e a destinação do bem."))
    c.append(("Dados pessoais",
        "Os dados, documentos e imagens coletados destinam-se à execução do serviço, ao cumprimento de obrigação legal e "
        "ao exercício regular de direitos (Lei nº 13.709/2018 - LGPD), com acesso restrito aos responsáveis da loja."))

    titulo = "TERMO DE RESPONSABILIDADE - SOFTWARE / FRP / MDM" if tem_sw else "TERMO DE SERVIÇO E GARANTIA - HARDWARE"
    linhas = [f"## {titulo}", f"Ordem de Serviço nº {os['numero_os']} - emitido em {fmt_data(emissao, True)}",
              f"LOJA: {', '.join(ident)}.", f"CLIENTE: {cliente}.", f"APARELHO: {aparelho}.",
              f"CLASSIFICAÇÃO: {TIPO_NOME[os['tipo_macro']]} / {SUBTIPOS[os['subtipo']]} / {os['plataforma']}. Técnico: {os['tecnico']}."]
    linhas += [f"{n}. {t.upper()}. {x}" for n, (t, x) in enumerate(c, 1)]
    linhas.append("O CLIENTE declara que leu, compreendeu e recebeu uma via deste termo.")
    return tipo, "\n".join(linhas)


def jload(s, padrao):
    try:
        return json.loads(s) if s else padrao
    except ValueError:
        return padrao
