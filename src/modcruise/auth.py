"""Editor accounts and sessions for ship mode.

``users.toml`` holds names and scrypt password hashes, written by the command
line only. A session is a signed cookie: name, issue time, and an HMAC over
them with a secret kept in ``session.key`` beside ``users.toml``.
"""

import base64
import hashlib
import hmac
import logging
import os
import tomllib
from datetime import UTC, datetime
from pathlib import Path

from modcruise.cruise import _write_toml
from modcruise.feed import iso_z, parse_iso

log = logging.getLogger("modcruise.auth")

SCRYPT_N, SCRYPT_R, SCRYPT_P = 16384, 8, 1


def hash_password(password: str) -> str:
    """``scrypt$n=16384,r=8,p=1$<salt b64>$<key b64>`` with a fresh 16-byte salt."""
    salt = os.urandom(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=SCRYPT_N, r=SCRYPT_R, p=SCRYPT_P)
    return (
        f"scrypt$n={SCRYPT_N},r={SCRYPT_R},p={SCRYPT_P}$"
        f"{base64.b64encode(salt).decode()}${base64.b64encode(key).decode()}"
    )


def verify_password(password: str, hashed: str) -> bool:
    try:
        scheme, params, salt_b64, key_b64 = hashed.split("$")
        if scheme != "scrypt":
            return False
        kv = dict(p.split("=") for p in params.split(","))
        n, r, p = int(kv["n"]), int(kv["r"]), int(kv["p"])
        salt, key = base64.b64decode(salt_b64), base64.b64decode(key_b64)
    except (ValueError, KeyError):
        return False
    candidate = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=len(key))
    return hmac.compare_digest(candidate, key)


def _created(value) -> datetime:
    """A ``created`` value as read by tomllib: an ISO string, or a TOML datetime when the
    quotes were dropped by hand. A naive datetime is UTC, as in `parse_iso`."""
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    if isinstance(value, str):
        return parse_iso(value)
    raise ValueError(f"created is not a date: {value!r}")


def _usable(row) -> bool:
    """A user row the login path can read: string name and hash, a readable created date.

    A hand-edited file with a number for a hash or a free-text date is valid TOML, so it
    passed the parse and raised later in ``verify`` or ``created``, a 500 on login.
    """
    if not isinstance(row, dict):
        return False
    if not isinstance(row.get("name"), str) or not isinstance(row.get("hash"), str):
        return False
    if "created" in row:
        try:
            _created(row["created"])
        except ValueError:
            return False
    return True


class Users:
    """The ``users.toml`` file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._bad: str | None = None  # the last unreadable-file message, logged once

    def _rows(self, strict: bool = False) -> list:
        """Every row of the file as written. Unreadable file: raise when ``strict``, else
        no rows (nobody logs in)."""
        if not self.path.exists():
            return []
        try:
            with open(self.path, "rb") as f:
                return list(tomllib.load(f).get("users", []))
        except (tomllib.TOMLDecodeError, OSError) as e:
            if strict:
                raise
            self._warn_once(f"users file unusable, nobody can log in: {self.path}: {e}")
            return []

    def _load(self, strict: bool = False) -> list[dict]:
        """The usable user rows. Unreadable file: raise when ``strict``, else no users.

        ``add`` and ``remove`` read strictly so a corrupt file is never rewritten
        from an empty table, and they write every row back, so a row this filter
        skips is never erased by a CLI command.
        """
        rows = self._rows(strict)
        kept = [u for u in rows if _usable(u)]
        if len(kept) != len(rows):
            n = len(rows) - len(kept)
            self._warn_once(f"{self.path}: {n} user row(s) skipped (name, hash or created bad)")
        return kept

    def _warn_once(self, message: str) -> None:
        if message != self._bad:
            log.warning("%s", message)
            self._bad = message

    def _save(self, users: list[dict]) -> None:
        _write_toml({"users": users}, self.path)

    def names(self) -> list[str]:
        return [u["name"] for u in self._load()]

    def add(self, name: str, password: str) -> None:
        rows = self._rows(strict=True)
        if any(isinstance(u, dict) and u.get("name") == name for u in rows):
            raise ValueError(f"user {name!r} exists")
        rows.append(
            {"name": name, "hash": hash_password(password), "created": iso_z(datetime.now(UTC))}
        )
        self._save(rows)

    def remove(self, name: str) -> None:
        rows = self._rows(strict=True)
        kept = [u for u in rows if not (isinstance(u, dict) and u.get("name") == name)]
        if len(kept) == len(rows):
            raise ValueError(f"no user {name!r}")
        self._save(kept)

    def verify(self, name: str, password: str) -> bool:
        for u in self._load():
            if u["name"] == name:
                return verify_password(password, u["hash"])
        return False

    def created(self, name: str) -> datetime | None:
        """When the account was added, or None when the name is unknown or undated."""
        for u in self._load():
            if u["name"] == name:
                return _created(u["created"]) if "created" in u else None
        return None


class Sessions:
    """Signed session tokens with a secret in ``secret_path`` (created with mode 600)."""

    def __init__(self, secret_path: Path, max_age_s: int = 30 * 86400) -> None:
        self.secret_path = Path(secret_path)
        self.max_age_s = max_age_s
        if not self.secret_path.exists():
            self.secret_path.parent.mkdir(parents=True, exist_ok=True)
            self.secret_path.write_bytes(os.urandom(32))
            self.secret_path.chmod(0o600)
        self._secret = self.secret_path.read_bytes()

    def _sign(self, payload: str) -> str:
        return hmac.new(self._secret, payload.encode(), hashlib.sha256).hexdigest()

    def issue(self, name: str, now: datetime) -> str:
        payload = base64.urlsafe_b64encode(f"{name}|{iso_z(now)}".encode()).decode().rstrip("=")
        return f"{payload}.{self._sign(payload)}"

    def verify(self, token: str, now: datetime) -> str | None:
        """The user name when the signature holds and the token is younger than ``max_age_s``."""
        parsed = self.parse(token, now)
        return None if parsed is None else parsed[0]

    def parse(self, token: str, now: datetime) -> tuple[str, datetime] | None:
        """``(name, issued)`` of a valid token, else None. Same checks as ``verify``."""
        try:
            payload, sig = token.split(".")
        except ValueError:
            return None
        # bytes, because compare_digest raises TypeError on a non-ASCII str (a latin-1 cookie)
        if not hmac.compare_digest(self._sign(payload).encode(), sig.encode()):
            return None
        try:
            padded = payload + "=" * (-len(payload) % 4)
            name, issued_s = base64.urlsafe_b64decode(padded).decode().split("|")
            issued = parse_iso(issued_s)
            age = (now - issued).total_seconds()
        except (ValueError, UnicodeDecodeError):
            return None
        if age < 0 or age > self.max_age_s:
            return None
        return name, issued
