"""Projeção anual sobre ativos e negociações da carteira fictícia."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import exemplo
import gerar
import ir


class ImpostoDeRenda(unittest.TestCase):
    ticker, nome, *_ = next(p for p in exemplo.LISTADOS["Posição - Ações"] if p[0] == exemplo.NEGOCIACOES[0][2])

    def doc(self, mes, qtd=0, compra=0, venda=0, preco=10, proventos=(), anual=False):
        posicoes = gerar.agrupar_rv([{
            "id": f"RV:{self.ticker}:{exemplo.CORRETORA}", "ticker": self.ticker, "nome": self.nome,
            "classe_b3": "Ações Brasil", "instituicao": exemplo.CORRETORA, "quantidade": qtd, "valor": qtd * 99,
        }]) if qtd else {}
        negociacoes = [{"ticker": self.ticker, "qtd_compra": compra, "qtd_venda": venda, "pm_compra": preco}] if compra or venda else []
        return {"mes": mes, "posicoes": posicoes, "negociacoes": negociacoes,
                "proventos": list(proventos), "proventos_do_ano": anual}

    def provento(self, valor):
        return {"ticker": self.ticker, "tipo": "Dividendo", "valor": valor}

    def test_ano_completo_fecha_pelo_custo_e_compara_anual_sem_somar_duas_vezes(self):
        docs = [self.doc("2024-12"), self.doc("2025-01", 10, compra=10, proventos=[self.provento(12)]),
                self.doc("2025-02", 15, compra=5, preco=20), self.doc("2025-03", 12, venda=3)]
        docs += [self.doc(f"2025-{m:02d}", 12) for m in range(4, 13)]
        docs += [self.doc("2026-01", 12)]
        anos = ir.montar(docs, {"2025": [self.provento(13)]})
        self.assertEqual(list(anos), ["2025"])
        bem, = anos["2025"]["bens"]
        self.assertEqual(bem["anterior"], {"quantidade": 0, "custo": 0})
        self.assertEqual(bem["atual"], {"quantidade": 12, "custo": 160, "pm": 13.3333})
        prov, = anos["2025"]["proventos"]
        self.assertEqual((prov["valor"], prov["anual"]), (12, 13))

    def test_liquidacao_no_mes_seguinte_e_compra_e_venda_sem_ordem(self):
        docs = [self.doc("2025-01"), self.doc("2025-02", compra=10), self.doc("2025-03", 10),
                self.doc("2025-04", 12, compra=4, venda=2)]
        custos = [c.get(self.ticker, {}) for _, c in ir._estimativas(docs)]
        self.assertIn("difere", custos[1]["motivo"])
        self.assertEqual(custos[2]["custo"], 100)
        self.assertIn("sem ordem", custos[3]["motivo"])

    def test_historico_inicial_e_amortizacao_exigem_conferencia(self):
        docs = [self.doc("2025-01", 10), self.doc("2025-02", venda=10), self.doc("2025-03", 5, compra=5),
                self.doc("2025-04", 5, proventos=[{**self.provento(1), "tipo": "Amortização"}])]
        custos = [c[self.ticker] for _, c in ir._estimativas(docs)]
        self.assertIn("Histórico inicial", custos[0]["motivo"])
        self.assertEqual(custos[1]["custo"], 0)
        self.assertEqual(custos[2]["custo"], 50)
        self.assertIn("Evento", custos[3]["motivo"])

    def test_dezembro_anual_substitui_proventos_mensais(self):
        docs = [self.doc("2025-01", proventos=[self.provento(2)])]
        docs += [self.doc(f"2025-{m:02d}") for m in range(2, 12)]
        docs += [self.doc("2025-12", proventos=[self.provento(8)], anual=True)]
        ano = ir.montar(docs, {})["2025"]
        self.assertEqual(ano["fonte_proventos"], "Anual consolidado")
        self.assertEqual(ano["proventos"][0]["valor"], 8)
        self.assertEqual(ir.montar(docs[1:], {}), {})
