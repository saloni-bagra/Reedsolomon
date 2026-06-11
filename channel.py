"""
Channel impairments for offline testing. These simulate, in software, the
things the air will do to your bytes, so you exercise every robustness feature
on the bench before any RF exists.

  bit_errors  : random isolated bit flips (thermal-noise-like)
  burst_errors: contiguous runs of corruption (fades, polarisation nulls)
  delete_span : a chunk of bytes vanishes (a dropout; destroys byte alignment,
                forcing the deframer to re-acquire on the next sync word)
  pad_noise   : random bytes between/around frames (receiver not yet locked)
"""
import random


def bit_errors(data: bytes, ber: float, seed=0) -> bytes:
    rng = random.Random(seed)
    out = bytearray(data)
    for i in range(len(out)):
        b = out[i]
        for bit in range(8):
            if rng.random() < ber:
                b ^= (1 << bit)
        out[i] = b
    return bytes(out)


def burst_errors(data: bytes, n_bursts: int, burst_bytes: int, seed=0) -> bytes:
    rng = random.Random(seed)
    out = bytearray(data)
    for _ in range(n_bursts):
        if len(out) <= burst_bytes:
            break
        start = rng.randrange(0, len(out) - burst_bytes)
        for j in range(start, start + burst_bytes):
            out[j] = rng.randrange(256)
    return bytes(out)


def delete_span(data: bytes, start: int, length: int) -> bytes:
    return data[:start] + data[start + length:]


def pad_noise(data: bytes, n: int, seed=0) -> bytes:
    rng = random.Random(seed)
    return bytes(rng.randrange(256) for _ in range(n)) + data
