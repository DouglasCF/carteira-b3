"""Resumo anual para conferência da declaração de IRPF com os dados da B3."""
from collections import defaultdict
from decimal import Decimal
from math import isclose

from importar import proximo_mes

EPS = 1e-6
ZERO = Decimal(0)


def _estimativas(docs):
    """Acompanha o custo pela quantidade negociada e confere com a custódia mensal."""
    saldos, divergentes, anterior = {}, set(), None
    for d in docs:
        quantidades = {p["ticker"]: p["quantidade"] for p in d["posicoes"].values() if p["id"].startswith("RV:")}
        movimentos = defaultdict(list)
        for n in d["negociacoes"]:
            movimentos[n["ticker"]].append(n)
        ajustes = {p["ticker"] for p in d["proventos"] if p["tipo"].casefold().startswith(("amortiza", "bonifica", "restitui"))}
        sem_base = anterior is None or proximo_mes(anterior) != d["mes"] or d.get("proventos_do_ano")
        fechamento, novas_divergencias = {}, set()
        for ticker in saldos.keys() | quantidades.keys() | movimentos.keys() | ajustes:
            qtd, custo, motivo = saldos.get(ticker, (0, ZERO, None))
            custodia = quantidades.get(ticker, 0)
            if sem_base:
                qtd, custo, motivo = custodia, None, "Histórico inicial ou mês sem negociações detalhadas"
            else:
                compras = sum(n["qtd_compra"] for n in movimentos[ticker])
                vendas = sum(n["qtd_venda"] for n in movimentos[ticker])
                qtd_final = qtd + compras - vendas
                if compras and vendas:
                    custo, motivo = None, "Compras e vendas no mesmo mês sem ordem das operações"
                elif compras and any(n["qtd_compra"] and n["pm_compra"] <= 0 for n in movimentos[ticker]):
                    custo, motivo = None, "Compra sem preço na B3"
                elif custo is not None and compras:
                    custo += sum(Decimal(str(n["qtd_compra"])) * Decimal(str(n["pm_compra"])) for n in movimentos[ticker])
                elif custo is not None and vendas and qtd > EPS:
                    custo *= Decimal(str(max(0, qtd_final))) / Decimal(str(qtd))
                qtd = qtd_final
                if ticker in ajustes:
                    custo, motivo = None, "Evento que pode alterar o custo de aquisição"

            if not isclose(custodia, qtd, abs_tol=EPS):
                divergencia = "Quantidade em custódia difere das negociações"
                fechamento[ticker] = {"motivo": divergencia}
                if ticker not in divergentes and qtd >= 0:
                    # A custódia pode refletir a negociação só no mês seguinte.
                    novas_divergencias.add(ticker)
                    saldos[ticker] = (qtd, custo, motivo)
                    continue
                qtd, custo, motivo = custodia, None, divergencia
            elif custodia <= EPS:
                fechamento[ticker] = {"custo": 0}
            elif custo is None:
                fechamento[ticker] = {"motivo": motivo}
            else:
                fechamento[ticker] = {"custo": float(round(custo, 2)), "pm": float(round(custo / Decimal(str(custodia)), 4))}

            if qtd > EPS:
                saldos[ticker] = (qtd, custo, motivo)
            else:
                saldos.pop(ticker, None)
        yield d, fechamento
        anterior, divergentes = d["mes"], novas_divergencias


def _bens(anterior, atual):
    ativos0, custos0 = anterior if anterior else ({}, {})
    ativos1, custos1 = atual

    def situacao(id, ativos, custos, tem_posicao):
        if not tem_posicao:
            return {"motivo": "Sem posição de dezembro na B3"}
        p = ativos.get(id)
        if id.startswith("RV:"):
            ticker = id[3:]
            return {"quantidade": p["quantidade"] if p else 0, **custos.get(ticker, {"custo": 0})}
        if p:
            return {"quantidade": p["quantidade"], "motivo": "Usar informe da instituição"}
        return {"quantidade": 0, "motivo": "Confirmar saldo pelo informe"}

    bens = []
    for id in ativos0.keys() | ativos1.keys():
        p = ativos1.get(id) or ativos0[id]
        bens.append({
            **{k: p[k] for k in ("ticker", "nome", "classe_b3", "instituicao", "cnpj", "tipo_rf") if p.get(k)},
            "anterior": situacao(id, ativos0, custos0, anterior is not None),
            "atual": situacao(id, ativos1, custos1, True),
        })
    return sorted(bens, key=lambda p: (p["classe_b3"], p.get("ticker", ""), p["nome"], p["instituicao"]))


def _somar_proventos(proventos):
    totais = defaultdict(lambda: ZERO)
    for p in proventos:
        totais[p["ticker"], p["tipo"]] += Decimal(str(p["valor"]))
    return {k: float(round(total, 2)) for k, total in totais.items()}


def _proventos(docs, anual, referencia):
    ultimo = docs[-1]
    mensais = not ultimo.get("proventos_do_ano")
    fonte = (p for d in docs for p in d["proventos"]) if mensais else ultimo["proventos"]
    totais = _somar_proventos(fonte)
    totais_anuais = _somar_proventos(anual or [])
    saida = []
    for ticker, tipo in sorted(totais.keys() | totais_anuais.keys(), key=lambda k: (k[1], k[0])):
        p = referencia.get(ticker, {})
        item = {"ticker": ticker, "tipo": tipo, "valor": totais.get((ticker, tipo))}
        item.update({k: p[k] for k in ("nome", "classe_b3") if p.get(k)})
        if p.get("cnpj") and p["classe_b3"] in ("Ações Brasil", "FIIs") and tipo in ("Dividendo", "Juros Sobre Capital Próprio", "Rendimento"):
            item["cnpj_ativo"] = p["cnpj"]  # cruzar com o informe: fonte pagadora pode ser outra
        if anual is not None:
            item["anual"] = totais_anuais.get((ticker, tipo))
        saida.append(item)
    return saida


def montar(docs, anuais):
    """Inclui os anos com janeiro a dezembro, usando 31/12 de ambos os anos para os bens."""
    por_ano = defaultdict(list)
    dezembros, referencias, saida = {}, {}, {}
    for d, custos in _estimativas(docs):
        ano, mes = d["mes"].split("-")
        por_ano[ano].append(d)
        for p in d["posicoes"].values():
            if p["id"].startswith("RV:"):
                anterior = referencias.get(p["ticker"], {})
                referencias[p["ticker"]] = {**anterior, **p}
        if mes != "12":
            continue
        ativos = {id: p for id, p in d["posicoes"].items() if p["quantidade"] > EPS or p["valor"] > 0}
        dezembros[ano] = (ativos, custos)
        meses = por_ano.pop(ano)
        if [m["mes"] for m in meses] != [f"{ano}-{i:02d}" for i in range(1, 13)]:
            continue
        anual = None if d.get("proventos_do_ano") else anuais.get(ano)
        saida[ano] = {
            "bens": _bens(dezembros.get(str(int(ano) - 1)), dezembros[ano]),
            "proventos": _proventos(meses, anual, referencias),
            "fonte_proventos": "Anual consolidado" if d.get("proventos_do_ano") else "Relatórios mensais",
            "comparacao_anual": anual is not None,
        }
    return saida
