"""Stage 2 data layer: the model's analytical dataset built from the stage-1 outputs (censo-superior-br).

The stage-1 Parquet tables replace the original warehouse tables:

    EXT_TB_IES_BR        <- ies     (<parquet_root>/ies/*.parquet)
    EXT_TB_IES_CURSOS_BR <- cursos  (<parquet_root>/cursos/*.parquet)
    EXT_TB_IES_IGC_BR    <- igc     (<parquet_root>/igc/*.parquet)

sql/duckdb/01-04 build VW_IES_AGRUPADO_TCC2 in an in-memory DuckDB and RECORTE_SQL applies the model's
sample cut. Before reading, every Parquet file is checked against <parquet_root>/../manifesto.json.
"""
import hashlib
import json
from pathlib import Path

import duckdb

REPO_ROOT = Path(__file__).resolve().parents[1]
SQL_DIR = REPO_ROOT / "sql" / "duckdb"
DEFAULT_PARQUET_ROOT = REPO_ROOT / "censo-superior-br" / "dados" / "parquet"
SQL_FILES = (
    "01_build_ies_course_aggregates.sql",
    "02_build_ies_poles_support.sql",
    "03_build_tsg_lagged_entrants_support.sql",
    "04_create_analytical_view.sql",
)
TABLES = {"EXT_TB_IES_BR": "ies", "EXT_TB_IES_CURSOS_BR": "cursos", "EXT_TB_IES_IGC_BR": "igc"}

# Sample cut of the model, moved verbatim from modeling_pipeline.load_data; used by both engines.
RECORTE_SQL = """
    SELECT
        Cod_IES,
        NU_ANO_CENSO,
        taxa_evasao,
        cat_uni_priv,
        cat_cu_priv,
        igc_continuo,
        peso_ead,
        peso_apoio_social,
        peso_ativ_extracur,
        matriculas,
        cat_priv
    FROM VW_IES_AGRUPADO_TCC2
    WHERE NU_ANO_CENSO IN (2021, 2022)
      AND igc_continuo IS NOT NULL
      AND matriculas > 100
      AND cat_priv = 1
    """

# The original query has no ORDER BY; a fixed order makes the random forest split reproducible.
RECORTE_ORDER = "ORDER BY TRY_CAST(Cod_IES AS BIGINT), Cod_IES, NU_ANO_CENSO"


class ManifestError(RuntimeError):
    pass


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest().upper()


def _parquet_files(root, table):
    return sorted((Path(root) / table).glob("*.parquet"))


def verify_manifest(parquet_root):
    """Check bytes and SHA-256 of every Parquet file of the three tables against manifesto.json.

    Returns the number of files checked. Raises ManifestError when the manifest is missing, a table has no
    file, a file is not listed, a file differs from its record or a listed file is missing.
    """
    root = Path(parquet_root)
    manifest_path = root.parent / "manifesto.json"
    if not manifest_path.is_file():
        raise ManifestError(f"{manifest_path}: manifest not found")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    listed = {a["caminho"]: a for s in manifest.get("saidas", []) for a in s.get("arquivos", [])}
    checked = 0
    for table in TABLES.values():
        files = _parquet_files(root, table)
        if not files:
            raise ManifestError(f"{root / table}: no parquet files")
        for path in files:
            rel = path.relative_to(root.parent).as_posix()
            record = listed.get(rel)
            if record is None:
                raise ManifestError(f"{rel}: not listed in {manifest_path.name}")
            if path.stat().st_size != record["bytes"] or _sha256(path) != str(record["sha256"]).upper():
                raise ManifestError(f"{rel}: differs from {manifest_path.name}")
            checked += 1
    prefixes = tuple(f"{root.name}/{table}/" for table in TABLES.values())
    missing = sorted(rel for rel in listed
                     if rel.startswith(prefixes) and rel.endswith(".parquet") and not (root.parent / rel).is_file())
    if missing:
        raise ManifestError(f"listed in {manifest_path.name} but missing: {missing}")
    return checked


def connect(parquet_root=DEFAULT_PARQUET_ROOT, mysql_rounding=False, verify=True):
    """In-memory DuckDB with the EXT_TB_* views over stage 1 and the objects of sql/duckdb/01-04."""
    root = Path(parquet_root)
    if verify:
        verify_manifest(root)
    con = duckdb.connect()
    con.execute("CREATE MACRO num(x) AS TRY_CAST(x AS DOUBLE)")
    division = "CAST(a AS DOUBLE) / NULLIF(CAST(b AS DOUBLE), 0)"
    con.execute(f"CREATE MACRO ratio(a, b) AS {f'ROUND({division}, 4)' if mysql_rounding else division}")
    for view, table in TABLES.items():
        files = _parquet_files(root, table)
        if not files:
            raise FileNotFoundError(f"{root / table}: no parquet files")
        listing = ", ".join("'" + p.as_posix().replace("'", "''") + "'" for p in files)
        con.execute(f"CREATE VIEW {view} AS SELECT * FROM read_parquet([{listing}])")
    for name in SQL_FILES:
        con.execute((SQL_DIR / name).read_text(encoding="utf-8"))
    return con


def load_recorte(parquet_root=DEFAULT_PARQUET_ROOT, mysql_rounding=False, verify=True):
    """The model's sample (RECORTE_SQL) as a DataFrame, in a fixed order."""
    con = connect(parquet_root, mysql_rounding=mysql_rounding, verify=verify)
    try:
        return con.execute(f"SELECT * FROM ({RECORTE_SQL}) recorte {RECORTE_ORDER}").df()
    finally:
        con.close()
