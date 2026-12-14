"""Store the user's default login choice and permissions separately from credentials."""

import os
import stat
import tempfile
from pathlib import Path

from pydantic import ValidationError

from .models.soft_token import AppCodePreferences
from .statements import StatementError


class AppCodePreferenceStore:
    def __init__(self, directory: Path) -> None:
        self._file = directory / "app-code-preferences.json"

    def _check_directory(self) -> None:
        mode = self._file.parent.lstat().st_mode
        if not stat.S_ISDIR(mode) or mode & 0o077:
            raise StatementError("The app-code settings directory must be private.")

    def read(self) -> AppCodePreferences:
        try:
            self._check_directory()
            info = self._file.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_size > 1024:
                return AppCodePreferences()
            return AppCodePreferences.model_validate_json(self._file.read_bytes())
        except (OSError, StatementError, ValidationError):
            return AppCodePreferences()

    def write(self, preferences: AppCodePreferences) -> None:
        if not preferences.enabled:
            try:
                self._check_directory()
                self._file.unlink(missing_ok=True)
            except FileNotFoundError:
                pass
            return
        self._file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        self._check_directory()
        descriptor, temporary = tempfile.mkstemp(dir=self._file.parent)
        try:
            with os.fdopen(descriptor, "w", encoding="utf-8") as file:
                file.write(preferences.model_dump_json())
            os.replace(temporary, self._file)
        finally:
            Path(temporary).unlink(missing_ok=True)
