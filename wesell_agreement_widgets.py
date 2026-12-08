"""AcroForm fields drawn in the order-form table of an agreement draft."""
from reportlab.lib.colors import HexColor
from reportlab.platypus import Flowable

from wesell_agreement_fillable import EDITABLE

FORM_FIELDS = {key: (label, size, options) for key, label, size, options in EDITABLE}


class AgreementWidget(Flowable):
    def __init__(self, key, value):
        super().__init__()
        self.key = key
        self.value = value
        self.width = 230
        self.height = 19

    def draw(self):
        label, maximum, options = FORM_FIELDS[self.key]
        props = dict(
            name=self.key, tooltip=label, value=self.value,
            x=0, y=0, width=self.width, height=self.height, relative=True,
            fontName="Helvetica", fontSize=10, textColor=HexColor("#142c49"),
            borderColor=HexColor("#6494bd"), fillColor=HexColor("#eaf4ff"),
            forceBorder=True,
        )
        if options:
            self.canv.acroForm.choice(options=list(options), **props)
        else:
            self.canv.acroForm.textfield(maxlen=maximum, **props)
