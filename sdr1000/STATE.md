# FlexRadio SDR-1000 USB + Quisk Project State

## Environment & Hardware
- Host OS: Ubuntu 26 (HP Z600 Workstation), project directory: ~/quisk/sdr1000
- USB Controller: CY7C68013A-56PVXC (FX2LP, SSOP-56) wired to match original CY7C64713-56LFXC DE-25 pinout
- Radio: FlexRadio SDR-1000 with RFE board and internal 200 MHz Valpey-Fisher oscillator (no external 10 MHz reference)
- Audio/Hardware Status: Radio, soundcard, and interface verified working under PowerSDR on Windows

## DE-25 to CY7C68013A Pinout
- DE-25 pin 1: PB0 (C0)
- DE-25 pins 2-9: PA0-PA7 (D0-D7)
- DE-25 pins 10, 11, 13: PD4*, PD5*, PD7* (* = 2.2K pull-up to 3.3V)
- DE-25 pin 12: PD6 (DO NOT populate 2.2K pull-up; leaving PD6 pulled up forces continuous TX on CY7C68013A)
- DE-25 pin 14: PB1 (C1)
- DE-25 pin 15: PB2* (2.2K pull-up to 3.3V, status input)
- DE-25 pins 16-17: PB3 (C2), PB4 (C3)
- DE-25 pins 18-25: Ground

## Two-Stage Firmware Architecture
1. Stage 1 (One-time / EEPROM): Load ozyfw-sdr1k.hex via fxload to set VID/PID 16c0:06e0.
2. Stage 2 (Runtime RAM load by quisk_hardware.py): Compile sdr1k_fx2.c with sdcc to sdr1k_fx2.hex. On open(), quisk_hardware.py uploads sdr1k_fx2.hex to FX2 RAM via vendor request 0xA0 (CPUCS 0xE600) until READ_VERSION (bRequest=0x0D, wValue=0x0007) returns "2026SDR1".

## Settled Register & Protocol Rules (from PowerSDR hardware_v2.cs)
- Vendor Request: bmRequestType=0x40 (OUT) / 0xC0 (IN), bRequest=0x0D (VRQ_SDR1K_CTL)
  - Subcommands (wValueL): 0x01=DDS_RESET, 0x02=WRITE_REG, 0x04=DDS_WRITE, 0x05=SR_LOAD, 0x06=READ_STATUS, 0x07=READ_VERSION
- AD9854 DDS Initialization (200 MHz direct clock, pll_mult=1):
  - 0x1D (CR3) = 0x10 (COMP_PD; keep QDAC enabled)
  - 0x1E (CR2) = 0x20 (BYPASS_PLL — DO NOT use 0x54 or 0x41)
  - 0x20 (CR0) = 0x40 (BYPASS_SINC)
  - Do NOT write 0x1F (CR1); leave at reset default.
  - FTW1 (0x04..0x09): round((freq_hz * 2^48) / 200000000.0)
- PIO_IC1 (Latch 0x02 -> PIO 0x09):
  - Always keep SCLR_NOT (0x04) and DCDR_NE (0x20) set (IC1_IDLE_MASK = 0x24) on every PIO_IC1 write; clearing 0x04 resets all RFE 74HC595 shift registers.
  - RX unmuted idle = 0xA4 (MUTE_NOT=0x80 | 0x24); TX = 0x64 (TR=0x40 | 0x24).
- PIO_IC3 (Latch 0x01 -> PIO 0x0A):
  - Bit 7 (0x80) controls INA163 gain relay: 0 = Preamp Off/Low (attenuated), 1 = Preamp Med/High (normal gain).
- RFE Shift Registers (SR_LOAD 0x05):
  - RFE_IC7 (0x08): Bit 6 (0x40) = PA_BIAS_OFF (1 in RX/standby, 0 in TX); bits 0..1 (0x03) = RFE_TR; bit 4 (0x10) = 10 dB attenuator.
  - RFE_IC9 (0x18) & RFE_IC10 (0x10): 40m = (0x20, 0x10 [LPF5 + BPF2_PT]); 20m = (0x08, 0x20 [LPF3 + BPF3_PT]).
  - RFE_IC11 (0x00): 0x20 in RX (ADC_CS_NOT=1), bit 6 (0x40) = PA_TR in TX.

## Remaining Verification Items
- Apply inverted SetPreamp bit polarity in quisk_hardware.py (bit 7 = 0 for Off/Low, 1 for Med/High).
- Verify TX/RX PTT switching (OnButtonPTT) and all HF bands in Quisk.
