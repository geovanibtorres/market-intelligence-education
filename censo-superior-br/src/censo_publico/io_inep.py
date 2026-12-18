# -*- coding: utf-8 -*-
"""Leitura dos pacotes do INEP direto do zip (o zip é a fonte imutável).

- valida o md5 de cada CSV contra o arquivo md5 do próprio pacote;
- encoding: com BOM => UTF-8 (2025+); sem BOM => Windows-1252 (2013-2024);
- grava um CSV UTF-8 temporário para o DuckDB e devolve o caminho.
"""
import codecs
import hashlib
import os
import re
import zipfile

BOM = b"\xef\xbb\xbf"


class ErroFonte(Exception):
    pass


def localizar(zf, padrao):
    rx = re.compile(padrao, re.I)
    achados = [n for n in zf.namelist() if rx.search(os.path.basename(n))]
    if len(achados) != 1:
        raise ErroFonte(f"padrão {padrao!r}: esperado 1 membro, achados {achados}")
    return achados[0]


def md5s_oficiais(zf):
    nomes = [n for n in zf.namelist() if "md5" in os.path.basename(n).lower() and n.lower().endswith(".txt")]
    if not nomes:
        raise ErroFonte("pacote sem arquivo md5")
    txt = zf.read(nomes[0]).decode("latin-1")
    return {m.group(1).lower() for m in re.finditer(r"\b([0-9a-fA-F]{32})\b", txt)}


def extrair_utf8(zip_path, padrao, destino_dir):
    """Extrai o CSV que casa com `padrao`, valida md5 e grava em UTF-8. Retorna (caminho, metadados)."""
    os.makedirs(destino_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        membro = localizar(zf, padrao)
        oficiais = md5s_oficiais(zf)
        with zf.open(membro) as f:
            cabeca = f.read(3)
        encoding = "utf-8" if cabeca == BOM else "cp1252"
        saida = os.path.join(destino_dir, os.path.basename(membro).rsplit(".", 1)[0] + ".utf8.csv")
        md5 = hashlib.md5()
        decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
        n_bytes = 0
        with zf.open(membro) as f, open(saida, "w", encoding="utf-8", newline="") as out:
            primeiro = True
            for bloco in iter(lambda: f.read(1 << 22), b""):
                md5.update(bloco)
                n_bytes += len(bloco)
                if primeiro and bloco.startswith(BOM):
                    bloco = bloco[3:]
                primeiro = False
                out.write(decoder.decode(bloco))
            out.write(decoder.decode(b"", final=True))
    digest = md5.hexdigest()
    if digest not in oficiais:
        raise ErroFonte(f"md5 de {membro} ({digest}) não confere com o pacote")
    if encoding == "cp1252":
        with open(saida, encoding="utf-8") as chk:
            amostra = chk.read(2_000_000)
        if "Ã§" in amostra or "Ã£" in amostra:
            raise ErroFonte(f"{membro}: sinais de UTF-8 lido como cp1252 (mojibake)")
    return saida, {"membro": os.path.basename(membro), "encoding_origem": encoding, "bytes": n_bytes, "md5": digest}


def sha256_arquivo(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest().upper()


def ler_csv(con, caminho, nome_view):
    """Registra o CSV como view DuckDB, tudo como texto (as conversões são explícitas no pipeline)."""
    caminho_sql = caminho.replace("\\", "/").replace("'", "''")
    con.execute(
        f"CREATE OR REPLACE VIEW {nome_view} AS SELECT * FROM read_csv('{caminho_sql}', delim=';', "
        f"header=true, all_varchar=true, quote='\"', null_padding=true, strict_mode=false)"
    )
    return [r[0] for r in con.execute(f"DESCRIBE {nome_view}").fetchall()]


def q(col, alias=None):
    """Identificador SQL citado, opcionalmente qualificado pelo alias da tabela."""
    return f'{alias}."{col}"' if alias else f'"{col}"'


def num_ate_2024(expr):
    """Inteiro dos layouts até 2024 (sem separador de milhar)."""
    return f"TRY_CAST(NULLIF(TRIM({expr}), '') AS BIGINT)"


def num_2025(expr):
    """Inteiro do layout 2025+: remove ponto de milhar e trata '-' (supressão LGPD) como NULL."""
    return f"TRY_CAST(REPLACE(NULLIF(NULLIF(TRIM({expr}), ''), '-'), '.', '') AS BIGINT)"


def texto(expr):
    return f"NULLIF({expr}, '')"


def checar_numericos(con, tabela_origem, colunas, conversor, alias_from=""):
    """Medição: conta valores não vazios que o conversor não conseguiu transformar em inteiro."""
    if not colunas:
        return {}
    partes = [
        f"SUM(CASE WHEN NULLIF(NULLIF(TRIM({q(c)}), ''), '-') IS NOT NULL AND {conversor(q(c))} IS NULL "
        f"THEN 1 ELSE 0 END) AS \"{c}\"" for c in colunas
    ]
    linha = con.execute(f"SELECT {', '.join(partes)} FROM {tabela_origem} {alias_from}").fetchone()
    return {c: v for c, v in zip(colunas, linha) if v}
