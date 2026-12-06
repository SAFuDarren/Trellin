# SPDX-License-Identifier: Apache-2.0
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import pytest

pytestmark = pytest.mark.offline
FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/workbench_fixture.py"


@contextmanager
def fixture_origin():
    with subprocess.Popen(
        [sys.executable, str(FIXTURE), "--port", "0"],
        stdout=subprocess.PIPE, text=True,
    ) as process, ThreadPoolExecutor(max_workers=1) as reader:
        try:
            line = reader.submit(process.stdout.readline).result(timeout=10)
            url = line.removeprefix("Workbench fixture: ").strip()
            address = urlsplit(url)
            assert address.hostname == "127.0.0.1"
            assert address.port
            yield f"{address.scheme}://{address.netloc}"
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


def request(origin, path, payload=None):
    data = None if payload is None else json.dumps(payload).encode()
    connection = HTTPConnection(urlsplit(origin).netloc, timeout=5)
    try:
        method = "GET" if data is None else "POST"
        connection.request(method, path, body=data)
        response = connection.getresponse()
        assert response.status == 200
        return json.load(response)
    finally:
        connection.close()


def test_parallel_workbench_fixtures_bind_and_reset_independently():
    path = "/api/project-canvas"
    with fixture_origin() as first, fixture_origin() as second:
        assert first != second
        origins = ((first, "first-node"), (second, "second-node"))
        for origin, node in origins:
            request(origin, path, {"action": "move", "id": node, "x": 12, "y": 34})
        for origin, node in origins:
            assert request(origin, path)["positions"] == {node: {"x": 12, "y": 34}}
        request(first, "/__reset", {})
        assert request(first, path)["positions"] == {}
        assert request(second, path)["positions"] == {"second-node": {"x": 12, "y": 34}}
