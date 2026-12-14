"""Store independently selected app-code profiles in the macOS Keychain."""

import json
import stat
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel

from .models.soft_token import AppCodeProfile, AppCodeProfileId, SoftTokenCredentials
from .statements import StatementError

SERVICE = "abnamro-mcp.app-code"
LEGACY_PROFILE_ID = "default"
_ENTRY = "default"
_LOCK_PATH = Path.home() / "Library/Application Support/abnamro-mcp/credentials.lock"


class _SavedProfile(BaseModel):
    profile_id: AppCodeProfileId
    credentials: SoftTokenCredentials

    def summary(self) -> AppCodeProfile:
        return AppCodeProfile(
            profile_id=self.profile_id,
            account_last_four=self.credentials.iban[-4:],
            card_last_two=f"{self.credentials.card:02d}"[-2:],
        )


class _KeychainProfiles(BaseModel):
    version: Literal[1]
    profiles: list[_SavedProfile]


class AppCodeProfileSelectionRequired(StatementError):
    def __init__(self, profiles: list[AppCodeProfile]) -> None:
        super().__init__("Choose a saved app-code profile.")
        self.profiles = profiles


def keychain_available() -> bool:
    return sys.platform == "darwin"


@contextmanager
def _lock_profiles() -> Iterator[None]:
    from fcntl import LOCK_EX, flock

    try:
        _LOCK_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        mode = _LOCK_PATH.parent.lstat().st_mode
        if not stat.S_ISDIR(mode) or mode & 0o077:
            raise StatementError("The app-code profile lock directory must be private.")
        with _LOCK_PATH.open("a", encoding="utf-8") as lock:
            flock(lock, LOCK_EX)
            yield
    except OSError:
        raise StatementError("The saved app-code profiles could not be locked.") from None


class AppCodeCredentialStore:
    def __init__(self) -> None:
        if not keychain_available():
            raise StatementError("macOS Keychain is unavailable on this computer.")
        try:
            from keyring.backends.macOS import Keyring

            if Keyring.priority <= 0:
                raise RuntimeError("The macOS Keychain backend is unavailable.")
            self._keychain = Keyring()
        except (ImportError, OSError, RuntimeError):
            raise StatementError("macOS Keychain could not be opened.") from None

    def _read_profiles(self) -> list[_SavedProfile]:
        from keyring.errors import KeyringError

        try:
            secret = self._keychain.get_password(SERVICE, _ENTRY)
            if secret is None:
                return []
            data = json.loads(secret)
            if isinstance(data, dict) and "profiles" not in data:
                return [
                    _SavedProfile(
                        profile_id=LEGACY_PROFILE_ID,
                        credentials=SoftTokenCredentials.model_validate(data),
                    )
                ]
            profiles = _KeychainProfiles.model_validate(data).profiles
            if len({item.profile_id for item in profiles}) != len(profiles) or len(
                {(item.credentials.iban, item.credentials.card) for item in profiles}
            ) != len(profiles):
                raise ValueError("Duplicate app-code profile.")
            return profiles
        except (KeyringError, OSError, RuntimeError, ValueError):
            raise StatementError("macOS Keychain could not read the app-code profiles.") from None

    def _write_profiles(self, profiles: list[_SavedProfile]) -> None:
        from keyring.backends.macOS import api
        from keyring.errors import KeyringError, PasswordDeleteError

        try:
            if not profiles:
                self._keychain.delete_password(SERVICE, _ENTRY)
                return
            data = {
                "version": 1,
                "profiles": [
                    {
                        "profile_id": item.profile_id,
                        "credentials": {
                            "iban": item.credentials.iban,
                            "card": item.credentials.card,
                            "pin": item.credentials.pin.get_secret_value(),
                        },
                    }
                    for item in profiles
                ],
            }
            self._keychain.set_password(SERVICE, _ENTRY, json.dumps(data))
        except PasswordDeleteError as error:
            if not isinstance(error.__cause__, api.NotFound):
                raise StatementError(
                    "macOS Keychain could not remove the app-code details."
                ) from None
        except (KeyringError, OSError, RuntimeError):
            raise StatementError("macOS Keychain could not update the app-code profiles.") from None

    @staticmethod
    def _select(
        entries: list[_SavedProfile], profile_id: AppCodeProfileId | None
    ) -> _SavedProfile | None:
        if profile_id is not None:
            return next((entry for entry in entries if entry.profile_id == profile_id), None)
        if len(entries) > 1:
            raise AppCodeProfileSelectionRequired([entry.summary() for entry in entries])
        return entries[0] if entries else None

    def list_profiles(self) -> list[AppCodeProfile]:
        return [entry.summary() for entry in self._read_profiles()]

    def save(self, credentials: SoftTokenCredentials) -> AppCodeProfile:
        with _lock_profiles():
            profiles = self._read_profiles()
            existing = next(
                (
                    item
                    for item in profiles
                    if (item.credentials.iban, item.credentials.card)
                    == (credentials.iban, credentials.card)
                ),
                None,
            )
            updated = _SavedProfile(
                profile_id=existing.profile_id if existing is not None else uuid4().hex,
                credentials=credentials,
            )
            updated_profiles = [item for item in profiles if item.profile_id != updated.profile_id]
            updated_profiles.append(updated)
            self._write_profiles(updated_profiles)
            return updated.summary()

    def read(
        self, profile_id: AppCodeProfileId | None = None
    ) -> tuple[AppCodeProfile, SoftTokenCredentials] | None:
        selected = self._select(self._read_profiles(), profile_id)
        return (selected.summary(), selected.credentials) if selected is not None else None

    def delete(self, profile_id: AppCodeProfileId | None = None) -> AppCodeProfileId | None:
        with _lock_profiles():
            profiles = self._read_profiles()
            selected = self._select(profiles, profile_id)
            if selected is None:
                return None
            self._write_profiles(
                [item for item in profiles if item.profile_id != selected.profile_id]
            )
            return selected.profile_id
