# -*- coding: utf-8 -*-
"""Pipeline do Censo da Educação Superior (INEP) + IGC (INEP) + e-MEC.

Gera, por tabela e ano, Parquet (zstd) e TSV (formato do LOAD DATA do MySQL), mais um manifesto com fontes,
contagens, totais e SHA-256 de cada arquivo. Nada é carregado em banco.

Uso (a partir da raiz do projeto):
  python -m censo_publico.pipeline --config config/fontes.json
  python -m censo_publico.pipeline --config config/fontes.json --tabelas cursos --anos-cursos 2025
  python -m censo_publico.pipeline --config config/fontes.json --tabelas ies     # após atualizar o e-MEC
Opções: --tabelas ies,cursos,igc  --anos-ies/--anos-cursos/--anos-igc 2013-2025 ou 2019,2021
        --saida dados  --trabalho <pasta temporária>  --formatos parquet,tsv  --tsv-sem-gzip
        --corrigir-co-cine-rotulo-2020  --mapear-rvoutros
Opções do config ("opcoes"; padrão entre parênteses): mapear_rvoutros (true), corrigir_co_cine_rotulo_2020 (true),
emec_modo ("texto" | "excel"; "texto"). O modo compatível está em config/fontes_compat.json.
"""
import argparse
import datetime
import json
import os
import shutil
import sys
import tempfile
import time
import zipfile

import duckdb

from . import cursos, emec, ies, igc, io_inep, saida
from .schema import CURSOS_COLS, IES_COLS_PUBLICO, IGC_COLS

PADROES = {
    "ies_ate_2024": r"^MICRODADOS_(ED_SUP|CADASTRO)_IES_\d{4}\.CSV$",
    "cursos_ate_2024": r"^MICRODADOS_CADASTRO_CURSOS_\d{4}\.CSV$",
    "ies": r"tabela_ies\.csv$", "docente": r"tabela_docente\.csv$",
    "curso": r"tabela_curso\.csv$", "aluno": r"tabela_aluno\.csv$",
}
ORDEM = {
    "ies": "TRY_CAST(\"Cod_IES\" AS BIGINT), \"Cod_IES\"",
    "cursos": "TRY_CAST(\"CO_CURSO\" AS BIGINT), \"TP_DIMENSAO\", \"CO_MUNICIPIO\"",
    "igc": "TRY_CAST(\"cod_ies\" AS BIGINT), \"cod_ies\"",
}
TOTAIS = {
    "ies": ["QT_TEC_TOTAL", "QT_DOC_TOTAL", "QT_DOC_EXE"],
    "cursos": ["QT_CURSO", "QT_MAT", "QT_ING", "QT_CONC", "QT_VG_TOTAL", "QT_INSCRITO_TOTAL"],
    "igc": ["num_cursos_cpc_trienio"],
}


def intervalo(txt):
    anos = set()
    for parte in str(txt).split(","):
        if "-" in parte:
            a, b = parte.split("-")
            anos.update(range(int(a), int(b) + 1))
        elif parte.strip():
            anos.add(int(parte))
    return sorted(anos)


class Config:
    def __init__(self, caminho):
        self.caminho = os.path.abspath(caminho)
        self.raiz = os.path.dirname(os.path.dirname(self.caminho))
        with open(self.caminho, encoding="utf-8") as f:
            self.d = json.load(f)

    def _abs(self, p):
        return p if os.path.isabs(p) else os.path.normpath(os.path.join(self.raiz, p))

    def zip_microdados(self, ano):
        m = self.d["microdados"]
        nome = m["arquivos"].get(str(ano))
        if not nome:
            raise io_inep.ErroFonte(f"config: sem zip de microdados para {ano}")
        return self._abs(os.path.join(m["pasta"], nome))

    def arquivos_igc(self, anos):
        g = self.d["igc"]
        for ano, e in g.get("extras", {}).items():
            igc.registrar_ano(int(ano), e["arquivo"], e.get("abas", ["IGC"]), int(e.get("tipos_como", 2023)))
        arq = igc.arquivos_padrao(self._abs(g["pasta"]), anos)
        for ano, p in g.get("substituir", {}).items():
            if int(ano) in arq:
                arq[int(ano)] = self._abs(p)
        return arq

    def emec(self):
        return self._abs(self.d["emec"])

    def opcao(self, nome, padrao):
        return self.d.get("opcoes", {}).get(nome, padrao)

    def anos(self, tabela):
        return intervalo(self.d["anos"][tabela])


def layout_novo(caminho_zip):
    with zipfile.ZipFile(caminho_zip) as zf:
        return any("tabela_curso" in os.path.basename(n).lower() for n in zf.namelist())


def conectar(caminho_db, trabalho, memoria="3GB", threads=4, spill="4GB"):
    """DuckDB com limites explícitos (máquina compartilhada): memória, threads e spill na pasta de trabalho.
    A ordem de inserção não é preservada; todas as saídas têm ORDER BY explícito."""
    con = duckdb.connect(caminho_db)
    tmp = os.path.join(trabalho, "duckdb_tmp").replace("\\", "/")
    con.execute(f"SET memory_limit = '{memoria}'; SET threads = {int(threads)}; SET temp_directory = '{tmp}'; "
                f"SET max_temp_directory_size = '{spill}'; SET preserve_insertion_order = false")
    return con


class Execucao:
    def __init__(self, cfg, saida_dir, trabalho, formatos, gzip_tsv):
        self.cfg, self.saida, self.trabalho = cfg, os.path.abspath(saida_dir), trabalho
        self.formatos, self.gzip_tsv = formatos, gzip_tsv
        self.con = conectar(os.path.join(trabalho, "pipeline.duckdb"), trabalho)
        self.manifesto = {"gerado_em": datetime.datetime.now().isoformat(timespec="seconds"),
                          "config": os.path.relpath(cfg.caminho, cfg.raiz), "fontes": [], "saidas": []}

    def log(self, msg):
        print(f"[{datetime.datetime.now():%H:%M:%S}] {msg}", flush=True)

    def extrair(self, ano, chave):
        z = self.cfg.zip_microdados(ano)
        caminho, meta = io_inep.extrair_utf8(z, PADROES[chave], self.trabalho)
        meta.update({"ano": ano, "zip": os.path.basename(z), "zip_sha256": io_inep.sha256_arquivo(z)})
        self.manifesto["fontes"].append(meta)
        return caminho

    def gravar(self, tabela, colunas, ano, where):
        rotulo = str(ano) if ano is not None else "sem_ano"
        tot = ", ".join(f"SUM(\"{c}\")" for c in TOTAIS[tabela])
        r = self.con.execute(f"SELECT COUNT(*), {tot} FROM {tabela} WHERE {where}").fetchone()
        reg = {"tabela": tabela, "ano": rotulo, "linhas": r[0], "totais": dict(zip(TOTAIS[tabela], r[1:])),
               "arquivos": []}
        if "parquet" in self.formatos:
            p = os.path.join(self.saida, "parquet", tabela, f"{tabela}_{rotulo}.parquet")
            n = saida.escrever_parquet(self.con, tabela, where, p, ORDEM[tabela])
            reg["arquivos"].append(self._arquivo(p, n))
        if "tsv" in self.formatos:
            p = os.path.join(self.saida, "tsv", tabela, f"{tabela}_{rotulo}.tsv" + (".gz" if self.gzip_tsv else ""))
            n = saida.escrever_tsv(self.con, tabela, colunas, where, p, ORDEM[tabela])
            reg["arquivos"].append(self._arquivo(p, n))
        for a in reg["arquivos"]:
            if a["linhas"] != reg["linhas"]:
                raise RuntimeError(f"{a['caminho']}: {a['linhas']} linhas gravadas, esperado {reg['linhas']}")
        self.manifesto["saidas"].append(reg)
        self.log(f"{tabela} {rotulo}: {reg['linhas']} linhas")

    def _arquivo(self, p, n):
        return {"caminho": os.path.relpath(p, self.saida).replace("\\", "/"), "linhas": n,
                "bytes": os.path.getsize(p), "sha256": saida.sha256(p)}

    def limpar(self, *caminhos):
        for c in caminhos:
            if c and os.path.exists(c) and os.path.dirname(os.path.abspath(c)) == os.path.abspath(self.trabalho):
                os.remove(c)

    # ------------------------------------------------------------------ tabelas
    def ies(self, anos):
        for ano in anos:
            z = self.cfg.zip_microdados(ano)
            if layout_novo(z):
                c_ies, c_doc = self.extrair(ano, "ies"), self.extrair(ano, "docente")
                ies.censo_2025(self.con, ano, c_ies, c_doc)
                self.limpar(c_ies, c_doc)
            else:
                c = self.extrair(ano, "ies_ate_2024")
                ies.censo_ate_2024(self.con, ano, c)
                self.limpar(c)
        emec_df = emec.ler(self.cfg.emec(), modo=self.cfg.opcao("emec_modo", "texto"))
        self.manifesto["fontes"].append({"emec": os.path.basename(self.cfg.emec()),
                                         "sha256": io_inep.sha256_arquivo(self.cfg.emec()), "linhas": len(emec_df),
                                         **emec_df.attrs.get("emec", {})})
        n = ies.montar(self.con, anos, emec_df)
        self.con.execute("CREATE OR REPLACE TABLE ies AS SELECT * FROM ies_publico")
        self.log(f"ies: {n} linhas (anos {anos[0]}-{anos[-1]} + e-MEC sem Censo)")
        texto = [r[0] for r in self.con.execute("DESCRIBE ies").fetchall() if r[1] == "VARCHAR"]
        self.manifesto["fora_do_bmp_ies"] = saida.fora_do_bmp(self.con, "ies", texto)
        for ano in anos:
            self.gravar("ies", IES_COLS_PUBLICO, ano, f"NU_ANO_CENSO = '{ano}'")
        self.gravar("ies", IES_COLS_PUBLICO, None, "NU_ANO_CENSO IS NULL")

    def cursos(self, anos, corrigir_2020, mapear_rvoutros):
        for ano in anos:
            z = self.cfg.zip_microdados(ano)
            if layout_novo(z):
                c_cur, c_alu = self.extrair(ano, "curso"), self.extrair(ano, "aluno")
                cursos.novo_layout(self.con, ano, c_cur, c_alu, mapear_rvoutros=mapear_rvoutros)
                self.limpar(c_cur, c_alu)
            else:
                c = self.extrair(ano, "cursos_ate_2024")
                cursos.layout_ate_2024(self.con, ano, c, corrigir_co_cine_rotulo_2020=corrigir_2020)
                self.limpar(c)
            self.con.execute(f"CREATE OR REPLACE TABLE cursos AS SELECT * FROM cursos_{ano}")
            self.con.execute(f"DROP TABLE cursos_{ano}")
            texto = [r[0] for r in self.con.execute("DESCRIBE cursos").fetchall() if r[1] == "VARCHAR"]
            bmp = saida.fora_do_bmp(self.con, "cursos", texto)
            if bmp:
                self.manifesto.setdefault("fora_do_bmp_cursos", {})[str(ano)] = bmp
            self.gravar("cursos", CURSOS_COLS, ano, f"NU_ANO_CENSO = '{ano}'")
            self.con.execute("DROP TABLE cursos")

    def igc(self, anos):
        arquivos = self.cfg.arquivos_igc(anos)
        for ano, p in arquivos.items():
            self.manifesto["fontes"].append({"igc": ano, "arquivo": os.path.basename(p),
                                             "sha256": io_inep.sha256_arquivo(p)})
        igc.montar(self.con, arquivos)
        for ano in anos:
            self.gravar("igc", IGC_COLS, ano, f"ano_igc = '{ano}'")


def mesclar_manifesto(caminho, novo):
    """Execuções parciais (ex.: só cursos 2025) atualizam o manifesto existente: cada (tabela, ano) e cada
    fonte ficam com o registro mais recente."""
    if not os.path.exists(caminho):
        novo["execucoes"] = [{k: novo[k] for k in ("gerado_em", "parametros", "duracao_s") if k in novo}]
        return novo
    with open(caminho, encoding="utf-8") as f:
        velho = json.load(f)
    saidas = {(s["tabela"], s["ano"]): s for s in velho.get("saidas", [])}
    saidas.update({(s["tabela"], s["ano"]): s for s in novo["saidas"]})

    def chave_fonte(x):
        # Só existe um e-MEC vigente: uma execução nova substitui o registro anterior, mesmo com outro nome.
        if "emec" in x:
            return "emec"
        return json.dumps({k: v for k, v in x.items() if k in ("ano", "membro", "igc")}, sort_keys=True)
    fontes = {chave_fonte(x): x for x in velho.get("fontes", [])}
    fontes.update({chave_fonte(x): x for x in novo["fontes"]})
    out = dict(velho)
    out.update({k: v for k, v in novo.items() if k not in ("saidas", "fontes")})
    out["saidas"] = sorted(saidas.values(), key=lambda s: (s["tabela"], s["ano"]))
    out["fontes"] = list(fontes.values())
    out["execucoes"] = velho.get("execucoes", []) + [
        {k: novo[k] for k in ("gerado_em", "parametros", "duracao_s") if k in novo}]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--tabelas", default="ies,cursos,igc")
    ap.add_argument("--anos-ies")
    ap.add_argument("--anos-cursos")
    ap.add_argument("--anos-igc")
    ap.add_argument("--saida", default="dados")
    ap.add_argument("--trabalho")
    ap.add_argument("--formatos", default="parquet,tsv")
    ap.add_argument("--tsv-sem-gzip", action="store_true")
    ap.add_argument("--corrigir-co-cine-rotulo-2020", action="store_true",
                    help="2020: CO_CINE_ROTULO vem de CO_CINE_ROTULO2; também via opcoes do config (padrão: sim)")
    ap.add_argument("--mapear-rvoutros", action="store_true",
                    help="2025+: QT_*_RVOUTROS <- QT_*_RVOUTRA; também via opcoes do config (padrão: sim)")
    a = ap.parse_args(argv)

    cfg = Config(a.config)
    corrigir_2020 = a.corrigir_co_cine_rotulo_2020 or bool(cfg.opcao("corrigir_co_cine_rotulo_2020", True))
    mapear_rvoutros = a.mapear_rvoutros or bool(cfg.opcao("mapear_rvoutros", True))
    tabelas = [t.strip() for t in a.tabelas.split(",") if t.strip()]
    saida_dir = a.saida if os.path.isabs(a.saida) else os.path.join(cfg.raiz, a.saida)
    trabalho = a.trabalho or tempfile.mkdtemp(prefix="censo_publico_")
    os.makedirs(trabalho, exist_ok=True)
    ex = Execucao(cfg, saida_dir, trabalho, {f.strip() for f in a.formatos.split(",")}, not a.tsv_sem_gzip)
    ex.manifesto["parametros"] = {"tabelas": tabelas, "corrigir_co_cine_rotulo_2020": corrigir_2020,
                                  "mapear_rvoutros": mapear_rvoutros,
                                  "emec_modo": cfg.opcao("emec_modo", "texto")}
    t0 = time.time()
    try:
        if "ies" in tabelas:
            ex.ies(intervalo(a.anos_ies) if a.anos_ies else cfg.anos("ies"))
        if "cursos" in tabelas:
            ex.cursos(intervalo(a.anos_cursos) if a.anos_cursos else cfg.anos("cursos"),
                      corrigir_2020, mapear_rvoutros)
        if "igc" in tabelas:
            ex.igc(intervalo(a.anos_igc) if a.anos_igc else cfg.anos("igc"))
    finally:
        ex.con.close()
    ex.manifesto["duracao_s"] = round(time.time() - t0, 1)
    os.makedirs(saida_dir, exist_ok=True)
    caminho_manifesto = os.path.join(saida_dir, "manifesto.json")
    with open(caminho_manifesto + ".tmp", "w", encoding="utf-8") as f:
        json.dump(mesclar_manifesto(caminho_manifesto, ex.manifesto), f, ensure_ascii=False, indent=1, default=str)
    os.replace(caminho_manifesto + ".tmp", caminho_manifesto)
    if not a.trabalho:
        shutil.rmtree(trabalho, ignore_errors=True)
    ex.log(f"concluído em {ex.manifesto['duracao_s']} s; manifesto em {os.path.join(saida_dir, 'manifesto.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
