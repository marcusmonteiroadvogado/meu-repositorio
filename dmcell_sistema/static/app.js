"use strict";
// Evita lançamento duplicado por clique duplo.
document.addEventListener("submit", e => {
  const f = e.target;
  if (f.dataset.confirma && !confirm(f.dataset.confirma)) { e.preventDefault(); return; }
  if (e.defaultPrevented) return;
  setTimeout(() => f.querySelectorAll("button").forEach(b => b.disabled = true), 0);
});
window.addEventListener("pageshow", () => document.querySelectorAll("button").forEach(b => b.disabled = false));

const cent = t => {
  let s = String(t ?? "").replace(/R\$|\s/g, "");
  if (s.includes(",")) s = s.replace(/\./g, "").replace(",", ".");
  else if (/^\d{1,3}(\.\d{3})+$/.test(s)) s = s.replace(/\./g, "");
  const v = Math.round(parseFloat(s || "0") * 100);
  return Number.isFinite(v) ? v : 0;
};
const brl = c => (c / 100).toLocaleString("pt-BR", { style: "currency", currency: "BRL" });
const virg = c => (c / 100).toFixed(2).replace(".", ",");
const el = (tag, props = {}, ...filhos) => { const n = Object.assign(document.createElement(tag), props); n.append(...filhos); return n; };

// Editor de itens: orçamento, PDV e lançamento na OS (opc.direto = envia ao incluir).
function editorItens(raiz, cat, itens, opc = {}) {
  const form = raiz.closest("form"), campo = form.querySelector("[name=itens]");
  const cli = form.querySelector("[name=cliente_id]");
  const pct = form.querySelector("[name=desconto_pct]"), fixo = form.querySelector("[name=desconto_valor]");
  const cliente = () => cli ? cat.clientes.find(c => c.id == cli.value) : null;
  const lojista = () => (opc.categoria || cliente()?.categoria || "").startsWith("Lojista");
  const preco = (p, l) => l ? p.preco_lojista : p.preco_consumidor;
  let eraLojista = lojista();

  const tipo = el("select", {}, el("option", { value: "p", textContent: "Peça / produto do estoque" }), el("option", { value: "s", textContent: "Serviço / mão de obra" }));
  const filtro = el("input", { placeholder: "Filtrar por nome ou código" });
  const prod = el("select");
  const desc = el("input", { placeholder: "Ex.: mão de obra troca de tela", maxLength: 200 });
  const macro = el("select", {}, ...[["HARDWARE", "HW"], ["SOFTWARE", "SW"], ["HIBRIDO", "HB"]].map(([v, t]) => el("option", { value: v, textContent: t })));
  const qtd = el("input", { type: "number", min: 1, value: 1 });
  const val = el("input", { inputMode: "decimal", placeholder: "0,00" });
  const cort = el("input", { type: "checkbox" });
  const add = el("button", { type: "button", textContent: "Incluir" });
  const lb = (t, n) => el("label", {}, t, n);
  const lF = lb("Buscar", filtro), lP = lb("Item", prod), lD = lb("Descrição", desc), lM = lb("Tipo", macro);
  const lC = el("label", {}, cort, "Cortesia");
  raiz.append(el("div", { className: "grade" }, lb("Lançar", tipo), lF, lP, lD, lM, lb("Qtd.", qtd), lb("Preço unit. (R$)", val), el("div", { className: "acoes" }, lC, add)));

  const sugerir = () => { const p = cat.produtos.find(x => x.id == prod.value); if (tipo.value === "p") val.value = p ? virg(preco(p, lojista())) : ""; };
  const opcoes = () => {
    const q = filtro.value.toLowerCase();
    prod.replaceChildren(...cat.produtos.filter(p => (p.nome + " " + p.sku).toLowerCase().includes(q))
      .map(p => el("option", { value: p.id, textContent: `${p.nome} [${p.sku}] - saldo ${p.saldo}` })));
    sugerir();
  };
  const alternar = () => {
    const peca = tipo.value === "p";
    lF.hidden = lP.hidden = !peca; lD.hidden = peca; lM.hidden = peca || !opc.macro;
    val.value = ""; if (peca) sugerir();
  };
  tipo.onchange = alternar; filtro.oninput = opcoes; prod.onchange = sugerir;
  [filtro, desc, qtd, val].forEach(i => i.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); add.click(); } }));

  const corpo = el("tbody"), resumo = el("p", { className: "total" });
  if (!opc.direto) raiz.append(el("div", { className: "rolar" }, el("table", {}, el("thead", {}, el("tr", {},
    ...["Item", "Qtd.", "Preço unit.", "Total", "Cortesia", ""].map(t => el("th", { textContent: t })))), corpo)), resumo);

  const somar = () => {
    campo.value = JSON.stringify(itens);
    if (opc.direto) return;
    let bruto = 0, cortesia = 0;
    itens.forEach(i => { const v = cent(i.preco) * i.quantidade; bruto += v; if (i.cortesia) cortesia += v; });
    const sub = bruto - cortesia;
    const p = parseFloat((pct?.value || "0").replace(",", ".")) || 0;
    const d = Math.min(sub, Math.round(sub * p / 100) + cent(fixo?.value));
    resumo.replaceChildren(`Itens ${brl(bruto)}` + (cortesia ? ` − cortesias ${brl(cortesia)}` : "") + (d ? ` − desconto ${brl(d)}` : "") + " = ", el("b", { textContent: brl(sub - d) }));
  };
  const desenhar = () => {
    corpo.replaceChildren(...itens.map((i, n) => {
      const q = el("input", { type: "number", min: 1, value: i.quantidade }), v = el("input", { value: i.preco, inputMode: "decimal" });
      const c = el("input", { type: "checkbox", checked: !!i.cortesia }), t = el("td", { className: "n" });
      const at = () => { t.textContent = brl(cent(i.preco) * i.quantidade); t.classList.toggle("risco", !!i.cortesia); somar(); };
      q.oninput = () => { i.quantidade = parseInt(q.value) || 0; at(); };
      v.oninput = () => { i.preco = v.value; at(); };
      c.onchange = () => { i.cortesia = c.checked ? 1 : 0; at(); };
      const x = el("button", { type: "button", className: "per mini", textContent: "Remover", onclick: () => { itens.splice(n, 1); desenhar(); } });
      at();
      return el("tr", {}, el("td", { textContent: i.descricao }), el("td", {}, q), el("td", {}, v), t, el("td", {}, c), el("td", {}, x));
    }));
    somar();
  };
  add.onclick = () => {
    const p = tipo.value === "p" ? cat.produtos.find(x => x.id == prod.value) : null;
    if (tipo.value === "p" && !p) return alert("Selecione um item do estoque.");
    if (!p && !desc.value.trim()) return alert("Descreva o serviço.");
    itens.push({ produto_id: p ? p.id : null, descricao: p ? p.nome : desc.value.trim(), quantidade: parseInt(qtd.value) || 1, preco: val.value || "0", cortesia: cort.checked ? 1 : 0, tipo_macro: p ? null : macro.value });
    if (opc.direto) { somar(); form.requestSubmit(); return; }
    desc.value = ""; qtd.value = 1; cort.checked = false; filtro.value = ""; opcoes(); alternar(); desenhar();
  };
  if (!opc.direto) form.addEventListener("submit", e => {
    if (!itens.length) { e.preventDefault(); e.stopPropagation(); alert("Clique em “Incluir” para lançar ao menos um item ou serviço."); }
  });
  [pct, fixo].forEach(i => i?.addEventListener("input", somar));
  cli?.addEventListener("change", () => {
    const agora = lojista();
    itens.forEach(i => {  // troca consumidor/lojista: reaplica a tabela só onde o preço não foi editado
      const p = cat.produtos.find(x => x.id == i.produto_id);
      if (p && cent(i.preco) === preco(p, eraLojista)) i.preco = virg(preco(p, agora));
    });
    eraLojista = agora;
    if (pct) pct.value = String(cliente()?.desconto_padrao || 0).replace(".", ",");
    sugerir(); desenhar();
  });
  opcoes(); alternar(); desenhar();
}
