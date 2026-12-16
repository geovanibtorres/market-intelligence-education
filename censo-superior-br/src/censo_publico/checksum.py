# -*- coding: utf-8 -*-
"""Checksum por coluna calculado de forma idêntica no MySQL e no DuckDB (útil para conferir uma carga em MySQL).

checksum(col) = SUM(inteiro dos 8 primeiros hex do MD5 do texto do valor); NULL vira '\\N'.
Equivalência verificada: MD5 sobre UTF-8; CAST de inteiro, data e texto idênticos; double inteiro é
normalizado no DuckDB ('0.0' -> '0') para casar com o MySQL.
"""


def _mysql_txt(col):
    return f"COALESCE(CAST(`{col}` AS CHAR), '\\\\N')"


def _duck_txt(col, tipo=None):
    if tipo in ("DOUBLE", "FLOAT", "REAL"):
        c = f"\"{col}\""
        txt = (f"CASE WHEN {c} = trunc({c}) AND abs({c}) < 1e15 THEN CAST(CAST({c} AS BIGINT) AS VARCHAR) "
               f"ELSE CAST({c} AS VARCHAR) END")
        return f"COALESCE({txt}, '\\N')"
    return f"COALESCE(CAST(\"{col}\" AS VARCHAR), '\\N')"


def tipos(con, tabela):
    return {r[0]: r[1] for r in con.execute(f"DESCRIBE {tabela}").fetchall()}


def sql_mysql_checksum(tabela, colunas, where, agrupar=None):
    """SELECT para o MySQL; com `agrupar`, uma linha por valor da coluna de agrupamento."""
    partes = ([f"`{agrupar}` AS `__grupo`"] if agrupar else []) + ["COUNT(*) AS `__linhas`"]
    for c in colunas:
        partes.append(f"SUM(CONV(LEFT(MD5({_mysql_txt(c)}),8),16,10)) AS `{c}`")
    sql = f"SELECT {', '.join(partes)} FROM `{tabela}` WHERE {where}"
    return sql + (f" GROUP BY `{agrupar}`" if agrupar else "")


def duck_checksum(con, tabela, colunas, where):
    tp = tipos(con, tabela)
    partes = ["COUNT(*) AS __linhas"]
    for c in colunas:
        partes.append(f"SUM(('0x' || left(md5({_duck_txt(c, tp.get(c))}), 8))::UBIGINT) AS \"{c}\"")
    linha = con.execute(f"SELECT {', '.join(partes)} FROM {tabela} WHERE {where}").fetchone()
    return dict(zip(["__linhas"] + list(colunas), [int(v) if v is not None else 0 for v in linha]))


def sql_mysql_hash_linha(tabela, chave_sql, colunas, where):
    concat = ", ".join(_mysql_txt(c) for c in colunas)
    return f"SELECT {chave_sql} AS chave, MD5(CONCAT_WS('|', {concat})) AS h FROM `{tabela}` WHERE {where}"


def duck_hash_linha(con, tabela, chave_sql, colunas, where):
    tp = tipos(con, tabela)
    concat = ", ".join(_duck_txt(c, tp.get(c)) for c in colunas)
    return dict(con.execute(
        f"SELECT CAST({chave_sql} AS VARCHAR), md5(concat_ws('|', {concat})) FROM {tabela} WHERE {where}").fetchall())


def comparar(esperado, obtido):
    """(iguais, divergentes) por coluna; valores ausentes no esperado contam como divergentes."""
    iguais, diverg = [], {}
    for c, v in obtido.items():
        d = esperado.get(c)
        d = int(d) if d is not None else None
        (iguais.append(c) if d == v else diverg.__setitem__(c, (d, v)))
    return iguais, diverg
