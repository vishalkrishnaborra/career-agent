from __future__ import annotations

import ctypes
import hmac
import os
import stat
from collections.abc import Callable
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


_NONCE_LENGTH = 12


class VaultError(RuntimeError):
    """Raised when encrypted data cannot be accessed safely."""


class _DataBlob(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.c_ulong),
        ("pbData", ctypes.POINTER(ctypes.c_ubyte)),
    ]


def _dpapi_transform(data: bytes, *, protect: bool) -> bytes:
    if os.name != "nt":
        return data

    try:
        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        buffer = ctypes.create_string_buffer(data)
        source = _DataBlob(
            len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_ubyte))
        )
        destination = _DataBlob()
        flags = 0x1

        if protect:
            operation = crypt32.CryptProtectData
            operation.argtypes = [
                ctypes.POINTER(_DataBlob),
                ctypes.c_wchar_p,
                ctypes.POINTER(_DataBlob),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(_DataBlob),
            ]
        else:
            operation = crypt32.CryptUnprotectData
            operation.argtypes = [
                ctypes.POINTER(_DataBlob),
                ctypes.c_void_p,
                ctypes.POINTER(_DataBlob),
                ctypes.c_void_p,
                ctypes.c_void_p,
                ctypes.c_ulong,
                ctypes.POINTER(_DataBlob),
            ]
        operation.restype = ctypes.c_int

        if not operation(
            ctypes.byref(source),
            None,
            None,
            None,
            None,
            flags,
            ctypes.byref(destination),
        ):
            raise VaultError("The operating system could not access the vault key.")

        try:
            return ctypes.string_at(destination.pbData, destination.cbData)
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(destination.pbData)
    except (AttributeError, OSError, TypeError) as error:
        raise VaultError(
            "The operating system could not access the vault key."
        ) from error


class Vault:
    def __init__(self, key_path: Path) -> None:
        self.key_path = Path(key_path)

    def _load_or_create_key(
        self, encrypted_data_exists: Callable[[], bool]
    ) -> bytes:
        if self.key_path.exists():
            try:
                if os.name != "nt":
                    mode = stat.S_IMODE(self.key_path.stat().st_mode)
                    if mode & 0o077:
                        raise VaultError("Vault key permissions are too broad.")
                key = _dpapi_transform(self.key_path.read_bytes(), protect=False)
            except (OSError, VaultError) as error:
                raise VaultError(
                    "The vault key is unavailable; restore its original backup."
                ) from error
            if len(key) != 32:
                raise VaultError(
                    "The vault key is invalid; restore its original backup."
                )
            return key

        if encrypted_data_exists():
            raise VaultError(
                "Encrypted data exists but its key is missing; restore the original key."
            )

        key = AESGCM.generate_key(bit_length=256)
        protected_key = _dpapi_transform(key, protect=True)
        try:
            self.key_path.parent.mkdir(parents=True, exist_ok=True)
            if os.name != "nt":
                os.chmod(self.key_path.parent.parent, 0o700)
                os.chmod(self.key_path.parent, 0o700)
            descriptor = os.open(
                self.key_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            with os.fdopen(descriptor, "wb") as key_file:
                key_file.write(protected_key)
            if os.name != "nt":
                os.chmod(self.key_path, 0o600)
        except FileExistsError:
            return self._load_or_create_key(encrypted_data_exists)
        except OSError as error:
            raise VaultError("The vault key could not be stored securely.") from error
        return key

    def encrypt(
        self,
        plaintext: bytes,
        *,
        encrypted_data_exists: Callable[[], bool],
        associated_data: bytes,
    ) -> bytes:
        key = self._load_or_create_key(encrypted_data_exists)
        nonce = os.urandom(_NONCE_LENGTH)
        return nonce + AESGCM(key).encrypt(nonce, plaintext, associated_data)

    def fingerprint(self, value: bytes, *, encrypted_data_exists: Callable[[], bool]) -> str:
        key = self._load_or_create_key(encrypted_data_exists)
        return hmac.digest(key, value, "sha256").hex()

    def decrypt(
        self,
        ciphertext: bytes,
        *,
        encrypted_data_exists: Callable[[], bool],
        associated_data: bytes,
    ) -> bytes:
        if len(ciphertext) <= _NONCE_LENGTH:
            raise VaultError("Encrypted data is invalid.")
        key = self._load_or_create_key(encrypted_data_exists)
        nonce, encrypted = ciphertext[:_NONCE_LENGTH], ciphertext[_NONCE_LENGTH:]
        try:
            return AESGCM(key).decrypt(nonce, encrypted, associated_data)
        except InvalidTag as error:
            raise VaultError(
                "Encrypted data could not be decrypted; restore its original key."
            ) from error
