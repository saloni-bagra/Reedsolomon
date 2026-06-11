# Balloon GNSS-RO Telemetry Downlink: A From-Scratch Primer

Goal: get OBS + NAV + NMEA from a Mosaic-X5 on a balloon (30 to 35 km altitude, up to 70 to 90 km ground distance, near Hyderabad) down to a ground station, with enough understanding of the radio physics to make sound design choices.

This assumes no prior comms knowledge. Read top to bottom once, then use it as reference.

---

## 0. The single most important decision (read this first)

Before any radio talk, decide this:

> **Do you need the full high-rate data live on the ground, or can you log everything onboard and recover it after landing?**

This one choice changes everything downstream. Here is why.

| Strategy | What crosses the radio link | Consequence |
|---|---|---|
| **Store-and-forward** | Only health/telemetry + maybe decimated data | Tiny data rate, easy link, cheap radio, science data safe on SD card |
| **Real-time full downlink** | Entire 50 Hz OBS stream | Large data rate, hard link, the radio becomes the bottleneck |

For RO science you want the **full 50 Hz carrier phase**. If you can physically recover the payload, the right answer is almost always:

- **Log everything to the Pi's SD card (and a backup)** at full rate. This is your real science dataset.
- **Downlink a low-rate channel live**: GPS position, altitude, battery, link health, and optionally a heavily decimated data preview.
- Treat the live downlink as **insurance and situational awareness**, not the primary data path.

Only go for full real-time downlink if recovery is genuinely uncertain (balloon may burst over inaccessible terrain). That is a much harder radio problem, covered in Section 9.

The rest of this primer teaches the concepts either way, because even the "easy" telemetry link needs them.

---

## 1. The big picture

A communications link has three parts. Always.

```
[ TRANSMITTER ] ---> ( CHANNEL ) ---> [ RECEIVER ]
   balloon side        the air          ground side
```

Your full system:

```
Mosaic-X5  -->  RPi  -->  packetiser  -->  TX radio  --))) air (((-->  RX radio (RTL-SDR)  -->  ground PC  -->  RO pipeline
 (sensor)    (capture)    (framing+FEC)   (modulator)   90 km      (demod)              (reassemble)   (science)
```

Each arrow is a place data can be lost or corrupted. The job of "comms engineering" is making the probability of loss acceptably small, at acceptable cost, within the law.

---

## 2. Data rate: measure it before anything else

Everything (bandwidth, frequency choice, feasibility) is driven by **how many bits per second** you must move. Do not guess this. Measure it.

On the Pi, log 60 seconds of the exact streams you intend to send, then:

```
bits_per_second = (file_size_in_bytes * 8) / 60
```

Rough expectation for a multi-constellation, multi-frequency Mosaic-X5 in SBF at 50 Hz:

| Stream | Nature | Rough rate (uncompressed) |
|---|---|---|
| OBS (carrier phase, pseudorange, C/N0) | high rate, the science payload | ~0.6 to 1 Mbit/s |
| NAV (ephemerides) | low rate, updates every ~30 s to hours | a few kbit/s, mostly redundant at 50 Hz |
| NMEA (position/time) | derived, redundant if you have OBS | small, drop it for the science link |

Two immediate lessons:

1. **Not all three streams deserve equal treatment.** NAV barely changes; you do not need it at 50 Hz. NMEA is derivable from OBS. The bandwidth hog is OBS carrier phase.
2. **0.6 to 1 Mbit/s is a lot** for a small airborne radio over 90 km. Hold that number; Section 8 shows what fits.

Compression helps. Generic compression (zstd) or GNSS-specific (RINEX Hatanaka) can cut OBS by 3 to 5x. Measure compressed size too.

---

## 3. Decibels: the language of radio

Everything in radio is in **dB** because the numbers span an enormous range (a transmitter is a billion-billion times stronger than what the receiver hears). dB turns multiplication into addition.

**The rule:** dB = 10 x log10(power ratio).

| Ratio | dB | Intuition |
|---|---|---|
| x2 | +3 dB | double the power |
| x10 | +10 dB | ten times |
| x100 | +20 dB | hundred times |
| /2 | -3 dB | half |
| /1000 | -30 dB | thousandth |

Two absolute units you will use constantly:

- **dBm**: power relative to 1 milliwatt. 0 dBm = 1 mW. +30 dBm = 1 W. -100 dBm = a ten-billionth of a milliwatt (a typical faint received signal).
- **dBi**: antenna gain relative to an ideal isotropic (equal-in-all-directions) antenna.

Why this matters: **every stage of the link is just addition and subtraction in dB.** Transmit power, antenna gains, path loss, cable loss, all add up to the received power. That sum is the link budget (Section 6).

---

## 4. Gain, and how it affects everything

"Gain" appears in three different places. They are not the same thing, and conflating them causes real mistakes.

### 4.1 Transmitter power (how loud you shout)
The RF power out of your transmitter, in dBm. More power = more range, more battery drain, and a legal ceiling (Section 7). Going from 100 mW (+20 dBm) to 1 W (+30 dBm) is +10 dB, a 10x power increase, bought with battery and heat.

### 4.2 Antenna gain (how you focus the shout)
An antenna does not create energy; it **focuses** it. A high-gain antenna is directional: louder in one direction, deaf elsewhere. Measured in dBi.

- **Omnidirectional** (~0 to 3 dBi): radiates roughly equally all around. Good when you cannot point (a tumbling balloon). Low gain.
- **Directional** (Yagi, helical, dish; +8 to +20 dBi): concentrates energy into a beam. Big gain, but you must point it.

Key consequence for your flight: the **balloon** antenna should be near-omni (it swings and rotates, you cannot point it). The **ground** antenna can and should be high-gain and pointed at the balloon, because the ground station is fixed and you know roughly where the balloon is. This asymmetry is normal and it is where you buy most of your link margin.

### 4.3 Receiver gain (how hard you listen) and why AGC is dangerous for science
This is the gain you met on the Pluto ("Slow Attack" = AGC, automatic gain control). The receiver amplifies the faint incoming signal. Two points:

- Amplifying the signal also amplifies the noise. Gain alone does not improve the signal-to-noise ratio (Section 5). What it does is lift the signal into the range the digitiser can see.
- **AGC changes the gain on its own, continuously.** That is fine for "is something there", but it destroys amplitude measurements because the scale keeps shifting. For any quantitative work, set **manual fixed gain**. (This is exactly why I told you to switch the Pluto off Slow Attack.)

---

## 5. Noise, SNR, sensitivity

### 5.1 The noise floor
Every receiver hears a constant background hiss from thermal motion of electrons. You cannot remove it. Its power is:

```
Noise power (dBm) = -174 + 10*log10(bandwidth_Hz) + NF
```

- **-174 dBm/Hz** is the thermal noise of nature at room temperature, per hertz of bandwidth.
- **+10log10(bandwidth)**: wider bandwidth lets in more noise. This is critical (Section 5.3).
- **NF (noise figure)**: extra noise your receiver's own electronics add, in dB. A good front end is 1 to 3 dB. A Low-Noise Amplifier (LNA) at the antenna keeps NF low.

Worked: a 200 kHz wide channel with a 3 dB NF has a noise floor of -174 + 53 + 3 = **-118 dBm**.

### 5.2 SNR: the only thing that matters for decoding
**Signal-to-Noise Ratio** = received signal power minus noise power, in dB. A digital link needs the signal some amount **above** the noise floor to decode reliably. With error correction (Section 8.2) you might need only 6 to 10 dB of SNR. Without it, more.

You saw this directly on the Pluto: the 800 MHz spike sat ~23 dB above the noise floor. That 23 dB **is** the SNR.

### 5.3 The bandwidth trade-off (this trips everyone up)
Wider bandwidth lets you send more bits per second (Section 8.1), **but** it raises the noise floor (Section 5.1), which lowers SNR. So:

> More data rate needs more bandwidth, which costs you sensitivity, which you must pay back with more power or antenna gain.

This tension is the heart of every link design. There is no free lunch.

### 5.4 Sensitivity
A receiver's **sensitivity** is the weakest signal it can decode, = noise floor + required SNR. Better sensitivity (a more negative dBm number) = longer range. You improve it with a lower NF (an LNA), a narrower bandwidth, or stronger error correction.

---

## 6. The link budget (the master calculation)

A link budget is just an addition sum in dB that answers: **will the signal arriving at the receiver be strong enough?**

```
Received power (dBm) =
      Tx power (dBm)
    + Tx antenna gain (dBi)
    - path loss (dB)
    - misc losses (cables, mismatch, atmosphere) (dB)
    + Rx antenna gain (dBi)
```

Then:

```
Link margin (dB) = Received power - Receiver sensitivity
```

You want margin **positive**, with comfort. Aim for 10 to 20 dB of margin to survive fading, antenna mispointing, balloon swing, and weather.

### 6.1 Path loss (why distance and frequency hurt)
In free space (which is close to your case, since at 30 km altitude there are no obstructions):

```
FSPL (dB) = 20*log10(distance_km) + 20*log10(freq_MHz) + 32.44
```

Two lessons baked into that formula:

- **Doubling distance costs 6 dB.** 
- **Doubling frequency also costs 6 dB.** Lower frequency travels further for the same power.

### 6.2 Your scenario is geometrically favourable
At 30 to 35 km altitude the radio horizon is enormous (hundreds of km) and there is clear line of sight to a ground station 90 km away. So you are close to ideal free-space conditions: no terrain blocking, minimal multipath. The hard part is not reaching the balloon; it is fitting your data rate into a legal channel. The next worked example shows exactly that.

### 6.3 Worked example: 868 MHz, 90 km (illustrative, recompute with your real numbers)

| Term | Value | Note |
|---|---|---|
| Tx power | +30 dBm | 1 W, the India license-free ceiling (Section 7) |
| Tx antenna gain | +2 dBi | small near-omni on the balloon |
| Path loss (FSPL, 868 MHz, 90 km) | -130.3 dB | from the formula |
| Misc losses | -5 dB | cable, polarisation mismatch, margin |
| Rx antenna gain | +12 dBi | a pointed Yagi on the ground |
| **Received power** | **-91.3 dBm** | sum of the above |
| Receiver noise floor (200 kHz, NF 3 dB) | -118 dBm | from Section 5.1 |
| Required SNR (with FEC) | +8 dB | reliable decode |
| **Required signal** | **-110 dBm** | floor + SNR |
| **Link margin** | **+18.7 dB** | received minus required |

So the **link itself closes comfortably** at 90 km. Good. The catch is hiding in "200 kHz": that bandwidth is the legal limit on this band, and it caps your data rate. That is the real fight, not distance. See Section 8.

### 6.4 Frequency comparison at 90 km

| Band | FSPL at 90 km | Bandwidth you can legally use | Verdict |
|---|---|---|---|
| 144 MHz (amateur 2 m) | ~114.7 dB | narrow channels | best range, tiny data rate, needs license |
| 433 / 865-868 MHz | ~124 to 130 dB | up to 200 kHz (license-free 865-868) | good balance, modest data rate |
| 2.4 GHz (license-free) | ~139 dB | tens of MHz | worst path loss, but huge data rate; needs gain + pointing |

Pattern: **low frequency favours range and licensing simplicity but starves data rate; high frequency feeds data rate but demands antenna gain and pointing.**

---

## 7. Frequency selection and licensing (India)

This is country-specific and the rules change, so treat the below as a starting map and confirm against the current **National Frequency Allocation Plan (NFAP 2025), Annexure 1** and the WPC wing of the DoT before transmitting. Verify the airborne angle specifically.

### 7.1 License-free (ISM / short-range device) options
- **865 to 868 MHz**: the practical choice. India's license-exempt short-range device band, explicitly allowed for telemetry, telecommand and data. Typical limits: max transmitter output ~1 W, max effective radiated power ~4 W, and occupied bandwidth capped (historically 200 kHz). That bandwidth cap is your binding constraint on data rate.
- **2.4 GHz (2400 to 2483.5 MHz)**: license-free (Wi-Fi, Bluetooth live here). Wide bandwidth available, so high data rates, but worse path loss and you will need ground antenna gain and pointing.
- **Equipment still needs ETA** (Equipment Type Approval, often self-declaration for license-exempt bands). A home-built SDR transmitter is a grey area; understand that before flying one.

### 7.2 Amateur (HAM) options
- India issues an **Amateur Wireless Telegraph Station Licence** via WPC (exam + license). VHF/UHF amateur allocations (around 144 MHz and 430 MHz) exist and allow higher power than license-free.
- Two big catches for your use case:
  - **Encryption is generally prohibited** on amateur bands. Your telemetry must be sent in the clear.
  - **Airborne amateur operation** has additional restrictions in many jurisdictions; confirm India's position before assuming you can transmit from a balloon on amateur frequencies.

### 7.3 The balloon itself
A high-altitude balloon launch in Indian airspace involves **DGCA / airspace clearance** independent of the radio. The radio payload is one approval; the flight is another. Start both early.

### 7.4 Recommendation
For a first experiment with payload recovery planned: **865 to 868 MHz, license-free, modest data rate live downlink, full data logged onboard.** It avoids the licensing and encryption complications and the link closes easily (Section 6.3). Move to 2.4 GHz only if you decide you must downlink high-rate data live.

---

## 8. From bits to RF, and back

### 8.1 Bandwidth and data rate (Nyquist / Shannon, intuitively)
- **Nyquist**: the symbol rate you can push is roughly proportional to the bandwidth. More hertz, more symbols per second.
- **Shannon**: the absolute ceiling on error-free bits per second is `BW * log2(1 + SNR)`. More bandwidth or more SNR raises the ceiling.

Practical rule of thumb: in a clean link you get very roughly **1 to 2 bits per second per hertz** of bandwidth after real-world overhead. So a 200 kHz license-free channel realistically carries on the order of **100 to 300 kbit/s** before error-correction overhead. Compare that to your measured OBS rate from Section 2; that comparison tells you immediately whether full real-time downlink is feasible or whether you must decimate or store-and-forward.

### 8.2 Modulation (how bits ride on radio)
A bare radio wave carries no information. **Modulation** varies the wave to encode bits:
- **Frequency shift (FSK / GFSK)**: shift the frequency slightly for 0 vs 1. Robust, simple, used by most cheap telemetry radios (LoRa is a cousin). Good for weak-signal links.
- **Phase shift (BPSK / QPSK)**: shift the wave's phase. More bits per symbol, needs better SNR.
- Higher-order schemes pack more bits per hertz but demand more SNR. The bandwidth/SNR trade-off (Section 5.3) again.

For a first robust link, **FSK-family or LoRa** is the friendly choice: it trades data rate for sensitivity, which is exactly the right trade for telemetry.

### 8.3 Packetisation (framing, addressing, integrity)
You cannot just stream raw bytes over the air; noise will corrupt them and you will not know where one record ends and the next begins. You wrap data in **packets**:

```
[ preamble ][ sync word ][ header: length, sequence no. ][ payload ][ checksum/CRC ]
```

- **Preamble + sync word**: lets the receiver find the start of a packet in the noise.
- **Sequence number**: lets the ground detect and order dropped packets.
- **CRC (checksum)**: lets the ground detect a corrupted packet and discard it.

### 8.4 Forward Error Correction (FEC)
A balloon link is one-way in practice (you cannot easily ask for retransmits). So you add **redundancy** that lets the receiver **repair** errors without asking again. This is FEC (Reed-Solomon, convolutional, LDPC). Cost: it inflates your data (typically 1.3 to 2x more bits), eating bandwidth. Benefit: it buys back several dB of effective SNR. Almost always worth it for a noisy airborne link.

### 8.5 Putting it together (the realistic balloon telemetry stack)
A pragmatic, well-trodden path: feed your bytes into a **LoRa** module (or an FSK telemetry radio). LoRa handles modulation, packetisation, and FEC for you in hardware, and is famous for working at very low SNR over long range, exactly the balloon use case. You lose data rate (LoRa is slow, often a few kbit/s), which is **fine for the telemetry/health channel** and forces the store-and-forward discipline that protects your science data anyway.

---

## 9. The full chain, step by step

### Stage A: Capture from the Mosaic-X5 on the Pi
The Mosaic-X5 presents over USB/serial/IP. Configure it to output SBF (binary, compact) for the science log and a light NMEA/position stream for telemetry. On the Pi, run a logger that:
- Writes the **full SBF stream to SD card** (your primary dataset; mirror to a second card if you can).
- Forks a **low-rate subset** (position, altitude, time, a few satellites' C/N0) to the downlink path.

### Stage B: Packetise
Wrap the downlink subset into packets (Section 8.3) with sequence numbers and CRC. If using a LoRa/FSK module, much of this is handled for you; you mainly define the payload format.

### Stage C: Transmit
Either:
- A **dedicated LoRa/FSK telemetry module** (simplest, robust, low data rate), or
- An **SDR transmitter** (Pluto) running a GNU Radio modulator (flexible, higher data rate possible, but more work, more power, and the legality of a home-built airborne transmitter needs checking).

For a first flight, the dedicated module is the lower-risk choice.

### Stage D: Receive on the ground (RTL-SDR)
An **RTL-SDR** is a cheap receive-only SDR dongle. On the ground PC it digitises the band; GNU Radio (or dedicated LoRa decoder hardware) demodulates and recovers packets. Pair it with:
- A **pointed high-gain antenna** (Yagi) aimed at the balloon's predicted position.
- An **LNA at the antenna** to keep the noise figure low (Section 5.4). Cable loss before the first amplifier directly worsens NF, so put the LNA at the antenna, not at the radio.

Note: an RTL-SDR receives only. It is perfect for the ground end and for all your bench tests, but it cannot transmit.

### Stage E: Reassemble and feed the pipeline
On the ground PC: check CRCs, drop bad packets, order by sequence number, log gaps, and write the reassembled stream to disk in the format your existing RO pipeline expects. The live downlink gives you situational awareness during flight; the recovered SD card gives you the full-rate science.

---

## 10. Test plan (crawl, walk, run)

Never debug a comms chain for the first time at 90 km. Build confidence in stages, each one isolating new failure modes.

| Stage | Setup | What it proves |
|---|---|---|
| 1. Wired loopback | TX bytes -> RX with no radio (or via cable/attenuator) | Your packetiser, CRC, reassembly logic is correct |
| 2. Bench RF, short range | TX and RX a few metres apart, low power | Modulation, sync, demod work over real RF |
| 3. Ground range test | TX on a rooftop, RX with the real ground antenna, a few km away, line of sight | Antenna pointing, real path loss, your link margin estimate |
| 4. Altitude proxy | TX on a drone or tall building; or a tethered/short free flight | Behaviour with the geometry and movement of flight |
| 5. Full flight | the real thing, with everything logging onboard as backup | Everything, with a safety net |

At each stage, log received SNR and packet loss, and compare to your link-budget prediction. When measured margin disagrees with predicted margin, you have found something worth understanding (wrong antenna gain, cable loss, polarisation mismatch, an interferer).

A specific early test using gear you already have: put a known signal on the Pluto (transmit, indoors, low power, legal-band), and receive it on the RTL-SDR. That single exercise teaches you the whole TX-channel-RX loop with hardware in hand before any balloon-specific work.

---

## 11. Antennas and polarisation (a short but high-leverage topic)

Because antenna gain is where you buy most of your margin (Section 4.2), a few rules:

- **Match polarisation.** A vertically polarised TX antenna and a horizontally polarised RX antenna can lose you 20 dB to a mismatch. A tumbling balloon scrambles polarisation, which is an argument for a **circularly polarised** or near-omni balloon antenna and accepting a few dB of loss rather than risking a deep null.
- **Point the ground antenna and keep pointing it.** The balloon moves; a high-gain Yagi has a narrow beam. Either track it by hand using the live position telemetry, or use a wider-beam (lower-gain) antenna and accept less margin.
- **LNA at the antenna, not at the radio.** Every dB of cable loss before the first amplifier adds directly to your noise figure and is gone forever.
- **Height and clear horizon at the ground site.** You have clear LOS to a high balloon, so the main enemy on the ground is local obstruction and interference near the horizon. Pick an elevated, RF-quiet site.

---

## 12. Recommended architecture for your first flight

Pulling it together, the lowest-risk design that still gets you the science:

1. **Log full 50 Hz SBF to SD card on the Pi** (mirrored). This is the dataset your RO pipeline consumes. Recovery of the payload is the plan.
2. **Downlink a low-rate telemetry + decimated-data channel** over **865 to 868 MHz license-free**, using a **LoRa/FSK module** (handles modulation, packets, FEC). Carries position, altitude, health, and a thinned data preview.
3. **Ground station**: RTL-SDR (or matching LoRa receiver) + LNA at the antenna + a pointed Yagi, tracking the balloon using the live position.
4. **Recompute the link budget** (Section 6) with your real measured data rate, real antenna gains, and real receiver NF. Aim for >10 dB margin.
5. **Walk the test plan** (Section 10) in order. Do not skip stages.
6. **Confirm regulatory status** (NFAP 2025 / WPC for the radio; DGCA for the balloon) before flying.

Only escalate to full real-time high-rate downlink (wider bandwidth at 2.4 GHz, or an amateur-licensed high-power link) if payload recovery is genuinely off the table. That is a materially harder project.

---

## 13. Glossary

| Term | Meaning |
|---|---|
| dB | logarithmic ratio of two powers |
| dBm | power relative to 1 mW (0 dBm = 1 mW, +30 dBm = 1 W) |
| dBi | antenna gain relative to an isotropic radiator |
| FSPL | free-space path loss, how much signal weakens over distance |
| SNR | signal-to-noise ratio, how far the signal sits above the noise |
| Noise figure (NF) | extra noise the receiver electronics add |
| LNA | low-noise amplifier, placed at the antenna to set a low NF |
| Sensitivity | weakest signal a receiver can decode |
| Link margin | spare dB between received signal and what is needed |
| Modulation | how bits are encoded onto a radio wave (FSK, PSK, LoRa) |
| FEC | forward error correction, repairs errors without retransmission |
| CRC | checksum that detects corrupted packets |
| Packet | framed unit of data (preamble, header, payload, CRC) |
| AGC | automatic gain control, varies receiver gain on its own |
| ISM band | license-free band for short-range devices |
| ETA | Equipment Type Approval (WPC) |
| SBF | Septentrio Binary Format, the Mosaic-X5's compact data format |
| RTL-SDR | cheap receive-only SDR dongle |

---

*Numbers in worked examples are illustrative. Recompute every link budget with your own measured data rate, antenna gains, and receiver noise figure before trusting it. Verify all frequency and licensing details against current WPC / NFAP 2025 and DGCA rules before transmitting or flying.*
