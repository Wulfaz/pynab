import ctypes
import unittest
from ctypes.util import find_library
from pathlib import Path
from types import SimpleNamespace

from nabd.mpg123_compat import Mpg123, use_64bit_off_t

SOUND = Path(__file__).parents[2] / "nabclockd/sounds/wakeup/Respiration01.mp3"


def fake_function(name):
    return SimpleNamespace(name=name, restype=ctypes.c_int)


class TestUse64BitOffT(unittest.TestCase):
    def test_lib_with_plain_names_is_unchanged(self):
        open_function = fake_function("mpg123_open")
        lib = SimpleNamespace(
            mpg123_open=open_function,
            mpg123_open_64=fake_function("mpg123_open_64"),
        )
        self.assertFalse(use_64bit_off_t(lib))
        self.assertIs(lib.mpg123_open, open_function)

    def test_lib_with_only_64bit_names(self):
        # libmpg123 on Debian 13 armhf
        lib = SimpleNamespace(
            **{
                f"mpg123_{name}_64": fake_function(f"mpg123_{name}_64")
                for name in ("open", "decode_frame", "length", "framelength")
            }
        )
        self.assertTrue(use_64bit_off_t(lib))
        self.assertEqual(lib.mpg123_open.name, "mpg123_open_64")
        self.assertEqual(
            lib.mpg123_decode_frame.name, "mpg123_decode_frame_64"
        )
        self.assertEqual(lib.mpg123_length.restype, ctypes.c_int64)
        self.assertEqual(lib.mpg123_framelength.restype, ctypes.c_int64)


@unittest.skipIf(find_library("mpg123") is None, "libmpg123 is missing")
class TestDecode(unittest.TestCase):
    def test_decode_file(self):
        mp3 = Mpg123(str(SOUND))
        rate, channels, encoding = mp3.get_format()
        self.assertGreater(rate, 0)
        self.assertGreater(len(b"".join(mp3.iter_frames())), 0)
        self.assertIsInstance(mp3.offset, mp3._off_t)

    def test_decode_feed(self):
        mp3 = Mpg123()
        mp3.feed(SOUND.read_bytes())
        self.assertGreater(len(b"".join(mp3.iter_frames())), 0)
