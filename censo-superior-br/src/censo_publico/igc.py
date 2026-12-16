# -*- coding: utf-8 -*-
"""IGC (Índice Geral de Cursos, INEP): tabela `igc` a partir das planilhas públicas.

Regras (cada ano declara 17 campos com nome e tipo; ver TIPOS_DECLARADOS):
  - união de linhas por nome de campo; o tipo final de cada campo é o da união (real ou inteiro com texto
    vira texto: real -> '%.17g' com arredondamento de metade para cima, inteiro -> str);
  - célula numérica num campo de texto vira texto como no e-MEC (inteiro int32 -> str; demais -> '%g');
  - texto lido do Excel tem o fim aparado; em campo numérico, texto não numérico vira NULL e '-' vira 0;
  - Ano nulo -> 2017 (o arquivo 2017 não traz Ano); não houve IGC 2020: o arquivo/aba de 2019 é lido de novo
    e rotulado 2020 (para não gerar 2020, tire o ano de anos.igc na config);
  - exclui a linha de nota de rodapé do IGC 2021 (texto em Ano);
  - remove Organização Acadêmica, Categoria Administrativa, Sigla da UF e (Observação);
  - a coluna 'observacao' existe na saída e fica NULL.

Em 2013-2016 os arquivos do INEP trazem três abas (Universidades/Centros/Faculdades): a base do ano é a união
das três. Os nomes de coluna variam entre os anos e são mapeados por ALIASES; os cabeçalhos são aparados.
"""
import os
from decimal import ROUND_HALF_UP, Decimal

import openpyxl

from .schema import IGC_COLS, igc_tipo

CANONICOS = [
    "Ano", "Código da IES", "Nome da IES", "Sigla da IES", "Organização Acadêmica", "Categoria Administrativa",
    "Sigla da UF", "Nº de Cursos com CPC no triênio", "Alfa (Proporção de Graduação)",
    "Conceito Médio de Graduação", "Beta (Proporção de Mestrado - Equivalente)", "Conceito Médio de Mestrado",
    "Gama (Proporção de Doutorandos – Equivalente)", "Conceito Médio do doutorado", "IGC (Contínuo)",
    "IGC (Faixa)", "(Observação)",
]
SAIDA = {
    "Ano": "ano_igc", "Código da IES": "cod_ies", "Nome da IES": "nome_ies", "Sigla da IES": "sg_ies",
    "Nº de Cursos com CPC no triênio": "num_cursos_cpc_trienio",
    "Alfa (Proporção de Graduação)": "alfa_proporção_graduacao", "Conceito Médio de Graduação": "conceito_graduacao",
    "Beta (Proporção de Mestrado - Equivalente)": "beta_proporção_mestrandos_equivalente",
    "Conceito Médio de Mestrado": "conceito_mestrado",
    "Gama (Proporção de Doutorandos – Equivalente)": "gama_proporção_doutorandos_equivalente",
    "Conceito Médio do doutorado": "conceito_doutorado", "IGC (Contínuo)": "igc_continuo",
    "IGC (Faixa)": "igc_faixa",
}
# Nomes publicados pelo INEP (minúsculo, aparado, sem '*') -> nome canônico.
ALIASES = {
    "ano": "Ano", "nu_ano": "Ano",
    "código da ies": "Código da IES", "cód.ies": "Código da IES", "co_ies": "Código da IES",
    "nome da ies": "Nome da IES", "no_ies": "Nome da IES",
    "sigla da ies": "Sigla da IES", "sg_ies": "Sigla da IES",
    "organização acadêmica": "Organização Acadêmica", "org. acadêmica": "Organização Acadêmica",
    "no_orgacad": "Organização Acadêmica",
    "categoria administrativa": "Categoria Administrativa", "categ. administrativa": "Categoria Administrativa",
    "no_categad": "Categoria Administrativa",
    "sigla da uf": "Sigla da UF", "uf da ies": "Sigla da UF", "sg_uf": "Sigla da UF",
    "nº de cursos com cpc no triênio": "Nº de Cursos com CPC no triênio",
    "nr. de cursos com cpc no triênio": "Nº de Cursos com CPC no triênio",
    "n_cursos_cpc": "Nº de Cursos com CPC no triênio",
    "alfa (proporção de graduação)": "Alfa (Proporção de Graduação)",
    "alfa(proporção de graduandos)": "Alfa (Proporção de Graduação)",
    "alfa (proporção de graduandos)": "Alfa (Proporção de Graduação)", "alfa": "Alfa (Proporção de Graduação)",
    "conceito médio de graduação": "Conceito Médio de Graduação",
    "conceito médio da graduação": "Conceito Médio de Graduação", "g_ies": "Conceito Médio de Graduação",
    "beta (proporção de mestrado - equivalente)": "Beta (Proporção de Mestrado - Equivalente)",
    "beta(proporção de mestrandos - equivalente)": "Beta (Proporção de Mestrado - Equivalente)",
    "beta (proporção de mestrandos - equivalente)": "Beta (Proporção de Mestrado - Equivalente)",
    "beta": "Beta (Proporção de Mestrado - Equivalente)",
    "conceito médio de mestrado": "Conceito Médio de Mestrado",
    "conceito médio do mestrado": "Conceito Médio de Mestrado", "m": "Conceito Médio de Mestrado",
    "gama (proporção de doutorandos – equivalente)": "Gama (Proporção de Doutorandos – Equivalente)",
    "gama(proporção de doutorandos - equivalente)": "Gama (Proporção de Doutorandos – Equivalente)",
    "gama (proporção de doutorandos - equivalente)": "Gama (Proporção de Doutorandos – Equivalente)",
    "gama": "Gama (Proporção de Doutorandos – Equivalente)",
    "conceito médio do doutorado": "Conceito Médio do doutorado", "d": "Conceito Médio do doutorado",
    "igc (contínuo)": "IGC (Contínuo)", "igc": "IGC (Contínuo)",
    "igc (faixa)": "IGC (Faixa)", "fx_igc": "IGC (Faixa)",
    "(observação)": "(Observação)", "observação": "(Observação)", "tx_obs": "(Observação)",
    "tx_obs (observação)": "(Observação)", "obs:": "(Observação)", "obs": "(Observação)",
}
# Colunas publicadas que não entram na saída.
IGNORADAS = {"nr. de cursos avaliados no triênio", "entidade beneficiente de assistência social (cebas)"}

S, R, I = "string", "real", "integer"
_PADRAO = {c: S for c in CANONICOS}
_PADRAO.update({"Nº de Cursos com CPC no triênio": I, "Alfa (Proporção de Graduação)": R,
                "Conceito Médio de Graduação": R, "Beta (Proporção de Mestrado - Equivalente)": R,
                "Conceito Médio de Mestrado": R, "Gama (Proporção de Doutorandos – Equivalente)": R,
                "Conceito Médio do doutorado": R, "IGC (Contínuo)": R})
_2019 = dict(_PADRAO, **{"Alfa (Proporção de Graduação)": S, "Beta (Proporção de Mestrado - Equivalente)": S,
                         "Conceito Médio de Mestrado": S, "Gama (Proporção de Doutorandos – Equivalente)": S,
                         "Conceito Médio do doutorado": S})
# Tipo declarado de cada campo, por ano (define a conversão das células e o tipo da união).
TIPOS_DECLARADOS = {
    2013: _PADRAO, 2014: _PADRAO, 2015: _PADRAO, 2016: _PADRAO,
    2017: dict(_PADRAO, **{"IGC (Faixa)": I}),
    2018: _PADRAO, 2019: _2019, 2020: _2019,
    2021: dict(_PADRAO, **{"IGC (Faixa)": I}),
    2022: dict(_PADRAO, **{"Ano": I, "Código da IES": I, "(Observação)": I}),
    2023: _PADRAO,
}
# Arquivos e abas do INEP por ano (2013-2016: a base do ano é a união das três abas).
ABAS_TODOS = ["Universidades e Ifet", "Centros Univ e Cefet", "Faculdades"]
FONTES = {
    2013: ("igc_2013_09022015.xlsx", ABAS_TODOS),
    2014: ("igc_2014.xlsx", ABAS_TODOS),
    2015: ("igc_2015_portal_04_12_2017.xlsx", ABAS_TODOS),
    2016: ("resultado_igc_2016_11042018.xlsx", ABAS_TODOS),
    2017: ("resultado_igc_2017.xlsx", ["Portal igc_2017"]),
    2018: ("portal_IGC_edicao2018.xlsx", ["IGC"]),
    2019: ("IGC_2019.xlsx", ["IGC_2019"]),
    2020: ("IGC_2019.xlsx", ["IGC_2019"]),
    2021: ("IGC_2021.xlsx", ["IGC_2021"]),
    2022: ("igc_2022.xlsx", ["IGC"]),
    2023: ("IGC_2023.xlsx", ["IGC"]),
}
REMAP_ANO = {2017: (None, "2017"), 2020: ("2019", "2020")}
NOTA_RODAPE_2021 = ("* Nome, sigla, Organização Acadêmica, Categoria Administrativa e código e-MEC da IES são "
                    "divulgados cosniderando o status de cada dado no momento da isncrição no Enade.")
# Tipo final de cada campo após a união de todos os anos.
TIPO_UNIAO = {}
for _c in CANONICOS:
    _ts = {TIPOS_DECLARADOS[a][_c] for a in TIPOS_DECLARADOS}
    TIPO_UNIAO[_c] = S if S in _ts else (R if R in _ts else I)


class ErroIGC(Exception):
    pass


def registrar_ano(ano, arquivo, abas, tipos_como=2023):
    """Inclui um ano novo de IGC com o layout de tipos de um ano conhecido.

    Use quando o INEP publicar um ano novo (ex.: 2024): config igc.extras = {"2024": {"arquivo": "IGC_2024.xlsx",
    "abas": ["IGC"], "tipos_como": 2023}}. Cabeçalhos desconhecidos fazem o processo parar (_canonico)."""
    if ano in FONTES and FONTES[ano] != (arquivo, list(abas)):
        raise ErroIGC(f"IGC {ano} já definido como {FONTES[ano]}")
    FONTES[ano] = (arquivo, list(abas))
    TIPOS_DECLARADOS[ano] = TIPOS_DECLARADOS[tipos_como]


def _canonico(h):
    k = str(h).strip().rstrip("*").strip().lower()
    if k in IGNORADAS:
        return None
    if k not in ALIASES:
        raise ErroIGC(f"cabeçalho do IGC não mapeado: {h!r}")
    return ALIASES[k]


def _aba(wb, nome):
    for n in wb.sheetnames:
        if n.strip().lower() == nome.strip().lower():
            return wb[n]
    raise ErroIGC(f"aba {nome!r} não encontrada; abas: {wb.sheetnames}")


def _como_tipo(v, tipo):
    """Valor da célula no tipo declarado do campo.

    Regras (todas as ocorrências nas fontes 2013-2023):
      - texto: o fim é aparado (36 de 36 células com espaço final aparecem aparadas; os espaços iniciais
        são preservados);
      - texto em campo numérico: 'NA', 'Sub judice' e vazio viram NULL; só o sinal ('-') vira 0 (2 de 2).
    """
    if v is None or (isinstance(v, str) and v.strip() == ""):
        return None
    if tipo == S:
        if isinstance(v, bool):
            return str(v)
        if isinstance(v, (int, float)):
            if float(v).is_integer() and -2**31 <= int(v) < 2**31:
                return str(int(v))
            return "%g" % v
        return str(v).rstrip(" ")
    if isinstance(v, str):
        t = v.strip()
        if t in ("-", "+"):
            v = 0.0
        else:
            try:
                v = float(t.replace(",", "."))
            except ValueError:
                return None
    if tipo == I:
        return int(v) if float(v).is_integer() else None
    return float(v)


def _g17(v):
    """'%.17g' com arredondamento de metade para cima sobre o valor decimal exato do double
    (ex.: 0.786212921142578125 -> '0.78621292114257813'; o '%.17g' do Python daria ...812)."""
    if v == 0:
        return "0"
    d = Decimal(v)
    exp = d.adjusted()
    q = d.quantize(Decimal(1).scaleb(exp - 16), rounding=ROUND_HALF_UP)
    if q.adjusted() != exp:
        exp = q.adjusted()
        q = d.quantize(Decimal(1).scaleb(exp - 16), rounding=ROUND_HALF_UP)
    if -4 <= exp < 17:
        s = format(q, "f")
        return s.rstrip("0").rstrip(".") if "." in s else s
    m = format(q.scaleb(-exp), "f")
    m = m.rstrip("0").rstrip(".") if "." in m else m
    return f"{m}e{'-' if exp < 0 else '+'}{abs(exp):02d}"


def _na_uniao(v, tipo_origem, tipo_final):
    if v is None or tipo_origem == tipo_final:
        return v
    if tipo_final == S:
        return str(v) if tipo_origem == I else _g17(v)
    if tipo_final == R:
        return float(v)
    return v


def arquivos_padrao(pasta, anos=None):
    """Caminho do arquivo de cada ano dentro de `pasta`, com os nomes publicados pelo INEP."""
    return {a: os.path.join(pasta, FONTES[a][0]) for a in sorted(anos or FONTES)}


def ler_ano(caminho_xlsx, ano):
    _, abas = FONTES[ano]
    tipos = TIPOS_DECLARADOS[ano]
    wb = openpyxl.load_workbook(caminho_xlsx, read_only=True, data_only=True)
    linhas = []
    for nome in abas:
        it = _aba(wb, nome).iter_rows(values_only=True)
        cab = [_canonico(h) if h is not None else None for h in next(it)]
        for r in it:
            if all(v is None or (isinstance(v, str) and v.strip() == "") for v in r):
                continue
            d = {c: None for c in CANONICOS}
            for c, v in zip(cab, r):
                if c is not None:
                    d[c] = _como_tipo(v, tipos[c])
            linhas.append(d)
    wb.close()
    saida = []
    for d in linhas:
        if ano == 2021 and d["Ano"] == NOTA_RODAPE_2021:
            continue
        for c in CANONICOS:
            d[c] = _na_uniao(d[c], tipos[c], TIPO_UNIAO[c])
        if ano in REMAP_ANO:
            de, para = REMAP_ANO[ano]
            if d["Ano"] == de:
                d["Ano"] = para
        if d["Ano"] is None or not str(d["Ano"]).isdigit():
            raise ErroIGC(f"IGC {ano}: linha com Ano inválido {d['Ano']!r}")
        if str(d["Ano"]) != str(ano):
            raise ErroIGC(f"IGC {ano}: arquivo traz Ano {d['Ano']!r} (arquivo ou aba errados?)")
        saida.append(d)
    return saida


def montar(con, arquivos):
    """Cria a tabela 'igc' no DuckDB no layout de saída (14 colunas). `arquivos` = {ano: caminho do xlsx}."""
    import pandas as pd
    regs = []
    for ano in sorted(arquivos):
        regs.extend(ler_ano(arquivos[ano], ano))
    df = pd.DataFrame([{SAIDA[c]: d[c] for c in SAIDA} for d in regs])
    df["observacao"] = None
    for c in IGC_COLS:
        df[c] = df[c].astype("object")
    con.register("igc_df", df)
    sel = ", ".join(f"CAST(\"{c}\" AS {igc_tipo(c)}) AS \"{c}\"" for c in IGC_COLS)
    con.execute(f"CREATE OR REPLACE TABLE igc AS SELECT {sel} FROM igc_df")
    con.unregister("igc_df")
    return con.execute("SELECT ano_igc, COUNT(*) FROM igc GROUP BY 1 ORDER BY 1").fetchall()
