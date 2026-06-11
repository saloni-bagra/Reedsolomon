# Data plane: framing + FEC + re-sync (build steps 1 to 2)

Pure-software downlink data plane for the balloon SBF link. No RF, no hardware.
This is deliberately the first thing built and tested, because it holds the
most bug-prone logic (framing, error correction, re-synchronisation, gap-tolerant
reassembly) and you can prove all of it offline before any flowgraph exists.

## Files

| File | Role |
|---|---|
| `framing.py` | `Framer` (bytes -> frames) and `Deframer` (frames -> bytes). RS + CRC + sync + idle frames. |
| `channel.py` | Software impairments: bit errors, bursts, dropouts, leading noise. |
| `run_test.py` | End-to-end harness: synthetic SBF -> frame -> impair -> deframe -> verify. |

## Run

```bash
pip install reedsolo --break-system-packages
python3 run_test.py
```

## On-air frame

```
SYNC(4) || RS_encode[ SEQ(2) FLAGS(1) LEN(1) PAYLOAD(200) CRC32(4) ]
```
- `SYNC` = CCSDS marker 0x1ACFFC1D, outside the FEC (you must find a frame before decoding it). Correlated with a 2-bit tolerance.
- RS(240,208): corrects up to 16 byte-errors per frame.
- CRC32: catches anything RS could not repair, so corruption is never accepted silently.
- `FLAGS` bit0 = idle frame: emitted during source lulls to keep the stream continuous; discarded on receive.
- `SEQ`: lets the receiver detect and log dropped frames.

## How to read the test output

Every case must show `corrupt-undetected = 0`. That is the safety property: a
frame is either correct, repaired, or counted as lost, never silently wrong.
Recovery degrades gracefully as errors rise, and the dropout case shows the
deframer re-locking on the next sync after losing alignment.

## Where the real system plugs in

This data plane is RF-agnostic. Two seams connect it to the rest:

1. **Source seam (TX).** Replace `make_sbf()` in the harness with real bytes
   from the Mosaic-X5: read `/dev/ttyACM0` (or the TCP SBF port) and pass the
   bytes to `Framer.feed()`. Call `Framer.idle()` whenever no bytes are ready,
   so the modulator never starves.

2. **RF seam.** The framed byte stream from `Framer` goes to the GNU Radio TX
   flowgraph (modulator -> Pluto). On the ground, GNU Radio's access-code
   correlator does bit-level sync and hands byte-aligned frames to
   `Deframer.push()`, which returns recovered `(seq, payload)` pairs to
   reassemble and write back out as SBF.

## Tuning knobs (config, not code)

- `PAYLOAD_LEN`: smaller frames lose less per fade and re-sync faster (air); larger frames are more efficient (bench). 
- `NSYM`: more RS parity = stronger correction, more overhead.
- `sync_tol`: higher tolerates a noisier sync word but risks false locks.

## Next steps

- Add cross-frame block interleaving as the next robustness layer (spreads a
  fade longer than one frame across several codewords). Build it the same way:
  implement, then test it on the bench with a long `delete_span` / burst.
- Then build the RF plane: GNU Radio TX (QPSK + RRC + Pluto sink) and RX
  (RTL-SDR source + clock/carrier recovery + access-code correlator), starting
  wired through an attenuator, per the test ladder.
