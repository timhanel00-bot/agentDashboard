"""Agent CLI config files edited in place: secrets stay on disk, a changed file is not
overwritten, only named files are served."""

import json
import stat

import pytest

CONFIG = {
    "$schema": "https://opencode.ai/config.json",
    "provider": {
        "fz": {
            "options": {"baseURL": "https://x/v1", "apiKey": "sk-secret"},
            "models": {"m": {"name": "M"}},
        },
        "env": {"options": {"apiKey": "{env:KEY}"}},
    },
}


@pytest.fixture
def opencode(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_DASHBOARD_TEROK_MOUNTS", str(tmp_path))
    path = tmp_path / "_opencode-config" / "opencode.json"
    path.parent.mkdir()
    path.write_text(json.dumps(CONFIG))
    path.chmod(0o600)
    return path


def test_read_hides_literal_secrets_only(client, opencode):
    shown = client.get("/api/cli-config/opencode").json()
    assert "sk-secret" not in shown["text"]
    data = json.loads(shown["text"])
    assert data["provider"]["fz"]["options"]["apiKey"] == "<hidden 1>"
    assert data["provider"]["env"]["options"]["apiKey"] == "{env:KEY}"
    assert shown["container_path"] == "/home/dev/.config/opencode/opencode.json"


def test_save_in_place_keeps_secrets_and_mode(client, opencode):
    shown = client.get("/api/cli-config/opencode").json()
    data = json.loads(shown["text"])
    data["provider"]["fz"]["models"]["n"] = {"name": "N"}
    response = client.put(
        "/api/cli-config/opencode", json={"text": json.dumps(data), "sha": shown["sha"]}
    )
    assert response.status_code == 200, response.text
    on_disk = json.loads(opencode.read_text())
    assert on_disk["provider"]["fz"]["options"]["apiKey"] == "sk-secret"
    assert set(on_disk["provider"]["fz"]["models"]) == {"m", "n"}
    assert stat.S_IMODE(opencode.stat().st_mode) == 0o600
    # The old sha no longer matches: someone else's save is not overwritten.
    stale = client.put("/api/cli-config/opencode", json={"text": "{}", "sha": shown["sha"]})
    assert stale.status_code == 409


def test_invalid_text_and_unknown_files_are_refused(client, opencode):
    sha = client.get("/api/cli-config/opencode").json()["sha"]
    for text, message in (("{", "not valid JSON"), ("[]", "one JSON object")):
        response = client.put("/api/cli-config/opencode", json={"text": text, "sha": sha})
        assert response.status_code == 400 and message in response.text
    forged = json.dumps({"apiKey": "<hidden 7>"})
    assert (
        client.put("/api/cli-config/opencode", json={"text": forged, "sha": sha}).status_code == 400
    )
    assert client.get("/api/cli-config/..%2F..%2Fetc").status_code == 404
    assert client.get("/api/cli-config/codex").status_code == 404
    assert json.loads(opencode.read_text()) == CONFIG


def test_comments_are_left_to_the_user(client, opencode):
    opencode.write_text('{\n  // a comment\n  "a": 1\n}\n')
    assert client.get("/api/cli-config/opencode").status_code == 409
