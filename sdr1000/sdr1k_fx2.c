#include <stdint.h>

/* EZ-USB FX2LP / CY7C64713 SFRs */
__sfr __at (0x80) IOA;
__sfr __at (0x90) IOB;
__sfr __at (0x91) EXIF;
__sfr __at (0xA0) IOC;
__sfr __at (0xB0) IOD;
__sfr __at (0xB2) OEA;
__sfr __at (0xB3) OEB;
__sfr __at (0xB4) OEC;
__sfr __at (0xB5) OED;

/* EZ-USB FX2LP XDATA Registers */
__xdata __at (0xE600) volatile uint8_t CPUCS;
__xdata __at (0xE601) volatile uint8_t IFCONFIG;
__xdata __at (0xE65C) volatile uint8_t USBIE;
__xdata __at (0xE65D) volatile uint8_t USBIRQ;
__xdata __at (0xE668) volatile uint8_t PORTACFG;
__xdata __at (0xE68A) volatile uint8_t EP0BCH;
__xdata __at (0xE68B) volatile uint8_t EP0BCL;
__xdata __at (0xE6A0) volatile uint8_t EP0CS;
__xdata __at (0xE6B8) volatile uint8_t SETUPDAT[8];
__xdata __at (0xE740) volatile uint8_t EP0BUF[64];

/* PowerSDR hardware_v2.cs lpt+2 register values (before PC hardware ^ 0x0B inversion) */
#define PIO_IC1   0x09  /* BPF + TR + MUTE + RFE serial bus */
#define PIO_IC3   0x0A  /* External X2 + GAIN relay */
#define PIO_IC8   0x03  /* DDS Address + WRB (0x40) + RESET (0x80) */
#define PIO_IC11  0x0F  /* DDS 8-bit Data */
#define PIO_NONE  0x0B  /* Idle control port state */

/* PC parallel port hardware inverts C0 (bit 0), C1 (bit 1), and C3 (bit 3) */
#define LPT_CTRL_INV 0x0B

/* Active control bits on IOB (PB0=C0, PB1=C1, PB3=C2, PB4=C3; PB2 is input) */
#define IOB_CTRL_MASK 0x1B

#define DDSWRB    0x40
#define DDSRESET  0x80

/* RFE serial shift register lines on PIO_IC1 */
#define SER       0x01
#define SCK       0x02
#define SCLR_NOT  0x04
#define DCDR_NE   0x20

/* USB vendor request & wValueL sub-commands */
#define VRQ_SDR1K_CTL        0x0D
#define SUBCMD_DDS_RESET     0x01
#define SUBCMD_WRITE_REG     0x02
#define SUBCMD_DDS_WRITE     0x04
#define SUBCMD_SR_LOAD       0x05
#define SUBCMD_READ_STATUS   0x06
#define SUBCMD_READ_VERSION  0x07

static uint8_t pio_ic1_shadow = 0x00;

static void delay_us(uint8_t n) {
    volatile uint8_t i;
    while (n--) {
        for (i = 0; i < 6; i++) {
        }
    }
}

/* Map 4-bit LPT control nibble (C0..C3 = bits 0..3) to IOB (PB0, PB1, PB3, PB4) */
static uint8_t map_ctrl_to_pob(uint8_t ctrl_nibble) {
    uint8_t out = 0;
    if (ctrl_nibble & 0x01) out |= (1 << 0);  /* C0 -> PB0 */
    if (ctrl_nibble & 0x02) out |= (1 << 1);  /* C1 -> PB1 */
    if (ctrl_nibble & 0x04) out |= (1 << 3);  /* C2 -> PB3 */
    if (ctrl_nibble & 0x08) out |= (1 << 4);  /* C3 -> PB4 */
    return out;
}

/* CY7C64713 USB adapter wiring: IOA = DE-25 D0..D7 (PA0..PA7), IOB = C0..C3 (PB0, PB1, PB3, PB4) */
static void latch_register(uint8_t pio_addr, uint8_t data) {
    uint8_t active_pob = map_ctrl_to_pob((pio_addr ^ LPT_CTRL_INV) & 0x0F);
    uint8_t idle_pob   = map_ctrl_to_pob((PIO_NONE ^ LPT_CTRL_INV) & 0x0F);

    IOA = data;
    delay_us(2);
    IOB = (IOB & ~IOB_CTRL_MASK) | active_pob;
    delay_us(5);
    IOB = (IOB & ~IOB_CTRL_MASK) | idle_pob;
    delay_us(2);
}

static void dds_reset(void) {
    latch_register(PIO_IC8, DDSRESET | DDSWRB);
    delay_us(10);
    latch_register(PIO_IC8, DDSWRB);
}

static void dds_write(uint8_t addr, uint8_t data) {
    uint8_t a = addr & 0x3F;
    latch_register(PIO_IC11, data);
    latch_register(PIO_IC8, a | DDSWRB);
    latch_register(PIO_IC8, a);
    latch_register(PIO_IC8, a | DDSWRB);
}

static void rfe_sr_load(uint8_t rfe_addr, uint8_t data) {
    uint8_t mask;
    uint8_t base = (pio_ic1_shadow & 0xC0) | SCLR_NOT | DCDR_NE;
    uint8_t addr_bits = rfe_addr & 0x18;
    uint8_t tmp;

    latch_register(PIO_IC1, base);
    delay_us(5);

    for (mask = 0x80; mask > 0; mask >>= 1) {
        tmp = base | ((data & mask) ? SER : 0x00);
        latch_register(PIO_IC1, tmp);
        latch_register(PIO_IC1, tmp | SCK);
        latch_register(PIO_IC1, tmp);
    }

    latch_register(PIO_IC1, base | addr_bits);
    latch_register(PIO_IC1, (pio_ic1_shadow & 0xC0) | SCLR_NOT | addr_bits);
    latch_register(PIO_IC1, base | addr_bits);
    latch_register(PIO_IC1, base);
}

static void handle_setup(void) {
    uint8_t bmReq = SETUPDAT[0];
    uint8_t bReq  = SETUPDAT[1];
    uint8_t wValL = SETUPDAT[2];
    uint8_t wValH = SETUPDAT[3];
    uint8_t wIdxL = SETUPDAT[4];

    if (bReq == VRQ_SDR1K_CTL) {
        if (bmReq == 0x40) {
            if (wValL == SUBCMD_DDS_RESET) {
                dds_reset();
                EP0CS = 0x80;
                return;
            } else if (wValL == SUBCMD_WRITE_REG) {
                if (wValH == 0x02) {
                    pio_ic1_shadow = wIdxL;
                    latch_register(PIO_IC1, wIdxL);
                } else if (wValH == 0x01) {
                    latch_register(PIO_IC3, wIdxL);
                } else {
                    latch_register(wValH, wIdxL);
                }
                EP0CS = 0x80;
                return;
            } else if (wValL == SUBCMD_DDS_WRITE) {
                dds_write(wValH, wIdxL);
                EP0CS = 0x80;
                return;
            } else if (wValL == SUBCMD_SR_LOAD) {
                rfe_sr_load(wValH, wIdxL);
                EP0CS = 0x80;
                return;
            }
        } else if (bmReq == 0xC0) {
            if (wValL == SUBCMD_READ_STATUS) {
                /* PD7..PD4 on IOD[7:4], PB2* on IOB bit 2 */
                EP0BUF[0] = (IOD & 0xF0) | ((IOB & 0x04) ? 0x08 : 0x00);
                EP0BCH = 0;
                EP0BCL = 1;
                EP0CS = 0x80;
                return;
            } else if (wValL == SUBCMD_READ_VERSION) {
                EP0BUF[0]='2'; EP0BUF[1]='0'; EP0BUF[2]='2'; EP0BUF[3]='6';
                EP0BUF[4]='S'; EP0BUF[5]='D'; EP0BUF[6]='R'; EP0BUF[7]='1';
                EP0BCH = 0;
                EP0BCL = 8;
                EP0CS = 0x80;
                return;
            }
        }
    }
    EP0CS = 0x01;
}

void main(void) {
    uint8_t idle_pob = map_ctrl_to_pob((PIO_NONE ^ LPT_CTRL_INV) & 0x0F);

    CPUCS = 0x10;
    IFCONFIG = 0x00;
    PORTACFG = 0x00;
    OEA = 0xFF;          /* PA0..PA7 = DE-25 D0..D7 outputs */
    OEB = IOB_CTRL_MASK; /* PB0, PB1, PB3, PB4 = C0..C3 outputs; PB2 = input */
    OEC = 0x00;
    OED = 0x00;          /* PD7..PD4 = status inputs */
    IOA = 0x00;
    IOB = (IOB & ~IOB_CTRL_MASK) | idle_pob;

    USBIE = 0x01;
    USBIRQ = 0xFF;
    EXIF &= ~0x10;

    while (1) {
        if (USBIRQ & 0x01) {
            USBIRQ = 0x01;
            EXIF &= ~0x10;
            handle_setup();
        }
    }
}
