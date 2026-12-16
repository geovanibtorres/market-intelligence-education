import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "python"))
sys.path.insert(0, str(REPO_ROOT / "censo-superior-br" / "src"))

import analytical_dataset as ad  # noqa: E402
from censo_publico.schema import (  # noqa: E402
    CURSOS_COLS, IES_COLS_PUBLICO, IGC_COLS, cursos_tipo, ies_tipo, igc_tipo,
)

# IES 10: private university (cat 4, org 1), 2021 and 2022, IGC in both years -> in the sample.
# IES 20: public; 30: only 2020; 40: no IGC; 50: matriculas = 100 (cut is > 100); 99: e-MEC only (no year).
IES = [("10", "2021"), ("10", "2022"), ("20", "2021"), ("30", "2020"), ("40", "2021"), ("50", "2021"),
       ("99", None)]
CURSO = dict(TP_NIVEL_ACADEMICO="1", TP_GRAU_ACADEMICO="1", TP_ORGANIZACAO_ACADEMICA="1",
             TP_CATEGORIA_ADMINISTRATIVA="4", QT_CURSO=1)
CURSOS = [
    dict(CURSO, CO_IES="10", NU_ANO_CENSO="2021", TP_MODALIDADE_ENSINO="1", QT_MAT=150, QT_MAT_EAD=0,
         QT_SIT_TRANCADA=10, QT_SIT_DESVINCULADO=20, QT_MAT_APOIO_SOCIAL=30, QT_MAT_ATIV_EXTRACURRICULAR=15),
    dict(CURSO, CO_IES="10", NU_ANO_CENSO="2021", TP_MODALIDADE_ENSINO="2", QT_MAT=50, QT_MAT_EAD=50,
         QT_SIT_DESVINCULADO=20, QT_MAT_ATIV_EXTRACURRICULAR=5),
    # Non-numeric code: an implicit VARCHAR -> INTEGER cast would raise here.
    dict(CURSO, CO_IES="10", NU_ANO_CENSO="2021", TP_MODALIDADE_ENSINO="1", TP_GRAU_ACADEMICO="", QT_MAT=0),
    dict(CURSO, CO_IES="10", NU_ANO_CENSO="2022", TP_MODALIDADE_ENSINO="2", QT_MAT=300, QT_MAT_EAD=100),
    dict(CURSO, CO_IES="20", NU_ANO_CENSO="2021", TP_MODALIDADE_ENSINO="1", TP_CATEGORIA_ADMINISTRATIVA="1",
         QT_MAT=500),
    dict(CURSO, CO_IES="30", NU_ANO_CENSO="2020", TP_MODALIDADE_ENSINO="1", QT_MAT=500),
    dict(CURSO, CO_IES="40", NU_ANO_CENSO="2021", TP_MODALIDADE_ENSINO="1", QT_MAT=500),
    dict(CURSO, CO_IES="50", NU_ANO_CENSO="2021", TP_MODALIDADE_ENSINO="1", QT_MAT=100),
]
IGC = [("10", "2021", 3.5), ("10", "2022", 3.25), ("20", "2021", 2.0), ("30", "2020", 2.0), ("50", "2021", 2.0)]


def _write(con, path, columns, tipo, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    selects = []
    for row in rows:
        values = []
        for c in columns:
            v = row.get(c)
            if v is None and tipo(c) == "BIGINT" and c.startswith("QT_"):
                v = 0
            literal = "NULL" if v is None else (f"'{v}'" if isinstance(v, str) else repr(v))
            values.append(f'CAST({literal} AS {tipo(c)}) AS "{c}"')
        selects.append("SELECT " + ", ".join(values))
    con.execute(f"COPY ({' UNION ALL '.join(selects)}) TO '{path.as_posix()}' (FORMAT parquet)")


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest().upper()


def build_stage1(out):
    """Synthetic stage-1 output folder: parquet/<table>/*.parquet plus manifesto.json."""
    con = duckdb.connect()
    parquet = out / "parquet"
    _write(con, parquet / "ies" / "ies_sintetico.parquet", IES_COLS_PUBLICO, ies_tipo,
           [{"Cod_IES": c, "NU_ANO_CENSO": y} for c, y in IES])
    _write(con, parquet / "cursos" / "cursos_sintetico.parquet", CURSOS_COLS, cursos_tipo, CURSOS)
    _write(con, parquet / "igc" / "igc_sintetico.parquet", IGC_COLS, igc_tipo,
           [{"cod_ies": c, "ano_igc": y, "igc_continuo": v} for c, y, v in IGC])
    con.close()
    files = sorted(parquet.rglob("*.parquet"))
    manifest = {"saidas": [{"tabela": p.parent.name, "arquivos": [
        {"caminho": p.relative_to(out).as_posix(), "bytes": p.stat().st_size, "sha256": _sha256(p)}]}
        for p in files]}
    (out / "manifesto.json").write_text(json.dumps(manifest), encoding="utf-8")
    return parquet


class RecorteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.parquet = build_stage1(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_sample_cut_and_formulas(self):
        df = ad.load_recorte(self.parquet)
        self.assertEqual(list(zip(df["Cod_IES"], df["NU_ANO_CENSO"])), [("10", 2021), ("10", 2022)])
        r21 = df.iloc[0]
        # evasion = (10 + 40 + 0) / (200 + 10 + 40 + 0) * 100
        self.assertAlmostEqual(r21["taxa_evasao"], 20.0, places=12)
        self.assertAlmostEqual(r21["peso_ead"], 0.25, places=12)
        self.assertAlmostEqual(r21["peso_apoio_social"], 0.15, places=12)
        self.assertAlmostEqual(r21["peso_ativ_extracur"], 0.10, places=12)
        self.assertEqual((r21["matriculas"], r21["cat_uni_priv"], r21["cat_cu_priv"], r21["cat_priv"]),
                         (200, 1, 0, 1))
        self.assertEqual(r21["igc_continuo"], 3.5)
        self.assertAlmostEqual(df.iloc[1]["peso_ead"], 1 / 3, places=15)

    def test_mysql_rounding_rounds_divisions_to_4_decimals(self):
        df = ad.load_recorte(self.parquet, mysql_rounding=True)
        self.assertEqual(df.iloc[1]["peso_ead"], 0.3333)
        self.assertEqual(df.iloc[0]["taxa_evasao"], 20.0)

    def test_file_differing_from_manifest_is_rejected(self):
        manifest_path = self.parquet.parent / "manifesto.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["saidas"][0]["arquivos"][0]["sha256"] = "0" * 64
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ad.ManifestError):
            ad.load_recorte(self.parquet)

    def test_listed_file_missing_is_rejected(self):
        manifest_path = self.parquet.parent / "manifesto.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["saidas"].append({"tabela": "cursos", "arquivos": [
            {"caminho": "parquet/cursos/cursos_ausente.parquet", "bytes": 1, "sha256": "0" * 64}]})
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(ad.ManifestError, "missing"):
            ad.load_recorte(self.parquet)

    def test_missing_entry_outside_the_three_tables_is_ignored(self):
        manifest_path = self.parquet.parent / "manifesto.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["saidas"].append({"tabela": "outra", "arquivos": [
            {"caminho": "parquet/outra/outra_ausente.parquet", "bytes": 1, "sha256": "0" * 64},
            {"caminho": "tsv/cursos/cursos_ausente.tsv.gz", "bytes": 1, "sha256": "0" * 64}]})
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        self.assertEqual(len(ad.load_recorte(self.parquet)), 2)

    def test_file_not_in_manifest_is_rejected(self):
        extra = self.parquet / "igc" / "igc_extra.parquet"
        extra.write_bytes((self.parquet / "igc" / "igc_sintetico.parquet").read_bytes())
        with self.assertRaises(ad.ManifestError):
            ad.load_recorte(self.parquet)


if __name__ == "__main__":
    unittest.main()
