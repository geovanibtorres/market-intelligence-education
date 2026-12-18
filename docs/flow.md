# Technical Flow

## 0) Stage 1 — censo-superior-br

[`censo-superior-br/`](../censo-superior-br/) builds the public tables used by the model, one Parquet file per
table and year, with `manifesto.json` (rows, totals and SHA-256 of every file):

- `ies` → read as `EXT_TB_IES_BR`
- `cursos` → read as `EXT_TB_IES_CURSOS_BR`
- `igc` → read as `EXT_TB_IES_IGC_BR`

`python/analytical_dataset.py` checks the files against the manifest and registers them under these names in an
in-memory DuckDB. Code columns are text in stage 1, so `sql/duckdb/` compares them numerically with
`num(x) = TRY_CAST(x AS DOUBLE)`. The original MySQL files in `sql/` are kept for the `--source mysql` path.

## 1) Aggregation Layer

`CURSOS_MEDIDAS_AGRUPADO_IES` aggregates course-level census metrics to institution-year level.

Inputs:
- course-level table (`EXT_TB_IES_CURSOS_BR`)
- IGC table (`EXT_TB_IES_IGC_BR`)

Outputs:
- volumes (courses, seats, enrolled, entrants, graduates)
- modality splits (onsite, distance)
- support counts for evasion and student support indicators

## 2) Support Layer

`SUBQUERY_CURSOS_POLOS`
- computes number of municipalities (proxy for poles) by institution-year

`SUBQUERY_INGRESSANTES_TSG2`
- computes lagged entrants by degree group
- supports graduation success rate variable (TSG)

## 3) Analytical View

`VW_IES_AGRUPADO_TCC2`
- combines institution profile + aggregate outcomes + engineered ratios
- includes sample quality flags (`amostra_*`) and model predictors

## 4) Sample Cut

`RECORTE_SQL` in `python/analytical_dataset.py` selects the model sample from the view: years 2021 and 2022,
non-null IGC, `matriculas > 100` and private institutions (`cat_priv = 1`). The same query runs on DuckDB and on
the original MySQL view.

## 5) Validation Layer

`sql/99_run_quality_checks.sql` (MySQL only; not run on the DuckDB path) checks:
- expected panel-year coverage
- IGC linkage completeness
- duplicates at institution-year level

On the DuckDB path, `python/parity_check.py` records related checks (duplicate keys in the sample; IGC and
institution joins by text and by number) together with the parity metrics.

## 6) Modeling Layer (Python)

Dataset extraction from the analytical view, followed by:
- panel models: PanelOLS (reported as `Panel_FE`; fitted without entity effects) and RandomEffects
- random forest benchmark

Results are exported to `outputs/model_comparison.csv`. `python/parity_check.py` compares two stage-1 outputs
through the same data path and fits (sample, descriptives, R², coefficients and random forest metrics).
