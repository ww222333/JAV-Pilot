from __future__ import annotations

from jav_pilot.indexers.manju_cover_crypto import (
    _MEDIA_IV,
    _MEDIA_KEY,
    _add_round_key,
    _decrypt_block,
    _inv_mix_columns,
    _inv_shift_rows,
    _inv_sub_bytes,
    _key_expansion,
    _mul,
    _S,
    _xtime,
    decrypt_cover,
    image_content_type,
    looks_like_image,
    maybe_decrypt_manju_cover,
)


def _sub_bytes(state: bytearray) -> None:
    for i in range(16):
        state[i] = _S[state[i]]


def _shift_rows(state: bytearray) -> None:
    s = list(state)
    state[1], state[5], state[9], state[13] = s[5], s[9], s[13], s[1]
    state[2], state[6], state[10], state[14] = s[10], s[14], s[2], s[6]
    state[3], state[7], state[11], state[15] = s[15], s[3], s[7], s[11]


def _mix_columns(state: bytearray) -> None:
    for c in range(4):
        i = 4 * c
        a0, a1, a2, a3 = state[i : i + 4]
        state[i] = _mul(a0, 0x02) ^ _mul(a1, 0x03) ^ a2 ^ a3
        state[i + 1] = a0 ^ _mul(a1, 0x02) ^ _mul(a2, 0x03) ^ a3
        state[i + 2] = a0 ^ a1 ^ _mul(a2, 0x02) ^ _mul(a3, 0x03)
        state[i + 3] = _mul(a0, 0x03) ^ a1 ^ a2 ^ _mul(a3, 0x02)


def _encrypt_block(block: bytes, round_keys: list[bytes]) -> bytes:
    state = bytearray(block)
    _add_round_key(state, round_keys[0])
    for rnd in range(1, 10):
        _sub_bytes(state)
        _shift_rows(state)
        _mix_columns(state)
        _add_round_key(state, round_keys[rnd])
    _sub_bytes(state)
    _shift_rows(state)
    _add_round_key(state, round_keys[10])
    return bytes(state)


def _encrypt_cbc(plain: bytes, key: bytes = _MEDIA_KEY, iv: bytes = _MEDIA_IV) -> bytes:
    assert len(plain) % 16 == 0
    round_keys = _key_expansion(key)
    out = bytearray()
    prev = iv
    for i in range(0, len(plain), 16):
        block = bytes(a ^ b for a, b in zip(plain[i : i + 16], prev))
        cipher = _encrypt_block(block, round_keys)
        out.extend(cipher)
        prev = cipher
    return bytes(out)


def test_decrypt_roundtrip_jpeg_header() -> None:
    plain = b"\xff\xd8\xff\xe0" + (b"\x00" * 28)
    cipher = _encrypt_cbc(plain)
    out = decrypt_cover(cipher)
    assert out.startswith(b"\xff\xd8\xff")
    assert looks_like_image(out)
    assert image_content_type(out) == "image/jpeg"
    # Inverse helpers stay consistent with encrypt path.
    assert _xtime(0x80) == 0x1B
    state = bytearray(b"\x00" * 16)
    _inv_shift_rows(state)
    _inv_sub_bytes(state)
    _inv_mix_columns(state)
    _ = _decrypt_block(b"\x00" * 16, _key_expansion(_MEDIA_KEY))


def test_maybe_decrypt_rejects_wrong_host_for_garbage() -> None:
    garbage = b"\x00" * 32
    assert maybe_decrypt_manju_cover(garbage, host="evil.example") is None


def test_maybe_decrypt_passthrough_plain_jpeg() -> None:
    plain = b"\xff\xd8\xff\xe0" + (b"\x00" * 12)
    assert maybe_decrypt_manju_cover(plain, host="pic.qnlycc.cn") == (plain, "image/jpeg")
    assert maybe_decrypt_manju_cover(plain, host="pic.adjykj.com") == (plain, "image/jpeg")


def test_is_manju_cdn_host_accepts_rotating_pic_prefix() -> None:
    from jav_pilot.indexers.manju_cover_crypto import is_manju_cdn_host

    assert is_manju_cdn_host("pic.hfdqcn.cn", hosts=["pic.qnlycc.cn"])
    assert is_manju_cdn_host("pic.drleao.cn", hosts=[])
    assert not is_manju_cdn_host("cdn.evil.example", hosts=["pic.qnlycc.cn"])
    assert not is_manju_cdn_host("pic.", hosts=[])
