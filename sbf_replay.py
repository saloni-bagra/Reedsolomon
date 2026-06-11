"""
Measure the REAL Mosaic-X5 data rate from a capture, and run the tested data
plane (framing + FEC + re-sync) against actual receiver bytes instead of
synthetic ones.

This replaces the guessed 0.7 Mbit/s with your measured number, which decides
the frequency, bandwidth and whether full OBS fits a legal channel.

Capture first (on the Pi, with the receiver outputting the SBF blocks you
intend to downlink, at 50 Hz, under open sky):

    timeout 60 cat /dev/ttyACM0 > capture_60s.sbf      # serial/USB
    # or, if streaming over TCP:
    timeout 60 nc <recv_ip> <port> > capture_60s.sbf

Then:

    python sbf_replay.py capture_60s.sbf --duration 60
"""
import argparse, math
import framing as F
import channel as C


def occupied_bw_hz(info_bps, bits_per_sym=2, fec_rate=0.5, rolloff=0.35):
    coded = info_bps / fec_rate
    sym = coded / bits_per_sym
    return sym * (1 + rolloff)


def human_rate(bps):
    if bps >= 1e6: return f"{bps/1e6:.2f} Mbit/s"
    if bps >= 1e3: return f"{bps/1e3:.1f} kbit/s"
    return f"{bps:.0f} bit/s"


def frame_and_test(src, max_bytes):
    sample = src[:max_bytes]
    fr = F.Framer()
    stream = fr.feed(sample) + fr.flush()
    # ground truth seq->payload
    fr2 = F.Framer(); df0 = F.Deframer()
    sent = {s: p for s, p in df0.push(fr2.feed(sample) + fr2.flush())}
    overhead = (len(stream) / len(sample) - 1) * 100 if sample else 0
    print(f"\nFramed {len(sample)} real bytes -> {len(stream)} on-air "
          f"({overhead:+.0f}% overhead, {len(sent)} frames)")
    print(f"{'case':26s} | {'ok':>5} | {'undetected':>10} | {'lost':>5} | {'RS fixed':>9}")
    print("-" * 70)
    cases = [
        ("clean",                 lambda s: s),
        ("bit ber=1e-3",          lambda s: C.bit_errors(s, 1e-3, 7)),
        ("bit ber=4e-3",          lambda s: C.bit_errors(s, 4e-3, 7)),
        ("bursts 30x12B",         lambda s: C.burst_errors(s, 30, 12, 7)),
        ("dropout (del 1500B)",   lambda s: C.delete_span(s, len(s)//3, 1500)),
    ]
    for name, impair in cases:
        df = F.Deframer(sync_tol=2)
        got = {}
        cor = impair(stream)
        for k in range(0, len(cor), 4096):
            for s, p in df.push(cor[k:k+4096]):
                got[s] = p
        perfect = sum(1 for s, p in got.items() if sent.get(s) == p)
        wrong = len(got) - perfect
        lost = len(sent) - len([s for s in got if s in sent])
        print(f"{name:26s} | {perfect:5d} | {wrong:10d} | {lost:5d} | "
              f"{df.rs_corrected_bytes:7d} B")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("file", help="captured SBF byte file")
    ap.add_argument("--duration", type=float, default=None,
                    help="capture length in seconds (for the rate calc)")
    ap.add_argument("--max-bytes", type=int, default=200_000,
                    help="cap bytes used for the impairment battery (speed)")
    args = ap.parse_args()

    with open(args.file, "rb") as f:
        data = f.read()
    nbytes = len(data)
    print("=" * 70)
    print(f"CAPTURE: {args.file}")
    print(f"size: {nbytes} bytes ({nbytes/1024:.1f} KiB)")

    if args.duration:
        Bps = nbytes / args.duration
        bps = Bps * 8
        print(f"duration: {args.duration:.0f} s")
        print(f"DATA RATE: {Bps:.0f} B/s  =  {human_rate(bps)}")
        bw = occupied_bw_hz(bps)
        print(f"\nOccupied BW needed (QPSK, r=1/2 FEC): {bw/1e3:.0f} kHz")
        print(f"  fits 865-868 MHz license-free (<=200 kHz)? "
              f"{'YES' if bw <= 200e3 else 'NO'}")
        if bw > 200e3:
            print(f"  -> needs a wide channel (2.4 GHz license-free), "
                  f"or trim/compress to <={int(200e3/1.35/8/1e3*8)} kbit/s")
        # per-epoch view at 50 Hz
        print(f"\nAt 50 Hz that is ~{nbytes/args.duration/50:.0f} bytes per epoch.")
    else:
        print("(*) no --duration given, cannot compute data rate. "
              "Re-run with --duration <seconds>.")

    frame_and_test(data, args.max_bytes)


if __name__ == "__main__":
    main()
