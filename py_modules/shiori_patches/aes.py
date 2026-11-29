# This Source Code Form is subject to the terms of the Mozilla Public License, v. 2.0.
# If a copy of the MPL was not distributed with this file, You can obtain one at
# https://mozilla.org/MPL/2.0/.

"""AES-128 (CTR and CBC, no padding) through the system's OpenSSL libcrypto, for MEGA.
SteamOS ships libcrypto.so.3, and Decky's own Python loads it for its ssl module, so the
plugin needs no compiled wheel."""

from __future__ import annotations

import ctypes
import ctypes.util
import glob

_lib = None


def _load():
    global _lib
    if _lib is not None:
        return _lib
    names = []
    found = ctypes.util.find_library("crypto")
    if found:
        names.append(found)
    names += ["libcrypto.so.3", "libcrypto.so.1.1", "libcrypto.so"]
    names += glob.glob("/usr/lib/libcrypto.so*") + glob.glob("/opt/homebrew/opt/openssl@3/lib/libcrypto.3.dylib")
    for name in names:
        try:
            lib = ctypes.CDLL(name)
            lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
            lib.EVP_CIPHER_CTX_free.argtypes = [ctypes.c_void_p]
            for fn in ("EVP_aes_128_ctr", "EVP_aes_128_cbc"):
                getattr(lib, fn).restype = ctypes.c_void_p
            for fn in ("EVP_EncryptInit_ex", "EVP_DecryptInit_ex"):
                getattr(lib, fn).argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
            for fn in ("EVP_EncryptUpdate", "EVP_DecryptUpdate"):
                getattr(lib, fn).argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int), ctypes.c_char_p, ctypes.c_int]
            lib.EVP_CIPHER_CTX_set_padding.argtypes = [ctypes.c_void_p, ctypes.c_int]
            _lib = lib
            return lib
        except (OSError, AttributeError):
            continue
    raise RuntimeError("OpenSSL's libcrypto wasn't found, so MEGA files can't be decrypted.")


class _Cipher:
    def __init__(self, mode: str, key: bytes, iv: bytes, encrypt: bool = True):
        lib = _load()
        self.lib = lib
        self.encrypt = encrypt
        self.ctx = lib.EVP_CIPHER_CTX_new()
        cipher = lib.EVP_aes_128_ctr() if mode == "ctr" else lib.EVP_aes_128_cbc()
        init = lib.EVP_EncryptInit_ex if encrypt else lib.EVP_DecryptInit_ex
        if init(self.ctx, cipher, None, key, iv) != 1:
            raise RuntimeError("AES setup failed")
        lib.EVP_CIPHER_CTX_set_padding(self.ctx, 0)

    def update(self, data: bytes) -> bytes:
        if not data:
            return b""
        out = ctypes.create_string_buffer(len(data) + 16)
        written = ctypes.c_int(0)
        fn = self.lib.EVP_EncryptUpdate if self.encrypt else self.lib.EVP_DecryptUpdate
        if fn(self.ctx, out, ctypes.byref(written), data, len(data)) != 1:
            raise RuntimeError("AES failed")
        return out.raw[: written.value]

    def __del__(self):
        ctx = getattr(self, "ctx", None)
        if ctx:
            self.lib.EVP_CIPHER_CTX_free(ctx)


class CTR:
    """AES-128-CTR from `offset` bytes into the stream (counter = 8-byte nonce + block number)."""

    def __init__(self, key: bytes, nonce: bytes, offset: int = 0):
        block, skip = divmod(offset, 16)
        self._cipher = _Cipher("ctr", key, nonce + block.to_bytes(8, "big"))
        if skip:
            self._cipher.update(b"\0" * skip)

    def update(self, data: bytes) -> bytes:
        return self._cipher.update(data)


def cbc_encrypt(data: bytes, key: bytes, iv: bytes = b"\0" * 16) -> bytes:
    return _Cipher("cbc", key, iv, encrypt=True).update(data)


def cbc_decrypt(data: bytes, key: bytes, iv: bytes = b"\0" * 16) -> bytes:
    return _Cipher("cbc", key, iv, encrypt=False).update(data)


def available() -> bool:
    try:
        _load()
        return True
    except RuntimeError:
        return False


__all__ = ["CTR", "cbc_encrypt", "cbc_decrypt", "available"]
