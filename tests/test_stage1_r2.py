import functools
import hashlib
import http.server
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import analytical_dataset as ad  # noqa: E402
import stage1_r2 as r2  # noqa: E402
from test_analytical_dataset import build_stage1  # noqa: E402


class _QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        # Like the public r2.dev endpoint: refuse the default Python-urllib User-Agent.
        if self.headers.get("User-Agent", "").startswith("Python-urllib"):
            self.send_error(403)
            return
        super().do_GET()


class FetchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.served = root / "served"
        build_stage1(self.served)
        handler = functools.partial(_QuietHandler, directory=str(self.served))
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}/"
        self.dest = root / "dest"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_fetched_outputs_feed_the_model_sample(self):
        self.assertEqual(r2.fetch(self.base, self.dest, log=lambda m: None), 3)
        self.assertEqual(len(ad.load_recorte(self.dest / "parquet")), 2)
        self.assertEqual(r2.fetch(self.base, self.dest, log=lambda m: None), 0)

    def test_tampered_file_is_refused_and_not_written(self):
        target = next((self.served / "parquet" / "igc").glob("*.parquet"))
        target.write_bytes(target.read_bytes() + b"x")
        with self.assertRaisesRegex(r2.FetchError, "differ"):
            r2.fetch(self.base, self.dest, log=lambda m: None)
        self.assertFalse((self.dest / "parquet" / "igc" / target.name).exists())

    def test_path_outside_destination_is_refused(self):
        manifest_path = self.served / "manifesto.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["saidas"][0]["arquivos"][0]["caminho"] = "../fora.parquet"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaisesRegex(r2.FetchError, "unsafe"):
            r2.fetch(self.base, self.dest, log=lambda m: None)


class _FakeS3:
    """In-memory stand-in for the S3 client: put_object and head_object only."""

    def __init__(self, objects=None):
        self.objects = dict(objects or {})
        self.puts = []

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            exc = Exception("not found")
            exc.response = {"Error": {"Code": "404"}}
            raise exc
        body = self.objects[Key]
        return {"ContentLength": len(body), "ETag": '"' + hashlib.md5(body).hexdigest() + '"'}

    def put_object(self, Bucket, Key, Body, ContentType, ContentMD5):
        self.objects[Key] = Body
        self.puts.append(Key)


class PublishTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.source = Path(self.tmp.name) / "out"
        build_stage1(self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_uploads_parquet_then_readme_and_manifest_last_and_is_idempotent(self):
        client = _FakeS3()
        plan = r2.publish_plan(self.source)
        self.assertEqual(r2.publish(plan, client, "b", log=lambda m: None), 5)
        self.assertTrue(all(k.startswith(r2.DEFAULT_PREFIX + "parquet/") for k in client.puts[:3]))
        self.assertEqual(client.puts[-2:], [r2.DEFAULT_PREFIX + "LEIA-ME.txt", r2.DEFAULT_PREFIX + "manifesto.json"])
        self.assertEqual(r2.publish(plan, client, "b", log=lambda m: None), 0)

    def test_existing_object_with_other_content_is_refused_without_replace(self):
        key = r2.DEFAULT_PREFIX + "manifesto.json"
        client = _FakeS3({key: b"older"})
        plan = r2.publish_plan(self.source)
        with self.assertRaisesRegex(r2.PublishError, "exists with other content"):
            r2.publish(plan, client, "b", log=lambda m: None)
        self.assertEqual(client.puts, [])
        self.assertEqual(r2.publish(plan, client, "b", replace=True, log=lambda m: None), 5)

    def test_parquet_not_in_manifest_is_refused(self):
        igc = self.source / "parquet" / "igc"
        shutil.copy(next(igc.glob("*.parquet")), igc / "igc_extra.parquet")
        with self.assertRaisesRegex(r2.PublishError, "not listed"):
            r2.publish_plan(self.source)


class CredentialsTest(unittest.TestCase):
    def test_env_file_supplies_only_censo_keys_and_environment_wins(self):
        with tempfile.TemporaryDirectory() as d:
            env_file = Path(d) / ".env"
            env_file.write_text(
                "# comment\nR2_ACCESS_KEY_ID=other-project\nexport CENSO_R2_ACCOUNT_ID=\"acc\"\n"
                "CENSO_R2_ACCESS_KEY_ID='from-file'\nCENSO_R2_SECRET_ACCESS_KEY=s3cr3t\nCENSO_R2_BUCKET=\n",
                encoding="utf-8")
            creds = r2.credentials(env={"CENSO_R2_ACCESS_KEY_ID": "from-env", "R2_BUCKET": "other"}, env_file=env_file)
        self.assertEqual(creds, {"CENSO_R2_ACCOUNT_ID": "acc", "CENSO_R2_ACCESS_KEY_ID": "from-env",
                                 "CENSO_R2_SECRET_ACCESS_KEY": "s3cr3t"})

    def test_missing_credentials_name_the_censo_variables(self):
        with tempfile.TemporaryDirectory() as d:
            creds = r2.credentials(env={"R2_ACCOUNT_ID": "x"}, env_file=Path(d) / ".env")
        self.assertEqual(creds, {})
        try:
            import boto3  # noqa: F401
        except ImportError:
            self.skipTest("boto3 not installed")
        with self.assertRaisesRegex(r2.PublishError, "CENSO_R2_ACCOUNT_ID"):
            r2._client_from_env(creds)


if __name__ == "__main__":
    unittest.main()
