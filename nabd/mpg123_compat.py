"""mpg123 module working with a libmpg123 built with a 64-bit off_t.

Debian 13 (Trixie) rebuilt libmpg123 on 32-bit ARM (armhf, the Pi Zero)
with a 64-bit off_t (time64 transition). The library then only exports the
functions that take or return an off_t with a _64 suffix (mpg123_open_64,
mpg123_decode_frame_64...), so the mpg123 module (ctypes) fails with
"undefined symbol: mpg123_open". It also gives mpg123_decode_frame a
pointer to a size_t (4 bytes there) for the off_t frame offset (8 bytes).
"""

import ctypes

import mpg123  # type: ignore

# libmpg123 functions with an off_t argument or result used by mpg123.py
OFF_T_FUNCTIONS = ("open", "decode_frame", "length", "framelength")


def use_64bit_off_t(lib) -> bool:
    """Make the plain names point to the _64 functions, if needed.

    Return True if lib uses a 64-bit off_t without exporting the plain
    names (the caller must then use a 64-bit frame offset).
    """
    if hasattr(lib, "mpg123_open") or not hasattr(lib, "mpg123_open_64"):
        return False
    for name in OFF_T_FUNCTIONS:
        setattr(lib, f"mpg123_{name}", getattr(lib, f"mpg123_{name}_64"))
    lib.mpg123_length.restype = ctypes.c_int64
    lib.mpg123_framelength.restype = ctypes.c_int64
    return True


class Mpg123(mpg123.Mpg123):
    _off_t = ctypes.c_size_t  # what mpg123.py uses

    def init_library(self, library_path=None):
        lib = super().init_library(library_path)
        if use_64bit_off_t(lib):
            self._off_t = ctypes.c_int64
        return lib

    # mpg123.py sets self.offset to a c_size_t: store an off_t instead.
    @property
    def offset(self):
        return self._offset

    @offset.setter
    def offset(self, value):
        self._offset = self._off_t(value.value)
