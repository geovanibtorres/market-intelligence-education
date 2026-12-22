# Variable Notes (Core Modeling Set)

## Dependent Variable

- `taxa_evasao`: evasion rate proxy at institution-year level

## Key Explanatory Variables

- `igc_continuo`: institution quality index
- `peso_ead`: share of distance-learning enrollment
- `peso_apoio_social`: share of students with social support
- `peso_ativ_extracur`: share of students in extracurricular activities
- `cat_uni_priv`: private university flag
- `cat_cu_priv`: private university center flag

## Sample Filters Used by the Model

Applied in [`python/analytical_dataset.py`](../python/analytical_dataset.py):

- years 2021-2022 (panel)
- private institutions (`cat_priv = 1`)
- non-null IGC
- minimum enrollment threshold (`matriculas > 100`)

The original analysis also described a 2022-only baseline variant; it is not implemented. The original modeling
notebook is not available (see [parity.md](parity.md)).
