# FlexRadio SDR-1000 USB Interface for Quisk (Linux)

Open-source firmware (`sdr1k_fx2.c`) and custom Quisk hardware control module (`quisk_hardware.py`) for operating a FlexRadio SDR-1000 (with RFE board and internal 200 MHz Valpey-Fisher oscillator) on Linux using a Cypress FX2LP (`CY7C68013A-56PVXC`) USB-to-DE25 adapter.

Hardware build notes, schematics, and background documentation are available on the project page:
https://pages.cs.wisc.edu/~timc/e/sdr1k-usb/

## Repository Contents

* `sdr1k_fx2.c` - 8051 C firmware for the Cypress FX2LP (`CY7C68013A`), compiled with `sdcc` into `sdr1k_fx2.hex`. Translates USB vendor control requests (`bRequest = 0x0D`) into parallel PIO latch strobes, AD9854 DDS writes, and RFE 74HC595 shift-register serial loads.

* `quisk_hardware.py` - Custom Quisk hardware module (`Hardware` class) that uploads `sdr1k_fx2.hex` to FX2 RAM at startup, initializes the AD9854 DDS and RFE latches, and handles VFO tuning, band switching, preamp/attenuator relays, and PTT sequencing.

* `test_sdr1k_usb.py` - Standalone `pyusb` diagnostic utility for testing USB control transfers, PIO latches, RFE shift registers, and AD9854 frequency tuning words independently of Quisk.

## Hardware Pinout (DE-25 to CY7C68013A-56PVXC)

The adapter replicates the original FlexRadio `CY7C64713-56LFXC` USB interface pinout:

| DE-25 Pin | FX2LP Pin | Signal | Notes |
| ----- | ----- | ----- | ----- |
| 1 | `PB0` | `C0` | Parallel control bit 0 (hardware inverted) |
| 2 - 9 | `PA0` - `PA7` | `D0` - `D7` | 8-bit parallel data bus |
| 10 | `PD4` | Status | 2.2 kOhm pull-up to 3.3 V |
| 11 | `PD5` | Status | 2.2 kOhm pull-up to 3.3 V |
| 12 | `PD6` | TX / Status | Leave unpopulated (do not install a 2.2 kOhm pull-up on `CY7C68013A`) |
| 13 | `PD7` | Status | 2.2 kOhm pull-up to 3.3 V |
| 14 | `PB1` | `C1` | Parallel control bit 1 (hardware inverted) |
| 15 | `PB2` | Status | 2.2 kOhm pull-up to 3.3 V (`PA_DATA` / status input) |
| 16 | `PB3` | `C2` | Parallel control bit 2 |
| 17 | `PB4` | `C3` | Parallel control bit 3 (hardware inverted) |
| 18 - 25 | `GND` | Ground | Signal ground |

## Build and Setup (Ubuntu 26)

1. **Prerequisites:** Install `sdcc`, `fxload`, `python3-usb` (`pyusb`), and `quisk`, and add `udev` permissions (`MODE="0666"`) for USB VID/PIDs `04b4:1004`, `fffe:0007`, and `16c0:06e0`.

2. **Stage 1 Firmware (One-Time EEPROM / VID-PID Setup):** Use `fxload` with `Vend_Ax.hex` and `ozyfw-sdr1k.hex` to configure the `CY7C68013A` USB descriptors and enumerate as `16c0:06e0`.

See: https://pages.cs.wisc.edu/~timc/e/sdr1k-usb/


3. **Compile Stage 2 Firmware (`sdr1k_fx2.hex`):** Compile `sdr1k_fx2.c` and copy the Intel HEX output to `sdr1k_fx2.hex`:

   `sdcc -mmcs51 --code-size 0x2000 --xram-loc 0x2000 sdr1k_fx2.c -o sdr1k_fx2.ihx && cp sdr1k_fx2.ihx sdr1k_fx2.hex`

   When Quisk starts, `quisk_hardware.py` queries `SUBCMD_READ_VERSION` and uploads `sdr1k_fx2.hex` to FX2 RAM via vendor request `0xA0` (`CPUCS = 0xE600`) if `"2026SDR1"` is not yet running.

4. **Quisk Configuration:** Point your Quisk radio configuration's **Hardware file path** to `~/quisk/sdr1000/quisk_hardware.py` and configure your IQ soundcard input/output channels.

## USB Control Protocol (`bRequest = 0x0D`)

`sdr1k_fx2.c` implements vendor request `VRQ_SDR1K_CTL` (`0x0D`) on `EP0`:

| `bmRequestType` | `wValueL` | Subcommand | Parameters |
| ----- | ----- | ----- | ----- |
| `0x40` (OUT) | `0x01` | `SUBCMD_DDS_RESET` | Pulses AD9854 `RESET` via `PIO_IC8` (`0x03`) |
| `0x40` (OUT) | `0x02` | `SUBCMD_WRITE_REG` | `wValueH`: `0x01` = `PIO_IC3` (`0x0A`), `0x02` = `PIO_IC1` (`0x09`); `wIndexL`: data byte |
| `0x40` (OUT) | `0x04` | `SUBCMD_DDS_WRITE` | `wValueH`: AD9854 register (`0x00`-`0x3F`); `wIndexL`: data byte |
| `0x40` (OUT) | `0x05` | `SUBCMD_SR_LOAD` | `wValueH`: RFE 74HC139 address (`0x08`, `0x18`, `0x10`, `0x00`); `wIndexL`: shift-register byte |
| `0xC0` (IN) | `0x06` | `SUBCMD_READ_STATUS` | Returns 1 byte (`IOD[7:4]` and `PB2`) |
| `0xC0` (IN) | `0x07` | `SUBCMD_READ_VERSION` | Returns 8-byte ASCII string `"2026SDR1"` |

## Technical Notes

* **AD9854 200 MHz Oscillator:** Configured for direct 1x clocking (`CR2` `0x1E` = `0x20` `BYPASS_PLL`, `CR3` `0x1D` = `0x10` `COMP_PD`, `CR0` `0x20` = `0x40` `BYPASS_SINC`) with `FTW1 = round((freq_hz * 2^48) / 200000000.0)`.

* **RFE Shift Register Retention:** Every write to `PIO_IC1` (`0x09`) preserves `SCLR_NOT` (`0x04`) and `DCDR_NE` (`0x20`) (`0x24` mask) so the RFE 74HC595 latches (`IC7`, `IC9`, `IC10`, `IC11`) are not cleared between commands.

* **Preamp Gain Relay Polarity:** Bit 7 (`0x80`) of `PIO_IC3` (`0x0A`) selects normal gain when set (`1` = Med/High) and attenuated gain when cleared (`0` = Off/Low).

* **Standalone Testing:** Run `test_sdr1k_usb.py` (with Quisk closed) to verify USB enumeration, version readout, latch writes, RFE shift-register loads, and DDS tuning word transfers.

## Acknowledgments and Licensing

The PIO latch addresses, RFE 74HC595 shift-register bit assignments, band-pass/low-pass filter mappings, and AD9854 DDS initialization constants in this project were derived from FlexRadio Systems' PowerSDR `hardware_v2.cs` (Copyright 2003-2013 FlexRadio Systems, licensed under the GNU General Public License v2 or later). In accordance with those terms, this software is distributed under the GNU General Public License v2 (or later).
