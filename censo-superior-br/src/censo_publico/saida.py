# -*- coding: utf-8 -*-
"""Saídas: Parquet (zstd) e TSV no formato padrão do LOAD DATA do MySQL.

TSV: uma linha de cabeçalho com os nomes das colunas; campos separados por TAB; NULL = \\N; barra invertida,
TAB, quebra de linha e retorno de carro escapados com barra invertida (FIELDS TERMINATED BY '\\t'
ESCAPED BY '\\\\' LINES TERMINATED BY '\\n', sem aspas). Doubles saem na menor representação exata.
"""
import gzip
import hashlib
import os

TAB = "\t"
_DESESCAPES = {"\\": "\\", "t": "\t", "n": "\n", "r": "\r", "0": "\x00"}


def _campo_sql(col):
    # Em SQL do DuckDB a barra invertida é literal: '\' -> '\\', TAB -> '\t', LF -> '\n', CR -> '\r'.
    esc = (f"replace(replace(replace(replace(CAST(\"{col}\" AS VARCHAR), '\\', '\\\\'), chr(9), '\\t'), "
           f"chr(10), '\\n'), chr(13), '\\r')")
    return f"COALESCE({esc}, '\\N')"


def _abrir(caminho):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    if caminho.endswith(".gz"):
        return gzip.open(caminho, "wt", encoding="utf-8", newline="\n", compresslevel=6)
    return open(caminho, "w", encoding="utf-8", newline="\n")


def escrever_tsv(con, tabela, colunas, where, caminho, ordem=None, lote=50_000):
    """Grava o TSV e devolve o número de linhas de dados."""
    linha = " || chr(9) || ".join(_campo_sql(c) for c in colunas)
    cur = con.execute(f"SELECT {linha} FROM {tabela} WHERE {where}" + (f" ORDER BY {ordem}" if ordem else ""))
    n = 0
    with _abrir(caminho) as f:
        f.write(TAB.join(colunas) + "\n")
        while True:
            bloco = cur.fetchmany(lote)
            if not bloco:
                break
            f.write("\n".join(r[0] for r in bloco))
            f.write("\n")
            n += len(bloco)
    return n


def ler_tsv(caminho):
    """Lê o TSV com a semântica do LOAD DATA (para provar a ida e volta). Devolve (colunas, iterador)."""
    abrir = gzip.open if caminho.endswith(".gz") else open
    f = abrir(caminho, "rt", encoding="utf-8", newline="\n")
    colunas = f.readline().rstrip("\n").split(TAB)

    def campo(s):
        if s == "\\N":
            return None
        if "\\" not in s:
            return s
        out, i = [], 0
        while i < len(s):
            ch = s[i]
            if ch == "\\" and i + 1 < len(s):
                out.append(_DESESCAPES.get(s[i + 1], s[i + 1]))
                i += 2
            else:
                out.append(ch)
                i += 1
        return "".join(out)

    def linhas():
        try:
            for ln in f:
                partes = ln.rstrip("\n").split(TAB)
                if len(partes) != len(colunas):
                    raise ValueError(f"{caminho}: linha com {len(partes)} campos (esperado {len(colunas)})")
                yield [campo(p) for p in partes]
        finally:
            f.close()

    return colunas, linhas()


def escrever_parquet(con, tabela, where, caminho, ordem=None):
    os.makedirs(os.path.dirname(caminho), exist_ok=True)
    c = caminho.replace("\\", "/").replace("'", "''")
    sel = f"SELECT * FROM {tabela} WHERE {where}" + (f" ORDER BY {ordem}" if ordem else "")
    con.execute(f"COPY ({sel}) TO '{c}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    return con.execute(f"SELECT COUNT(*) FROM read_parquet('{c}')").fetchone()[0]


def fora_do_bmp(con, tabela, colunas_texto, where="TRUE"):
    """Medição: células com caracteres fora do BMP (o utf8mb3 do MySQL não os armazena)."""
    if not colunas_texto:
        return {}
    partes = [f"SUM(CASE WHEN regexp_matches(\"{c}\", '[\\x{{10000}}-\\x{{10FFFF}}]') THEN 1 ELSE 0 END) AS \"{c}\""
              for c in colunas_texto]
    r = con.execute(f"SELECT {', '.join(partes)} FROM {tabela} WHERE {where}").fetchone()
    return {c: int(v) for c, v in zip(colunas_texto, r) if v}


def verificar_tsv(con, caminho, tabela_ref, where, lote=100_000):
    """Prova de ida e volta: relê o TSV como o LOAD DATA, converte para os tipos de `tabela_ref` e compara
    o checksum tipado coluna a coluna com as linhas de origem. Devolve {coluna: (origem, tsv)} divergentes."""
    import pandas as pd

    from .checksum import comparar, duck_checksum, tipos
    tp = tipos(con, tabela_ref)
    colunas, linhas = ler_tsv(caminho)
    if colunas != [c for c in tp if c in colunas] or set(colunas) - set(tp):
        raise ValueError(f"{caminho}: cabeçalho não corresponde a {tabela_ref}")
    nome = "tsv_relido"
    con.execute(f"CREATE OR REPLACE TEMP TABLE {nome} AS SELECT * FROM {tabela_ref} WHERE FALSE")
    buf = []

    def descarregar():
        df = pd.DataFrame(buf, columns=colunas, dtype="object")
        con.register("tsv_df", df)
        sel = ", ".join(f"CAST(\"{c}\" AS {tp[c]})" for c in colunas)
        con.execute(f"INSERT INTO {nome} ({', '.join(chr(34) + c + chr(34) for c in colunas)}) SELECT {sel} FROM tsv_df")
        con.unregister("tsv_df")
        buf.clear()

    for r in linhas:
        buf.append(r)
        if len(buf) >= lote:
            descarregar()
    if buf:
        descarregar()
    _, div = comparar(duck_checksum(con, tabela_ref, colunas, where), duck_checksum(con, nome, colunas, "TRUE"))
    con.execute(f"DROP TABLE {nome}")
    return div


def sha256(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest().upper()
