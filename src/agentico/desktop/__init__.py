"""Everything that touches Windows: what is on screen, and acting on it."""

import sys

# comtypes sets up COM for whichever thread imports it first: the main one,
# where Qt needs this mode. The desktop thread picks its own in `Reader`.
sys.coinit_flags = 2  # COINIT_APARTMENTTHREADED


class Refused(Exception):
    """A line was not carried out. `code` is what the engine is told."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
