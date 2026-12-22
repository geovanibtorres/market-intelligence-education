# Publicação dos dados no Cloudflare R2

**Estado: publicado.** A versão `v1` está no bucket `censo-superior-br` desde 18/12/2026 (40 objetos), com leitura
pública em <https://pub-4c6b0319cd5e4af2863629837ec177d4.r2.dev/censo-superior-br/v1/>. O envio e o download usam
`python/stage1_r2.py`, na raiz do repositório market-intelligence-education (ver o README da raiz).

As saídas não são versionadas no Git (o zip de 2025 sozinho passa de 100 MB). Elas são publicadas num bucket R2
com acesso de leitura público, junto com o manifesto; o repositório guarda o código e a lista de fontes.

## Layout no bucket

```
bucket censo-superior-br
  censo-superior-br/v1/
    LEIA-ME.txt
    manifesto.json
    parquet/ies/ies_2013.parquet … ies_2025.parquet, ies_sem_ano.parquet
    parquet/cursos/cursos_2013.parquet … cursos_2025.parquet
    parquet/igc/igc_2013.parquet … igc_2023.parquet
```

- Só Parquet (zstd). O TSV fica local; ele existe para carga em MySQL.
- `v1` é o schema atual. Uma mudança incompatível de colunas abre `v2`; `v1` continua disponível.
- O `manifesto.json` lista cada arquivo com caminho relativo, linhas, totais e SHA-256, além das fontes usadas.
  Quem consome confere o que baixou.
- O `LEIA-ME.txt` cita as fontes e o repositório.

## Gerar a versão de publicação

O `publish` só aceita Parquet e recusa Parquet na pasta que não esteja no manifesto. Em `censo-superior-br/`:

```powershell
$env:PYTHONPATH = "src"
python -m censo_publico.pipeline --config config/fontes.json --formatos parquet
```

A saída vai para `dados/`. Se essa pasta tiver Parquet de outra execução, gere numa pasta limpa.

## Enviar

Crie no painel do R2 um token de API com permissão Object Read & Write **só nesse bucket**. As credenciais ficam
no ambiente ou no `.env` da raiz do repositório (ignorado pelo Git), com os nomes de `.env.example`:
`CENSO_R2_ACCOUNT_ID`, `CENSO_R2_ACCESS_KEY_ID`, `CENSO_R2_SECRET_ACCESS_KEY` e `CENSO_R2_BUCKET` (padrão
`censo-superior-br`). Nunca no repositório.

Da raiz do repositório:

```powershell
python -B python/stage1_r2.py publish --source censo-superior-br/dados            # simulação: mostra o plano
python -B python/stage1_r2.py publish --source censo-superior-br/dados --execute
```

- Antes de enviar, confere cada Parquet contra o manifesto (bytes e SHA-256).
- Antes do primeiro envio, confere todos os objetos: se algum já existe com outro conteúdo, para sem enviar nada.
  Dados novos no mesmo schema (republicação do INEP, ano novo, atualização do e-MEC) exigem `--replace`.
- Envia os Parquet, depois o `LEIA-ME.txt` e por último o `manifesto.json`, e confirma cada objeto por tamanho e
  ETag.
- Não apaga nada do bucket: um arquivo que saiu da publicação fica lá até ser removido no painel.

Depois do envio, rode o `fetch` (abaixo) numa pasta vazia para conferir a leitura pública.

## Ler

Sem credenciais, pelo endereço público. O `fetch` baixa tudo, confere o SHA-256 e grava onde o modelo lê:

```powershell
python -B python/stage1_r2.py fetch --base-url https://pub-4c6b0319cd5e4af2863629837ec177d4.r2.dev/censo-superior-br/v1/
```

Para consultar sem baixar, com DuckDB (a extensão `httpfs` é instalada no primeiro uso):

```python
import duckdb, json, urllib.request
base = "https://pub-4c6b0319cd5e4af2863629837ec177d4.r2.dev/censo-superior-br/v1/"
# o r2.dev responde 403 ao User-Agent padrão do urllib
req = urllib.request.Request(base + "manifesto.json", headers={"User-Agent": "censo-superior-br-exemplo"})
m = json.load(urllib.request.urlopen(req))
arquivos = [base + a["caminho"] for s in m["saidas"] if s["tabela"] == "cursos" for a in s["arquivos"]]
duckdb.sql(f"SELECT NU_ANO_CENSO, SUM(QT_MAT) FROM read_parquet({arquivos}) GROUP BY 1 ORDER BY 1").show()
```

Por HTTP não há listagem de pasta, então os caminhos vêm do manifesto. Com credenciais de leitura pela API S3,
`read_parquet('s3://<bucket>/censo-superior-br/v1/parquet/cursos/*.parquet')` também funciona.

O `r2.dev` tem limite de taxa e a Cloudflare não o recomenda para produção. Se um download falhar, espere e rode o
`fetch` de novo: os arquivos já baixados e conferidos são pulados.
