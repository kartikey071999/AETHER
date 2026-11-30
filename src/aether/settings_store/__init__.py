"""User-owned, atomic credential overrides. No secret values belong in diagnostics.

File format (version 2)::

    {"version": 2, "encryption": "dpapi" | "none", "values": {field: stored value}}

On Windows every value is encrypted with DPAPI (current-user scope) and stored as base64.
Elsewhere values are stored as-is, marked ``"encryption": "none"``, in an owner-only (0600) file.
A legacy plaintext file (a flat ``{field: value}`` object) is read once and rewritten in the
current format. A value that cannot be decrypted is treated as not configured.
"""

import base64
import binascii
import ctypes
import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from pydantic import SecretStr

_logger = logging.getLogger("aether.security.credentials")

FORMAT_VERSION = 2
_ENCRYPTIONS = frozenset({"dpapi", "none"})
# Application-specific DPAPI entropy: other programs running as the same user cannot decrypt
# the values with a bare CryptUnprotectData call.
_DPAPI_ENTROPY = b"aether.settings_store.credentials.v2"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1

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


def _system_tool(name: str) -> str:
    """Absolute path of a Windows system tool, so a same-named program on PATH is never run."""
    root = os.environ.get("SystemRoot", "")
    tool = os.path.join(root, "System32", f"{name}.exe")
    if not root or not os.path.isabs(tool) or not os.path.isfile(tool):
        raise CredentialStoreError("Cannot locate Windows system tools")
    return tool


def _restrict_windows(path: Path) -> None:
    # Apply an explicit user-only DACL before any plaintext is written.
    identity = subprocess.run(
        [_system_tool("whoami"), "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
    )
    sid = re.search(r"S-1-[0-9-]+", identity.stdout)
    if sid is None:
        raise CredentialStoreError("Cannot determine credential file owner")
    subprocess.run(
        [_system_tool("icacls"), str(path), "/inheritance:r", "/grant:r", f"*{sid[0]}:(F)"],
        check=True,
        capture_output=True,
    )


def _restrict(path: Path) -> None:
    if os.name == "nt":
        _restrict_windows(path)
    else:
        path.chmod(0o600)


def _encryption() -> str:
    """The protection applied to values written on this platform."""
    return "dpapi" if os.name == "nt" else "none"


class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(function_name: str, data: bytes) -> bytes:
    """Call CryptProtectData/CryptUnprotectData; raises OSError without any payload detail."""
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    function = getattr(crypt32, function_name)
    blob = ctypes.POINTER(_DataBlob)
    function.argtypes = [
        blob,
        ctypes.c_void_p,
        blob,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_uint32,
        blob,
    ]
    function.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p

    source_buffer = ctypes.create_string_buffer(data, len(data))
    entropy_buffer = ctypes.create_string_buffer(_DPAPI_ENTROPY, len(_DPAPI_ENTROPY))
    source = _DataBlob(len(data), ctypes.cast(source_buffer, ctypes.POINTER(ctypes.c_char)))
    entropy = _DataBlob(
        len(_DPAPI_ENTROPY), ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_char))
    )
    output = _DataBlob()
    try:
        if not function(
            ctypes.byref(source),
            None,
            ctypes.byref(entropy),
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(output),
        ):
            raise OSError(ctypes.get_last_error(), f"{function_name} failed")
        return ctypes.string_at(output.pbData, output.cbData)
    finally:
        ctypes.memset(source_buffer, 0, len(data))
        if output.pbData:
            address = ctypes.cast(output.pbData, ctypes.c_void_p)
            ctypes.memset(address, 0, output.cbData)
            kernel32.LocalFree(address)


def _protect(data: bytes) -> bytes:
    return _dpapi("CryptProtectData", data)


def _unprotect(data: bytes) -> bytes:
    return _dpapi("CryptUnprotectData", data)


def _encrypt(value: str) -> str:
    return base64.b64encode(_protect(value.encode("utf-8"))).decode("ascii")


def _decrypt(value: str) -> str | None:
    """Return the plaintext, or None when this user/machine cannot decrypt the value."""
    if _encryption() != "dpapi":
        return None
    try:
        return _unprotect(base64.b64decode(value, validate=True)).decode("utf-8")
    except (OSError, binascii.Error, UnicodeDecodeError):
        return None


class CredentialStore:
    def __init__(self, data_dir: Path) -> None:
        self.path = data_dir / "credentials.json"

    def load(self) -> dict[str, SecretStr]:
        unreadable: list[str] = []
        try:
            with self.path.open(encoding="utf-8") as stream:
                raw = json.loads(stream.read(32_769))
            if not isinstance(raw, dict):
                raise TypeError
            legacy = "version" not in raw
            if legacy:
                stored, encryption = raw, "none"
            else:
                if (
                    raw.keys() != {"version", "encryption", "values"}
                    or raw["version"] != FORMAT_VERSION
                    or raw["encryption"] not in _ENCRYPTIONS
                ):
                    raise ValueError
                stored, encryption = raw["values"], raw["encryption"]
            if not isinstance(stored, dict) or stored.keys() - FIELDS:
                raise ValueError
            if any(not isinstance(value, str) or not value for value in stored.values()):
                raise ValueError
            values: dict[str, SecretStr] = {}
            for name, value in stored.items():
                plain = value if encryption == "none" else _decrypt(value)
                if plain is None:
                    unreadable.append(name)
                else:
                    values[name] = SecretStr(plain)
            for provider, fields in PROVIDER_FIELDS.items():
                validate_fields(provider, {k: v for k, v in values.items() if k in fields})
        except FileNotFoundError:
            return {}
        except (OSError, TypeError, ValueError):
            raise CredentialStoreError("Cannot read credential store") from None
        if unreadable:
            # Field names are fixed identifiers, never secret values.
            _logger.warning(
                "Saved credentials could not be decrypted by this user on this machine and are "
                "treated as not configured; re-enter them on the Setup page: %s",
                ", ".join(sorted(unreadable)),
            )
        elif legacy or encryption != _encryption():
            try:
                self.write(values)
            except CredentialStoreError:
                _logger.warning("Credential store could not be rewritten in protected form")
            else:
                _logger.info("Credential store migrated to protected format")
        return values

    def write(self, values: dict[str, SecretStr]) -> None:
        if values.keys() - FIELDS:
            raise CredentialStoreError("Unknown credential field")
        for provider, fields in PROVIDER_FIELDS.items():
            validate_fields(provider, {k: v for k, v in values.items() if k in fields})
        temporary: Path | None = None
        try:
            encryption = _encryption()
            stored = {k: v.get_secret_value() for k, v in values.items() if v.get_secret_value()}
            if encryption == "dpapi":
                stored = {k: _encrypt(v) for k, v in stored.items()}
            document = {"version": FORMAT_VERSION, "encryption": encryption, "values": stored}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            fd, name = tempfile.mkstemp(prefix=".credentials-", dir=self.path.parent)
            temporary = Path(name)
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                _restrict(temporary)
                json.dump(document, stream)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except (OSError, subprocess.SubprocessError):
            raise CredentialStoreError("Cannot write credential store") from None
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
