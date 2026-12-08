import os
import time
import usb.core
import usb.util
import _quisk as QS
from quisk_hardware_model import Hardware as BaseHardware

# USB Vendor/Product IDs:
#   RAW_VID/PID: Enumerated adapter after one-time ozyfw-sdr1k.hex load
#   OZY_VID/PID: Alternate Ozy re-enumeration ID
RAW_VID = 0x16C0
RAW_PID = 0x06E0
OZY_VID = 0xFFFE
OZY_PID = 0x0007

# FX2 Vendor Request & Subcommands (2026SDR1 firmware)
VRQ_SDR1K_CTL       = 0x0D
SUBCMD_DDS_RESET    = 0x01
SUBCMD_WRITE_REG    = 0x02
SUBCMD_DDS_WRITE    = 0x04
SUBCMD_SR_LOAD      = 0x05
SUBCMD_READ_STATUS  = 0x06
SUBCMD_READ_VERSION = 0x07

# Parallel-bus latch addresses on the SDR-1000 PIO board
#   PIO_IC3 (0x0A): External X2 outputs (bits 0..6) + INA163 GainRelay (bit 7: 0=normal gain, 1=attenuated)
#   PIO_IC1 (0x09): RFE serial lines (bits 0..5) + TR (bit 6: 0=RX, 1=TX) + MUTE_NOT (bit 7: 1=unmuted, 0=muted)
SDR1K_LATCH_EXT = 0x01
SDR1K_LATCH_BPF = 0x02

# PIO_IC1 bitmasks
# Keeping SCLR_NOT (0x04) and DCDR_NE (0x20) high prevents clearing the RFE 74HC595 shift registers
IC1_SCLR_NOT_BIT = 0x04  # Bit 2: 1 = RFE shift registers enabled (0 = master clear)
IC1_DCDR_NE_BIT  = 0x20  # Bit 5: 1 = RFE 74HC138 decoder disabled (idle)
IC1_IDLE_MASK    = IC1_SCLR_NOT_BIT | IC1_DCDR_NE_BIT  # 0x24
IC1_TR_BIT       = 0x40  # Bit 6: 1 = TX, 0 = RX
IC1_MUTE_NOT_BIT = 0x80  # Bit 7: 1 = RX unmuted, 0 = RX muted

# PIO_IC3 bitmasks
IC3_GAIN_ATTEN_BIT = 0x80  # Bit 7: 0 = normal RX gain, 1 = INA163 attenuated

# RFE 74HC595 shift register decoder addresses (per PowerSDR hardware_v2.cs)
RFE_IC7  = 0x08  # AMP2(0), AMP1(1) [RFE_TR], XVTX(2), XVEN(3), ATTN(4), IMPR_EN(5), PA_BIAS_NOT(6), IMPR(7)
RFE_IC9  = 0x18  # LPF0(AUX), LPF1(6m), LPF2(60m), LPF3(20m), LPF4(30m), LPF5(40m), LPF6(12/10m), LPF7(80m)
RFE_IC10 = 0x10  # LPF8(17/15m, bit 0), LPF9(160m, bit 1), BPF5_PT..BPF0_PT (bits 2..7)
RFE_IC11 = 0x00  # PA LPF (bits 0..2), ADC SPI (bits 3..5), PA_TR (bit 6), ATU_CTL (bit 7)

# RFE_IC7 & RFE_IC11 bitmasks (per hardware_v2.cs: PA_BIAS bit 6 is 1=OFF/RX, 0=ON/TX)
RFE_IC7_PA_BIAS_OFF = 0x40  # Bit 6: 1 = PA bias disabled (RX/standby), 0 = enabled (TX)
RFE_IC7_RFE_TR      = 0x03  # Bits 0..1: AMP1 | AMP2
RFE_IC7_ATTN_BIT    = 0x10  # Bit 4: 1 = RFE 10 dB attenuator engaged
RFE_IC11_PA_TR      = 0x40  # Bit 6: 1 = PA T/R relay engaged

# AD9854 DDS reference clock (200 MHz internal Valpey-Fisher oscillator, PLL bypassed)
DDS_CLOCK_HZ = 200_000_000.0
FIRMWARE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sdr1k_fx2.hex")

# Relay settling time (seconds) to prevent hot-switching on TX/RX transitions
PTT_RELAY_DELAY_S = 0.015

# Band -> (rfe_ic9_lpf, rfe_ic10_lpf_and_bpf) verified against hardware_v2.cs BPFRelay & RFE_LPF
BAND_RFE_MAP = {
    "160": (0x00, 0x02 | 0x80),  # LPF9 (bit 1) + BPF0_PT (bit 7)
    "80":  (0x80, 0x00 | 0x40),  # LPF7 (bit 7) + BPF1_PT (bit 6)
    "60":  (0x04, 0x00 | 0x40),  # LPF2 (bit 2) + BPF1_PT (bit 6)
    "40":  (0x20, 0x00 | 0x10),  # LPF5 (bit 5) + BPF2_PT (bit 4)
    "30":  (0x10, 0x00 | 0x20),  # LPF4 (bit 4) + BPF3_PT (bit 5)
    "20":  (0x08, 0x00 | 0x20),  # LPF3 (bit 3) + BPF3_PT (bit 5)
    "17":  (0x00, 0x01 | 0x08),  # LPF8 (bit 0) + BPF4_PT (bit 3)
    "15":  (0x00, 0x01 | 0x08),  # LPF8 (bit 0) + BPF4_PT (bit 3)
    "12":  (0x40, 0x00 | 0x08),  # LPF6 (bit 6) + BPF4_PT (bit 3)
    "10":  (0x40, 0x00 | 0x08),  # LPF6 (bit 6) + BPF4_PT (bit 3)
    "6":   (0x02, 0x00 | 0x04),  # LPF1 (bit 1) + BPF5_PT (bit 2)
}

# Frequency ranges (Hz) for automatic RFE filter switching during VFO tuning
FREQ_BAND_RANGES = [
    (1_500_000,  2_500_000,  "160"),
    (3_000_000,  4_500_000,  "80"),
    (5_000_000,  6_000_000,  "60"),
    (6_500_000,  8_000_000,  "40"),
    (9_500_000,  11_000_000, "30"),
    (13_500_000, 15_000_000, "20"),
    (17_500_000, 19_000_000, "17"),
    (20_500_000, 22_000_000, "15"),
    (24_000_000, 26_000_000, "12"),
    (27_000_000, 30_000_000, "10"),
    (48_000_000, 56_000_000, "6"),
]


def _freq_to_band(freq_hz):
    for low_hz, high_hz, band_name in FREQ_BAND_RANGES:
        if low_hz <= freq_hz <= high_hz:
            return band_name
    return None


def _find_adapter():
    return (
        usb.core.find(idVendor=RAW_VID, idProduct=RAW_PID)
        or usb.core.find(idVendor=OZY_VID, idProduct=OZY_PID)
    )


def _load_fx2_hex(dev, hex_path):
    """Upload Intel HEX firmware to the Cypress FX2 RAM and release CPU reset."""
    if not os.path.isfile(hex_path):
        raise FileNotFoundError(f"FX2 firmware not found: {hex_path}")
    dev.ctrl_transfer(0x40, 0xA0, 0xE600, 0, bytes([0x01]), timeout=500)
    with open(hex_path, "r", encoding="ascii") as f:
        for line in f:
            line = line.strip()
            if not line.startswith(":"):
                continue
            rec = bytes.fromhex(line[1:])
            length, addr, rec_type = rec[0], (rec[1] << 8) | rec[2], rec[3]
            if rec_type == 0x00 and length > 0:
                dev.ctrl_transfer(0x40, 0xA0, addr, 0, rec[4:4 + length], timeout=500)
    dev.ctrl_transfer(0x40, 0xA0, 0xE600, 0, bytes([0x00]), timeout=500)


class Hardware(BaseHardware):
    def __init__(self, app, conf):
        super().__init__(app, conf)
        self.dev = None
        self.vfo_freq = 7_050_000
        self.tune_freq = 7_050_000
        self.current_band = "40"
        self.ptt_state = 0

        # Shadow registers initialized per hardware_v2.cs Init() / Constructor
        self.ic1_shadow = IC1_MUTE_NOT_BIT | IC1_IDLE_MASK  # 0xA4: RX unmuted, TR=0, RFE SCLR_NOT & DCDR_NE high
        self.ic3_shadow = 0x00                              # Normal RX gain (bit 7=0)
        self.rfe_ic7_shadow = RFE_IC7_PA_BIAS_OFF           # 0x40: PA bias off, RFE_TR=0, ATTN=0
        self.rfe_ic9_shadow, self.rfe_ic10_shadow = BAND_RFE_MAP["40"]
        self.rfe_ic11_shadow = 0x20                         # ADC_CS_NOT high (bit 5), PA_TR=0

    def open(self):
        self.dev = _find_adapter()
        if self.dev is None:
            raise RuntimeError("FlexRadio SDR-1000 USB interface (16c0:06e0 or fffe:0007) not found")

        try:
            if self.dev.is_kernel_driver_active(0):
                self.dev.detach_kernel_driver(0)
        except (usb.core.USBError, NotImplementedError):
            pass

        self.dev.set_configuration()

        try:
            ver = bytes(
                self.dev.ctrl_transfer(0xC0, VRQ_SDR1K_CTL, SUBCMD_READ_VERSION, 0, 8, timeout=200)
            ).decode("ascii", errors="ignore")
        except usb.core.USBError:
            ver = ""

        # Load sdr1k_fx2.hex into FX2 RAM if 2026SDR1 firmware is not already running
        if ver != "2026SDR1":
            print(f"[OPEN] Loading FX2 firmware: {FIRMWARE_PATH}", flush=True)
            _load_fx2_hex(self.dev, FIRMWARE_PATH)
            usb.util.dispose_resources(self.dev)
            self.dev = None
            for _ in range(30):
                time.sleep(0.1)
                self.dev = _find_adapter()
                if self.dev is not None:
                    break
            if self.dev is None:
                raise RuntimeError("SDR-1000 USB interface did not re-enumerate after firmware load")
            self.dev.set_configuration()
            ver = bytes(
                self.dev.ctrl_transfer(0xC0, VRQ_SDR1K_CTL, SUBCMD_READ_VERSION, 0, 8, timeout=500)
            ).decode("ascii", errors="ignore")

        print(f"[OPEN] Connected firmware version='{ver}'", flush=True)
        usb.util.claim_interface(self.dev, 0)

        # Assert PIO_IC1 (with SCLR_NOT high) BEFORE loading RFE shift registers
        self._write_latch(SDR1K_LATCH_EXT, self.ic3_shadow)
        self._write_latch(SDR1K_LATCH_BPF, self.ic1_shadow)

        # Load RFE shift registers and initialize AD9854 DDS per hardware_v2.cs
        self._sr_load(RFE_IC7, self.rfe_ic7_shadow)
        self._sr_load(RFE_IC9, self.rfe_ic9_shadow)
        self._sr_load(RFE_IC10, self.rfe_ic10_shadow)
        self._sr_load(RFE_IC11, self.rfe_ic11_shadow)
        self._init_dds()
        self._set_dds_freq(self.vfo_freq)
        return f"FlexRadio SDR-1000 + RFE ({ver})"

    def close(self):
        if self.dev is not None:
            try:
                QS.set_key_down(0)
                # Mute RX (MUTE_NOT=0) and drop TX relay while keeping RFE idle lines high
                self._write_latch(SDR1K_LATCH_BPF, IC1_IDLE_MASK)
                usb.util.release_interface(self.dev, 0)
            except Exception:
                pass
            usb.util.dispose_resources(self.dev)
            self.dev = None

    def _ctrl_out(self, w_val, w_idx, timeout_ms=500):
        if self.dev is None:
            return False
        try:
            self.dev.ctrl_transfer(0x40, VRQ_SDR1K_CTL, w_val, w_idx, None, timeout=timeout_ms)
            return True
        except usb.core.USBError as e:
            print(f"[USB ERR] wVal=0x{w_val:04X} wIdx=0x{w_idx:04X} err={e}", flush=True)
            return False

    def _write_latch(self, latch_id, data_byte):
        w_val = ((latch_id & 0xFF) << 8) | SUBCMD_WRITE_REG
        ok = self._ctrl_out(w_val, data_byte & 0xFF)
        if latch_id == SDR1K_LATCH_BPF:
            tr = "TX" if (data_byte & IC1_TR_BIT) else "RX"
            mute = "UNMUTED" if (data_byte & IC1_MUTE_NOT_BIT) else "MUTED"
            print(f"[LATCH BPF/IC1] byte=0x{data_byte:02X} ({tr}, {mute}) ok={ok}", flush=True)
        elif latch_id == SDR1K_LATCH_EXT:
            gain = "ATTEN" if (data_byte & IC3_GAIN_ATTEN_BIT) else "NORMAL"
            print(f"[LATCH EXT/IC3] byte=0x{data_byte:02X} (gain={gain}) ok={ok}", flush=True)
        else:
            print(f"[LATCH 0x{latch_id:02X}] byte=0x{data_byte:02X} ok={ok}", flush=True)
        return ok

    def _sr_load(self, rfe_reg, data_byte):
        w_val = ((rfe_reg & 0xFF) << 8) | SUBCMD_SR_LOAD
        ok = self._ctrl_out(w_val, data_byte & 0xFF)
        print(f"[RFE SR] reg=0x{rfe_reg:02X} byte=0x{data_byte:02X} ok={ok}", flush=True)
        return ok

    def _dds_write(self, addr, data):
        w_val = ((addr & 0x3F) << 8) | SUBCMD_DDS_WRITE
        return self._ctrl_out(w_val, data & 0xFF)

    def _init_dds(self):
        """Reset and configure the AD9854 exactly per PowerSDR hardware_v2.cs ResetDDS():
          0x1D: COMP_PD (0x10)
          0x1E: BYPASS_PLL (0x20) when pll_mult == 1 (200 MHz internal oscillator)
          0x20: BYPASS_SINC (0x40)
        """
        r0 = self._ctrl_out(SUBCMD_DDS_RESET, 0)
        r1 = self._dds_write(0x1D, 0x10)  # COMP_PD
        r2 = self._dds_write(0x1E, 0x20)  # BYPASS_PLL (pll_mult == 1)
        r3 = self._dds_write(0x20, 0x40)  # BYPASS_SINC
        print(f"[DDS INIT] reset={r0} regs={[r1, r2, r3]}", flush=True)

    def _set_dds_freq(self, freq_hz):
        """Program the 48-bit Frequency Tuning Word (FTW1, regs 0x04..0x09)."""
        dds_hz = float(freq_hz)
        ftw = int(round((dds_hz * (1 << 48)) / DDS_CLOCK_HZ))
        results = []
        for i in range(6):
            byte_val = (ftw >> (40 - i * 8)) & 0xFF
            results.append(self._dds_write(0x04 + i, byte_val))
        print(
            f"[DDS TUNE] rf={freq_hz} Hz lo={dds_hz:.0f} Hz ftw=0x{ftw:012X} ok={all(results)}",
            flush=True,
        )

    def _apply_band_filters(self, band):
        ic9_val, ic10_val = BAND_RFE_MAP.get(band, (0x01, 0x00))  # Fallback: LPF0 (AUX)
        self.current_band = band
        self.rfe_ic9_shadow = ic9_val
        self.rfe_ic10_shadow = ic10_val
        print(f"[RFE BAND] band={band} ic9=0x{ic9_val:02X} ic10=0x{ic10_val:02X}", flush=True)
        self._sr_load(RFE_IC9, self.rfe_ic9_shadow)
        self._sr_load(RFE_IC10, self.rfe_ic10_shadow)

    def ChangeFrequency(self, tune, vfo, source="", band="", event=None):
        self.tune_freq = tune
        if vfo != self.vfo_freq:
            self.vfo_freq = vfo
            print(f"[Quisk] ChangeFrequency tune={tune} vfo={vfo}", flush=True)
            inferred_band = band if band in BAND_RFE_MAP else _freq_to_band(vfo)
            if inferred_band and inferred_band != self.current_band:
                self._apply_band_filters(inferred_band)
            self._set_dds_freq(vfo)
        return tune, vfo

    def ChangeBand(self, band):
        super().ChangeBand(band)
        print(f"[Quisk] ChangeBand band={band}", flush=True)
        self._apply_band_filters(band)

    def SetPreamp(self, mode):
        """Control the PIO_IC3 INA163 gain relay (called from quisk_widgets.py)."""
        if mode in ("Preamp: Off", "Preamp: Low"):
            self.ic3_shadow &= ~IC3_GAIN_ATTEN_BIT
        else:
            self.ic3_shadow |= IC3_GAIN_ATTEN_BIT
        self._write_latch(SDR1K_LATCH_EXT, self.ic3_shadow)

    def SetAttenuator(self, enabled):
        """Toggle the RFE_IC7 10 dB attenuator relay (called from quisk_widgets.py)."""
        if enabled:
            self.rfe_ic7_shadow |= RFE_IC7_ATTN_BIT
        else:
            self.rfe_ic7_shadow &= ~RFE_IC7_ATTN_BIT
        self._sr_load(RFE_IC7, self.rfe_ic7_shadow)

    def OnButtonPTT(self, event=None):
        """Handle both GUI PTT button clicks and software/CAT PTT (event=None)."""
        if event is not None:
            new_ptt = 1 if event.GetEventObject().GetValue() else 0
        else:
            new_ptt = 1 if self.application.IsKeyDown() else 0

        if new_ptt == self.ptt_state:
            return
        self.ptt_state = new_ptt

        if self.ptt_state:
            # TX sequence: mute RX & switch relays first, wait to settle, then enable RF drive
            self.ic1_shadow = (self.ic1_shadow & ~IC1_MUTE_NOT_BIT) | IC1_TR_BIT | IC1_IDLE_MASK
            self.rfe_ic7_shadow = (self.rfe_ic7_shadow & ~RFE_IC7_PA_BIAS_OFF) | RFE_IC7_RFE_TR
            self.rfe_ic11_shadow |= RFE_IC11_PA_TR
            self._write_latch(SDR1K_LATCH_BPF, self.ic1_shadow)
            self._sr_load(RFE_IC7, self.rfe_ic7_shadow)
            self._sr_load(RFE_IC11, self.rfe_ic11_shadow)
            time.sleep(PTT_RELAY_DELAY_S)
            QS.set_key_down(1)
        else:
            # RX sequence: drop RF drive first, wait for decay, then release relays & unmute RX
            QS.set_key_down(0)
            time.sleep(PTT_RELAY_DELAY_S)
            self.ic1_shadow = (self.ic1_shadow & ~IC1_TR_BIT) | IC1_MUTE_NOT_BIT | IC1_IDLE_MASK
            self.rfe_ic7_shadow = (self.rfe_ic7_shadow & ~RFE_IC7_RFE_TR) | RFE_IC7_PA_BIAS_OFF
            self.rfe_ic11_shadow &= ~RFE_IC11_PA_TR
            self._write_latch(SDR1K_LATCH_BPF, self.ic1_shadow)
            self._sr_load(RFE_IC7, self.rfe_ic7_shadow)
            self._sr_load(RFE_IC11, self.rfe_ic11_shadow)
