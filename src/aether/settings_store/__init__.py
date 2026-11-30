"""User-owned, atomic credential overrides. No secret values belong in diagnostics."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr

PROVIDER_FIELDS = {
    "azure_openai": ("azure_openai_endpoint", "azure_openai_key", "openai_api_version"),
    "azure_anthropic": ("anthropic_endpoint", "anthropic_api_key", "anthropic_api_version"),
    "groq": ("groq_api_key",),
    "github": ("AETHER_WEB_GITHUB_TOKEN",),
}
FIELDS = frozenset(field for fields in PROVIDER_FIELDS.values() for field in fields)


class CredentialStoreError(RuntimeError):
    """Credential storage is unavailable or malformed (never includes file contents)."""


def validate_fields(provider: str, values: dict[str, SecretStr]) -> dict[str, SecretStr]:
    if provider not in PROVIDER_FIELDS or values.keys() - set(PROVIDER_FIELDS[provider]):
        raise ValueError("Unknown provider or field")
    for name, secret in values.items():
        value = secret.get_secret_value()
        if value == "":
            continue
        if name.endswith("_endpoint"):
            try:
                parts = urlsplit(value)
                valid = (
                    len(value) <= 2048
                    and value.isascii()
                    and not any(c.isspace() or not c.isprintable() for c in value)
                    and "\\" not in value
                    and parts.scheme == "https"
                    and bool(parts.hostname)
                    and not parts.username
                    and not parts.password
                    and not parts.query
                    and not parts.fragment
                    and (parts.port is None or 1 <= parts.port <= 65535)
                )
            except ValueError:
                valid = False
        elif name.endswith("_version"):
            valid = re.fullmatch(r"[0-9A-Za-z.\-]{1,32}", value) is not None
        else:
            valid = 8 <= len(value) <= 512 and value.isascii() and value.isprintable()
            if name == "AETHER_WEB_GITHUB_TOKEN":
                valid = valid and not any(c.isspace() for c in value)
        if not valid:
            raise ValueError("Invalid credential field")
    return values


def _restrict(path: Path) -> None:
    if os.name == "nt":
        # Apply an explicit user-only DACL before any plaintext is written.
        identity = subprocess.run(
            ["whoami", "/user", "/fo", "csv", "/nh"],
            check=True,
            capture_output=True,
            text=True,
        )
        sid = re.search(r"S-1-[0-9-]+", identity.stdout)
        if sid is None:
            raise CredentialStoreError("Cannot determine credential file owner")
        subprocess.run(
            ["icacls", str(path), "/inheritance:r", "/grant:r", f"*{sid[0]}:(F)"],
            check=True,
            capture_output=True,
        )
    else:
        path.chmod(0o600)


class CredentialStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "credentials.json"

    def load(self) -> dict[str, SecretStr]:
        try:
            with self.path.open(encoding="utf-8") as stream:
                raw = json.loads(stream.read(32_769))
            if not isinstance(raw, dict) or raw.keys() - FIELDS:
                raise ValueError
            if any(not isinstance(value, str) or not value for value in raw.values()):
                raise ValueError
            values = {name: SecretStr(value) for name, value in raw.items()}
            for provider, fields in PROVIDER_FIELDS.items():
                validate_fields(provider, {k: v for k, v in values.items() if k in fields})
            return values
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            raise CredentialStoreError("Cannot read credential store") from None

    def write(self, values: dict[str, SecretStr]) -> None:
        if values.keys() - FIELDS:
            raise CredentialStoreError("Unknown credential field")
        for provider, fields in PROVIDER_FIELDS.items():
            validate_fields(provider, {k: v for k, v in values.items() if k in fields})
        temporary: Path | None = None
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".credentials-", dir=self.path.parent)
            temporary = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                _restrict(temporary)
                json.dump(
                    {k: v.get_secret_value() for k, v in values.items() if v.get_secret_value()},
                    stream,
                )
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except (OSError, subprocess.SubprocessError):
            raise CredentialStoreError("Cannot write credential store") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
