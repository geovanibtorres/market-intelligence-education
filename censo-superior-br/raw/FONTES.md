# Fontes brutas

[FONTES.tsv](FONTES.tsv) lista cada arquivo usado pelo pipeline com URL, bytes, SHA-256 e data de obtenção. É a
referência do `python -m censo_publico.baixar`, que baixa o que falta e confere tudo. Os microdados não são
versionados (ver `.gitignore`); o IGC e a exportação do e-MEC são versionados em `raw/igc/` e `raw/emec/`, com os
mesmos bytes registrados no TSV.

Páginas oficiais:
- Microdados do Censo da Educação Superior (INEP):
  https://www.gov.br/inep/pt-br/acesso-a-informacao/dados-abertos/microdados/censo-da-educacao-superior
- Indicadores de Qualidade da Educação Superior, IGC (INEP):
  https://www.gov.br/inep/pt-br/acesso-a-informacao/dados-abertos/indicadores-educacionais/indicadores-de-qualidade-da-educacao-superior
- e-MEC (Consulta Pública Avançada, exportação de IES): https://emec.mec.gov.br

Notas:
- **Microdados:** os zips do INEP trazem um arquivo md5; o pipeline confere o md5 de cada CSV antes de usá-lo. O
  2023 foi republicado com dados novos em 30/12/2025. O 2024 foi reembalado em 10/07/2026 com os mesmos CSVs.
- **IGC:** não há md5 oficial; vale o SHA-256. Não houve IGC 2020 e o IGC 2024 não foi publicado (verificado em
  15/12/2026).
- **e-MEC:** exportado à mão (Consulta Avançada > Instituição de Ensino Superior > situação "Ativa" > Exportar). O
  nome é fixo e o arquivo é sobrescrito a cada atualização; atualize a linha dele no TSV e versione o arquivo novo.

Os dados são públicos. Ao usá-los, cite as fontes: INEP/MEC — Censo da Educação Superior; INEP — Índice Geral de
Cursos (IGC); MEC — Cadastro e-MEC.
