# -*- coding: utf-8 -*-
"""Testes das regras do pipeline (rodar: python -m unittest discover -s tests)."""
import datetime
import json
import os
import pathlib
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

import duckdb  # noqa: E402

from censo_publico import baixar, emec, igc, pipeline, saida  # noqa: E402
from censo_publico.checksum import comparar, duck_checksum  # noqa: E402


def _html_emec(linhas, total=None):
    def tr(valores, tag="td"):
        return "<tr>" + "".join(f"<{tag}>{v}</{tag}>" for v in valores) + "</tr>\n"
    return ("<html><head><meta charset='utf-8'></head><body>\n"
            "<p>Relatório Processado : 11/12/2026 - 11:49:09</p>\n"
            f"<p>Total de Registro(s) : {len(linhas) if total is None else total}</p>\n<table>\n"
            + tr(emec.COLUNAS, "th") + "".join(tr([ln.get(c, "") for c in emec.COLUNAS]) for ln in linhas)
            + "</table></body></html>\n")


class TestEmecHTML(unittest.TestCase):
    IES_40 = {"Código Mantenedora": "17", "Razão Social": "  ASSOCIAÇÃO   X  ", "CNPJ": "01.234.567/0001-89",
              "Código IES": "40", "Telefone": "8005911306", "Endereço Sede": "RUA A", "IGC": "3,5", "Ano CI": "2019",
              "Data do Ato de Criação da IES": "01/02/2003", "Situação da IES": "Ativa"}
    IES_1542 = {"Código Mantenedora": "18", "Código IES": "1542", "Telefone": "343823.0331",
                "Data do Ato de Criação da IES": "2010-05-06", "Situação da IES": "Ativa"}

    def ler(self, linhas, total=None, modo="excel"):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "emec.xls")
            with open(p, "w", encoding="utf-8") as f:
                f.write(_html_emec(linhas, total))
            return emec.ler(p, modo=modo)

    def test_conversao_como_excel_e_dedup(self):
        dup = dict(self.IES_40, **{"Endereço Sede": "RUA B"})
        df = self.ler([self.IES_40, dup, self.IES_1542])
        self.assertEqual(list(df["Código IES"]), ["40", "1542"])
        meta = df.attrs["emec"]
        self.assertEqual((meta["formato"], meta["total_declarado"], meta["linhas_repetidas_removidas"]), ("html", 3, 1))
        self.assertEqual((meta["codigos_repetidos"], meta["processado_em"]), (["40"], "11/12/2026 11:49:09"))
        a, b = df.iloc[0], df.iloc[1]
        self.assertEqual(a["Razão Social"], "ASSOCIAÇÃO X")
        self.assertEqual(a["CNPJ"], "01.234.567/0001-89")
        self.assertEqual(a["Telefone"], "8.00591e+09")
        self.assertEqual(b["Telefone"], "3.438.230.331")
        self.assertEqual((a["IGC"], a["Ano CI"], a["Endereço Sede"]), ("3.5", "2019", "RUA A"))
        self.assertEqual(a["Data do Ato de Criação da IES"], datetime.date(2003, 2, 1))
        self.assertEqual(b["Data do Ato de Criação da IES"], datetime.date(2010, 5, 6))
        self.assertIsNone(b["Sigla"])

    def test_modo_texto_mantem_o_exibido(self):
        df = self.ler([self.IES_40], modo="texto")
        self.assertEqual((df.iloc[0]["Telefone"], df.iloc[0]["IGC"]), ("8005911306", "3,5"))

    def test_modo_padrao_e_texto(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "emec.xls")
            with open(p, "w", encoding="utf-8") as f:
                f.write(_html_emec([self.IES_40]))
            df = emec.ler(p)
        self.assertEqual((df.attrs["emec"]["modo"], df.iloc[0]["Telefone"]), ("texto", "8005911306"))

    def test_total_declarado_diferente_para(self):
        with self.assertRaises(emec.ErroEmec):
            self.ler([self.IES_40], total=2)

    def test_codigo_repetido_com_outra_diferenca_para(self):
        with self.assertRaises(emec.ErroEmec):
            self.ler([self.IES_40, dict(self.IES_40, Telefone="1133222202")])


class TestIGCAnoNovo(unittest.TestCase):
    ANO = 2099

    def tearDown(self):
        igc.FONTES.pop(self.ANO, None)
        igc.TIPOS_DECLARADOS.pop(self.ANO, None)

    def test_registrar_ano_usa_tipos_de_um_ano_conhecido(self):
        igc.registrar_ano(self.ANO, "IGC_2099.xlsx", ["IGC"], tipos_como=2023)
        self.assertIs(igc.TIPOS_DECLARADOS[self.ANO], igc.TIPOS_DECLARADOS[2023])
        igc.registrar_ano(self.ANO, "IGC_2099.xlsx", ["IGC"])
        with self.assertRaises(igc.ErroIGC):
            igc.registrar_ano(self.ANO, "outro.xlsx", ["IGC"])

    def test_extras_da_config(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "config"))
            p = os.path.join(d, "config", "fontes.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"igc": {"pasta": "raw/igc", "substituir": {},
                                   "extras": {str(self.ANO): {"arquivo": "IGC_2099.xlsx", "abas": ["IGC"]}}}}, f)
            arq = pipeline.Config(p).arquivos_igc([2023, self.ANO])
            self.assertEqual(arq[self.ANO], os.path.join(d, "raw", "igc", "IGC_2099.xlsx"))
            self.assertIn(2023, arq)


class TestIGC(unittest.TestCase):
    def test_g17_arredonda_empate_para_cima(self):
        self.assertEqual(igc._g17(0.786212921142578125), "0.78621292114257813")
        self.assertEqual("%.17g" % 0.786212921142578125, "0.78621292114257812")

    def test_g17_igual_ao_printf_fora_de_empates(self):
        for v in (0.78, 0.246, 3.0394949913024902, 1e-05, 123.0, 2.5e20):
            self.assertEqual(igc._g17(v), "%.17g" % v, v)

    def test_tipos_do_excel(self):
        self.assertEqual(igc._como_tipo("-", igc.R), 0.0)
        self.assertIsNone(igc._como_tipo("NA", igc.R))
        self.assertIsNone(igc._como_tipo("Sub judice", igc.R))
        self.assertIsNone(igc._como_tipo("SC", igc.I))
        self.assertEqual(igc._como_tipo(" UNIVERSIDADE X  ", igc.S), " UNIVERSIDADE X")
        self.assertEqual(igc._como_tipo(0.793355, igc.S), "0.793355")
        self.assertEqual(igc._como_tipo(4, igc.S), "4")

    def test_uniao_de_tipos(self):
        self.assertEqual(igc._na_uniao(0.78, igc.R, igc.S), "0.78000000000000003")
        self.assertEqual(igc._na_uniao(2022, igc.I, igc.S), "2022")


class TestTSV(unittest.TestCase):
    def test_ida_e_volta_com_escapes(self):
        con = duckdb.connect()
        con.execute("CREATE TABLE t (a VARCHAR, b BIGINT, c DOUBLE, d DATE)")
        con.execute("INSERT INTO t VALUES ('x' || chr(9) || 'y', 1, 0.0, DATE '2020-01-02'), "
                    "('linha' || chr(10) || 'nova' || chr(13), NULL, 2.5, NULL), "
                    "('barra \\ fim \\N', -3, NULL, NULL), (NULL, 0, 1e-05, NULL), ('', 7, 3.0394949913024902, NULL)")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.tsv.gz")
            self.assertEqual(saida.escrever_tsv(con, "t", ["a", "b", "c", "d"], "TRUE", p), 5)
            self.assertEqual(saida.verificar_tsv(con, p, "t", "TRUE"), {})

    def test_verificacao_detecta_alteracao(self):
        con = duckdb.connect()
        con.execute("CREATE TABLE t AS SELECT 'abc' AS a, 1::BIGINT AS b")
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.tsv")
            saida.escrever_tsv(con, "t", ["a", "b"], "TRUE", p)
            with open(p, "a", encoding="utf-8") as f:
                f.write("abd\t1\n")
            self.assertTrue(saida.verificar_tsv(con, p, "t", "TRUE"))


class TestChecksum(unittest.TestCase):
    def test_double_inteiro_como_mysql(self):
        con = duckdb.connect()
        con.execute("CREATE TABLE a AS SELECT 0.0::DOUBLE AS x UNION ALL SELECT 2.5")
        con.execute("CREATE TABLE b AS SELECT '0' AS x UNION ALL SELECT '2.5'")
        _, div = comparar(duck_checksum(con, "b", ["x"], "TRUE"), duck_checksum(con, "a", ["x"], "TRUE"))
        self.assertEqual(div, {})


class TestManifesto(unittest.TestCase):
    def test_execucao_parcial_preserva_outros_anos(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "manifesto.json")
            base = {"saidas": [{"tabela": "cursos", "ano": "2024", "linhas": 1}], "fontes": [{"ano": 2024, "membro": "x"}]}
            primeiro = pipeline.mesclar_manifesto(p, base)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(primeiro, f)
            novo = {"saidas": [{"tabela": "cursos", "ano": "2025", "linhas": 2}], "fontes": [{"ano": 2025, "membro": "y"}]}
            m = pipeline.mesclar_manifesto(p, novo)
            self.assertEqual([s["ano"] for s in m["saidas"]], ["2024", "2025"])
            self.assertEqual(len(m["fontes"]), 2)
            self.assertEqual(len(m["execucoes"]), 2)


class TestBaixar(unittest.TestCase):
    def _fonte(self, d, conteudo):
        p = os.path.join(d, "origem.bin")
        with open(p, "wb") as f:
            f.write(conteudo)
        return pathlib.Path(p).as_uri()

    def test_baixa_confere_e_depois_so_verifica(self):
        with tempfile.TemporaryDirectory() as d:
            url = self._fonte(d, b"abc")
            ln = {"arquivo": "igc/x.xlsx", "url": url, "bytes": "3", "sha256": baixar.sha256(os.path.join(d, "origem.bin"))}
            raw = os.path.join(d, "raw")
            self.assertEqual(baixar.processar(raw, [ln], log=lambda m: None), [])
            with open(os.path.join(raw, "igc", "x.xlsx"), "rb") as f:
                self.assertEqual(f.read(), b"abc")
            self.assertEqual(baixar.processar(raw, [ln], verificar_apenas=True, log=lambda m: None), [])

    def test_fonte_republicada_nao_substitui(self):
        with tempfile.TemporaryDirectory() as d:
            url = self._fonte(d, b"abcd")
            ln = {"arquivo": "igc/x.xlsx", "url": url, "bytes": "3", "sha256": "0" * 64}
            raw = os.path.join(d, "raw")
            erros = baixar.processar(raw, [ln], log=lambda m: None)
            self.assertEqual(len(erros), 1)
            self.assertFalse(os.path.exists(os.path.join(raw, "igc", "x.xlsx")))
            self.assertTrue(os.path.exists(os.path.join(raw, "igc", "x.xlsx.novo")))
            manual = dict(ln, url="")
            self.assertIn("manual", baixar.processar(raw, [manual], log=lambda m: None)[0])


if __name__ == "__main__":
    unittest.main()
