import time
import unittest

from nabd.leds import Led, LedsSoft


class LedsInterface(LedsSoft):
    # Overrides must be honoured: LedsSoft used to read its own class
    # attributes, ignoring LedsNeoPixel's PULSING_RATE.
    PULSING_RATE = 0.05
    PULSING_STEPS = 10

    def __init__(self):
        super().__init__()
        self.calls = []

    def do_set(self, led, red, green, blue):
        self.calls.append(("do_set", led, red, green, blue))

    def do_show(self):
        self.calls.append("do_show")


class TestLeds(unittest.TestCase):
    def setUp(self):
        self.leds = LedsInterface()

    def tearDown(self):
        self.leds.stop()

    def test_set1(self):
        self.leds.set1(0, 10, 20, 30)
        time.sleep(0.1)
        self.assertEqual(
            self.leds.calls, [("do_set", 0, 10, 20, 30), "do_show"]
        )

    def test_setall(self):
        self.leds.setall(10, 20, 30)
        time.sleep(0.1)
        self.assertEqual(
            self.leds.calls,
            [
                ("do_set", Led.BOTTOM, 10, 20, 30),
                ("do_set", Led.RIGHT, 10, 20, 30),
                ("do_set", Led.CENTER, 10, 20, 30),
                ("do_set", Led.LEFT, 10, 20, 30),
                ("do_set", Led.NOSE, 10, 20, 30),
                "do_show",
            ],
        )

    def test_pulse(self):
        # Cosine pulse in PULSING_STEPS (10) steps: slow near black and near
        # the color, black again after 20 steps, then it starts over.
        self.leds.pulse(Led.BOTTOM, 100, 0, 200)
        time.sleep(1.3)
        up = [0, 2, 10, 21, 35, 50, 65, 79, 90, 98, 100]
        levels = up + up[-2::-1] + up[1:3]
        calls = self.leds.calls[: 2 * len(levels)]
        self.assertEqual({call[1] for call in calls[::2]}, {Led.BOTTOM})
        self.assertEqual([call[2] for call in calls[::2]], levels, "red")
        self.assertEqual([call[3] for call in calls[::2]], [0] * len(levels))
        self.assertEqual(
            [call[4] for call in calls[::2]],
            [0, 5, 19, 41, 69, 100, 131, 159, 181, 195, 200]
            + [195, 181, 159, 131, 100, 69, 41, 19, 5, 0]
            + [5, 19],
            "blue",
        )
        self.assertEqual(calls[1::2], ["do_show"] * len(levels))
