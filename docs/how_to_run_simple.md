# How To Run (Simple, Public Data Only)

This runbook uses public INEP/MEC sources only.

## 1) Prerequisites

- Python 3.12+
- About 3.5 GB of free disk for a full stage-1 run (downloads of ~936 MB, temporary files and outputs)

## 2) Install dependencies

From the repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r censo-superior-br/requirements.txt -r requirements.txt
```

Shortcut: to run only the model, skip step 3 and download the published stage-1 outputs (~155 MB, checked by
SHA-256), then go to step 5:

```powershell
python python/stage1_r2.py fetch --base-url https://pub-4c6b0319cd5e4af2863629837ec177d4.r2.dev/censo-superior-br/v1/
```

## 3) Stage 1 — build the public tables

```powershell
cd censo-superior-br
$env:PYTHONPATH = "src"
python -m censo_publico.baixar
```

`baixar` downloads the INEP microdata listed in `raw/FONTES.tsv` and checks every source by SHA-256, including the IGC
spreadsheets and the e-MEC report that come with the repository (to refresh the e-MEC report, see
`censo-superior-br/ATUALIZACAO.md`). Then:

```powershell
python -m censo_publico.pipeline --config config/fontes.json --formatos parquet
cd ..
```

The model only needs 2021 and 2022. A smaller run downloads and builds just those years:

```powershell
cd censo-superior-br
$env:PYTHONPATH = "src"
python -m censo_publico.baixar --filtro superior_2021
python -m censo_publico.baixar --filtro superior_2022
python -m censo_publico.pipeline --config config/fontes.json --formatos parquet `
  --anos-ies 2021-2022 --anos-cursos 2021-2022 --anos-igc 2021-2022
cd ..
```

## 4) Check outputs

- `censo-superior-br/dados/manifesto.json`
- `censo-superior-br/dados/parquet/ies/ies_<year>.parquet` and `ies_sem_ano.parquet`
- `censo-superior-br/dados/parquet/cursos/cursos_<year>.parquet`
- `censo-superior-br/dados/parquet/igc/igc_<year>.parquet`

Row counts per year are listed in `censo-superior-br/README.md`.

## 5) Stage 2 — run the model

```powershell
python python/modeling_pipeline.py
```

Output: `outputs/model_comparison.csv`. Use `--parquet-root <folder>` to read another stage-1 output: the
`parquet` folder of that output, with its `manifesto.json` in the parent folder.

## Legacy consolidator

`python/consolidate_mec_public_data.py` is superseded by stage 1 and kept for reference only: it copies the raw
CSV/XLSX files to bronze/silver Parquet and does not produce the tables the model reads.
