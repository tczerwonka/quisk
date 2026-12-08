import wx


class BottomWidgets:
    """Custom bottom-row controls for the FlexRadio SDR-1000 + RFE.

    Adds:
      - Preamp cycle button -> hardware.SetPreamp(mode)
      - 10 dB RFE attenuator toggle -> hardware.SetAttenuator(enabled)
    """

    def __init__(self, app, hardware, conf, frame, gbs, vertBox):
        self.config = conf
        self.hardware = hardware
        self.application = app
        self.num_rows_added = 1

        row = app.widget_row
        col = getattr(app, "button_start_col", 0)

        # Preamp cycle button (PIO_IC3 bit 7: Off/Low = attenuated, Med/High = normal RX gain)
        self.preamp_labels = (
            "Preamp: High",
            "Preamp: Med",
            "Preamp: Low",
            "Preamp: Off",
        )
        self.preamp_btn = app.QuiskCycleCheckbutton(
            frame,
            self.OnBtnPreamp,
            self.preamp_labels,
            color=conf.color_btn,
        )
        # Default to "Preamp: High" (index 0) to match ic3_shadow = 0x00 (normal RX gain)
        self.preamp_btn.SetIndex(0)
        gbs.Add(self.preamp_btn, (row, col), (1, 2), flag=wx.EXPAND)
        col += 2

        # RFE 10 dB attenuator toggle (RFE_IC7 bit 4)
        self.attn_btn = app.QuiskCheckbutton(
            frame,
            self.OnBtnAttenuator,
            "RFE Attn",
            color=conf.color_btn,
        )
        self.attn_btn.SetValue(False)
        gbs.Add(self.attn_btn, (row, col), (1, 2), flag=wx.EXPAND)

    def OnBtnPreamp(self, event):
        btn = event.GetEventObject()
        mode = btn.GetLabel()
        self.hardware.SetPreamp(mode)

    def OnBtnAttenuator(self, event):
        btn = event.GetEventObject()
        enabled = bool(btn.GetValue())
        self.hardware.SetAttenuator(enabled)
