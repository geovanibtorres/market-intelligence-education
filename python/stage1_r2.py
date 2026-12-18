"""Publish the stage-1 Parquet outputs to a Cloudflare R2 bucket and fetch them back over public HTTP.

publish (data owner; credentials only in the environment or in the git-ignored .env at the repository root):

    python -B python/stage1_r2.py publish --source censo-superior-br/dados            # dry run
    python -B python/stage1_r2.py publish --source censo-superior-br/dados --execute

    Credentials: CENSO_R2_ACCOUNT_ID, CENSO_R2_ACCESS_KEY_ID, CENSO_R2_SECRET_ACCESS_KEY and CENSO_R2_BUCKET
    (default censo-superior-br). The names are distinct from other projects' R2_* variables on purpose. Values
    already in the environment win; otherwise only CENSO_R2_* lines of .env are read (see .env.example).
    Every Parquet file listed in manifesto.json is checked against its bytes and SHA-256, uploaded under
    <prefix>parquet/... with Content-MD5 and confirmed by size and ETag; LEIA-ME.txt and manifesto.json go last.
    All objects are checked before the first upload: an existing object with different content stops the run
    with nothing uploaded, unless --replace is given.

fetch (anyone; no credentials):

    python -B python/stage1_r2.py fetch --base-url https://<public-host>/censo-superior-br/v1/

    Downloads manifesto.json, then every Parquet file it lists, checks bytes and SHA-256 and writes them under
    --dest (default censo-superior-br/dados), so python/modeling_pipeline.py runs on them unchanged.
"""
import argparse
import base64
import hashlib
import json
import os
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path, PurePosixPath

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = REPO_ROOT / "censo-superior-br" / "dados"
DEFAULT_BUCKET = "censo-superior-br"
DEFAULT_PREFIX = "censo-superior-br/v1/"
ENV_FILE = REPO_ROOT / ".env"
ENV_PREFIX = "CENSO_R2_"
MANIFEST = "manifesto.json"
README_KEY = "LEIA-ME.txt"
README_TEXT = """censo-superior-br v1: tabelas anuais ies, cursos e igc (Parquet) geradas pelo pipeline
https://github.com/geovanibtorres/market-intelligence-education (pasta censo-superior-br/).

Fontes (dados públicos): INEP/MEC, Censo da Educação Superior; INEP, Índice Geral de Cursos (IGC);
MEC, Cadastro e-MEC. Ao usar estes arquivos, cite as fontes.

manifesto.json lista cada arquivo com linhas, totais e SHA-256, além das fontes usadas.
"""


class PublishError(RuntimeError):
    pass


class FetchError(RuntimeError):
    pass


def _sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest().upper()


def _safe_relative(caminho):
    """Manifest paths must be relative POSIX paths without '..' (no writing outside the destination)."""
    p = PurePosixPath(caminho)
    if p.is_absolute() or ".." in p.parts or not p.parts or ":" in p.parts[0] or "\\" in caminho:
        raise FetchError(f"unsafe path in manifest: {caminho!r}")
    return p


def manifest_parquet(manifest):
    """Parquet entries of a manifest as (relative path, bytes, SHA-256)."""
    out = []
    for saida in manifest.get("saidas", []):
        for a in saida.get("arquivos", []):
            out.append((a["caminho"], int(a["bytes"]), str(a["sha256"]).upper()))
    return out


# ------------------------------------------------------------------ publish
def publish_plan(source, prefix=DEFAULT_PREFIX):
    """Upload plan [(local path, key)]: Parquet files first, LEIA-ME.txt and manifesto.json last.

    Raises PublishError when the manifest lists a non-Parquet file, a listed file is missing or differs, or a
    Parquet file on disk is not listed.
    """
    source = Path(source)
    manifest_path = source / MANIFEST
    if not manifest_path.is_file():
        raise PublishError(f"{manifest_path}: manifest not found")
    listed = manifest_parquet(json.loads(manifest_path.read_text(encoding="utf-8")))
    if not listed:
        raise PublishError(f"{manifest_path.name}: no files listed")
    plan = []
    for caminho, size, sha in listed:
        rel = _safe_relative(caminho)
        if rel.suffix != ".parquet":
            raise PublishError(f"{caminho}: only Parquet is published (generate with --formatos parquet)")
        path = source / rel
        if not path.is_file():
            raise PublishError(f"{caminho}: listed in {MANIFEST} but missing")
        if path.stat().st_size != size or _sha256(path) != sha:
            raise PublishError(f"{caminho}: differs from {MANIFEST}")
        plan.append((path, prefix + rel.as_posix()))
    on_disk = {p.relative_to(source).as_posix() for p in source.rglob("*.parquet")}
    extra = sorted(on_disk - {c for c, _, _ in listed})
    if extra:
        raise PublishError(f"not listed in {MANIFEST}: {extra}")
    plan.append((None, prefix + README_KEY))
    plan.append((manifest_path, prefix + MANIFEST))
    return plan


def credentials(env=None, env_file=ENV_FILE):
    """CENSO_R2_* values: the environment first, then CENSO_R2_* lines of env_file (other lines are ignored)."""
    env = os.environ if env is None else env
    values = {k: v for k, v in env.items() if k.startswith(ENV_PREFIX) and v}
    path = Path(env_file)
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("export "):
                line = line[len("export "):].strip()
            key, sep, value = line.partition("=")
            key, value = key.strip(), value.strip().strip('"').strip("'")
            if sep and key.startswith(ENV_PREFIX) and value and key not in values:
                values[key] = value
    return values


def _client_from_env(creds):
    import boto3  # only the publisher needs it

    names = [ENV_PREFIX + n for n in ("ACCOUNT_ID", "ACCESS_KEY_ID", "SECRET_ACCESS_KEY")]
    missing = [n for n in names if not creds.get(n)]
    if missing:
        raise PublishError(f"set {', '.join(missing)} in the environment or in {ENV_FILE.name}")
    return boto3.client(
        "s3",
        endpoint_url=f"https://{creds[names[0]]}.r2.cloudflarestorage.com",
        aws_access_key_id=creds[names[1]],
        aws_secret_access_key=creds[names[2]],
        region_name="auto",
    )


def _content_type(key):
    if key.endswith(".json"):
        return "application/json"
    if key.endswith(".txt"):
        return "text/plain; charset=utf-8"
    return "application/vnd.apache.parquet"


def _existing_etag(client, bucket, key):
    try:
        return client.head_object(Bucket=bucket, Key=key)["ETag"].strip('"')
    except Exception as exc:  # botocore ClientError; the code says whether the object is missing
        code = str(getattr(exc, "response", {}).get("Error", {}).get("Code", ""))
        if code in {"404", "NoSuchKey", "NotFound"}:
            return None
        raise


def publish(plan, client, bucket, replace=False, log=print):
    """Upload the plan; returns the number of objects uploaded (objects already identical are skipped).

    All keys are checked before the first upload, so a refusal leaves the bucket untouched.
    """
    bodies = [(key, path.read_bytes() if path is not None else README_TEXT.encode("utf-8")) for path, key in plan]
    pending = []
    for key, body in bodies:
        md5 = hashlib.md5(body).hexdigest()
        current = _existing_etag(client, bucket, key)
        if current == md5:
            log(f"same     {key}")
            continue
        if current is not None and not replace:
            raise PublishError(f"{key}: exists with other content (use --replace to overwrite); nothing uploaded")
        pending.append((key, body, md5))
    for key, body, md5 in pending:
        client.put_object(Bucket=bucket, Key=key, Body=body, ContentType=_content_type(key),
                          ContentMD5=base64.b64encode(bytes.fromhex(md5)).decode("ascii"))
        head = client.head_object(Bucket=bucket, Key=key)
        if int(head["ContentLength"]) != len(body) or head["ETag"].strip('"') != md5:
            raise PublishError(f"{key}: stored object does not match (size or ETag)")
        log(f"uploaded {key} ({len(body)} bytes)")
    return len(pending)


# ------------------------------------------------------------------ fetch
USER_AGENT = "censo-superior-br-fetch/1 (+https://github.com/geovanibtorres/market-intelligence-education)"


def _get(url, timeout=120, attempts=3):
    # The public r2.dev endpoint answers 403 to the default Python-urllib User-Agent.
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or attempt == attempts:
                raise
            time.sleep(2 * attempt)
        except OSError:
            if attempt == attempts:
                raise
            time.sleep(2 * attempt)


def fetch(base_url, dest=DEFAULT_DEST, log=print):
    """Download manifesto.json and every Parquet file it lists into dest; returns the number of files written."""
    base = base_url if base_url.endswith("/") else base_url + "/"
    dest = Path(dest)
    manifest_bytes = _get(base + MANIFEST)
    entries = manifest_parquet(json.loads(manifest_bytes.decode("utf-8")))
    if not entries:
        raise FetchError(f"{MANIFEST}: no files listed")
    written = 0
    for caminho, size, sha in entries:
        rel = _safe_relative(caminho)
        target = dest / rel
        if target.is_file() and target.stat().st_size == size and _sha256(target) == sha:
            log(f"same     {caminho}")
            continue
        data = _get(base + rel.as_posix())
        if len(data) != size or hashlib.sha256(data).hexdigest().upper() != sha:
            raise FetchError(f"{caminho}: downloaded bytes differ from {MANIFEST}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            tmp.write(data)
        os.replace(tmp.name, target)
        log(f"fetched  {caminho} ({size} bytes)")
        written += 1
    dest.mkdir(parents=True, exist_ok=True)
    (dest / MANIFEST).write_bytes(manifest_bytes)
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("publish", help="upload the stage-1 Parquet outputs (dry run unless --execute)")
    p.add_argument("--source", required=True, help="stage-1 output folder with manifesto.json and parquet/")
    p.add_argument("--prefix", default=DEFAULT_PREFIX)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--replace", action="store_true", help="overwrite objects that exist with other content")
    f = sub.add_parser("fetch", help="download the published outputs over public HTTP")
    f.add_argument("--base-url", required=True, help="public URL of the version folder, e.g. https://<host>/censo-superior-br/v1/")
    f.add_argument("--dest", default=str(DEFAULT_DEST))
    a = ap.parse_args(argv)
    try:
        if a.cmd == "fetch":
            n = fetch(a.base_url, a.dest)
            print(f"done: {n} files written to {a.dest}")
            return 0
        plan = publish_plan(a.source, a.prefix)
        if not a.execute:
            for path, key in plan:
                print(f"plan     {key}" + (f" ({path.stat().st_size} bytes)" if path is not None else ""))
            print(f"dry run: {len(plan)} objects; add --execute to upload")
            return 0
        creds = credentials()
        bucket = creds.get(ENV_PREFIX + "BUCKET", DEFAULT_BUCKET)
        n = publish(plan, _client_from_env(creds), bucket, replace=a.replace)
        print(f"done: {n} objects uploaded to {bucket}/{a.prefix}")
        return 0
    except (PublishError, FetchError, OSError, ValueError) as exc:
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
