"""Run deployment checks against a disposable, checkout-owned S3-compatible bucket."""

import json
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from uuid import uuid4
from xml.etree import ElementTree

IMAGE = "rustfs/rustfs@sha256:69bd3c4d8d79b74723bfd68c9fbd9085155d4d4b44a5a136d87502f3075cc68c"
CACHE_CONTROL = "public, max-age=31536000, immutable"


class SmokeBucket:
    def __init__(self, tmp: Path, port: int) -> None:
        name = f"release-{uuid4().hex}"
        self.endpoint = f"http://127.0.0.1:{port}"
        self.url = f"{self.endpoint}/{name}/"
        self.container_url = self.url.replace("127.0.0.1", "host.docker.internal")
        self.private = {
            "MEDIA_S3_BUCKET": name,
            "MEDIA_S3_ENDPOINT": self.endpoint.replace("127.0.0.1", "host.docker.internal"),
            "MEDIA_S3_REGION": "us-east-1",
            "MEDIA_S3_ACCESS_KEY_ID": uuid4().hex,
            "MEDIA_S3_SECRET_ACCESS_KEY": uuid4().hex,
        }
        self.env_file = tmp / "publish.env"
        self.env_file.write_text("".join(f"{key}={value}\n" for key, value in self.private.items()))
        self.env_file.chmod(0o600)

    def request(
        self,
        method: str,
        suffix: str = "",
        *,
        data: bytes | None = None,
        headers: tuple[str, ...] = (),
        retries: int = 0,
    ) -> bytes:
        access, secret = self.private["MEDIA_S3_ACCESS_KEY_ID"], self.private["MEDIA_S3_SECRET_ACCESS_KEY"]
        command = [
            "curl",
            "--silent",
            "--show-error",
            "--fail-with-body",
            "--max-time",
            "20",
            "--retry",
            str(retries),
            "--aws-sigv4",
            "aws:amz:us-east-1:s3",
            "--user",
            f"{access}:{secret}",
            "-X",
            method,
            self.url + suffix,
        ]
        for header in headers:
            command += ["-H", header]
        if data is not None:
            command += ["--data-binary", "@-"]
        result = subprocess.run(command, input=data, capture_output=True, timeout=25)
        assert result.returncode == 0, (method, suffix, result.stdout.decode(errors="replace"))
        return result.stdout

    def policy(self, action: str = "", key: str = "", *, readable: set[str] | None = None) -> None:
        bucket = self.private["MEDIA_S3_BUCKET"]
        resource = f"arn:aws:s3:::{bucket}/"
        allowed: str | list[str] = resource + "*" if readable is None else [resource + key for key in sorted(readable)]
        statements = [{"Effect": "Allow", "Principal": "*", "Action": "s3:GetObject", "Resource": allowed}]
        if action:
            statements.append(
                {"Effect": "Deny", "Principal": "*", "Action": f"s3:{action}", "Resource": resource + key}
            )
        self.request("PUT", "?policy", data=json.dumps({"Version": "2012-10-17", "Statement": statements}).encode())

    def versions(self) -> dict[str, list[str]]:
        tree = ElementTree.fromstring(self.request("GET", "?versions"))
        versions: dict[str, list[str]] = {}
        for tag in ("Version", "DeleteMarker"):
            for row in tree.findall(f"{{*}}{tag}"):
                versions.setdefault(row.findtext("{*}Key", ""), []).append(row.findtext("{*}VersionId", ""))
        return versions

    def read(self, key: str, expected: bytes) -> None:
        with urlopen(self.url + key, timeout=10) as reply:
            assert reply.headers["Content-Type"] == ("audio/mpeg" if key.endswith(".mp3") else "image/png"), key
            assert reply.headers["Cache-Control"] == CACHE_CONTROL, key
            assert reply.read() == expected, key

    def install(self, env: dict[str, str], settings: dict[str, str]) -> None:
        env["MEDIA_PUBLISH_ENV_FILE"] = str(self.env_file)
        settings["MEDIA_BASE_URL"] = self.container_url


@contextmanager
def smoke_bucket(tmp: Path, env: dict[str, str]) -> Iterator[SmokeBucket]:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    bucket = SmokeBucket(tmp, port)
    name = bucket.private["MEDIA_S3_BUCKET"]
    settings = {
        **env,
        "RUSTFS_ACCESS_KEY": bucket.private["MEDIA_S3_ACCESS_KEY_ID"],
        "RUSTFS_SECRET_KEY": bucket.private["MEDIA_S3_SECRET_ACCESS_KEY"],
    }
    subprocess.run(
        [
            "docker",
            "run",
            "-d",
            "--rm",
            "--name",
            name,
            "-p",
            f"127.0.0.1:{port}:9000",
            "--label",
            f"com.divineruin.clone={env['WT_CLONE_ID']}",
            "--label",
            f"com.divineruin.checkout={env['WT_CHECKOUT_ID']}",
            "--label",
            "divineruin.acceptance=1",
            "-e",
            "RUSTFS_ACCESS_KEY",
            "-e",
            "RUSTFS_SECRET_KEY",
            IMAGE,
        ],
        env=settings,
        check=True,
        capture_output=True,
        timeout=120,
    )
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                with urlopen(bucket.endpoint + "/health", timeout=1):
                    break
            except HTTPError as error:
                if error.code != 503:
                    raise
            except URLError as error:
                if not isinstance(error.reason, (ConnectionError, TimeoutError)):
                    raise
            except (ConnectionError, TimeoutError):
                pass
            time.sleep(0.25)
        else:
            raise RuntimeError("RustFS did not become ready")
        bucket.request("PUT", retries=4)
        bucket.policy()
        bucket.request(
            "PUT",
            "?versioning",
            data=b'<VersioningConfiguration xmlns="http://s3.amazonaws.com/doc/2006-03-01/"><Status>Enabled</Status></VersioningConfiguration>',
        )
        yield bucket
    finally:
        subprocess.run(["docker", "stop", "-t", "1", name], check=True, capture_output=True, timeout=20)
