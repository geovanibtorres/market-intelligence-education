# Publicação dos dados no Cloudflare R2

**Estado: desenho.** O envio é feito no ambiente de quem publica, com as credenciais de lá. Nada deste documento foi
executado. No repositório market-intelligence-education, o envio e o download usam `python/stage1_r2.py` (raiz do
repositório; ver o README da raiz), que segue este layout.

As saídas não são versionadas no Git (o zip de 2025 sozinho passa de 100 MB). Elas são publicadas num bucket R2
com acesso de leitura público, e o repositório guarda só o código, a lista de fontes e o manifesto.

## Layout no bucket

```
censo-superior-br/
  v1/
    manifesto.json
    parquet/ies/ies_2013.parquet … ies_2025.parquet, ies_sem_ano.parquet
    parquet/cursos/cursos_2013.parquet … cursos_2025.parquet
    parquet/igc/igc_2013.parquet … igc_2023.parquet
```

- Só Parquet (zstd). O TSV fica local; ele existe para carga em MySQL.
- `v1` é o schema atual. Uma mudança incompatível de colunas abre `v2`; `v1` continua disponível.
- O `manifesto.json` lista cada arquivo com caminho relativo, linhas, totais e SHA-256, além das fontes usadas.
  Quem consome confere o que baixou.

## Gerar a versão de publicação

Numa pasta de saída limpa, para que o manifesto liste só o que será enviado:

```powershell
$env:PYTHONPATH = "src"
python -m censo_publico.pipeline --config config/fontes.json --formatos parquet --saida dados_publicacao
```

## Enviar

Crie no painel do R2 um token de API com escrita **só nesse bucket**. A Access Key, o Secret e o Account ID ficam
em variáveis de ambiente ou no gerenciador de credenciais da máquina, nunca no repositório. Exemplo com a AWS CLI
(o R2 tem API compatível com S3):

```powershell
aws s3 sync dados_publicacao s3://<bucket>/censo-superior-br/v1/ `
  --endpoint-url https://<account_id>.r2.cloudflarestorage.com --delete
```

`--delete` remove do bucket arquivos que não existem mais na saída; confira o que será apagado com `--dryrun` antes.
Depois do envio, baixe o `manifesto.json` publicado e confira o SHA-256 de alguns arquivos.

## Ler

Com o acesso público ligado (subdomínio `r2.dev` ou domínio próprio):

```python
import duckdb, json, urllib.request
base = "https://<dominio>/censo-superior-br/v1/"
m = json.load(urllib.request.urlopen(base + "manifesto.json"))
arquivos = [base + a["caminho"] for s in m["saidas"] if s["tabela"] == "cursos" for a in s["arquivos"]]
duckdb.sql(f"SELECT NU_ANO_CENSO, SUM(QT_MAT) FROM read_parquet({arquivos}) GROUP BY 1 ORDER BY 1").show()
```

Por HTTP não há listagem de pasta, então os caminhos vêm do manifesto. Com credenciais de leitura pela API S3,
`read_parquet('s3://<bucket>/censo-superior-br/v1/parquet/cursos/*.parquet')` também funciona.
