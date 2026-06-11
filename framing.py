"""
Data-plane framing for continuous telemetry downlink.

On-air frame layout (fixed length, so the receiver can re-sync after any loss):

    SYNC(4) || RS_encode[ SEQ(2) FLAGS(1) LEN(1) PAYLOAD(P) CRC32(4) ]

- SYNC is the CCSDS attached sync marker 0x1ACFFC1D. It sits OUTSIDE the FEC,
  because you must find the frame before you can decode it. The receiver
  correlates against it with a bit-error tolerance.
- Everything after SYNC is Reed-Solomon protected (corrects up to nsym/2 byte
  errors per frame) and CRC-checked (catches anything RS could not repair).
- FLAGS bit0 = idle frame. Idle frames keep the modulator fed and the receiver
  loops locked during data lulls; the receiver discards them.
- SEQ lets the receiver detect and log dropped data frames.

This module is pure software and has no RF or hardware dependency, so it is
fully testable offline. The RF plane (GNU Radio) sits below it: in the real
system GNU Radio's access-code correlator does the bit-level sync and hands
byte-aligned candidate frames up to the Deframer here.
"""
import struct
import zlib
try:
    from creedsolo import RSCodec, ReedSolomonError   # fast compiled codec
    _FAST = True
except ImportError:
    from reedsolo import RSCodec, ReedSolomonError        # pure-Python fallback
    _FAST = False

SYNC = bytes([0x1A, 0xCF, 0xFC, 0x1D])   # CCSDS ASM
PAYLOAD_LEN = 200                         # data bytes carried per frame
NSYM = 32                                 # RS parity bytes -> corrects 16 byte errors/frame
HDR = struct.Struct(">HBB")               # SEQ(2) FLAGS(1) LEN(1)
CRC = struct.Struct(">I")                 # CRC32(4)
BODY_LEN = HDR.size + PAYLOAD_LEN + CRC.size      # 4 + 200 + 4 = 208
CODEWORD_LEN = BODY_LEN + NSYM                    # 240 (<=255, valid GF(2^8) RS)
FRAME_LEN = len(SYNC) + CODEWORD_LEN              # 244 bytes on air

FLAG_IDLE = 0x01
SEQ_IDLE = 0xFFFF

_rs = RSCodec(NSYM)


def _build_body(seq, flags, payload):
    pad = payload + bytes(PAYLOAD_LEN - len(payload))
    head = HDR.pack(seq & 0xFFFF, flags, len(payload))
    crc = zlib.crc32(head + pad) & 0xFFFFFFFF
    return head + pad + CRC.pack(crc)


def _encode_frame(seq, flags, payload):
    body = _build_body(seq, flags, payload)
    return SYNC + bytes(_rs.encode(bytearray(body)))


class Framer:
    """Turns a byte stream into a continuous sequence of fixed-length frames.

    Call feed() with whatever SBF bytes are available; it emits as many full
    data frames as it can. Call idle() to emit a fill frame when the source has
    nothing, so the on-air stream never goes silent.
    """
    def __init__(self):
        self._buf = bytearray()
        self._seq = 0

    def feed(self, data: bytes):
        self._buf += data
        out = bytearray()
        while len(self._buf) >= PAYLOAD_LEN:
            chunk = bytes(self._buf[:PAYLOAD_LEN])
            del self._buf[:PAYLOAD_LEN]
            out += _encode_frame(self._seq, 0, chunk)
            self._seq = (self._seq + 1) & 0xFFFF
        return bytes(out)

    def flush(self):
        """Emit any remaining buffered bytes as one short (padded) frame."""
        if not self._buf:
            return b""
        chunk = bytes(self._buf)
        self._buf.clear()
        f = _encode_frame(self._seq, 0, chunk)
        self._seq = (self._seq + 1) & 0xFFFF
        return f

    def idle(self):
        return _encode_frame(SEQ_IDLE, FLAG_IDLE, b"")


def _popcount(b: bytes) -> int:
    return sum(bin(x).count("1") for x in b)


class Deframer:
    """Recovers frames from a (corrupted) byte stream.

    Scans for SYNC allowing up to `sync_tol` bit errors in the 4 sync bytes,
    Reed-Solomon decodes the following codeword, and CRC-checks the result.
    On any loss it keeps scanning and re-locks on the next good sync, so a
    dropout costs only the frames it actually hit.
    """
    def __init__(self, sync_tol=2):
        self._buf = bytearray()
        self.sync_tol = sync_tol
        # stats
        self.frames_ok = 0
        self.crc_fail = 0
        self.rs_fail = 0
        self.idle_skipped = 0
        self.rs_corrected_bytes = 0

    def push(self, data: bytes):
        """Append bytes, return list of (seq, payload) for good data frames."""
        self._buf += data
        results = []
        i = 0
        n = len(self._buf)
        while i + FRAME_LEN <= n:
            if _popcount(bytes(a ^ b for a, b in
                               zip(self._buf[i:i + 4], SYNC))) <= self.sync_tol:
                cw = bytes(self._buf[i + 4:i + FRAME_LEN])
                frame = self._try_decode(cw)
                if frame is not None:
                    seq, flags, payload = frame
                    if flags & FLAG_IDLE:
                        self.idle_skipped += 1
                    else:
                        self.frames_ok += 1
                        results.append((seq, payload))
                    i += FRAME_LEN          # consume the whole frame
                    continue
            i += 1                          # no/!bad sync here, slide one byte
        del self._buf[:i]                   # keep the unconsumed tail
        return results

    def _try_decode(self, cw):
        try:
            dec = _rs.decode(bytearray(cw))
        except ReedSolomonError:
            self.rs_fail += 1
            return None
        body = bytes(dec[0])
        # count corrected bytes (decoded full vs received)
        full = bytes(dec[1])
        self.rs_corrected_bytes += sum(1 for a, b in zip(full, cw) if a != b)
        seq, flags, ln = HDR.unpack(body[:HDR.size])
        payload_field = body[HDR.size:HDR.size + PAYLOAD_LEN]
        rx_crc = CRC.unpack(body[HDR.size + PAYLOAD_LEN:])[0]
        if (zlib.crc32(body[:HDR.size + PAYLOAD_LEN]) & 0xFFFFFFFF) != rx_crc:
            self.crc_fail += 1
            return None
        return seq, flags, payload_field[:ln]
