import pytest

from aether.api.app import allowed_hosts
from aether.config import AetherSettings


@pytest.mark.parametrize("host", ["evil.example", "evil.example:8000", "testserver"])
def test_foreign_host_header_is_refused(client, host):
    response = client.get("/health", headers={"Host": host})

    assert response.status_code == 400


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost", "LOCALHOST:8000"])
def test_loopback_host_header_is_served(client, host):
    response = client.get("/health", headers={"Host": host})

    assert response.status_code == 200


def test_configured_api_host_is_allowed():
    named = AetherSettings(_env_file=None, api_host="aether.lan")
    ipv6 = AetherSettings(_env_file=None, api_host="::1")

    assert allowed_hosts(named) == ["127.0.0.1", "localhost", "aether.lan"]
    assert allowed_hosts(ipv6) == ["127.0.0.1", "localhost", "[::1]"]
