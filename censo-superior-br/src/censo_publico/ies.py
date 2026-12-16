# -*- coding: utf-8 -*-
"""Tabela `ies`: Censo da Educação Superior (INEP) de todos os anos mais o cadastro do e-MEC.

Passos: união dos anos por nome de coluna; rótulos de TP_CATEGORIA_ADMINISTRATIVA e TP_ORGANIZACAO_ACADEMICA;
FULL OUTER JOIN e-MEC x Censo em Código IES = CO_IES com COALESCE (e-MEC primeiro); UPPER nos nomes;
renomeações; classificacao = RANK() ORDER BY NU_ANO_CENSO DESC (nulos por último).
"""
from . import io_inep
from .schema import IES_COLS_CENSO, IES_COLS_PUBLICO, ies_tipo

# Colunas do Censo usadas antes do join (inclui as que só servem ao join).
CENSO_PRE_JOIN = ["SG_UF_IES", "NO_MUNICIPIO_IES", "TP_ORGANIZACAO_ACADEMICA", "TP_CATEGORIA_ADMINISTRATIVA",
                  "NO_MANTENEDORA", "CO_MANTENEDORA", "CO_IES", "NO_IES", "SG_IES"]
CENSO_COLS = IES_COLS_CENSO + CENSO_PRE_JOIN

REMAP_CATEGORIA = {
    "1": "Pública Federal", "2": "Pública Estadual", "3": "Pública Municipal",
    "4": "Privada com fins lucrativos", "5": "Privada sem fins lucrativos",
    "6": "Privada - Particular em sentido estrito", "7": "Especial",
    "8": "Privada comunitária", "9": "Privada confessional",
}
REMAP_ORGANIZACAO = {
    "1": "Universidade", "2": "Centro Universitário", "3": "Faculdade",
    "4": "Instituto Federal de Educação, Ciência e Tecnologia", "5": "Centro Federal de Educação Tecnológica",
}
# 2025: descontinuadas pelo INEP — ficam NULL.
DESCONTINUADAS_2025 = {"NO_MESORREGIAO_IES", "CO_MESORREGIAO_IES", "NO_MICRORREGIAO_IES",
                       "CO_MICRORREGIAO_IES", "IN_ACESSO_OUTRAS_BASES"}


def _sql_case(col, mapa):
    whens = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in mapa.items())
    return f"CASE {col} {whens} ELSE {col} END"


def censo_ate_2024(con, ano, csv_path):
    """Layout 2013-2024: um CSV de IES por ano."""
    view = f"src_ies_{ano}"
    cols = set(io_inep.ler_csv(con, csv_path, view))
    sel = []
    for c in CENSO_COLS:
        if c not in cols:
            sel.append(f"CAST(NULL AS {'BIGINT' if c.startswith('QT_') else 'VARCHAR'}) AS \"{c}\"")
        elif c.startswith("QT_"):
            sel.append(f"{io_inep.num_ate_2024(io_inep.q(c))} AS \"{c}\"")
        else:
            sel.append(f"{io_inep.texto(io_inep.q(c))} AS \"{c}\"")
    falhas = io_inep.checar_numericos(con, view, [c for c in CENSO_COLS if c.startswith("QT_") and c in cols],
                                      io_inep.num_ate_2024)
    if falhas:
        raise io_inep.ErroFonte(f"IES {ano}: valores não numéricos em {falhas}")
    con.execute(f"CREATE OR REPLACE TABLE ies_censo_{ano} AS SELECT {', '.join(sel)} FROM {view}")
    _checar_ano(con, ano)


def censo_2025(con, ano, csv_ies, csv_docente):
    """Layout 2025+: tabela_ies + tabela_docente nível IES."""
    v_ies, v_doc = f"src_ies_{ano}", f"src_doc_{ano}"
    cols_ies = set(io_inep.ler_csv(con, csv_ies, v_ies))
    cols_doc = set(io_inep.ler_csv(con, csv_docente, v_doc))
    sel = []
    for c in CENSO_COLS:
        if c in DESCONTINUADAS_2025:
            sel.append(f"CAST(NULL AS VARCHAR) AS \"{c}\"")
        elif c == "QT_DOC_EXE":
            sel.append(f"{io_inep.num_2025(io_inep.q('QT_DOC_TOTAL', 'd'))} AS \"{c}\"")
        elif c.startswith("QT_DOC"):
            if c not in cols_doc:
                raise io_inep.ErroFonte(f"{ano}: coluna {c} ausente na tabela_docente")
            sel.append(f"{io_inep.num_2025(io_inep.q(c, 'd'))} AS \"{c}\"")
        elif c not in cols_ies:
            raise io_inep.ErroFonte(f"{ano}: coluna {c} ausente na tabela_ies")
        elif c.startswith("QT_"):
            sel.append(f"{io_inep.num_2025(io_inep.q(c, 'i'))} AS \"{c}\"")
        else:
            sel.append(f"{io_inep.texto(io_inep.q(c, 'i'))} AS \"{c}\"")
    falhas = io_inep.checar_numericos(con, v_ies, [c for c in CENSO_COLS if c.startswith("QT_") and not c.startswith("QT_DOC")],
                                      io_inep.num_2025)
    falhas.update(io_inep.checar_numericos(con, f"(SELECT * FROM {v_doc} WHERE TP_NIVEL_AGREGACAO='1')",
                                           [c for c in CENSO_COLS if c.startswith("QT_DOC") and c != "QT_DOC_EXE"],
                                           io_inep.num_2025))
    if falhas:
        raise io_inep.ErroFonte(f"IES {ano}: valores não numéricos em {falhas}")
    con.execute(
        f"CREATE OR REPLACE TABLE ies_censo_{ano} AS SELECT {', '.join(sel)} FROM {v_ies} i "
        f"LEFT JOIN (SELECT * FROM {v_doc} WHERE TP_NIVEL_AGREGACAO = '1') d ON d.CO_IES = i.CO_IES"
    )
    sem_doc = con.execute(
        f"SELECT COUNT(*) FROM {v_ies} i WHERE i.CO_IES NOT IN (SELECT CO_IES FROM {v_doc} WHERE TP_NIVEL_AGREGACAO='1')"
    ).fetchone()[0]
    dup_doc = con.execute(
        f"SELECT COUNT(*) - COUNT(DISTINCT CO_IES) FROM {v_doc} WHERE TP_NIVEL_AGREGACAO='1'").fetchone()[0]
    if sem_doc or dup_doc:
        raise io_inep.ErroFonte(f"{ano}: IES sem docente nível 1 = {sem_doc}; duplicadas = {dup_doc}")
    _checar_ano(con, ano)


def _checar_ano(con, ano):
    n, n_ies, anos = con.execute(
        f"SELECT COUNT(*), COUNT(DISTINCT CO_IES), LIST(DISTINCT NU_ANO_CENSO) FROM ies_censo_{ano}").fetchone()
    if n != n_ies or anos != [str(ano)]:
        raise io_inep.ErroFonte(f"IES {ano}: linhas={n}, IES distintas={n_ies}, anos={anos}")


def montar(con, anos, emec_df):
    """União dos anos + FULL JOIN e-MEC. Cria a tabela ies_publico (colunas IES_COLS_PUBLICO)."""
    uniao = " UNION ALL ".join(f"SELECT * FROM ies_censo_{a}" for a in sorted(anos))
    con.execute(f"CREATE OR REPLACE TABLE ies_uniao AS {uniao}")
    con.register("emec_df", emec_df)
    con.execute("CREATE OR REPLACE TABLE emec AS SELECT * FROM emec_df")
    con.unregister("emec_df")

    cat = _sql_case("c.TP_CATEGORIA_ADMINISTRATIVA", REMAP_CATEGORIA)
    org = _sql_case("c.TP_ORGANIZACAO_ACADEMICA", REMAP_ORGANIZACAO)
    expr = {
        "Situacao_IES": "upper(e.\"Situação da IES\")",
        "Cod_IES": "COALESCE(e.\"Código IES\", c.CO_IES)",
        "Nome_IES": "upper(COALESCE(e.\"Instituição(IES)\", c.NO_IES))",
        "CNPJ": "e.CNPJ",
        "Cod_Mantenodora": "COALESCE(e.\"Código Mantenedora\", c.CO_MANTENEDORA)",
        "Razao_Social": "upper(COALESCE(e.\"Razão Social\", c.NO_MANTENEDORA))",
        "Sigla_IES": "upper(COALESCE(e.Sigla, c.SG_IES))",
        "Data_Criacao_IES": "e.\"Data do Ato de Criação da IES\"",
        "Tipo_Credenciamento": "upper(e.\"Tipo de Credenciamento\")",
        "Categoria": "upper(e.Categoria)",
        "Cat_Administrativa": f"upper(COALESCE(e.\"Categoria Administrativa\", {cat}))",
        "Natureza_Jurídica": "upper(e.\"Natureza Jurídica\")",
        "Organizacao_Academica": f"upper(COALESCE(e.\"Organização Acadêmica\", {org}))",
        "Telefone": "e.Telefone",
        "Sitio": "e.Sitio",
        "e-Mail": "e.\"e-Mail\"",
        "Representante_Legal": "e.\"Representante Legal\"",
        "Reitor/Dirigente Principal": "e.\"Reitor/Dirigente Principal\"",
        "Sinalizacoes_Vigentes": "upper(e.\"Sinalizações Vigentes\")",
        "CI": "e.CI", "Ano CI": "e.\"Ano CI\"", "CI-EaD": "e.\"CI-EaD\"", "Ano CI-EaD": "e.\"Ano CI-EaD\"",
        "IGC": "e.IGC", "Ano IGC": "e.\"Ano IGC\"",
        "classificacao": "RANK() OVER (ORDER BY c.NU_ANO_CENSO DESC NULLS LAST)",
        "Municipio": "upper(COALESCE(e.\"Município\", c.NO_MUNICIPIO_IES))",
        "SG_UF": "COALESCE(e.UF, c.SG_UF_IES)",
        "NO_BAIRRO_IES": "upper(c.NO_BAIRRO_IES)",
        "DS_COMPLEMENTO_ENDERECO_IES": "upper(c.DS_COMPLEMENTO_ENDERECO_IES)",
    }
    sel = []
    for col in IES_COLS_PUBLICO:
        e = expr.get(col, f"c.\"{col}\"")
        sel.append(f"CAST({e} AS {ies_tipo(col)}) AS \"{col}\"")
    con.execute(
        "CREATE OR REPLACE TABLE ies_publico AS SELECT " + ", ".join(sel) +
        " FROM emec e FULL OUTER JOIN ies_uniao c ON e.\"Código IES\" = c.CO_IES"
    )
    dup = con.execute(
        "SELECT COUNT(*) FROM (SELECT Cod_IES, NU_ANO_CENSO FROM ies_publico GROUP BY ALL HAVING COUNT(*) > 1)"
    ).fetchone()[0]
    if dup:
        raise io_inep.ErroFonte(f"ies_publico: {dup} chaves (Cod_IES, NU_ANO_CENSO) duplicadas")
    return con.execute("SELECT COUNT(*) FROM ies_publico").fetchone()[0]
