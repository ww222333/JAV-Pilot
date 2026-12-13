"""AES-CBC cover decrypt for manju CDN ciphertext (matches site crypto-worker.js).

Same fixed key/IV as Amane ``mdcx.huangguoai`` / site frontend worker.
Prefer ``cryptography`` (already a project dependency); fall back to a small
stdlib AES only when the package is unavailable.
"""

from __future__ import annotations

from collections.abc import Iterable

# Fallback when caller omits hosts (tests / ranking without a site row).
_DEFAULT_MANJU_CDN_HOSTS = frozenset(
    {
        "pic.qnlycc.cn",
        "pic.elcvgx.com",
        "pic.adjykj.com",
        "pic.hfdqcn.cn",
        "pic.drleao.cn",
        "pic.gwvoos.com",
    }
)

_S = bytes(
    int(x, 16)
    for x in """
63 7c 77 7b f2 6b 6f c5 30 01 67 2b fe d7 ab 76
ca 82 c9 7d fa 59 47 f0 ad d4 a2 af 9c a4 72 c0
b7 fd 93 26 36 3f f7 cc 34 a5 e5 f1 71 d8 31 15
04 c7 23 c3 18 96 05 9a 07 12 80 e2 eb 27 b2 75
09 83 2c 1a 1b 6e 5a a0 52 3b d6 b3 29 e3 2f 84
53 d1 00 ed 20 fc b1 5b 6a cb be 39 4a 4c 58 cf
d0 ef aa fb 43 4d 33 85 45 f9 02 7f 50 3c 9f a8
51 a3 40 8f 92 9d 38 f5 bc b6 da 21 10 ff f3 d2
cd 0c 13 ec 5f 97 44 17 c4 a7 7e 3d 64 5d 19 73
60 81 4f dc 22 2a 90 88 46 ee b8 14 de 5e 0b db
e0 32 3a 0a 49 06 24 5c c2 d3 ac 62 91 95 e4 79
e7 c8 37 6d 8d d5 4e a9 6c 56 f4 ea 65 7a ae 08
ba 78 25 2e 1c a6 b4 c6 e8 dd 74 1f 4b bd 8b 8a
70 3e b5 66 48 03 f6 0e 61 35 57 b9 86 c1 1d 9e
e1 f8 98 11 69 d9 8e 94 9b 1e 87 e9 ce 55 28 df
8c a1 89 0d bf e6 42 68 41 99 2d 0f b0 54 bb 16
""".split()
)
_SI = bytes(_S.index(i) for i in range(256))
_RCON = [0x01, 0x02, 0x04, 0x08, 0x10, 0x20, 0x40, 0x80, 0x1B, 0x36]

# crypto-worker.js i0.media_key / media_iv
_MEDIA_KEY = b"f5d965df75336270"
_MEDIA_IV = b"97b60394abc2fbe1"

def is_manju_cdn_host(host: object, hosts: Iterable[str] | None = None) -> bool:
    """True for known whitelist hosts or rotating ``pic.*`` cover CDNs."""
    clean = str(host or "").strip().lower().rstrip(".")
    if not clean:
        return False
    # Huangguo rotates pic.<random> often; prefix match avoids hand-maintaining each host.
    if clean.startswith("pic.") and "." in clean[4:]:
        return True
    allowed = (
        frozenset(str(item).strip().lower() for item in hosts if str(item).strip())
        if hosts is not None
        else _DEFAULT_MANJU_CDN_HOSTS
    )
    return clean in allowed


def looks_like_image(payload: bytes) -> bool:
    if payload.startswith(b"\xff\xd8\xff"):
        return True
    if payload.startswith(b"\x89PNG"):
        return True
    if payload.startswith(b"GIF8"):
        return True
    return len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP"


def image_content_type(payload: bytes) -> str:
    if payload.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if payload.startswith(b"\x89PNG"):
        return "image/png"
    if payload.startswith(b"GIF8"):
        return "image/gif"
    if len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
        return "image/webp"
    raise ValueError("payload is not a recognized image")


def _xtime(a: int) -> int:
    return ((a << 1) ^ 0x1B) & 0xFF if a & 0x80 else (a << 1) & 0xFF


def _mul(a: int, b: int) -> int:
    r = 0
    for _ in range(8):
        if b & 1:
            r ^= a
        a = _xtime(a)
        b >>= 1
    return r


def _key_expansion(key: bytes) -> list[bytes]:
    w = [key[i : i + 4] for i in range(0, 16, 4)]
    for i in range(4, 44):
        t = w[i - 1]
        if i % 4 == 0:
            t = bytes([_S[t[1]], _S[t[2]], _S[t[3]], _S[t[0]]])
            t = bytes([t[0] ^ _RCON[i // 4 - 1], t[1], t[2], t[3]])
        w.append(bytes(a ^ b for a, b in zip(w[i - 4], t)))
    return [b"".join(w[i : i + 4]) for i in range(0, 44, 4)]


def _add_round_key(state: bytearray, rk: bytes) -> None:
    for i in range(16):
        state[i] ^= rk[i]


def _inv_shift_rows(state: bytearray) -> None:
    s = list(state)
    state[1], state[5], state[9], state[13] = s[13], s[1], s[5], s[9]
    state[2], state[6], state[10], state[14] = s[10], s[14], s[2], s[6]
    state[3], state[7], state[11], state[15] = s[7], s[11], s[15], s[3]


def _inv_sub_bytes(state: bytearray) -> None:
    for i in range(16):
        state[i] = _SI[state[i]]


def _inv_mix_columns(state: bytearray) -> None:
    for c in range(4):
        i = 4 * c
        a0, a1, a2, a3 = state[i : i + 4]
        state[i] = _mul(a0, 0x0E) ^ _mul(a1, 0x0B) ^ _mul(a2, 0x0D) ^ _mul(a3, 0x09)
        state[i + 1] = _mul(a0, 0x09) ^ _mul(a1, 0x0E) ^ _mul(a2, 0x0B) ^ _mul(a3, 0x0D)
        state[i + 2] = _mul(a0, 0x0D) ^ _mul(a1, 0x09) ^ _mul(a2, 0x0E) ^ _mul(a3, 0x0B)
        state[i + 3] = _mul(a0, 0x0B) ^ _mul(a1, 0x0D) ^ _mul(a2, 0x09) ^ _mul(a3, 0x0E)


def _decrypt_block(block: bytes, round_keys: list[bytes]) -> bytes:
    state = bytearray(block)
    _add_round_key(state, round_keys[10])
    for rnd in range(9, 0, -1):
        _inv_shift_rows(state)
        _inv_sub_bytes(state)
        _add_round_key(state, round_keys[rnd])
        _inv_mix_columns(state)
    _inv_shift_rows(state)
    _inv_sub_bytes(state)
    _add_round_key(state, round_keys[0])
    return bytes(state)


def _decrypt_cover_stdlib(ciphertext: bytes, key: bytes, iv: bytes) -> bytes:
    round_keys = _key_expansion(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(ciphertext), 16):
        block = ciphertext[i : i + 16]
        plain = bytes(a ^ b for a, b in zip(_decrypt_block(block, round_keys), prev))
        out.extend(plain)
        prev = block
    return bytes(out)


def _decrypt_cover_cryptography(ciphertext: bytes, key: bytes, iv: bytes) -> bytes:
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from cryptography.hazmat.primitives.padding import PKCS7

    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    plain = decryptor.update(ciphertext) + decryptor.finalize()
    try:
        unpadder = PKCS7(128).unpadder()
        candidate = unpadder.update(plain) + unpadder.finalize()
    except ValueError:
        candidate = plain
    if looks_like_image(candidate):
        return candidate
    if candidate is not plain and looks_like_image(plain):
        return plain
    raise ValueError("decrypted payload is not a recognized image")


def decrypt_cover(ciphertext: bytes, *, key: bytes = _MEDIA_KEY, iv: bytes = _MEDIA_IV) -> bytes:
    """Decrypt CDN ciphertext to JPEG/PNG/…; raises ValueError on invalid input."""
    if len(key) != 16 or len(iv) != 16:
        raise ValueError("key/iv must be 16 bytes")
    if not ciphertext or len(ciphertext) % 16 != 0:
        raise ValueError(f"ciphertext length must be multiple of 16, got {len(ciphertext)}")
    try:
        return _decrypt_cover_cryptography(ciphertext, key, iv)
    except ImportError:
        plain_b = _decrypt_cover_stdlib(ciphertext, key, iv)
        if not looks_like_image(plain_b):
            raise ValueError("decrypted payload is not a recognized image")
        return plain_b


def maybe_decrypt_manju_cover(
    payload: bytes,
    *,
    host: object = "",
    hosts: Iterable[str] | None = None,
) -> tuple[bytes, str] | None:
    """Return decrypted (body, content_type) when payload is manju CDN ciphertext."""
    if looks_like_image(payload):
        return payload, image_content_type(payload)
    if host and not is_manju_cdn_host(host, hosts):
        return None
    try:
        plain = decrypt_cover(payload)
    except ValueError:
        return None
    return plain, image_content_type(plain)


__all__ = [
    "decrypt_cover",
    "image_content_type",
    "is_manju_cdn_host",
    "looks_like_image",
    "maybe_decrypt_manju_cover",
]
