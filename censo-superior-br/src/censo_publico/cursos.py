# -*- coding: utf-8 -*-
"""Tabela `cursos`: layout até 2024 (CSV CADASTRO_CURSOS) e o mesmo grão reconstruído no layout 2025+.

Layout até 2024: as 8 colunas derivadas (presencial e EAD; ver schema.CURSOS_DERIVADAS e CURSOS_EAD) e UPPER em
NO_CURSO e NO_CINE_ROTULO; colunas do arquivo que não estão no layout de saída são descartadas e as ausentes no
arquivo ficam NULL.

Layout 2025+: o grão curso x município com TP_DIMENSAO 1-4 é reconstruído a partir de
tabela_curso e tabela_aluno (TP_NIVEL_AGREGACAO 2 = curso; 3 = local de oferta):
  1 = presencial, uma linha por curso (cadastro, vagas e inscritos da tabela_curso; alunos do nível 2);
  2 = EAD/semipresencial por curso x município do local de oferta no Brasil (nível 3 agregado; QT_CURSO,
      vagas e inscritos = 0, como em 2024);
  3 = EAD/semipresencial nível Brasil (QT_CURSO, vagas e inscritos da tabela_curso; alunos = 0);
  4 = EAD/semipresencial no exterior (nível 3 com IN_LO_EXTERIOR = 1, por curso; QT_CURSO, vagas e inscritos = 0).
Regras: presencial = diurno + integral + noturno; semipresencial mantém o código 3 e *_EAD = total - presencial
(colunas EAD diretas = só EAD); ponto de milhar removido e '-' (supressão) = NULL; renomeações e somas do layout
novo em DO_CURSO e RENOMES_ALUNO; variáveis sem fonte no layout novo = NULL.
"""
from . import io_inep
from .schema import CURSOS_COLS, CURSOS_DERIVADAS, CURSOS_EAD, cursos_tipo

TEXTO_UPPER = {"NO_CURSO", "NO_CINE_ROTULO"}
DERIVADAS = {d[0] for d in CURSOS_DERIVADAS} | {d[0] for d in CURSOS_EAD}


def _cast_final(expr, col):
    return f"CAST({expr} AS {cursos_tipo(col)}) AS \"{col}\""


def layout_ate_2024(con, ano, csv_path, corrigir_co_cine_rotulo_2020=True):
    """Layout até 2024. Em 2020 o INEP publicou CO_CINE_ROTULO como CO_CINE_ROTULO2: com a correção (padrão)
    a coluna vem de CO_CINE_ROTULO2; sem ela (modo compatível) fica NULL nesse ano."""
    view = f"src_cursos_{ano}"
    cols = set(io_inep.ler_csv(con, csv_path, view))
    origem = {c: c for c in cols}
    if corrigir_co_cine_rotulo_2020 and "CO_CINE_ROTULO2" in cols and "CO_CINE_ROTULO" not in cols:
        origem["CO_CINE_ROTULO"] = "CO_CINE_ROTULO2"

    def n(c):
        return io_inep.num_ate_2024(io_inep.q(origem[c])) if c in origem else "CAST(NULL AS BIGINT)"

    base = {}
    for alvo, a, b in CURSOS_DERIVADAS:
        base[alvo] = f"(COALESCE({n(a)}, 0) + COALESCE({n(b)}, 0))"
    for alvo, tot, pres in CURSOS_EAD:
        base[alvo] = f"(COALESCE({n(tot)}, 0) - COALESCE({base[pres]}, 0))"
    sel = []
    for c in CURSOS_COLS:
        if c in base:
            e = base[c]
        elif c not in origem:
            e = "NULL"
        elif cursos_tipo(c) == "BIGINT":
            e = n(c)
        elif c in TEXTO_UPPER:
            e = f"upper({io_inep.texto(io_inep.q(origem[c]))})"
        else:
            e = io_inep.texto(io_inep.q(origem[c]))
        sel.append(_cast_final(e, c))
    qt = [c for c in cols if c.startswith("QT_")]
    falhas = io_inep.checar_numericos(con, view, qt, io_inep.num_ate_2024)
    if falhas:
        raise io_inep.ErroFonte(f"cursos {ano}: valores não numéricos em {falhas}")
    con.execute(f"CREATE OR REPLACE TABLE cursos_{ano} AS SELECT {', '.join(sel)} FROM {view}")
    return con.execute(f"SELECT COUNT(*) FROM cursos_{ano}").fetchone()[0]


# ---------------------------------------------------------------- layout 2025+
GEO = {"NO_REGIAO": "NO_REGIAO_LO", "CO_REGIAO": "CO_REGIAO_LO", "NO_UF": "NO_UF_LO", "SG_UF": "SG_UF_LO",
       "CO_UF": "CO_UF_LO", "NO_MUNICIPIO": "NO_MUNICIPIO_LO", "CO_MUNICIPIO": "CO_MUNICIPIO_LO",
       "IN_CAPITAL": "IN_CAPITAL_LO"}
CADASTRO = ["NU_ANO_CENSO", "TP_ORGANIZACAO_ACADEMICA", "TP_CATEGORIA_ADMINISTRATIVA", "TP_REDE", "CO_IES",
            "CO_CURSO", "NO_CURSO", "CO_CINE_ROTULO", "NO_CINE_ROTULO", "CO_CINE_AREA_GERAL", "NO_CINE_AREA_GERAL",
            "CO_CINE_AREA_ESPECIFICA", "NO_CINE_AREA_ESPECIFICA", "CO_CINE_AREA_DETALHADA",
            "NO_CINE_AREA_DETALHADA", "TP_GRAU_ACADEMICO", "IN_GRATUITO", "TP_MODALIDADE_ENSINO",
            "TP_NIVEL_ACADEMICO"]
# Medidas da tabela_curso (alvo -> lista de colunas somadas).
DO_CURSO = {
    "QT_CURSO": ["QT_CURSO"],
    "QT_VG_TOTAL": ["QT_VAGA_TOTAL"],
    "QT_VG_TOTAL_EAD": ["QT_VAGAS_TOTAL_EAD"],
    "QT_VG_NOVA": ["QT_VAGA_NOVA"],
    "QT_VG_REMANESC": ["QT_VAGA_REMANESC"],
    "QT_VG_PROG_ESPECIAL": ["QT_VAGA_PROG_ESPECIAL"],
    "QT_INSCRITO_TOTAL": ["QT_INSCRITO_TOTAL"],
    "QT_INSCRITO_TOTAL_EAD": ["QT_INSCRITO_TOTAL_EAD"],
    "QT_INSC_VG_NOVA": [f"QT_INSC_VAGA_NOVA_{t}" for t in ("MATUTINO", "VESPERTINO", "INTEGRAL", "NOTURNO", "SEMI_PRES", "EAD")],
    "QT_INSC_VG_REMANESC": [f"QT_INSC_VAGA_REMAN_{t}" for t in ("MATUTINO", "VESPERTINO", "INTEGRAL", "NOTURNO", "SEMI_PRES", "EAD")],
    "QT_INSC_VG_PROG_ESPECIAL": [f"QT_INSC_PROG_ESP_{t}" for t in ("MATUTINO", "VESPERTINO", "INTEGRAL", "NOTURNO", "SEMI_PRES", "EAD")],
    "QT_VG_TOTAL_PRESENCIAL": ["QT_VAGAS_TOTAL_DIURNO", "QT_VAGAS_TOTAL_INTEGRAL", "QT_VAGAS_TOTAL_NOTURNO"],
    "QT_INSCRITO_TOTAL_PRESENCIAL": ["QT_INSCRITO_TOTAL_DIURNO", "QT_INSCRITO_TOTAL_INTEGRAL", "QT_INSCRITO_TOTAL_NOTURNO"],
}
# Renomeações da tabela_aluno. Demais medidas de aluno: mesmo nome.
RENOMES_ALUNO = {
    "QT_ALUNO_DEFICIENTE": "QT_ALUNO_PCD", "QT_ING_DEFICIENTE": "QT_ING_PCD", "QT_MAT_DEFICIENTE": "QT_MAT_PCD",
    "QT_CONC_DEFICIENTE": "QT_CONC_PCD",
    "QT_ING_RPFIES": "QT_ING_FIN_REEMB_PROG_IES", "QT_MAT_RPFIES": "QT_MAT_FIN_REEMB_PROG_IES",
    "QT_CONC_RPFIES": "QT_CONC_FIN_REEMB_PROG_IES",
    "QT_ING_NRPFIES": "QT_ING_FIN_NAOREEMB_PROG_IES", "QT_MAT_NRPFIES": "QT_MAT_FIN_NAOREEMB_PROG_IES",
    "QT_CONC_NRPFIES": "QT_CONC_FIN_NAOREEMB_PROG_IES",
    "QT_SIT_TRANCADA": "QT_SIT_ALUNO_MAT_TRANCADA", "QT_SIT_DESVINCULADO": "QT_SIT_ALUNO_DESVINCULADO",
    "QT_SIT_TRANSFERIDO": "QT_SIT_ALUNO_TRANSFERIDO", "QT_SIT_FALECIDO": "QT_SIT_ALUNO_FALECIDO",
    "QT_APOIO_SOCIAL": "QT_ALUNO_APOIO_SOCIAL", "QT_ATIV_EXTRACURRICULAR": "QT_ALUNO_ATIV_EXTRACURRICULAR",
}
# RVOUTROS -> RVOUTRA (renomeação do INEP em 2025, magnitude conferida com 2024): aplicada com mapear_rvoutros=True.
RENOMES_PROVAVEIS = {"QT_ING_RVOUTROS": "QT_ING_RVOUTRA", "QT_MAT_RVOUTROS": "QT_MAT_RVOUTRA",
                     "QT_CONC_RVOUTROS": "QT_CONC_RVOUTRA"}
# Presencial = diurno (matutino + vespertino) + integral + noturno.
PRESENCIAL_ALUNO = {"QT_ING_PRESENCIAL": "QT_ING", "QT_MAT_PRESENCIAL": "QT_MAT", "QT_CONC_PRESENCIAL": "QT_CONC"}


def novo_layout(con, ano, csv_curso, csv_aluno, mapear_rvoutros=True):
    vc, va = f"src_curso_{ano}", f"src_aluno_{ano}"
    cols_c = set(io_inep.ler_csv(con, csv_curso, vc))
    cols_a = set(io_inep.ler_csv(con, csv_aluno, va))

    renomes = dict(RENOMES_ALUNO)
    if mapear_rvoutros:
        renomes.update(RENOMES_PROVAVEIS)
    medidas_curso = dict(DO_CURSO)
    medidas_aluno = {}
    for c in CURSOS_COLS:
        if c in medidas_curso or c in DERIVADAS or cursos_tipo(c) != "BIGINT":
            continue
        src = renomes.get(c, c)
        if src in cols_a:
            medidas_aluno[c] = [src]
    for alvo, prefixo in PRESENCIAL_ALUNO.items():
        medidas_aluno[alvo] = [f"{prefixo}_DIURNO", f"{prefixo}_INTEGRAL", f"{prefixo}_NOTURNO"]
    faltando = [s for v in medidas_curso.values() for s in v if s not in cols_c]
    faltando += [s for v in medidas_aluno.values() for s in v if s not in cols_a]
    faltando += [c for c in CADASTRO if c not in cols_c] + [g for g in GEO.values() if g not in cols_c or g not in cols_a]
    if faltando:
        raise io_inep.ErroFonte(f"cursos {ano}: colunas ausentes {sorted(set(faltando))}")

    falhas = io_inep.checar_numericos(con, vc, sorted({s for v in medidas_curso.values() for s in v}), io_inep.num_2025)
    falhas.update(io_inep.checar_numericos(con, va, sorted({s for v in medidas_aluno.values() for s in v}), io_inep.num_2025))
    if falhas:
        raise io_inep.ErroFonte(f"cursos {ano}: valores não numéricos em {falhas}")

    def soma_linha(srcs, alias):
        # Soma horizontal; NULL só se todas as parcelas forem NULL (supressão).
        partes = [io_inep.num_2025(io_inep.q(s, alias)) for s in srcs]
        if len(partes) == 1:
            return partes[0]
        return f"CASE WHEN {' AND '.join(p + ' IS NULL' for p in partes)} THEN NULL ELSE {' + '.join('COALESCE(' + p + ', 0)' for p in partes)} END"

    # Medidas de aluno no grão curso (nível 2) e curso x município / exterior (nível 3).
    m_nivel2 = ", ".join(f"{soma_linha(s, 'a')} AS \"{alvo}\"" for alvo, s in medidas_aluno.items())
    con.execute(f"CREATE OR REPLACE TEMP TABLE aluno_n2 AS SELECT a.CO_CURSO, {m_nivel2} FROM {va} a WHERE a.TP_NIVEL_AGREGACAO = '2'")
    m_nivel3 = ", ".join(f"{soma_linha(s, 'a')} AS \"{alvo}\"" for alvo, s in medidas_aluno.items())
    geo3 = ", ".join(f"a.\"{g}\" AS \"{alvo}\"" for alvo, g in GEO.items())
    con.execute(f"CREATE OR REPLACE TEMP TABLE aluno_n3 AS SELECT a.CO_CURSO, a.IN_LO_EXTERIOR, {geo3}, {m_nivel3} "
                f"FROM {va} a WHERE a.TP_NIVEL_AGREGACAO = '3' AND a.TP_MODALIDADE_ENSINO IN ('2', '3')")
    m_curso = ", ".join(f"{soma_linha(s, 'c')} AS \"{alvo}\"" for alvo, s in medidas_curso.items())
    cad = ", ".join(f"NULLIF(c.\"{k}\", '') AS \"{k}\"" for k in CADASTRO)
    geoc = ", ".join(f"NULLIF(c.\"{g}\", '') AS \"{alvo}\"" for alvo, g in GEO.items())
    con.execute(f"CREATE OR REPLACE TEMP TABLE curso_base AS SELECT {cad}, {geoc}, {m_curso} FROM {vc} c")

    dup = con.execute("SELECT COUNT(*) - COUNT(DISTINCT CO_CURSO) FROM curso_base").fetchone()[0]
    orfaos = con.execute("SELECT COUNT(*) FROM (SELECT CO_CURSO FROM aluno_n2 UNION SELECT CO_CURSO FROM aluno_n3) x "
                         "WHERE CO_CURSO NOT IN (SELECT CO_CURSO FROM curso_base)").fetchone()[0]
    if dup or orfaos:
        raise io_inep.ErroFonte(f"cursos {ano}: tabela_curso com {dup} cursos duplicados; {orfaos} cursos de aluno sem cadastro")

    alvos_aluno = list(medidas_aluno)
    alvos_curso = list(medidas_curso)
    agg3 = ", ".join(f"SUM(\"{m}\") AS \"{m}\"" for m in alvos_aluno)

    def linha(dim, fonte_geo, fonte_aluno, fonte_curso):
        sel = []
        for c in CURSOS_COLS:
            if c == "TP_DIMENSAO":
                e = f"'{dim}'"
            elif c in GEO:
                e = f"{fonte_geo}.\"{c}\"" if fonte_geo else "NULL"
            elif c in CADASTRO:
                e = f"upper(b.\"{c}\")" if c in TEXTO_UPPER else f"b.\"{c}\""
            elif c in medidas_curso:
                e = f"{fonte_curso}.\"{c}\"" if fonte_curso else "0"
            elif c in medidas_aluno:
                e = f"{fonte_aluno}.\"{c}\"" if fonte_aluno else "0"
            elif c in {d[0] for d in CURSOS_EAD}:
                tot, pres = next((t, p) for a, t, p in CURSOS_EAD if a == c)
                t_e = f"{fonte_aluno}.\"{tot}\"" if fonte_aluno else "0"
                p_e = f"{fonte_aluno}.\"{pres}\"" if fonte_aluno else "0"
                e = f"(COALESCE({t_e}, 0) - COALESCE({p_e}, 0))"
            else:
                e = "NULL"  # sem fonte no layout novo
            sel.append(_cast_final(e, c))
        return ", ".join(sel)

    con.execute(f"""
        CREATE OR REPLACE TABLE cursos_{ano} AS
        SELECT {linha('1', 'b', 'n2', 'b')} FROM curso_base b LEFT JOIN aluno_n2 n2 USING (CO_CURSO)
            WHERE b.TP_MODALIDADE_ENSINO = '1'
        UNION ALL
        SELECT {linha('2', 'g', 'g', None)} FROM (
            SELECT CO_CURSO, ANY_VALUE(NO_REGIAO) NO_REGIAO, ANY_VALUE(CO_REGIAO) CO_REGIAO, ANY_VALUE(NO_UF) NO_UF,
                   ANY_VALUE(SG_UF) SG_UF, ANY_VALUE(CO_UF) CO_UF, ANY_VALUE(NO_MUNICIPIO) NO_MUNICIPIO, CO_MUNICIPIO,
                   ANY_VALUE(IN_CAPITAL) IN_CAPITAL, {agg3}
            FROM aluno_n3 WHERE IN_LO_EXTERIOR = '0' GROUP BY CO_CURSO, CO_MUNICIPIO) g
            JOIN curso_base b USING (CO_CURSO)
        UNION ALL
        SELECT {linha('3', None, None, 'b')} FROM curso_base b WHERE b.TP_MODALIDADE_ENSINO IN ('2', '3')
        UNION ALL
        SELECT {linha('4', None, 'x', None)} FROM (
            SELECT CO_CURSO, {agg3} FROM aluno_n3 WHERE IN_LO_EXTERIOR = '1' GROUP BY CO_CURSO) x
            JOIN curso_base b USING (CO_CURSO)
    """)
    return con.execute(f"SELECT COUNT(*) FROM cursos_{ano}").fetchone()[0]


def conferir_totais_2025(con, ano, csv_aluno_view=None):
    """Medição: totais por dimensão vs. totais oficiais (nível 1 do aluno e tabela_curso)."""
    va, vc = f"src_aluno_{ano}", f"src_curso_{ano}"
    n = io_inep.num_2025
    of = con.execute(f"SELECT SUM({n(io_inep.q('QT_MAT'))}), SUM({n(io_inep.q('QT_ING'))}), SUM({n(io_inep.q('QT_CONC'))}) "
                     f"FROM {va} WHERE TP_NIVEL_AGREGACAO = '1'").fetchone()
    cu = con.execute(f"SELECT SUM({n(io_inep.q('QT_CURSO'))}), SUM({n(io_inep.q('QT_VAGA_TOTAL'))}), "
                     f"SUM({n(io_inep.q('QT_INSCRITO_TOTAL'))}) FROM {vc}").fetchone()
    tb = con.execute(f"SELECT SUM(QT_MAT), SUM(QT_ING), SUM(QT_CONC), SUM(QT_CURSO), SUM(QT_VG_TOTAL), "
                     f"SUM(QT_INSCRITO_TOTAL) FROM cursos_{ano}").fetchone()
    return {"oficial": {"QT_MAT": of[0], "QT_ING": of[1], "QT_CONC": of[2], "QT_CURSO": cu[0], "QT_VG_TOTAL": cu[1],
                        "QT_INSCRITO_TOTAL": cu[2]},
            "tabela": dict(zip(["QT_MAT", "QT_ING", "QT_CONC", "QT_CURSO", "QT_VG_TOTAL", "QT_INSCRITO_TOTAL"], tb))}
