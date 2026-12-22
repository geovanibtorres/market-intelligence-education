# Education Evasion Modeling (Public Portfolio)

## Overview

This repository documents an end-to-end higher education evasion analysis workflow in two chained stages:

1. **Stage 1 — data:** [`censo-superior-br/`](censo-superior-br/), a reproducible Python/DuckDB pipeline that
   unifies the Brazilian Higher Education Census (INEP, 2013–2025), the IGC quality index (INEP) and the e-MEC
   registry (MEC) into yearly tables with a single schema (`ies`, `cursos`, `igc`).
2. **Stage 2 — model:** SQL feature engineering and Python econometric and ML modeling on the stage-1 outputs.

## Data Provenance

The `censo-superior-br` pipeline processes public data only, from INEP (Higher Education Census and IGC) and MEC
(e-MEC registry). The IGC spreadsheets and the e-MEC report exported on 11/12/2026 are versioned under
`censo-superior-br/raw/`, so a clone only needs to download the census microdata, which come from INEP and are not
versioned. Every source is checked by SHA-256. Derived data is not versioned.

## Final Report

The final written report is not included in this repository. [docs/final-report](docs/final-report) is reserved
for it.

## Business Question

Which institutional characteristics are associated with higher student evasion rates in Brazilian higher education institutions (IES)?

## Data Scope

Stage-1 tables used by the model:

- `ies`: institution × census year (replaces `EXT_TB_IES_BR`)
- `cursos`: course × dimension × municipality (replaces `EXT_TB_IES_CURSOS_BR`)
- `igc`: institution × IGC year (replaces `EXT_TB_IES_IGC_BR`)

Time window used by the model: panel of 2021 and 2022. A 2022-only baseline variant is described in
[docs/variable_notes.md](docs/variable_notes.md) but is not implemented in the code.

## Repository Structure

- `censo-superior-br/`: stage 1 — pipeline code, tests, source list and its own bilingual README
- `sql/duckdb/`: stage 2 — feature engineering on the stage-1 outputs (DuckDB)
- `sql/`: the original MySQL version of the same SQL, kept for the `--source mysql` path
- `python/`: analytical dataset and sample cut (`analytical_dataset.py`), modeling pipeline
  (`modeling_pipeline.py`), parity harness (`parity_check.py`) and publication/download of the stage-1 outputs
  (`stage1_r2.py`)
- `tests/`: tests of the stage-2 data layer on synthetic data
- `docs/`: methodology, flow and variable notes

## Flow

1. Stage 1 downloads the INEP files, checks them by SHA-256 and writes `censo-superior-br/dados/parquet/<table>/`
   plus `censo-superior-br/dados/manifesto.json`.
2. `python/analytical_dataset.py` checks every Parquet file against the manifest, exposes the tables under the
   original names (`EXT_TB_*`), runs `sql/duckdb/01–04` and applies the model's sample cut.
3. `python/modeling_pipeline.py` fits the model families:
   - panel models: PanelOLS (reported as `Panel_FE`; fitted without entity effects) and RandomEffects
   - random forest benchmark
4. Summary metrics are exported to `outputs/model_comparison.csv`.

See [docs/flow.md](docs/flow.md).

## Security and Sanitization

- No credentials or connection strings are included. The optional MySQL path reads `DB_*` environment variables.
- Census microdata, stage-1 outputs and model outputs are excluded by `.gitignore`.

## How To Run

Python 3.12+. See [docs/how_to_run_simple.md](docs/how_to_run_simple.md) for the full runbook.

### Quick start from the published outputs

The stage-1 outputs (Parquet, 2013–2025) are published in a public Cloudflare R2 bucket with their `manifesto.json`.
`python/stage1_r2.py fetch` downloads them, checks every file by SHA-256 and writes them where the model reads:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r censo-superior-br/requirements.txt -r requirements.txt
python python/stage1_r2.py fetch --base-url https://pub-4c6b0319cd5e4af2863629837ec177d4.r2.dev/censo-superior-br/v1/
python python/modeling_pipeline.py
```

Public base URL: <https://pub-4c6b0319cd5e4af2863629837ec177d4.r2.dev/censo-superior-br/v1/> (`manifesto.json` lists
every file; `LEIA-ME.txt` cites the sources). Please cite the sources (INEP/MEC) when using the published files.
The URL is a Cloudflare `r2.dev` subdomain, which is rate-limited. If a download fails, wait and run `fetch` again:
files already downloaded and verified are skipped.

### Full run from the sources

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r censo-superior-br/requirements.txt -r requirements.txt

# Stage 1 (see censo-superior-br/README.md and censo-superior-br/ATUALIZACAO.md)
cd censo-superior-br
$env:PYTHONPATH = "src"
python -m censo_publico.baixar
python -m censo_publico.pipeline --config config/fontes.json --formatos parquet
cd ..

# Stage 2
python python/modeling_pipeline.py
```

`python python/modeling_pipeline.py --source mysql` keeps the original path: create the objects of `sql/` in a
MySQL database and set `DB_DIALECT`, `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER` and `DB_PASSWORD`.

Tests:

```powershell
python -m unittest discover -s tests
cd censo-superior-br; $env:PYTHONPATH = "src"; python -m unittest discover -s tests
```

## Main Output

- `outputs/model_comparison.csv`: model-level comparison metrics generated by the Python pipeline.

## License

The code is licensed under the [MIT License](LICENSE). The license does not cover the data: the sources are public
data from INEP and MEC, and the published stage-1 outputs are derived from them. When using the data, cite the
sources listed in [censo-superior-br/raw/FONTES.md](censo-superior-br/raw/FONTES.md).

## Resumo (PT-BR)

Etapa 1: o pipeline [`censo-superior-br/`](censo-superior-br/) une o Censo da Educação Superior (INEP, 2013–2025),
o IGC e o e-MEC em tabelas anuais com schema único, usando só dados públicos. Etapa 2: o modelo de evasão lê essas
saídas (`python/analytical_dataset.py` aplica o recorte) e grava as métricas em `outputs/model_comparison.csv`.
O IGC e o e-MEC vêm no repositório; os microdados são baixados do INEP; dados derivados não são versionados.
