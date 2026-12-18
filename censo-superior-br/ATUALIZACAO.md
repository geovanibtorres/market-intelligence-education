# Atualização periódica das fontes

Como obter e atualizar cada fonte pública e regenerar as saídas. Os passos assumem a raiz do projeto como pasta
atual e `PYTHONPATH=src` (PowerShell: `$env:PYTHONPATH = "src"`). Depois de qualquer atualização:
1. confira o `dados/manifesto.json` (fontes, linhas e totais);
2. registre a fonte nova em [raw/FONTES.tsv](raw/FONTES.tsv) (URL, bytes, SHA-256 e data) e confira tudo com
   `python -m censo_publico.baixar --verificar`.

## Primeira execução

1. `python -m censo_publico.baixar` baixa os microdados do INEP e confere bytes e SHA-256 de cada arquivo, inclusive
   do IGC e do e-MEC, que já vêm no repositório.
2. Para usar um e-MEC mais recente, exporte-o (abaixo) para `raw/emec/relatorio_consulta_publica_avancada_ies.xls`,
   atualize a linha dele em `raw/FONTES.tsv` e versione o arquivo novo.
3. `python -m censo_publico.pipeline --config config/fontes.json`.

## e-MEC (cadastro vigente das IES)

O relatório do e-MEC é um retrato do dia da extração. Ele é aplicado a **todos os anos** da tabela `ies`
(precedência sobre o Censo nos cadastrais). Por isso cada atualização regenera a `ies` inteira, mas não mexe em
`cursos` nem em `igc`.

1. Em https://emec.mec.gov.br, entre em **Consulta Avançada**, escolha **Instituição de Ensino Superior**, filtre
   a situação "Ativa" e use **Exportar**.
   - O arquivo baixado tem extensão `.xls`, mas é HTML. Não abra nem salve no Excel: o pipeline lê o HTML.
2. Salve **por cima** de `raw/emec/relatorio_consulta_publica_avancada_ies.xls`. O nome é fixo; o pipeline sempre
   usa a versão vigente.
3. Rode `python -m censo_publico.pipeline --config config/fontes.json --tabelas ies`.
4. O pipeline para, sem gravar nada, se:
   - o cabeçalho de 28 colunas mudou;
   - o "Total de Registro(s)" do relatório é diferente das linhas lidas;
   - o mesmo "Código IES" aparece com diferenças além de "Endereço Sede", coluna que não entra na saída.

     Repetições que só diferem nessa coluna são removidas, e a primeira fica. O manifesto registra os códigos
     repetidos, a data "Relatório Processado" e o total.
5. Compare as linhas sem ano (`ies_sem_ano`) e as contagens com a execução anterior no manifesto. As linhas com ano
   não mudam de quantidade; só mudam as colunas vindas do e-MEC.

Opção `emec_modo`:
- `"texto"` (padrão, `config/fontes.json`): mantém o texto exibido pelo e-MEC. Ex.: telefone `8005911306`.
- `"excel"` (`config/fontes_compat.json`): emula a conversão que o Excel faz ao abrir o HTML. Ex.: o telefone
  `8005911306` vira `8.00591e+09`. Serve para reproduzir saídas geradas com essa regra.

## IGC de um ano novo

Verificado em 15/12/2026: o INEP ainda não publicou o IGC 2024 (não há IGC 2020).

1. Na página dos Indicadores de Qualidade da Educação Superior do INEP, copie a URL da planilha do ano e inclua a
   linha em `raw/FONTES.tsv` (arquivo `igc/<nome publicado>`, URL, bytes e SHA-256 do arquivo baixado). Rode
   `python -m censo_publico.baixar --filtro igc/`.
2. Em `config/fontes.json` (e em `config/fontes_compat.json`, se usar):
   - inclua o ano em `igc.extras`, por exemplo
     `"2024": {"arquivo": "IGC_2024.xlsx", "abas": ["IGC"], "tipos_como": 2023}`, com o nome da aba do arquivo;
   - estenda `anos.igc` (ex.: `"2013-2024"`).
3. Rode `python -m censo_publico.pipeline --config config/fontes.json --tabelas igc --anos-igc 2024`.
4. O pipeline para nestes casos:
   - um cabeçalho que não conhece. Revise o mapeamento em `src/censo_publico/igc.py` (`ALIASES`); é mudança de
     código;
   - a coluna de ano do arquivo é diferente do ano pedido.

## Censo de um ano novo

1. Inclua o zip em `raw/FONTES.tsv` (URL na página de microdados do INEP; o nome muda entre anos, ex.:
   `microdados_censo_educacao_superior_2025.zip`) e rode `python -m censo_publico.baixar --filtro microdados/`.
   O pipeline confere o md5 de cada CSV contra o arquivo md5 do pacote.
2. Leia o Leia-me e o dicionário (Anexo I): veja encoding, variáveis novas, renomeadas e descontinuadas.
   - O pipeline detecta o layout (2013–2024 ou 2025+);
   - ele para se faltar uma coluna usada.
3. Em `config/fontes.json`, inclua o zip em `microdados.arquivos` e estenda `anos.ies` e `anos.cursos`.
4. Rode `python -m censo_publico.pipeline --config config/fontes.json --tabelas ies,cursos --anos-cursos <ano>`.
   - A `ies` é regenerada em todos os anos, porque `classificacao` e as linhas sem ano dependem do conjunto de
     anos.
   - Os cursos são gerados só no ano novo.
5. Confira os totais do ano novo contra as Notas Estatísticas do INEP: IES, docentes, cursos, matrículas e vagas
   de graduação (`TP_NIVEL_ACADEMICO = '1'`).

## Republicação pelo INEP

O INEP republica pacotes. Quando o SHA-256 muda, o `baixar` não substitui nada: guarda o download como
`<arquivo>.novo` e termina com erro. Compare o conteúdo antes de aceitar:
- se os CSVs são os mesmos (o md5 de cada CSV está no arquivo md5 do pacote), basta trocar o arquivo e atualizar a
  linha do TSV. Foi o caso do pacote 2024 em 10/07/2026: reembalado sem compressão, com o Leia-me atualizado e uma
  Nota informativa, e os mesmos CSVs;
- se os dados mudaram (ex.: o 2023, republicado em 30/12/2025), troque o arquivo, atualize o TSV e rode de novo
  aquele ano. A `ies` sempre roda inteira.
