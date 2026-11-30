import json
import logging
import os
import stat
import subprocess

import pytest
from pydantic import SecretStr

import aether.settings_store as module
from aether.models.settings import ProviderSettings
from aether.settings_store import CredentialStore, CredentialStoreError

FAKE = "obviously-fake-ui-credential"
ENDPOINT = "https://fake-resource.example.invalid/"
windows_only = pytest.mark.skipif(os.name != "nt", reason="DPAPI is Windows-only")


@pytest.fixture(autouse=True)
def capture_store_logs(caplog):
    # Attach directly: the observability setup may disable propagation of the "aether" tree.
    logger = logging.getLogger("aether.security.credentials")
    caplog.set_level(logging.DEBUG, logger=logger.name)
    logger.addHandler(caplog.handler)
    yield
    logger.removeHandler(caplog.handler)


@pytest.fixture
def fake_dpapi(monkeypatch):
    """Simulate DPAPI on any platform with a reversible, non-identity transform."""
    monkeypatch.setattr(module, "_encryption", lambda: "dpapi")
    monkeypatch.setattr(module, "_protect", lambda data: b"sealed:" + data[::-1])

    def unprotect(data):
        if not data.startswith(b"sealed:"):
            raise OSError(13, "CryptUnprotectData failed")
        return data[len(b"sealed:") :][::-1]

    monkeypatch.setattr(module, "_unprotect", unprotect)


def _values(path):
    document = json.loads(path.read_text())
    assert document["version"] == 2
    if document["encryption"] == "none":
        return document["values"]
    return {k: module._decrypt(v) for k, v in document["values"].items()}


def test_round_trip_atomic_replacement_and_private_permissions(tmp_path, monkeypatch):
    store = CredentialStore(tmp_path)
    store.write({"groq_api_key": SecretStr(FAKE)})
    assert store.load() == {"groq_api_key": SecretStr(FAKE)}
    assert FAKE not in repr(store.load())
    original = os.replace
    seen = []

    def replace(source, destination):
        assert source.parent == destination.parent
        assert _values(destination) == {"groq_api_key": FAKE}
        assert _values(source) == {"groq_api_key": FAKE + "-new"}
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
    def fail(path):
        assert path.read_bytes() == b""
        raise PermissionError("denied")

    monkeypatch.setattr(module, "_restrict", fail)
    with pytest.raises(CredentialStoreError):
        CredentialStore(tmp_path).write({"groq_api_key": SecretStr(FAKE)})
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    "body",
    [
        '{"groq_api_key":',
        "[]",
        '{"unexpected":"secret"}',
        '{"version":3,"encryption":"none","values":{}}',
        '{"version":2,"encryption":"rot13","values":{}}',
        '{"version":2,"encryption":"none","values":[]}',
        '{"version":2,"encryption":"none","values":{},"extra":1}',
    ],
)
def test_malformed_store_fails_closed(tmp_path, body):
    store = CredentialStore(tmp_path)
    store.path.write_text(body)
    with pytest.raises(CredentialStoreError, match="Cannot read"):
        store.load()


@windows_only
def test_dpapi_encrypts_values_at_rest(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    store = CredentialStore(tmp_path)
    values = {
        "azure_openai_endpoint": SecretStr(ENDPOINT),
        "azure_openai_key": SecretStr(FAKE),
        "openai_api_version": SecretStr("2024-06-01"),
    }
    store.write(values)
    raw = store.path.read_bytes()
    assert FAKE.encode() not in raw and ENDPOINT.encode() not in raw
    assert json.loads(raw)["encryption"] == "dpapi"
    assert store.load() == values
    assert FAKE not in caplog.text


@windows_only
def test_dpapi_tampered_value_is_not_configured(tmp_path, caplog):
    store = CredentialStore(tmp_path)
    store.write({"groq_api_key": SecretStr(FAKE)})
    document = json.loads(store.path.read_text())
    blob = bytearray(module.base64.b64decode(document["values"]["groq_api_key"]))
    blob[-1] ^= 0xFF
    document["values"]["groq_api_key"] = module.base64.b64encode(bytes(blob)).decode()
    store.path.write_text(json.dumps(document))
    assert store.load() == {}
    assert "groq_api_key" in caplog.text and FAKE not in caplog.text


def test_legacy_plaintext_file_is_migrated_to_encrypted_form(tmp_path, fake_dpapi, caplog):
    caplog.set_level(logging.DEBUG)
    store = CredentialStore(tmp_path)
    store.path.write_text(json.dumps({"groq_api_key": FAKE}))
    assert store.load() == {"groq_api_key": SecretStr(FAKE)}
    raw = store.path.read_bytes()
    assert FAKE.encode() not in raw
    assert json.loads(raw)["encryption"] == "dpapi"
    assert "migrated" in caplog.text and FAKE not in caplog.text
    before = store.path.stat().st_mtime_ns
    assert store.load() == {"groq_api_key": SecretStr(FAKE)}
    assert store.path.stat().st_mtime_ns == before
    assert list(tmp_path.iterdir()) == [store.path]


def test_legacy_file_without_encryption_is_marked_unencrypted(tmp_path, monkeypatch):
    monkeypatch.setattr(module, "_encryption", lambda: "none")
    store = CredentialStore(tmp_path)
    store.path.write_text(json.dumps({"groq_api_key": FAKE}))
    assert store.load() == {"groq_api_key": SecretStr(FAKE)}
    document = json.loads(store.path.read_text())
    assert document == {"version": 2, "encryption": "none", "values": {"groq_api_key": FAKE}}
    if os.name != "nt":
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_failed_migration_still_loads_and_keeps_file(tmp_path, fake_dpapi, monkeypatch, caplog):
    store = CredentialStore(tmp_path)
    legacy = json.dumps({"groq_api_key": FAKE})
    store.path.write_text(legacy)

    def fail(*args):
        raise OSError(FAKE)

    monkeypatch.setattr(os, "replace", fail)
    assert store.load() == {"groq_api_key": SecretStr(FAKE)}
    assert store.path.read_text() == legacy
    assert "could not be rewritten" in caplog.text and FAKE not in caplog.text


def test_undecryptable_values_are_not_configured_and_never_crash(
    tmp_path, fake_dpapi, monkeypatch, caplog
):
    monkeypatch.setenv("GROQ_API_KEY", "obviously-fake-env-credential")
    store = CredentialStore(tmp_path)
    foreign = module.base64.b64encode(b"another-users-blob").decode()
    body = json.dumps(
        {
            "version": 2,
            "encryption": "dpapi",
            "values": {"groq_api_key": foreign, "AETHER_WEB_GITHUB_TOKEN": "not base64!"},
        }
    )
    store.path.write_text(body)
    assert store.load() == {}
    assert "AETHER_WEB_GITHUB_TOKEN, groq_api_key" in caplog.text
    assert "another-users-blob" not in caplog.text and foreign not in caplog.text
    settings = ProviderSettings.load(tmp_path)
    assert settings.groq_api_key.get_secret_value().endswith("env-credential")
    assert store.path.read_text() == body


def test_encrypted_file_on_platform_without_dpapi_is_not_configured(tmp_path, monkeypatch):
    store = CredentialStore(tmp_path)
    body = json.dumps({"version": 2, "encryption": "dpapi", "values": {"groq_api_key": "AAAA"}})
    store.path.write_text(body)
    monkeypatch.setattr(module, "_encryption", lambda: "none")
    assert store.load() == {}
    assert store.path.read_text() == body


def test_encryption_failure_never_writes_file(tmp_path, fake_dpapi, monkeypatch):
    def fail(data):
        raise OSError(5, "CryptProtectData failed")

    monkeypatch.setattr(module, "_protect", fail)
    with pytest.raises(CredentialStoreError, match="Cannot write"):
        CredentialStore(tmp_path).write({"groq_api_key": SecretStr(FAKE)})
    assert not list(tmp_path.iterdir())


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
