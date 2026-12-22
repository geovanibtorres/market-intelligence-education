# censo-superior-br

[English below](#english)

Pipeline reprodutível que unifica o **Censo da Educação Superior (INEP)** de 2013 a 2025, o **IGC (INEP)** e o
cadastro do **e-MEC** em tabelas anuais com um schema único, em Python/DuckDB. Usa apenas dados públicos.

Em 2025 o INEP mudou o layout dos microdados (tabelas de curso, aluno, docente e local de oferta). O pipeline lê os
dois layouts e reconstrói, em 2025+, o mesmo grão dos anos anteriores, para que a série continue comparável.

## Estrutura

```
config/fontes.json          fontes, anos e opções (modo padrão)
config/fontes_compat.json   modo compatível (ver "Modos")
raw/FONTES.tsv              URL, bytes e SHA-256 de cada fonte bruta
raw/FONTES.md               páginas oficiais e notas sobre as fontes
raw/microdados/             microdados do INEP (não versionados; baixados por censo_publico.baixar)
raw/igc/, raw/emec/         IGC (INEP) e exportação do e-MEC (versionados; conferidos pelo baixar)
src/censo_publico/          código
tests/                      testes das regras
docs/PUBLICACAO_R2.md       publicação das saídas num bucket Cloudflare R2
ATUALIZACAO.md              como atualizar e-MEC, IGC e Censo de um ano novo
dados/                      saída (não versionada): parquet/<tabela>/, tsv/<tabela>/ e manifesto.json
```

## Como rodar

Requisitos: Python 3.12+ e `pip install -r requirements.txt` (duckdb, pandas, openpyxl, pyarrow).

```powershell
$env:PYTHONPATH = "src"
python -m censo_publico.baixar                                  # microdados do INEP; confere também IGC e e-MEC (SHA-256)
# o e-MEC versionado é a exportação de 11/12/2026; para atualizá-lo, ver ATUALIZACAO.md
python -m censo_publico.pipeline --config config/fontes.json    # tudo
python -m unittest discover -s tests                            # testes
```

Opções de linha de comando:
- `--tabelas ies,cursos,igc`;
- `--anos-ies`, `--anos-cursos` e `--anos-igc` (ex.: `2013-2025` ou `2019,2021`);
- `--formatos parquet,tsv`; `--tsv-sem-gzip`;
- `--saida <pasta>` e `--trabalho <pasta>` para os temporários.

Execuções parciais atualizam o manifesto sem perder os outros anos. O DuckDB roda com 3 GB de memória e 4 threads,
com o spill limitado à pasta de trabalho. A execução completa levou de 14 a 28 minutos nas medições e usa cerca de
2 GB de disco temporário, mais uns 400 MB de saída (Parquet e TSV).

## Modos

| Opção | Padrão (`config/fontes.json`) | Compatível (`config/fontes_compat.json`) |
|---|---|---|
| `emec_modo` | `texto`: o texto exibido pelo e-MEC (telefone `8005911306`) | `excel`: a conversão que o Excel faz ao abrir o HTML (telefone `8.00591e+09`) |
| `corrigir_co_cine_rotulo_2020` | `true`: em 2020, `CO_CINE_ROTULO` vem de `CO_CINE_ROTULO2` | `false`: `CO_CINE_ROTULO` fica NULL em 2020 |
| `mapear_rvoutros` | `true`: em 2025+, `QT_*_RVOUTROS` vem de `QT_*_RVOUTRA` | `true` |

O modo compatível reproduz saídas geradas com essas regras antes do modo padrão. Entre os dois modos mudam só
a coluna `Telefone` da `ies` (1.969 linhas na medição de 15/12/2026) e `CO_CINE_ROTULO` de 2020 em `cursos`
(344.691 linhas, NULL no modo compatível); contagens, schema e demais colunas são iguais.

## Tabelas geradas

| Tabela | Grão | Chave única (medida) | Colunas | Anos |
|---|---|---|---|---|
| `ies` | IES × ano do Censo, mais as IES que só constam no e-MEC (ano nulo) | `Cod_IES`, `NU_ANO_CENSO` | 101 | 2013–2025 |
| `cursos` | curso × dimensão (1 presencial; 2 EAD por município; 3 EAD Brasil; 4 exterior) × município | `NU_ANO_CENSO`, `CO_CURSO`, `TP_DIMENSAO`, `CO_MUNICIPIO` (nulo na maior parte das dimensões 3 e 4) | 188 | 2013–2025 |
| `igc` | IES × ano do IGC | `cod_ies`, `ano_igc` | 14 | 2013–2023 (2020 = IGC 2019) |

Arquivos:
- `dados/parquet/<tabela>/<tabela>_<ano>.parquet` (zstd), um por ano. `ies_sem_ano` traz as IES que só constam no
  e-MEC;
- o mesmo em `dados/tsv/` (gzip, formato do `LOAD DATA` do MySQL: TAB, `\N` = NULL, escapes com barra invertida);
- `dados/manifesto.json`: fontes (md5 e SHA-256), parâmetros, linhas, totais e SHA-256 de cada arquivo.

Tipos:
- códigos e textos são VARCHAR, com zeros à esquerda preservados;
- quantidades `QT_*` e `classificacao` são BIGINT; `Data_Criacao_IES` é DATE;
- no IGC, `conceito_graduacao` e `igc_continuo` são DOUBLE, `num_cursos_cpc_trienio` é BIGINT e o resto é VARCHAR.

Os nomes das colunas são estáveis, inclusive grafias herdadas como `Cod_Mantenodora`. Mudança incompatível de
colunas vira uma nova versão do schema.

Linhas por ano (`ies` com o e-MEC de 11/12/2026):

| Ano | ies | cursos | matrículas (QT_MAT) | igc |
|---|---|---|---|---|
| 2013 | 2.391 | 66.126 | 7.322.964 | 2.021 |
| 2014 | 2.368 | 73.569 | 7.839.765 | 2.042 |
| 2015 | 2.364 | 81.156 | 8.033.574 | 2.109 |
| 2016 | 2.407 | 92.866 | 8.052.254 | 2.132 |
| 2017 | 2.448 | 119.798 | 8.290.911 | 2.083 |
| 2018 | 2.537 | 182.892 | 8.451.748 | 2.071 |
| 2019 | 2.608 | 253.139 | 8.604.526 | 2.090 |
| 2020 | 2.457 | 344.691 | 8.680.945 | 2.090 |
| 2021 | 2.574 | 444.786 | 8.987.120 | 2.012 |
| 2022 | 2.595 | 573.019 | 9.444.116 | 2.023 |
| 2023 | 2.580 | 671.610 | 9.977.217 | 2.101 |
| 2024 | 2.561 | 720.349 | 10.227.266 | — |
| 2025 | 2.550 | 743.955 | 10.639.514 | — |
| sem ano | 478 | — | — | — |

## Regras

**Leitura dos microdados**
- O md5 de cada CSV é conferido contra o arquivo md5 do pacote.
- Encoding: com BOM é UTF-8 (2025+); sem BOM é Windows-1252 (2013–2024).
- O texto do CSV fica bruto: sem trim, e zeros à esquerda preservados.

**IES**
- União dos anos com FULL JOIN do e-MEC por código da IES (o e-MEC tem precedência nos cadastrais).
- `UPPER` nos nomes; rótulos de categoria administrativa e organização acadêmica quando o e-MEC não tem a IES.
- `classificacao` = RANK por ano decrescente, com nulo por último.
- Códigos de IES repetidos no e-MEC que só diferem em "Endereço Sede" (coluna que não entra na saída): fica a
  primeira linha.
- 2025: docentes vêm da `tabela_docente` (nível IES); `QT_DOC_EXE` = `QT_DOC_TOTAL`; meso e microrregião ficam
  NULL (o INEP passou a usar Regiões Geográficas).

**Cursos**
- Até 2024: as 8 colunas derivadas (presencial e EAD), `UPPER` em `NO_CURSO`/`NO_CINE_ROTULO` e as 188 colunas do
  layout. Colunas que não existem no ano ficam NULL.
- 2025+: o grão das dimensões 1–4 é reconstruído a partir de `tabela_curso` + `tabela_aluno` (níveis 2 e 3):
  - presencial = diurno + integral + noturno;
  - semipresencial mantém o código 3 e entra em `*_EAD` (total − presencial);
  - `-` (supressão) = NULL, e o ponto de milhar é removido;
  - 15 variáveis sem fonte no layout novo ficam NULL.

**IGC**
- Tipo declarado por campo e por ano; na união, campo com tipos diferentes vira texto.
- Real que vira texto usa `%.17g` com arredondamento de metade para cima; o fim do texto do Excel é aparado.
- Em campo numérico, texto vira NULL, exceto `-`, que vira 0.
- 2013–2016: as três abas do INEP (Universidades, Centros, Faculdades) formam a base do ano.
- 2017: ano nulo vira 2017. Não houve IGC 2020: 2020 é o IGC 2019 rotulado como 2020. Para não gerar 2020, use
  `"igc": "2013-2019,2021-2023"` em `anos`.

## Validação

- Os totais de 2025 batem com as Notas Estatísticas do INEP: 2.550 IES; 382.810 docentes; graduação com 45.748
  cursos, 10.639.174 matrículas e 25.903.675 vagas.
- O pipeline para, sem gravar, se: o md5 de um CSV não confere; falta uma coluna usada; um `QT_*` tem valor não
  numérico; a chave (`Cod_IES`, ano) se repete; o e-MEC declara um total diferente das linhas lidas; o IGC traz
  cabeçalho desconhecido ou ano trocado; o arquivo gravado tem número de linhas diferente da tabela.
- Os testes (`tests/`) cobrem a conversão do e-MEC, os tipos do IGC, a ida e volta do TSV, o manifesto e o download
  das fontes.

## Limitações conhecidas

- O INEP republica arquivos (ver [ATUALIZACAO.md](ATUALIZACAO.md)); o manifesto registra o md5/SHA-256 de cada
  fonte usada.
- O e-MEC é um retrato do dia da extração, aplicado a todos os anos. Uma IES que deixou de estar ativa perde os
  dados do e-MEC também nos anos em que existia.
- 2025: `QT_*_RVOUTROS` vem de `RVOUTRA` (renomeação do INEP, magnitude conferida com 2024).
- Não há IGC 2024 publicado (verificado em 15/12/2026). O ano entra pela config quando sair.

## Publicação dos dados

As saídas não vão para o Git; ver [docs/PUBLICACAO_R2.md](docs/PUBLICACAO_R2.md).

## Licença

O código está sob a licença MIT ([LICENSE](../LICENSE), na raiz do repositório). A licença não cobre os dados: as
fontes são dados públicos do INEP e do MEC, e as saídas publicadas derivam delas. Ao usar os dados, cite as fontes
([raw/FONTES.md](raw/FONTES.md)).

---

## English

**censo-superior-br** is a reproducible Python/DuckDB pipeline that unifies Brazil's Higher Education Census (INEP
microdata, 2013–2025), the IGC quality index (INEP) and the e-MEC institution registry into yearly tables with a
single schema. It uses public data only. INEP changed the microdata layout in 2025; the pipeline reads both layouts
and rebuilds the pre-2025 grain so the series stays comparable.

Quick start (Python 3.12+):

```powershell
pip install -r requirements.txt
$env:PYTHONPATH = "src"
python -m censo_publico.baixar                                  # downloads the INEP microdata, checks every source by SHA-256
# the versioned e-MEC report was exported on 11/12/2026; to refresh it, see ATUALIZACAO.md
python -m censo_publico.pipeline --config config/fontes.json
python -m unittest discover -s tests
```

Outputs: one Parquet (zstd) and one gzipped TSV file per table and year under `dados/`, plus `dados/manifesto.json`
with sources, row counts, totals and SHA-256 hashes. Tables:
- `ies`: one row per institution and census year, plus institutions found only in e-MEC;
- `cursos`: one row per course, dimension (on-site, distance learning by municipality, distance learning national,
  abroad) and municipality;
- `igc`: one row per institution and IGC year.

`config/fontes.json` is the default mode (e-MEC text as displayed, 2020 CINE label fixed).
`config/fontes_compat.json` reproduces outputs built with the earlier rules.

Validation: 2025 totals match INEP's official statistical notes (2,550 institutions; 10,639,174 undergraduate
enrollments). The pipeline stops on md5 mismatches, missing columns, non-numeric counts, duplicate keys and unknown
headers.

License: MIT for the code ([LICENSE](../LICENSE)). It does not cover the data, which is public (INEP/MEC); please
cite the sources. Detailed docs are in Portuguese:
[ATUALIZACAO.md](ATUALIZACAO.md), [raw/FONTES.md](raw/FONTES.md), [docs/PUBLICACAO_R2.md](docs/PUBLICACAO_R2.md).
