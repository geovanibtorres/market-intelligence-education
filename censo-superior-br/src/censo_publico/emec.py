# -*- coding: utf-8 -*-
"""Relatório de Consulta Pública Avançada do e-MEC (dado público do MEC).

Formatos aceitos (detectados pelo conteúdo, não pela extensão):
  - HTML exportado pelo portal e-MEC (arquivo .xls baixado em "Consulta Avançada > Exportar");
  - .xlsx: o mesmo relatório aberto e salvo no Excel.

Em ambos os modos, espaços em sequência viram um e as bordas são aparadas (como o HTML é exibido), e
'Data do Ato de Criação da IES' vira data. Modos de conversão do HTML:
  - 'texto' (padrão): mantém o texto exibido pelo e-MEC;
  - 'excel' (compatibilidade): emula o Excel (pt-BR) abrindo o HTML e salvando como .xlsx:
      - texto que parece número vira número: só dígitos -> inteiro; dígitos separados por '.' -> inteiro com
        formato de milhar '#,##0'; vírgula decimal -> decimal;
      - depois o número volta a texto (_texto): ex. telefone 8005911306 -> '8.00591e+09';
        '343823.0331' -> '3.438.230.331'.
O .xlsx sempre passa por _texto.

Linhas repetidas: o export pode trazer a mesma IES repetida com diferença só em 'Endereço Sede', coluna que não
entra na saída. Fica a primeira ocorrência; se sobrar código repetido com outra diferença, o processo para.
"""
import datetime
import decimal
import re
from html.parser import HTMLParser

import openpyxl
import pandas as pd

ABA = "relatorio_consulta_publica_avan"
COLUNAS = [
    "Código Mantenedora", "Razão Social", "CNPJ", "Natureza Jurídica", "Código IES", "Instituição(IES)",
    "Sigla", "Telefone", "Sitio", "e-Mail", "Endereço Sede", "Município", "UF", "Organização Acadêmica",
    "Tipo de Credenciamento", "Categoria", "Categoria Administrativa", "Data do Ato de Criação da IES",
    "CI", "Ano CI", "CI-EaD", "Ano CI-EaD", "IGC", "Ano IGC", "Reitor/Dirigente Principal",
    "Representante Legal", "Sinalizações Vigentes", "Situação da IES",
]
DATA = "Data do Ato de Criação da IES"
COLUNA_DESCARTADA = "Endereço Sede"
# Códigos e anos: texto do inteiro, sem casas decimais.
CODIGOS_COMO_TEXTO = {"Código Mantenedora", "Código IES", "Ano CI", "Ano CI-EaD", "Ano IGC"}
MODOS = ("texto", "excel")


class ErroEmec(ValueError):
    pass


def _texto(v, explicita, formato="General"):
    """Valor de célula do Excel (tipos mistos) como texto.

    - códigos e anos (CODIGOS_COMO_TEXTO): inteiro sem casas decimais;
    - célula numérica com formato de milhar ('#,##0'): texto exibido em pt-BR, com até 15 dígitos
      significativos e ponto como separador (ex.: 4832340400 -> '4.832.340.400');
    - demais números: inteiro dentro do intervalo int32 fica inteiro; o resto vira double gravado com %g
      (6 dígitos significativos). Ex.: 1133222202 -> '1133222202'; 4436212828 -> '4.43621e+09'.
    """
    if v is None:
        return None
    if isinstance(v, bool):
        return str(v)
    if isinstance(v, (int, float)):
        inteiro = float(v).is_integer()
        if explicita:
            return str(int(v)) if inteiro else repr(float(v))
        if formato and "#,##0" in formato and "." not in formato.split("#,##0", 1)[1][:1]:
            n = int(decimal.Decimal("%.15g" % v)) if isinstance(v, float) else int(v)
            return f"{n:,}".replace(",", ".")
        if inteiro and -2**31 <= int(v) < 2**31:
            return str(int(v))
        return "%g" % v
    if isinstance(v, (datetime.datetime, datetime.date)):
        return v.strftime("%Y-%m-%d")
    # O fim do texto é aparado (mesma regra do IGC).
    s = str(v).rstrip(" ")
    return s if s != "" else None


def _data(v):
    if v is None:
        return None
    if isinstance(v, datetime.datetime):
        return v.date()
    if isinstance(v, datetime.date):
        return v
    if isinstance(v, str):
        for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
            try:
                return datetime.datetime.strptime(v.strip(), fmt).date()
            except ValueError:
                pass
    raise ErroEmec(f"data do e-MEC não reconhecida: {v!r}")


# ---------------------------------------------------------------- HTML do portal
_ESPACOS = re.compile(r"[ \t\r\n\f]+")
_INTEIRO = re.compile(r"^-?\d+$")
_MILHAR = re.compile(r"^-?\d+(?:\.\d+)+$")
_DECIMAL = re.compile(r"^-?\d+,\d+$")


def _exibido(s):
    """Texto como o HTML é exibido: espaços em sequência viram um; bordas aparadas."""
    s = _ESPACOS.sub(" ", s).strip()
    return s if s != "" else None


def _como_excel(s):
    """Valor e formato numérico que o Excel (pt-BR) atribui ao abrir o HTML. Retorna (valor, formato)."""
    if s is None:
        return None, "General"
    if _INTEIRO.match(s):
        return (int(s) if len(s.lstrip("-")) <= 15 else float(s)), "General"
    if _MILHAR.match(s):
        d = s.replace(".", "")
        return (int(d) if len(d.lstrip("-")) <= 15 else float(d)), "#,##0"
    if _DECIMAL.match(s):
        return float(s.replace(",", ".")), "General"
    return s, "General"


class _Tabela(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.linhas, self._lin, self._cel, self.texto_fora = [], None, None, []

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._lin = []
        elif tag in ("td", "th") and self._lin is not None:
            self._cel = []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._cel is not None:
            self._lin.append("".join(self._cel))
            self._cel = None
        elif tag == "tr" and self._lin is not None:
            self.linhas.append(self._lin)
            self._lin = None

    def handle_data(self, d):
        if self._cel is not None:
            self._cel.append(d)
        elif self._lin is None:
            self.texto_fora.append(d)


def _ler_html(caminho):
    with open(caminho, encoding="utf-8") as f:
        p = _Tabela()
        p.feed(f.read())
    if not p.linhas:
        raise ErroEmec("HTML do e-MEC sem tabela")
    cab = [_exibido(c) or "" for c in p.linhas[0]]
    linhas = [ln for ln in p.linhas[1:] if any(c.strip() for c in ln)]
    topo = _ESPACOS.sub(" ", " ".join(p.texto_fora).replace("\xa0", " "))
    m_tot = re.search(r"Total de Registro\(s\)\s*:\s*(\d+)", topo)
    m_dt = re.search(r"Relat[óo]rio Processado\s*:\s*(\d{2}/\d{2}/\d{4})\s*-\s*(\d{2}:\d{2}:\d{2})", topo)
    meta = {"formato": "html", "processado_em": f"{m_dt.group(1)} {m_dt.group(2)}" if m_dt else None,
            "total_declarado": int(m_tot.group(1)) if m_tot else None, "linhas_lidas": len(linhas)}
    if meta["total_declarado"] is None or meta["total_declarado"] != len(linhas):
        raise ErroEmec(f"e-MEC: total declarado {meta['total_declarado']} != linhas lidas {len(linhas)}")
    return cab, linhas, meta


def _registros_html(caminho, modo):
    cab, linhas, meta = _ler_html(caminho)
    if cab != COLUNAS:
        raise ErroEmec(f"cabeçalho do e-MEC mudou: {cab}")
    regs = []
    for ln in linhas:
        if len(ln) != len(COLUNAS):
            raise ErroEmec(f"linha do e-MEC com {len(ln)} colunas")
        d = {}
        for c, bruto in zip(COLUNAS, ln):
            s = _exibido(bruto)
            if c == DATA:
                d[c] = _data(s)
            elif modo == "texto":
                d[c] = s
            else:
                v, fmt = _como_excel(s)
                d[c] = _texto(v, c in CODIGOS_COMO_TEXTO, fmt)
        regs.append(d)
    return regs, meta


# ---------------------------------------------------------------- xlsx (relatório salvo no Excel)
def _registros_xlsx(caminho):
    wb = openpyxl.load_workbook(caminho, read_only=True, data_only=True)
    ws = wb[ABA]
    linhas = ws.iter_rows()
    cab = [c.value for c in next(linhas)]
    if cab[:len(COLUNAS)] != COLUNAS:
        raise ErroEmec(f"cabeçalho do e-MEC mudou: {cab}")
    regs = []
    for celulas in linhas:
        r = [c.value for c in celulas]
        if all(v is None for v in r):
            continue
        d = {}
        for i, c in enumerate(COLUNAS):
            if c == DATA:
                d[c] = _data(r[i])
            else:
                d[c] = _texto(r[i], c in CODIGOS_COMO_TEXTO, getattr(celulas[i], "number_format", "General"))
        regs.append(d)
    wb.close()
    return regs, {"formato": "xlsx", "processado_em": None, "total_declarado": None, "linhas_lidas": len(regs)}


def ler(caminho, modo="texto"):
    """DataFrame com as 28 colunas do relatório, uma linha por 'Código IES'. Metadados em df.attrs['emec']."""
    if modo not in MODOS:
        raise ErroEmec(f"modo do e-MEC inválido: {modo}")
    with open(caminho, "rb") as f:
        inicio = f.read(4)
    if inicio.startswith(b"PK"):
        regs, meta = _registros_xlsx(caminho)
    else:
        regs, meta = _registros_html(caminho, modo)
    df = pd.DataFrame(regs, columns=COLUNAS)
    if df["Código IES"].isna().any():
        raise ErroEmec("e-MEC: 'Código IES' nulo")
    chave = [c for c in COLUNAS if c != COLUNA_DESCARTADA]
    antes = len(df)
    repetidos = sorted(df.loc[df["Código IES"].duplicated(keep=False), "Código IES"].unique(), key=int)
    df = df.drop_duplicates(subset=chave, keep="first").reset_index(drop=True)
    if df["Código IES"].duplicated().any():
        resto = sorted(df.loc[df["Código IES"].duplicated(keep=False), "Código IES"].unique(), key=int)
        raise ErroEmec(f"e-MEC: códigos repetidos com diferenças além de '{COLUNA_DESCARTADA}': {resto}")
    meta.update({"modo": modo, "linhas_unicas": len(df), "linhas_repetidas_removidas": antes - len(df),
                 "codigos_repetidos": repetidos})
    df.attrs["emec"] = meta
    return df
