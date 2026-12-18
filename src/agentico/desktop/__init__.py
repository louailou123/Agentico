"""Everything that touches Windows: what is on screen, and acting on it."""


class Refused(Exception):
    """A line was not carried out. `code` is what the engine is told."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code
