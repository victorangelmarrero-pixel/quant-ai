"""The phone may look at the dashboard but never change anything."""

import json

import pytest
from fastapi.testclient import TestClient

from quant_ai.api import app as api

PHONE = "mac.example.ts.net"


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "PHONE_FILE", tmp_path / "celular.json")
    return TestClient(api.app)


def allow(host=PHONE):
    api.PHONE_FILE.write_text(json.dumps({"host": host}))


def test_no_file_means_no_phone(client):
    assert client.get("/api/risk", headers={"host": PHONE}).status_code == 403


@pytest.mark.parametrize("text", ["", "[]", "{}", '{"host": ""}', '{"host": 5}'])
def test_broken_file_means_no_phone(client, text):
    api.PHONE_FILE.write_text(text)
    assert client.get("/api/risk", headers={"host": PHONE}).status_code == 403


def test_only_the_named_host_reads(client):
    allow()
    assert client.get("/api/risk", headers={"host": PHONE}).status_code == 200
    assert client.get("/api/risk", headers={"host": "other.ts.net"}).status_code == 403


@pytest.mark.parametrize("path", [f"/api/paper/{x}" for x in ("order", "create", "close", "deposit")])
def test_phone_never_writes(client, path):
    allow()
    answer = client.post(path, json={}, headers={"host": PHONE, "x-quant-local": "1"})
    assert answer.status_code == 403
    assert "solo se puede mirar" in answer.json()["detail"]
