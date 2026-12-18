"""Agentico: talk to your Windows PC."""
__version__ = "0.1.0"

# Screen positions are real pixels everywhere in Agentico. Windows must be told
# before the process makes its first window.
import ctypes as _ctypes

_ctypes.windll.user32.SetProcessDpiAwarenessContext(_ctypes.c_void_p(-4))  # per monitor, v2
