# Setting up the testbed

This document describes the hardware and how to install the two machines for the over-the-air runs.
For runs without radios, only the installation of the [README](../README.md#installation) is needed.

## Hardware

| Role | Hardware used in the paper |
|---|---|
| Transmitter | Raspberry Pi (Raspberry Pi OS) + HackRF One + 868 MHz antenna |
| Receiver | MacBook (macOS) + HackRF One + 868 MHz antenna |
| Network | both machines on the same local network (for NTP) |

- The antennas were a few metres apart, with line of sight, fixed in place for all the runs.
- Each `.raw` file of a 120 s run takes 480 MB, so the transmitter needs about 4 GB free for a block of runs.
- The Raspberry Pi needs a good power supply: with an under-voltage the HackRF can stop during a transmission.
  `vcgencmd get_throttled` must return `throttled=0x0`.

### Radio settings of the paper

| | Frequency | Sample rate | Gains |
|---|---|---|---|
| Transmitter (`send_at.py`) | 868 MHz | 2 Msps | TX VGA 40 dB, amplifier on (`-x 40 -a 1`) |
| Receiver (`collect_data_tesla.sh`) | 868 MHz | 2 Msps | amplifier off, LNA 32 dB, VGA 30 dB |

The receiver gains were chosen in preliminary runs as the combination with the lowest frame loss. At a few
metres the receiver amplifier saturates the signal, so it was left off. At another distance, other gains may be better.

> **Radio regulations.** Transmitting on any frequency requires the appropriate authorisation where you are.
> 868 MHz was chosen because it is outside the aviation band, so the test frames cannot reach real aircraft
> or air traffic control. **Never transmit at 1090 MHz.**

## Installing both machines

On **each** machine, as in the README:

```bash
git clone https://github.com/andremelo5/adsb-tesla-testbed.git
cd adsb-tesla-testbed
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

Both machines must have **the same commit** of the repository (`git log -1 --oneline` on both), because
each one generates the `.raw` files on its own and they must be identical.

### Receiver (macOS)

```bash
brew install hackrf pv librtlsdr pkg-config
cd external/dump1090 && make && cd ../..
hackrf_info                     # the HackRF must be listed
```

`sntp` comes with macOS. `ntp_clock.py` reads the output format of the macOS `sntp`. On Linux, `sntp`
(package `sntp` or `ntpsec`) may print a different format, and the regular expression `SNTP` in
`ntp_clock.py` would have to be adapted.

### Transmitter (Raspberry Pi OS)

```bash
sudo apt install hackrf chrony
hackrf_info                     # the HackRF must be listed
```

The transmitter does not need `dump1090`.

### HackRF firmware

Both HackRF One should run the same firmware version as their `hackrf` tools. `hackrf_info` shows both. To update
the firmware, follow the [official instructions](https://hackrf.readthedocs.io/en/latest/updating_firmware.html).

## Clock synchronisation (NTP)

TESLA needs the receiver to know the time of the transmitter within *δ* = 0.1 s
(see [architecture.md](architecture.md#time-and-clocks)). The testbed uses the transmitter as the time reference:

- the transmitter runs an NTP server (`chrony`);
- before and after each run, the receiver measures its offset to the transmitter with `sntp`
  (`src/receiver/collect_tesla/ntp_clock.py`). It does **not** change its system clock.

What matters is the offset between the two machines, not whether the transmitter's clock is right. Still,
`send_at.py` warns if `chrony` is not synchronised to an external server, because that state is unusual.

### Transmitter: allow NTP requests from the local network

Add one line to `/etc/chrony/chrony.conf`, with the address range of your network, and restart `chrony`:

```
allow <address range of your network> (e.g. 192.168.1.0/24)
```

```bash
sudo systemctl restart chrony
chronyc -n tracking     # "Leap status : Normal"; Reference ID must not be 7F7F0101 (local clock only)
hostname -I             # address of the transmitter, used by the receiver
```

### Receiver: check that the transmitter answers

```bash
sntp <transmitter address>
```

It must print an offset with a small uncertainty, e.g. `+0.003 +/- 0.002`. `ntp_clock.py` takes 12 measurements
and refuses to start a run if the best one has an uncertainty above 20 ms. A run whose offset changes by more than
50 ms between the start and the end is flagged.

If there is no answer: check the address, that both machines are on the same network, and that UDP port 123 is not
blocked by a firewall.

## Checklist before a session of runs

| Where | Check | Command |
|---|---|---|
| both | same commit | `git log -1 --oneline` |
| both | HackRF connected | `hackrf_info` |
| transmitter | clock synchronised | `chronyc -n tracking` |
| transmitter | power supply | `vcgencmd get_throttled` → `throttled=0x0` |
| transmitter | disk space (≈ 4 GB) | `df -h ~` |
| receiver | NTP answer | `sntp <transmitter address>` |
| receiver | `dump1090` built | `ls external/dump1090/dump1090` |
| both | antennas fixed, distance noted | |

Then follow [tests_over_the_air.md](tests_over_the_air.md).
