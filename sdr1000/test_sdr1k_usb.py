#!/usr/bin/env python3
import argparse
import time
import usb.core
import usb.util

VID = 0x16C0
PID = 0x06E0

VRQ_SDR1K_CTL = 0x0D
SUBCMD_DDS_RESET = 0x01
SUBCMD_WRITE_REG = 0x02
SUBCMD_DDS_WRITE = 0x04
SUBCMD_SR_LOAD = 0x05
SUBCMD_READ_STATUS = 0x06
SUBCMD_READ_VERSION = 0x07

SDR1K_LATCH_EXT = 0x01  # PIO_IC3 (0x0A)
SDR1K_LATCH_BPF = 0x02  # PIO_IC1 (0x09)
IC1_TR_BIT = 0x40
IC1_MUTE_NOT_BIT = 0x80

RFE_IC7 = 0x08
RFE_IC9 = 0x18
RFE_IC10 = 0x10
RFE_IC11 = 0x00

DDS_CLOCK_HZ = 200_000_000.0


def open_dev():
    dev = usb.core.find(idVendor=VID, idProduct=PID)
    if dev is None:
        raise RuntimeError(f"Device {VID:04x}:{PID:04x} not found")
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except (usb.core.USBError, NotImplementedError):
        pass
    dev.set_configuration()
    usb.util.claim_interface(dev, 0)
    return dev


def close_dev(dev):
    if dev is not None:
        try:
            usb.util.release_interface(dev, 0)
        except Exception:
            pass
        usb.util.dispose_resources(dev)


def ctrl_out(dev, w_val, w_idx, label=""):
    try:
        ret = dev.ctrl_transfer(0x40, VRQ_SDR1K_CTL, w_val, w_idx, None, timeout=500)
        print(f"[OUT OK] {label:<28} wVal=0x{w_val:04X} wIdx=0x{w_idx:04X} ret={ret}")
        return True
    except usb.core.USBError as exc:
        print(f"[OUT ERR] {label:<27} wVal=0x{w_val:04X} wIdx=0x{w_idx:04X} err={exc}")
        return False


def ctrl_in(dev, w_val, w_idx, length, label=""):
    try:
        data = bytes(dev.ctrl_transfer(0xC0, VRQ_SDR1K_CTL, w_val, w_idx, length, timeout=500))
        print(f"[IN  OK] {label:<28} wVal=0x{w_val:04X} data={data.hex()} ascii={data!r}")
        return data
    except usb.core.USBError as exc:
        print(f"[IN  ERR] {label:<27} wVal=0x{w_val:04X} err={exc}")
        return None


def write_latch(dev, latch_id, val, label=""):
    w_val = ((latch_id & 0xFF) << 8) | SUBCMD_WRITE_REG
    return ctrl_out(dev, w_val, val & 0xFF, label or f"latch(0x{latch_id:02X})=0x{val:02X}")


def sr_load(dev, rfe_reg, val, label=""):
    w_val = ((rfe_reg & 0xFF) << 8) | SUBCMD_SR_LOAD
    return ctrl_out(dev, w_val, val & 0xFF, label or f"sr(0x{rfe_reg:02X})=0x{val:02X}")


def dds_write(dev, addr, val, label=""):
    w_val = ((addr & 0x3F) << 8) | SUBCMD_DDS_WRITE
    return ctrl_out(dev, w_val, val & 0xFF, label or f"dds(0x{addr:02X})=0x{val:02X}")


def program_ftw(dev, freq_hz):
    ftw = int(round((float(freq_hz) * (1 << 48)) / DDS_CLOCK_HZ))
    print(f"[FTW] freq={freq_hz} Hz -> 48-bit=0x{ftw:012X}")
    ok = True
    for i in range(6):
        b = (ftw >> (40 - i * 8)) & 0xFF
        ok = dds_write(dev, 0x04 + i, b, f"FTW1[{i}] reg=0x{0x04 + i:02X}") and ok
    return ok


def main():
    parser = argparse.ArgumentParser(description="Test 2026SDR1 USB control transfers")
    parser.add_argument("--freq", type=int, default=7_100_000, help="Test frequency in Hz")
    parser.add_argument("--step", action="store_true", help="Pause between groups so you can listen/observe")
    args = parser.parse_args()

    dev = open_dev()
    try:
        ctrl_in(dev, SUBCMD_READ_VERSION, 0, 8, "read_version")
        ctrl_in(dev, SUBCMD_READ_STATUS, 0, 1, "read_status")

        if args.step:
            input("Press Enter to test IC1 mute/unmute toggle...")
        write_latch(dev, SDR1K_LATCH_BPF, 0x00, "ic1 muted/rx")
        time.sleep(0.2)
        write_latch(dev, SDR1K_LATCH_BPF, IC1_MUTE_NOT_BIT, "ic1 unmuted/rx")

        if args.step:
            input("Press Enter to test RFE 40m filter/relays...")
        sr_load(dev, RFE_IC7, 0x00, "rfe_ic7 rx")
        sr_load(dev, RFE_IC9, 0x20, "rfe_ic9 40m LPF5")
        sr_load(dev, RFE_IC10, 0x20, "rfe_ic10 40m BPF3_PT")
        sr_load(dev, RFE_IC11, 0x20, "rfe_ic11 idle")

        if args.step:
            input("Press Enter to test DDS reset + AD9854 regs + FTW...")
        ctrl_out(dev, SUBCMD_DDS_RESET, 0, "dds_reset")
        dds_write(dev, 0x1D, 0x10, "ad9854 cr3=0x10")
        dds_write(dev, 0x1E, 0x54, "ad9854 cr2=0x54")
        dds_write(dev, 0x1F, 0x01, "ad9854 cr1=0x01")
        dds_write(dev, 0x20, 0x40, "ad9854 cr0=0x40")
        program_ftw(dev, args.freq)
    finally:
        close_dev(dev)


if __name__ == "__main__":
    main()
