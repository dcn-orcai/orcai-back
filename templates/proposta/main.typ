// Orçaí: proposta comercial.
// Este arquivo define SÓ o design. O conteúdo vem de dados.json.
#let d = json("dados.json")

// ---------- Cores e tipografia ----------
#let grafite = rgb("#2b2b2b")
#let dourado = rgb("#d4a017")
#let tinta = rgb("#222222")
#let cinza = rgb("#5a5a5a")
#let borda = rgb("#cccccc")
#let fonte = "Liberation Sans"

// ---------- Números ----------
#let dois-digitos(n) = if n < 10 { "0" + str(n) } else { str(n) }
#let data-curta(iso) = iso.split("-").rev().join("/")
#let data-longa(iso) = {
  let meses = ("janeiro", "fevereiro", "março", "abril", "maio", "junho", "julho",
    "agosto", "setembro", "outubro", "novembro", "dezembro")
  let (a, m, dia) = iso.split("-")
  dia + " de " + meses.at(int(m) - 1) + " de " + a
}
#let centavos(v) = calc.round(decimal(v), digits: 2)
#let milhar(digitos) = {
  let g = digitos.clusters().rev().chunks(3).map(c => c.rev().join())
  g.rev().join(".")
}
#let moeda(v) = {
  let abs = calc.abs(centavos(v))
  let inteiro = calc.floor(abs)
  let cent = int((abs - decimal(inteiro)) * 100)
  (if v < decimal(0) { "- " } else { "" }) + "R$ " + milhar(str(inteiro)) + "," + dois-digitos(cent)
}
#let quantidade(v) = {
  let p = str(decimal(v)).split(".")
  let frac = if p.len() > 1 { p.at(1).trim("0", at: end) } else { "" }
  milhar(p.at(0)) + if frac != "" { "," + frac } else { "" }
}
#let extenso-999(n) = {
  if n == 100 { return "cem" }
  let u = ("", "um", "dois", "três", "quatro", "cinco", "seis", "sete", "oito", "nove", "dez", "onze", "doze",
    "treze", "quatorze", "quinze", "dezesseis", "dezessete", "dezoito", "dezenove")
  let dz = ("", "", "vinte", "trinta", "quarenta", "cinquenta", "sessenta", "setenta", "oitenta", "noventa")
  let c = ("", "cento", "duzentos", "trezentos", "quatrocentos", "quinhentos", "seiscentos", "setecentos",
    "oitocentos", "novecentos")
  let p = ()
  if n >= 100 { p.push(c.at(calc.quo(n, 100))) }
  let r = calc.rem(n, 100)
  if r >= 20 {
    p.push(dz.at(calc.quo(r, 10)))
    if calc.rem(r, 10) > 0 { p.push(u.at(calc.rem(r, 10))) }
  } else if r > 0 { p.push(u.at(r)) }
  p.join(" e ")
}
#let extenso(v) = {
  let abs = calc.abs(centavos(v))
  let n = calc.floor(abs)
  let cent = int((abs - decimal(n)) * 100)
  let bi = calc.quo(n, 1000000000)
  let mi = calc.rem(calc.quo(n, 1000000), 1000)
  let mil = calc.rem(calc.quo(n, 1000), 1000)
  let un = calc.rem(n, 1000)
  if bi > 999 { return none }
  let g = ()
  if bi > 0 { g.push((bi, extenso-999(bi) + if bi == 1 { " bilhão" } else { " bilhões" })) }
  if mi > 0 { g.push((mi, extenso-999(mi) + if mi == 1 { " milhão" } else { " milhões" })) }
  if mil > 0 { g.push((mil, if mil == 1 { "mil" } else { extenso-999(mil) + " mil" })) }
  if un > 0 { g.push((un, extenso-999(un))) }
  let t = ""
  for (i, (valor, nome)) in g.enumerate() {
    if i > 0 {
      let liga-e = i == g.len() - 1 and (valor < 100 or calc.rem(valor, 100) == 0)
      t += if liga-e { " e " } else { ", " }
    }
    t += nome
  }
  let partes = ()
  if n > 0 {
    let de = if mil == 0 and un == 0 and (mi > 0 or bi > 0) { " de" } else { "" }
    partes.push(t + de + if n == 1 { " real" } else { " reais" })
  }
  if cent > 0 { partes.push(extenso-999(cent) + if cent == 1 { " centavo" } else { " centavos" }) }
  if partes.len() == 0 { "zero real" } else { partes.join(" e ") }
}

// ---------- Cálculos ----------
#let desconto-de(base, desc) = {
  if desc == none { decimal(0) } else if desc.tipo == "percentual" {
    centavos(base * decimal(desc.valor) / decimal(100))
  } else { centavos(decimal(desc.valor)) }
}
#let linhas = d.itens.map(i => {
  let bruto = centavos(decimal(i.quantidade) * decimal(i.preco_unitario))
  let desc = desconto-de(bruto, i.desconto)
  (item: i, desconto: desc, total: bruto - desc)
})
#let subtotal = linhas.fold(decimal(0), (a, l) => a + l.total)
#let desconto-geral = desconto-de(subtotal, d.desconto_geral)
#let total = subtotal - desconto-geral
#let tem-desconto = linhas.any(l => l.desconto > decimal(0))

// ---------- Página ----------
#let contato = (d.emitente.telefone, d.emitente.email).filter(x => x != "").join("  •  ")
#let assina = if d.emitente.responsavel == "" { none } else {
  d.emitente.responsavel + if d.emitente.cargo != "" { " — " + d.emitente.cargo } else { "" }
}
#let cabecalho = block(width: 100%, fill: grafite, inset: (x: 8pt, y: 8pt), grid(
  columns: (1fr, auto), align: (left + horizon, right + horizon), column-gutter: 12pt,
  text(9pt, white, weight: "bold", upper(d.emitente.nome)),
  text(8pt, dourado, weight: "bold")[PROPOSTA COMERCIAL  Nº #d.numero],
))
#let rodape = {
  line(length: 100%, stroke: 0.8pt + dourado)
  v(-5pt)
  grid(columns: (1fr, auto), text(7.5pt, cinza, (d.emitente.nome, assina, if contato == none { "" } else { contato }).filter(x => x != none and x != "").join("  •  ")),
    context text(7.5pt, cinza)[#counter(page).display() / #counter(page).final().first()])
}

#set document(title: "Proposta " + d.numero, author: d.emitente.nome)
#set text(font: fonte, size: 10pt, fill: tinta, lang: "pt", region: "BR")
#set par(leading: 0.62em, spacing: 0.9em)
#set list(marker: text(8pt)[●], indent: 14pt, body-indent: 9pt, spacing: 0.7em)
#set page(paper: "a4", margin: (x: 50pt, top: 82pt, bottom: 62pt), header: cabecalho, footer: rodape,
  header-ascent: 14pt, footer-descent: 12pt)

// ---------- Componentes ----------
#let nivel1 = counter("nivel1")
#let nivel2 = counter("nivel2")
#let faixa(titulo, nivel: 1, numerar: true) = {
  if numerar {
    if nivel == 1 { nivel1.step(); nivel2.update(0) } else { nivel2.step() }
  }
  block(width: 100%, fill: grafite, inset: (x: 8pt, y: 6pt), above: 15pt, below: 11pt, sticky: true,
    text(10pt, white, weight: "bold", {
      if numerar { context {
        nivel1.display()
        if nivel == 2 { "." + nivel2.display() }
        ". "
      } }
      upper(titulo)
    }))
}
#let topico(t) = if t.rotulo != "" [*#t.rotulo:* #t.texto] else [#t.texto]
#let topicos(ts) = if ts.len() > 0 { list(..ts.map(topico)) }
#let ficha(pares) = table(
  columns: (2fr, 3fr), stroke: 0.5pt + borda, inset: (x: 5pt, y: 5pt),
  ..pares.map(p => (text(9pt, weight: "bold", p.rotulo + ":"), text(9pt, p.texto))).flatten(),
)
#let secao(s) = {
  faixa(s.titulo, nivel: s.nivel)
  if s.texto != "" { for p in s.texto.split("\n\n") { par(p) } }
  topicos(s.topicos)
  if s.tabela != none {
    table(columns: (1fr,) * s.tabela.colunas.len(), stroke: 0.5pt + borda, inset: 6pt,
      fill: (_, y) => if y == 0 { grafite },
      table.header(..s.tabela.colunas.map(c => text(9pt, white, weight: "bold", c))),
      ..s.tabela.linhas.flatten().map(c => text(9pt, c)))
  }
  if s.nota != "" { text(8.5pt, style: "italic", s.nota) }
}
#let logotipo(largura) = if d.emitente.logo != none {
  image("imagens/" + d.emitente.logo, width: largura, height: 110pt, fit: "contain")
} else {
  block(text(26pt, grafite, weight: "bold", upper(d.emitente.nome)))
}

// ---------- Capa ----------
#if d.mostrar_capa {
  page(header: none, footer: none, margin: (x: 50pt, top: 115pt, bottom: 60pt), align(center, {
    logotipo(230pt)
    v(38pt)
    text(12pt, cinza, weight: "bold")[PROPOSTA]
    v(-6pt)
    text(24pt, grafite, weight: "bold")[COMERCIAL]
    v(0pt)
    text(13pt, dourado, weight: "bold")[Nº #d.numero]
    v(22pt)
    line(length: 100%, stroke: 1pt + dourado)
    v(10pt)
    if d.titulo != "" { block(width: 88%, text(12pt, weight: "bold", hyphenate: false, upper(d.titulo.replace("-", "\u{2011}")))) }
    if d.subtitulo != "" { text(10pt, cinza, style: "italic", d.subtitulo) }
    if d.referencia != "" { v(2pt); text(9pt, weight: "bold")[REF.: #d.referencia] }
    v(22pt)
    block(width: 60%, stroke: 0.8pt + dourado, inset: 10pt, align(left, {
      let campo(r, t) = block(below: 9pt, { text(8pt, dourado, weight: "bold", upper(r)); linebreak(); text(10pt, t) })
      if d.cliente.nome != "" { campo("Solicitante / cliente", d.cliente.nome) }
      campo("Data", data-curta(d.data))
      if d.validade_dias != none { campo("Validade", str(d.validade_dias) + if d.validade_dias == 1 { " dia" } else { " dias" }) }
    }))
    if d.emitente.apresentacao != "" or d.emitente.diferenciais.len() > 0 {
      pagebreak()
      text(9.5pt, dourado, weight: "bold", tracking: 4pt)[DIFERENCIAL]
      v(-4pt)
      text(15pt, grafite, weight: "bold", upper(d.emitente.nome))
      v(6pt)
      align(left, { par(d.emitente.apresentacao); v(12pt); topicos(d.emitente.diferenciais) })
      v(24pt)
      line(length: 100%, stroke: 0.8pt + dourado)
      text(9pt, weight: "bold", upper(d.emitente.nome))
      linebreak()
      text(7.5pt, cinza, (if contato == none { "" } else { contato }, d.emitente.cidade).filter(x => x != "").join("  •  "))
    }
  }))
}
#counter(page).update(1)

// Sem conteúdo, o documento é só a capa.
#let tem-corpo = (d.cliente.nome, d.descricao, d.prazo).any(x => x != "") or d.validade_dias != none or (
  d.dados_projeto, d.secoes, d.itens, d.condicoes_pagamento, d.secoes_finais, d.observacoes, d.anexos,
).any(x => x.len() > 0) or not d.mostrar_capa
#if tem-corpo [

// ---------- Abertura ----------
#text(9pt, (d.emitente.cidade, data-longa(d.data)).filter(x => x != "").join(", "))

#if d.cliente.nome != "" [À \
*#upper(d.cliente.nome)*]
#if d.cliente.contato != "" [ \ A/C #d.cliente.contato]
#{
  let extras = (
    ("CNPJ/CPF", d.cliente.documento), ("Telefone", d.cliente.telefone),
    ("E-mail", d.cliente.email), ("Endereço", d.cliente.endereco),
  ).filter(e => e.at(1) != "")
  if extras.len() > 0 {
    block(text(9pt, cinza, extras.map(e => e.at(0) + ": " + e.at(1)).join("  •  ")))
  }
}

// ---------- Corpo ----------
#if d.descricao != "" {
  faixa("Descrição do fornecimento")
  for p in d.descricao.split("\n\n") { par(p) }
  if d.dados_projeto.len() > 0 {
    faixa("Dados do projeto", nivel: 2)
    ficha(d.dados_projeto)
  }
}
#for s in d.secoes { secao(s) }

#if d.itens.len() > 0 {
faixa("Investimento")
table(
  columns: if tem-desconto { (auto, 1fr, auto, auto, auto, auto) } else { (auto, 1fr, auto, auto, auto) },
  stroke: 0.5pt + borda, inset: (x: 6pt, y: 6pt),
  align: (x, y) => if y == 0 { center + horizon } else if x == 1 { left + horizon } else if x in (0, 2) { center + horizon } else { right + horizon },
  fill: (_, y) => if y == 0 { grafite },
  table.header(..("Item", "Descrição", "Qtd.", "Preço unit.", if tem-desconto { "Desconto" }, "Subtotal")
    .filter(c => c != none).map(c => text(9pt, white, weight: "bold", c))),
  ..linhas.enumerate().map(((n, l)) => (
    [#(n + 1)],
    { l.item.descricao; if l.item.detalhe != "" { linebreak(); text(8pt, cinza, l.item.detalhe) } },
    [#quantidade(l.item.quantidade) #l.item.unidade],
    moeda(decimal(l.item.preco_unitario)),
    if tem-desconto { if l.desconto > decimal(0) { moeda(-l.desconto) } else { "—" } },
    moeda(l.total),
  ).filter(c => c != none).map(c => text(9pt, c))).flatten(),
)

faixa("Valor total")
block(width: 100%, stroke: 0.8pt + dourado, inset: 9pt, breakable: false, {
  [O valor do investimento descrito nesta proposta é de:]
  if desconto-geral > decimal(0) {
    v(2pt)
    grid(columns: (1fr, auto), align: (left, right), row-gutter: 6pt, text(9pt, cinza)[Subtotal], text(9pt, cinza, moeda(subtotal)),
      text(9pt, cinza)[Desconto], text(9pt, cinza, moeda(-desconto-geral)))
  }
  v(2pt)
  text(13pt, weight: "bold", moeda(total))
  let e = extenso(total)
  if e != none { text(10pt)[ (#e)] }
})
}

#if d.prazo != "" { faixa("Prazo"); par(d.prazo) }
#if d.condicoes_pagamento.len() > 0 { faixa("Condições de pagamento"); topicos(d.condicoes_pagamento) }
#for s in d.secoes_finais { secao(s) }
#if d.observacoes.len() > 0 { faixa("Observações"); list(..d.observacoes.map(o => [#o])) }
#if d.validade_dias != none [
#faixa("Validade da proposta")
Esta proposta é válida por #d.validade_dias #if d.validade_dias == 1 [dia] else [dias], a partir de #data-curta(d.data).
]

#if d.emitente.responsavel != "" { block(breakable: false, above: 34pt, {
  [Atenciosamente,]
  v(34pt)
  line(length: 55%, stroke: 0.6pt + tinta)
  if d.emitente.responsavel != "" { text(9pt, weight: "bold", d.emitente.responsavel); linebreak() }
  if d.emitente.cargo != "" { text(8.5pt, d.emitente.cargo); linebreak() }
  if contato != none { text(8.5pt, contato); linebreak() }
  text(8.5pt, dourado, weight: "bold", upper(d.emitente.nome))
  if d.emitente.documento != "" { linebreak(); text(8pt, cinza)[CNPJ/CPF #d.emitente.documento] }
  if d.emitente.endereco != "" { linebreak(); text(8pt, cinza, d.emitente.endereco) }
}) }

// ---------- Anexos ----------
#for a in d.anexos {
  pagebreak()
  faixa("Anexo — " + a.titulo, numerar: false)
  align(center, image("imagens/" + a.imagem, width: 85%, height: 520pt, fit: "contain"))
  if a.legenda != "" { text(8.5pt, style: "italic", a.legenda) }
}
]
