# -*- coding: utf-8 -*-
"""Baixa as fontes públicas listadas em raw/FONTES.tsv e confere bytes e SHA-256.

Uso (a partir da raiz do projeto):
  python -m censo_publico.baixar                  # baixa o que falta e confere tudo
  python -m censo_publico.baixar --verificar      # só confere os arquivos locais
  python -m censo_publico.baixar --filtro igc/    # só as linhas cujo arquivo contém 'igc/'

Linhas sem URL (o e-MEC, exportado à mão no portal) só são conferidas.
Se o INEP republicar um arquivo, o SHA-256 muda: o download é guardado como <arquivo>.novo, nada é substituído
e o processo termina com erro. Revise a mudança e atualize a linha do TSV (ver ATUALIZACAO.md).
"""
import argparse
import csv
import hashlib
import os
import shutil
import sys
import time
import urllib.error
import urllib.request

CAMPOS = ["arquivo", "url", "bytes", "sha256", "obtido_em", "observacao"]


def sha256(caminho):
    h = hashlib.sha256()
    with open(caminho, "rb") as f:
        for b in iter(lambda: f.read(1 << 22), b""):
            h.update(b)
    return h.hexdigest().upper()


def ler_lista(caminho):
    with open(caminho, encoding="utf-8-sig", newline="") as f:
        linhas = list(csv.DictReader(f, delimiter="\t"))
    if linhas and list(linhas[0]) != CAMPOS:
        raise ValueError(f"{caminho}: colunas esperadas {CAMPOS}, encontradas {list(linhas[0])}")
    return linhas


def _baixar(url, destino, timeout, tentativas=3):
    parcial = destino + ".part"
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "censo-superior-br"})
    for n in range(1, tentativas + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r, open(parcial, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 22)
            return parcial
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            if n == tentativas:
                raise
            time.sleep(5 * n)


def processar(pasta_raw, linhas, verificar_apenas=False, timeout=300, log=print):
    """Devolve a lista de erros (vazia = tudo conferido)."""
    erros = []
    for ln in linhas:
        nome = ln["arquivo"]
        destino = os.path.join(pasta_raw, *nome.split("/"))
        esperado, tamanho = ln["sha256"].strip().upper(), int(ln["bytes"])
        if os.path.exists(destino):
            if os.path.getsize(destino) == tamanho and sha256(destino) == esperado:
                log(f"ok        {nome}")
            else:
                erros.append(f"{nome}: arquivo local difere do registrado (bytes ou SHA-256)")
            continue
        if verificar_apenas or not ln["url"].strip():
            motivo = "" if ln["url"].strip() else " (fonte manual; ver ATUALIZACAO.md)"
            erros.append(f"{nome}: ausente{motivo}")
            continue
        log(f"baixando  {nome}")
        parcial = _baixar(ln["url"].strip(), destino, timeout)
        obtido = sha256(parcial)
        if obtido != esperado or os.path.getsize(parcial) != tamanho:
            os.replace(parcial, destino + ".novo")
            erros.append(f"{nome}: a fonte mudou (SHA-256 {obtido}, {os.path.getsize(destino + '.novo')} bytes); "
                         f"download guardado em {nome}.novo")
            continue
        os.replace(parcial, destino)
        log(f"baixado   {nome}")
    return erros


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--raw", default="raw", help="pasta das fontes (padrão: raw)")
    ap.add_argument("--lista", help="TSV das fontes (padrão: <raw>/FONTES.tsv)")
    ap.add_argument("--filtro", help="só as linhas cujo arquivo contém este texto")
    ap.add_argument("--verificar", action="store_true", help="não baixa; só confere")
    ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args(argv)
    linhas = ler_lista(a.lista or os.path.join(a.raw, "FONTES.tsv"))
    if a.filtro:
        linhas = [ln for ln in linhas if a.filtro in ln["arquivo"]]
    erros = processar(a.raw, linhas, a.verificar, a.timeout)
    for e in erros:
        print(f"ERRO      {e}", file=sys.stderr)
    print(f"{len(linhas) - len(erros)}/{len(linhas)} fontes conferidas")
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main())
