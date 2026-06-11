"""
End-to-end data-plane test harness (no hardware).

Generates a synthetic SBF-like byte stream, frames it (with idle frames during
simulated source pauses), pushes it through a chosen channel impairment, then
deframes and reassembles. Verifies byte-perfect recovery of every frame that
survived, and reports loss accounting. This is build steps 1 and 2 of the plan:
prove framing + FEC + re-sync + idle-fill + reassembly before adding RF.
"""
import random
import framing as F
import channel as C


def make_sbf(nbytes, seed=1):
    """Stand-in for the real Mosaic-X5 SBF stream (structured, not pure noise)."""
    rng = random.Random(seed)
    out = bytearray()
    while len(out) < nbytes:
        # fake SBF block: sync '$@' + length + body
        body = bytes(rng.randrange(256) for _ in range(rng.choice([40, 56, 72])))
        out += b"$@" + len(body).to_bytes(2, "little") + body
    return bytes(out[:nbytes])


def encode_with_pauses(src, pause_every=6, pause_idles=2):
    """Frame src, injecting idle frames periodically to mimic source lulls."""
    fr = F.Framer()
    stream = bytearray()
    sent = {}                     # seq -> payload, ground truth for good frames
    # feed in 200-byte chunks; every few chunks, emit idle frames
    pos = 0
    chunk_i = 0
    while pos < len(src):
        stream += fr.feed(src[pos:pos + F.PAYLOAD_LEN])
        pos += F.PAYLOAD_LEN
        chunk_i += 1
        if chunk_i % pause_every == 0:
            for _ in range(pause_idles):
                stream += fr.idle()
    stream += fr.flush()
    # rebuild ground-truth seq->payload by re-framing cleanly
    fr2 = F.Framer()
    clean = fr2.feed(src) + fr2.flush()
    df = F.Deframer()
    for seq, pl in df.push(clean):
        sent[seq] = pl
    return bytes(stream), sent


def run_case(name, stream, sent, impair):
    corrupted = impair(stream)
    df = F.Deframer(sync_tol=2)
    got = {}
    # push in 4 KB pieces to mimic streaming arrival
    for k in range(0, len(corrupted), 4096):
        for seq, pl in df.push(corrupted[k:k + 4096]):
            got[seq] = pl
    # verify integrity of recovered frames
    perfect = sum(1 for s, pl in got.items() if sent.get(s) == pl)
    wrong = len(got) - perfect
    total = len(sent)
    lost = total - len([s for s in got if s in sent])
    print(f"{name:28s} | sent {total:4d} | ok {perfect:4d} | "
          f"corrupt-undetected {wrong:2d} | lost {lost:4d} | "
          f"RS-corrected {df.rs_corrected_bytes:5d} B | "
          f"crc_fail {df.crc_fail:3d} | rs_fail {df.rs_fail:3d} | idle {df.idle_skipped:3d}")
    return perfect, wrong, lost


def main():
    src = make_sbf(60_000)                       # ~60 KB synthetic SBF
    stream, sent = encode_with_pauses(src)
    print(f"source {len(src)} B  ->  on-air {len(stream)} B  "
          f"({len(sent)} data frames, frame={F.FRAME_LEN} B, "
          f"corrects {F.NSYM//2} byte-errors/frame)\n")
    print(f"{'case':28s} | {'sent':>9} | {'ok':>6} | {'undetected':>11} | "
          f"{'lost':>6} | {'RS work':>13} | {'crcF':>8} | {'rsF':>6} | idle")
    print("-" * 130)

    run_case("clean", stream, sent, lambda s: s)
    run_case("bit errors ber=1e-3", stream, sent, lambda s: C.bit_errors(s, 1e-3, 7))
    run_case("bit errors ber=4e-3", stream, sent, lambda s: C.bit_errors(s, 4e-3, 7))
    run_case("bit errors ber=8e-3", stream, sent, lambda s: C.bit_errors(s, 8e-3, 7))
    run_case("bursts 30x12B", stream, sent, lambda s: C.burst_errors(s, 30, 12, 7))
    run_case("dropout (delete 1500B)", stream, sent, lambda s: C.delete_span(s, 9000, 1500))
    run_case("unlocked start (+2000B noise)", stream, sent, lambda s: C.pad_noise(s, 2000, 7))


if __name__ == "__main__":
    main()
