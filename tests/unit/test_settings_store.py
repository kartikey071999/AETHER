import json
import os
import stat
import subprocess

import pytest
from pydantic import SecretStr

from aether.models.settings import ProviderSettings
from aether.settings_store import CredentialStore, CredentialStoreError

FAKE = "obviously-fake-ui-credential"


def test_round_trip_atomic_replacement_and_private_permissions(tmp_path, monkeypatch):
    store = CredentialStore(tmp_path)
    store.write({"groq_api_key": SecretStr(FAKE)})
    assert store.load() == {"groq_api_key": SecretStr(FAKE)}
    assert FAKE not in repr(store.load())
    original = os.replace
    seen = []

    def replace(source, destination):
        assert source.parent == destination.parent
        assert json.loads(destination.read_text()) == {"groq_api_key": FAKE}
        assert json.loads(source.read_text()) == {"groq_api_key": FAKE + "-new"}
        seen.append(source)
        original(source, destination)

    monkeypatch.setattr(os, "replace", replace)
    store.write({"groq_api_key": SecretStr(FAKE + "-new")})
    assert seen and not seen[0].exists()
    if os.name == "nt":
        acl = subprocess.run(
            ["icacls", str(store.path)], check=True, capture_output=True, text=True
        ).stdout
        assert "(I)" not in acl
        assert "(F)" in acl
    else:
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_failed_atomic_write_keeps_previous_file_and_cleans_temporary(tmp_path, monkeypatch):
    store = CredentialStore(tmp_path)
    store.write({"groq_api_key": SecretStr(FAKE)})

    def fail(*args):
        raise OSError(FAKE)

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(CredentialStoreError) as caught:
        store.write({"groq_api_key": SecretStr(FAKE + "-new")})
    assert FAKE not in str(caught.value)
    assert store.load()["groq_api_key"].get_secret_value() == FAKE
    assert list(tmp_path.iterdir()) == [store.path]


def test_permissions_failure_never_writes_plaintext(tmp_path, monkeypatch):
    import aether.settings_store as module

    def fail(path):
        assert path.read_bytes() == b""
        raise PermissionError("denied")

    monkeypatch.setattr(module, "_restrict", fail)
    with pytest.raises(CredentialStoreError):
        CredentialStore(tmp_path).write({"groq_api_key": SecretStr(FAKE)})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("body", ['{"groq_api_key":', "[]", '{"unexpected":"secret"}'])
def test_malformed_store_fails_closed(tmp_path, body):
    store = CredentialStore(tmp_path)
    store.path.write_text(body)
    with pytest.raises(CredentialStoreError, match="Cannot read"):
        store.load()


def test_ui_overrides_env_and_removal_restores_env(tmp_path, monkeypatch):
    monkeypatch.setenv("GROQ_API_KEY", "obviously-fake-env-credential")
    store = CredentialStore(tmp_path)
    assert (
        ProviderSettings.load(tmp_path).groq_api_key.get_secret_value().endswith("env-credential")
    )
    store.write({"groq_api_key": SecretStr(FAKE)})
    assert ProviderSettings.load(tmp_path).groq_api_key.get_secret_value() == FAKE
    store.write({})
    assert (
        ProviderSettings.load(tmp_path).groq_api_key.get_secret_value().endswith("env-credential")
    )


def test_agent_file_policy_excludes_credentials_and_temporary_files(tmp_path):
    from aether.security.policy import SecurityPolicy

    policy = SecurityPolicy(workspace_dir=tmp_path, artifact_dir=tmp_path, data_dir=tmp_path)
    assert policy.confine_path(tmp_path / "credentials.json") is None
    assert policy.confine_path(tmp_path / ".credentials-fake") is None
    assert policy.confine_path(tmp_path / "ordinary.json") is not None
