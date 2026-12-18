# Model parity: stage-1 outputs vs the original input

Measured on 2026-12-16 on branch `feat/censo-superior-br-etapa1`, with `python/parity_check.py` (`rtol = 1e-6`,
negative control on every comparison).

## Baseline

The original results were produced in a notebook that is not available, from tables in the original MySQL
database that is not reproducible here. **Parity with the original notebook is not verified.** Instead, the
original input is reconstructed as closely as possible and every difference is decomposed:

| Base | Stage 1 | Divisions | Role |
|---|---|---|---|
| B0 | compatible mode (`config/fontes_compat.json`) | rounded to 4 decimals (`--base-mysql-rounding` in `parity_check.py`), as MySQL divides the DECIMAL returned by `SUM` | reconstruction of the original input |
| Bc | compatible mode | DOUBLE | intermediate |
| **B1** | default mode (`config/fontes.json`) | DOUBLE | **official baseline of the model from now on** |

Inputs: INEP microdata 2021 and 2022, IGC 2021 and 2022 and the e-MEC report processed on 11/12/2026, all matching
the bytes and SHA-256 in [censo-superior-br/raw/FONTES.tsv](../censo-superior-br/raw/FONTES.tsv). The comparisons use
stage-1 runs for 2021–2022 (default mode in `dados_w2/`, compatible mode in `dados_compat/`); the full 2013–2025 run
in `dados/` was compared afterwards. Row counts and `SUM(QT_MAT)` match the table in the stage-1 README (ies
2,574 / 2,595; cursos 444,786 / 573,019; enrollments 8,987,120 / 9,444,116; igc 2,012 / 2,023).

## Results

| Comparison | What it isolates | Result |
|---|---|---|
| Bc × B1 | default vs compatible mode | **identical**: 84/84 metrics with zero difference, same institutions |
| B0 × Bc | MySQL rounding of divisions | same sample; 44 of 84 metrics outside `rtol` (below) |
| B1 × B1 (two runs) | determinism | equal within `rtol`; random forest metrics differ by ≤ 4e-16 between runs (floating-point order with `n_jobs=-1`) |
| B1 (2021–2022 run) × B1 (full 2013–2025 run) | scope of the stage-1 run | equal within `rtol` (84/84); the model does not depend on the other years |
| B0 × B1 | total | same as B0 × Bc |

Sample (identical in all bases): 1,460 institutions in 2021 and 1,473 in 2022 (2,933 rows), with the same set of
`Cod_IES`.

Effect of the MySQL rounding (B0 × B1, largest relative difference per group):

| Group | Largest relative difference |
|---|---|
| Descriptives of `taxa_evasao`, `peso_*` | 3.6e-05 |
| R² Panel_FE / Panel_RE | 4.6e-05 / 7.8e-06 |
| Coefficients | 3.4e-03 (`cat_uni_priv`, whose estimate is 9 to 34 times smaller than its standard error); intercept `cat_priv` 3.6e-06; all others ≤ 3.1e-04 |
| Standard errors | 2.4e-04 |
| Random forest MSE / R² | 1.9e-03 / 4.8e-02 (R² 0.0347 → 0.0365) |

Everything that does not depend on a division is identical: `matriculas`, `igc_continuo`, the category flags and the
sample.

## Model results (B1)

| Model | Metric | Value |
|---|---|---|
| Panel_FE | R² | 0.038595 |
| Panel_RE | R² | 0.063277 |
| RandomForest | MSE | 1.720234 |
| RandomForest | R² | 0.036474 |

Coefficients (robust standard errors in parentheses):

| Term | Panel_FE | Panel_RE |
|---|---|---|
| cat_priv (intercept) | 5.2888 (0.0514) | 5.2184 (0.0616) |
| cat_uni_priv | -0.010947 (0.09767) | -0.003677 (0.1248) |
| cat_cu_priv | 0.029576 (0.05529) | 0.026500 (0.06799) |
| igc_continuo | -0.0078534 (0.001871) | -0.0041064 (0.002054) |
| peso_ead | 0.0064443 (0.00139) | 0.0057754 (0.001816) |
| peso_apoio_social | -0.0050725 (0.001777) | -0.0075226 (0.002576) |
| peso_ativ_extracur | -0.0050897 (0.0008359) | -0.0047746 (0.0009743) |
| matriculas | 1.2433e-06 (7.363e-07) | 7.4926e-07 (7.323e-07) |

## Checks of the SQL port

- Codes compared numerically take only clean numeric values in 2021–2022 (`TP_MODALIDADE_ENSINO` 1/2;
  `TP_GRAU_ACADEMICO` 0–3 or NULL; `TP_NIVEL_ACADEMICO` 1/2), so text and numeric comparison agree.
- The IGC join matches the same 3,904 institution-years by text and by numeric value.
- The `ies` × `cursos` join matches all 5,169 institution-years of 2021–2022 by text and by numeric value, and the
  sample has no duplicate (`Cod_IES`, year) key.

## Properties of the model code (unchanged)

- `Panel_FE` is `PanelOLS` without `entity_effects`, i.e. a pooled regression.
- `cat_priv` is constant (1) in the sample and `sm.add_constant` skips the constant, so `cat_priv` is the intercept.
- The original query has no `ORDER BY`; the DuckDB path returns the sample ordered by `Cod_IES` and year so the
  random forest split is reproducible.

## Reproduce

```powershell
cd censo-superior-br
$env:PYTHONPATH = "src"
python -m censo_publico.pipeline --config config/fontes.json --formatos parquet --anos-ies 2021-2022 --anos-cursos 2021-2022 --anos-igc 2021-2022 --saida dados_w2
python -m censo_publico.pipeline --config config/fontes_compat.json --formatos parquet --anos-ies 2021-2022 --anos-cursos 2021-2022 --anos-igc 2021-2022 --saida dados_compat
cd ..
python -B python/parity_check.py --base censo-superior-br/dados_compat/parquet --base-mysql-rounding --cand censo-superior-br/dados_w2/parquet --out <folder> --negative-control
```
