import abc
import math
import time
from enum import Enum, unique
from threading import Condition, Lock, Thread


@unique
class Led(Enum):
    BOTTOM = 4
    RIGHT = 3  # when looking at the rabbit
    CENTER = 2
    LEFT = 1
    NOSE = 0


class Leds(object, metaclass=abc.ABCMeta):
    """Interface for leds"""

    @abc.abstractmethod
    def set1(self, led, red, green, blue):
        """
        Set the color of a given led.
        """
        raise NotImplementedError("Should have implemented")

    @abc.abstractmethod
    def pulse(self, led, red, green, blue):
        """
        Set a given led to pulse to a given color.
        """
        raise NotImplementedError("Should have implemented")

    @abc.abstractmethod
    def setall(self, red, green, blue):
        """
        Set the color of every led.
        """
        raise NotImplementedError("Should have implemented")

    def stop(self):
        """
        Stop the leds thread, if any.
        """


class LedsSoft(Leds, metaclass=abc.ABCMeta):
    """
    Base implementation with software pulsing.
    """

    # A pulse goes from black to the color in PULSING_STEPS steps, one every
    # PULSING_RATE seconds, then back (2 s each way). Subclasses can override
    # both. Few steps make the heartbeat visibly jerky (upstream #458).
    PULSING_RATE = 0.050  # every 50ms
    PULSING_STEPS = 40  # number of steps to reach target color

    def __init__(self):
        # Brightness at each step of a pulse, from 0 to 1 and back: a
        # cosine, slow near black and near the color, like breathing. A
        # linear ramp only touches the color for one short step, which looks
        # dimmer.
        steps = self.PULSING_STEPS
        self.pulse_curve = [
            (1 - math.cos(math.pi * step / steps)) / 2
            for step in range(2 * steps)
        ]
        self.condition = Condition()
        self.pending = []
        self.pulsing = {}
        self.pending_lock = Lock()
        self.last_pulse = None
        self.running = True
        self.thread = Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        with self.condition:
            while self.running:
                show = False
                with self.pending_lock:
                    for cmd, led, (r, g, b) in self.pending:
                        if cmd == "pulse":
                            self.do_set(led, 0, 0, 0)
                            show = True
                            if self.last_pulse is None:
                                self.last_pulse = time.time()
                            self.pulsing[led] = ((r, g, b), 0)
                        elif cmd == "set":
                            if led in self.pulsing:
                                del self.pulsing[led]
                            self.do_set(led, r, g, b)
                            show = True
                    self.pending = []
                next_pulse = None
                if len(self.pulsing) > 0:
                    now = time.time()
                    next_pulse = self.last_pulse + self.PULSING_RATE
                    if now >= next_pulse:
                        self.last_pulse = next_pulse
                        next_pulse = next_pulse + self.PULSING_RATE
                        new_pulsing = {}
                        for led, ((r, g, b), step) in self.pulsing.items():
                            step = (step + 1) % len(self.pulse_curve)
                            level = self.pulse_curve[step]
                            self.do_set(
                                led,
                                round(r * level),
                                round(g * level),
                                round(b * level),
                            )
                            show = True
                            new_pulsing[led] = ((r, g, b), step)
                        self.pulsing = new_pulsing
                else:
                    self.last_pulse = None
                if show:
                    self.do_show()
                timeout = None
                if next_pulse is not None:
                    delta = next_pulse - time.time()
                    timeout = max(0, delta)
                self.condition.wait(timeout=timeout)

    def set1(self, led, red, green, blue):
        with self.pending_lock:
            self.pending.append(("set", led, (red, green, blue)))
        with self.condition:
            self.condition.notify()

    def pulse(self, led, red, green, blue):
        with self.pending_lock:
            self.pending.append(("pulse", led, (red, green, blue)))
        with self.condition:
            self.condition.notify()

    def setall(self, red, green, blue):
        with self.pending_lock:
            for led in list(Led):
                self.pending.append(("set", led, (red, green, blue)))
        with self.condition:
            self.condition.notify()

    def stop(self):
        with self.condition:
            self.running = False
            self.condition.notify()
        self.thread.join()

    @abc.abstractmethod
    def do_set(self, led, red, green, blue):
        """
        Actually set a led.
        """

    @abc.abstractmethod
    def do_show(self):
        """
        Show all leds at once.
        """
