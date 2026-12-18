"""Parity harness for the model: compares two stage-1 outputs through the model's own data path and fits.

Run from the repository root (bytecode off, so tracked .pyc files are not rewritten):

    python -B python/parity_check.py --base <parquet_root> [--base-mysql-rounding] \
        --cand <parquet_root> [--cand-mysql-rounding] --out <folder> [--rtol 1e-6] [--negative-control]

For each side it records: n per year and the set of Cod_IES; descriptives of every model column before the
transformations; R² of Panel_FE/Panel_RE from run_panel_models; coefficients and standard errors of the
same fits; MSE/R² of run_rf. Values within rtol (relative) or 1e-12 (absolute) are EQUAL. Every metric enters the
verdict; cat_priv is constant (1) in the sample and sm.add_constant skips the constant, so cat_priv is the
intercept. It also records domain checks of the SQL port (code values, IGC and ies x cursos joins by text and by
number, duplicate keys in the sample). Writes <out>/parity.json and <out>/parity.md; exit code 0 when everything
compared is EQUAL, 1 otherwise, 2 on a measurement failure (including any error while measuring or reporting).
"""
import argparse
import json
import math
import sys
from pathlib import Path

import statsmodels.api as sm
from linearmodels.panel import PanelOLS, RandomEffects

import analytical_dataset as ad
import modeling_pipeline as mp

COLUMNS = ["taxa_evasao", "cat_uni_priv", "cat_cu_priv", "igc_continuo", "peso_ead", "peso_apoio_social",
           "peso_ativ_extracur", "matriculas", "cat_priv"]
ABS_TOL = 1e-12


class MeasurementError(RuntimeError):
    pass


def domain_checks(parquet_root, mysql_rounding):
    """Codes compared numerically by the port, the IGC and ies x cursos joins and key uniqueness, on 2021-2022."""
    con = ad.connect(parquet_root, mysql_rounding=mysql_rounding, verify=False)
    try:
        where = "WHERE NU_ANO_CENSO IN ('2021', '2022')"
        out = {}
        for col in ("TP_MODALIDADE_ENSINO", "TP_GRAU_ACADEMICO", "TP_NIVEL_ACADEMICO",
                    "TP_CATEGORIA_ADMINISTRATIVA", "TP_ORGANIZACAO_ACADEMICA"):
            rows = con.execute(f"SELECT {col}, COUNT(*) FROM EXT_TB_IES_CURSOS_BR {where} "
                               f"GROUP BY 1 ORDER BY 1 NULLS LAST").fetchall()
            out[f"values.{col}"] = {("NULL" if v is None else repr(v)): n for v, n in rows}
        text_join, numeric_join = con.execute(f"""
            SELECT
                COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM EXT_TB_IES_IGC_BR g
                    WHERE g.cod_ies = c.CO_IES AND g.ano_igc = c.NU_ANO_CENSO)),
                COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM EXT_TB_IES_IGC_BR g
                    WHERE num(g.cod_ies) = num(c.CO_IES) AND num(g.ano_igc) = num(c.NU_ANO_CENSO)))
            FROM (SELECT DISTINCT CO_IES, NU_ANO_CENSO FROM EXT_TB_IES_CURSOS_BR {where}) c""").fetchone()
        out["igc_join.text"] = text_join
        out["igc_join.numeric"] = numeric_join
        text_join, numeric_join, total = con.execute(f"""
            SELECT
                COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM EXT_TB_IES_BR i
                    WHERE i.Cod_IES = c.CO_IES AND i.NU_ANO_CENSO = c.NU_ANO_CENSO)),
                COUNT(*) FILTER (WHERE EXISTS (SELECT 1 FROM EXT_TB_IES_BR i
                    WHERE num(i.Cod_IES) = num(c.CO_IES) AND num(i.NU_ANO_CENSO) = num(c.NU_ANO_CENSO))),
                COUNT(*)
            FROM (SELECT DISTINCT CO_IES, NU_ANO_CENSO FROM EXT_TB_IES_CURSOS_BR {where}) c""").fetchone()
        out["ies_cursos_join.text"] = text_join
        out["ies_cursos_join.numeric"] = numeric_join
        out["ies_cursos_join.total"] = total
        out["duplicate_keys.recorte"] = con.execute(
            f"SELECT COUNT(*) FROM (SELECT Cod_IES, NU_ANO_CENSO FROM ({ad.RECORTE_SQL}) r "
            f"GROUP BY ALL HAVING COUNT(*) > 1)").fetchone()[0]
        return out
    finally:
        con.close()


def measure(parquet_root, mysql_rounding):
    raw = ad.load_recorte(parquet_root, mysql_rounding=mysql_rounding)
    metrics, ids = {}, sorted(raw["Cod_IES"].astype(str).unique())
    for year, n in raw.groupby("NU_ANO_CENSO").size().items():
        metrics[f"n.{int(year)}"] = int(n)
    metrics["n.total"] = int(len(raw))
    for col in COLUMNS:
        s = raw[col].astype(float)
        for stat, value in (("count", s.count()), ("mean", s.mean()), ("std", s.std()),
                            ("min", s.min()), ("max", s.max())):
            metrics[f"desc.{col}.{stat}"] = float(value)

    panel = mp.transform(mp.prepare(raw.copy()))
    reported = mp.run_panel_models(panel)
    y = panel["taxa_evasao"]
    X = sm.add_constant(panel.drop(columns=["taxa_evasao"]).astype(float))
    fits = {"Panel_FE": PanelOLS(y, X, check_rank=False).fit(cov_type="robust"),
            "Panel_RE": RandomEffects(y, X, check_rank=False).fit(cov_type="robust")}
    for name, value in zip(reported["model"], reported["value"]):
        if float(fits[name].rsquared) != value:
            raise MeasurementError(f"{name}: replicated R² {fits[name].rsquared} differs from model {value}")
        metrics[f"{name}.rsquared"] = value
        for term, coef in fits[name].params.items():
            metrics[f"{name}.params.{term}"] = float(coef)
        for term, se in fits[name].std_errors.items():
            metrics[f"{name}.std_errors.{term}"] = float(se)
    rf = mp.run_rf(panel)
    for metric, value in zip(rf["metric"], rf["value"]):
        metrics[f"RandomForest.{metric}"] = value
    return {"parquet_root": str(parquet_root), "mysql_rounding": mysql_rounding, "metrics": metrics,
            "cod_ies": ids, "domain": domain_checks(parquet_root, mysql_rounding)}


def _equal(a, b, rtol):
    if a is None or b is None:
        return a is b
    if isinstance(a, float) and isinstance(b, float) and math.isnan(a) and math.isnan(b):
        return True
    diff = abs(a - b)
    return diff <= ABS_TOL or diff <= rtol * max(abs(a), abs(b))


def compare(base, cand, rtol):
    rows = []
    for key in sorted(set(base) | set(cand)):
        a, b = base.get(key), cand.get(key)
        rows.append({"key": key, "base": a, "cand": b,
                     "abs_diff": None if a is None or b is None else abs(a - b),
                     "status": "EQUAL" if _equal(a, b, rtol) else "DIFF"})
    return rows


def write_report(out_dir, result):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "parity.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    lines = [f"# Parity: {result['verdict']}", "",
             f"- base: `{result['base']['parquet_root']}` (mysql_rounding={result['base']['mysql_rounding']})",
             f"- cand: `{result['cand']['parquet_root']}` (mysql_rounding={result['cand']['mysql_rounding']})",
             f"- rtol: {result['rtol']}; Cod_IES only in base: {len(result['cod_ies_only_base'])}; "
             f"only in cand: {len(result['cod_ies_only_cand'])}",
             f"- negative control: {result.get('negative_control', 'not run')}", "",
             "| key | base | cand | abs diff | status |", "|---|---|---|---|---|"]
    lines += [f"| {r['key']} | {r['base']} | {r['cand']} | {r['abs_diff']} | {r['status']} |"
              for r in result["rows"]]
    (out_dir / "parity.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", required=True)
    ap.add_argument("--base-mysql-rounding", action="store_true")
    ap.add_argument("--cand", required=True)
    ap.add_argument("--cand-mysql-rounding", action="store_true")
    ap.add_argument("--out", required=True)
    ap.add_argument("--rtol", type=float, default=1e-6)
    ap.add_argument("--negative-control", action="store_true",
                    help="also check that a perturbation of 10*rtol in one metric is reported as DIFF")
    a = ap.parse_args(argv)
    try:
        base = measure(Path(a.base), a.base_mysql_rounding)
        cand = measure(Path(a.cand), a.cand_mysql_rounding)
        return _report(a, base, cand)
    except Exception as exc:
        print(f"MEASUREMENT FAILURE: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


def _report(a, base, cand):
    rows = compare(base["metrics"], cand["metrics"], a.rtol)
    only_base = sorted(set(base["cod_ies"]) - set(cand["cod_ies"]))
    only_cand = sorted(set(cand["cod_ies"]) - set(base["cod_ies"]))
    differs = any(r["status"] == "DIFF" for r in rows) or only_base or only_cand
    result = {"verdict": "DIFF" if differs else "EQUAL", "rtol": a.rtol, "base": base, "cand": cand,
              "cod_ies_only_base": only_base, "cod_ies_only_cand": only_cand, "rows": rows}
    if a.negative_control:
        key = "desc.taxa_evasao.mean"
        perturbed = dict(cand["metrics"], **{key: cand["metrics"][key] * (1 + 10 * a.rtol)})
        detected = any(r["key"] == key and r["status"] == "DIFF" for r in compare(cand["metrics"], perturbed, a.rtol))
        result["negative_control"] = "DETECTED" if detected else "NOT DETECTED"
        if not detected:
            write_report(Path(a.out), result)
            print("MEASUREMENT FAILURE: negative control not detected", file=sys.stderr)
            return 2
    write_report(Path(a.out), result)
    print(f"{result['verdict']}: {sum(r['status'] == 'DIFF' for r in rows)} DIFF of {len(rows)}; "
          f"report in {a.out}")
    return 0 if result["verdict"] == "EQUAL" else 1


if __name__ == "__main__":
    sys.exit(main())
