"""Short interactive auditions with Qurt23's engine and existing Windows output."""
from dataclasses import dataclass
import threading
import numpy as np

from .design import check, draft
from .levels import PCMFeed
from .player import Output
from .synth import BLOCK, RATE, Engine


@dataclass(frozen=True)
class Controls:
    rpm: float
    throttle: float
    gain: float
    interior: bool = False
    device: str = ""
    response: float = 1.


class Audition:
    """One off-UI worker owns the engine and device for this dialog only."""

    def __init__(self, model, data, controls):
        self.model, self.data, self.controls = model, dict(data), controls
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._play, name="Engine audition", daemon=True)
        self.error = None
        self.rpm = 0
        self.levels = PCMFeed(RATE)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop_event.set()
        if self.thread.ident is not None:
            self.thread.join()

    def _play(self):
        try:
            sound = draft(self.model, self.data)
            check(sound)
            engine = Engine(sound)
            engine.warm(.5, .25)
            idle, red = (sound["engine"][k] for k in ("idle_rpm", "redline_rpm"))
            rpm, gain = idle, 0.
            if self.stop_event.is_set():
                return
            output = Output(preview_device=self.controls.device) if self.controls.device else Output()
            try:
                while not self.stop_event.is_set():
                    if not output.ready():
                        self.stop_event.wait(.002)
                        continue
                    controls = self.controls
                    # A moving target gives a smooth pull/lift even on a busy UI thread.
                    step = (red - idle) * (BLOCK / RATE) * controls.response / (2.5 if controls.rpm > rpm else 1.8)
                    rpm += max(-step, min(step, controls.rpm - rpm))
                    self.rpm = round(rpm)
                    block = engine.step(rpm, controls.throttle, True, interior=controls.interior)
                    if not np.isfinite(block).all():
                        raise ValueError("This engine produced invalid samples. Check its parameters.")
                    # Auditions use a draft, before the slower CLI calibration. Limit
                    # the draft's peaks first, so even extreme inputs respect volume.
                    gain += max(-.05, min(.05, controls.gain - gain))
                    samples = gain * np.tanh(block)
                    output.write(samples)
                    self.levels.push(samples, rpm=self.rpm)
            finally:
                output.close()
        except (OSError, ValueError, RuntimeError, AttributeError, KeyError) as exc:
            self.error = str(exc)
        finally:
            self.levels.set_status("error" if self.error is not None else "stopped")
