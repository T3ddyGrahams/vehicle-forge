"""Plays finished sounds beside a running game. Reads the telemetry log, writes to the Windows audio device, changes nothing in
the game. Several cars can be given; only the one that is driven is heard."""
import ctypes as c
from ctypes import wintypes as w
from collections import deque
from dataclasses import replace
from pathlib import Path
import time

import numpy as np

from .control import Control, Row
from .synth import BLOCK, RATE, Engine

STALE_MS, FROZEN_MS, RESUME_MS = 180, 100, 160


def parse(line, now, model):
    """wall ms, game ms, km/h, model, engine, throttle key, brake key, rpm -> Row, or None for anything but a fresh row of this car."""
    fields = line.strip().split(",")
    if len(fields) != 8 or fields[3] != model or any(value not in ("0", "1") for value in fields[4:7]):
        return None
    try:
        wall, game, speed, rpm = int(fields[0]), int(fields[1]), float(fields[2]), float(fields[7])
    except ValueError:
        return None
    on = fields[4] == "1"
    if not 0 <= now - wall < STALE_MS or game <= 0 or not 0 <= speed < 500 or on and not 300 <= rpm <= 12000:
        return None
    return Row(game, speed, rpm if on else 0.0, on, float(fields[5]), fields[6] == "1")


class Menu:
    """Keeps the sound off for as long as the pause menu may be open.

    The VISE headers document no call that tells whether the menu is open: is_clock_paused is the clock of the game world, and
    _GET_PAUSE_STATE_FLAGS has neither a signature nor a meaning there. The game timer may go on behind the menu. So the menu
    counts as open after Escape, after a lost focus and when a moving car stands still in the data, and it stays open until
    the car does something that needs a driver at the controls. In doubt there is silence."""

    def __init__(self):
        self.open, self.rows, self.absent = False, deque(), None

    def suspect(self):
        self.open = True
        self.rows.clear()

    def seat(self, game, present):
        """Getting into a car is proof: it takes a second and cannot be done from a menu."""
        if present:
            if self.absent is not None and game - self.absent >= 1000:
                self.open = False
                self.rows.clear()
            self.absent = None
        elif self.absent is None or game < self.absent:
            self.absent = game

    def step(self, row):
        """Feed one row of the driven car, None if there is none."""
        rows = self.rows
        if row is None or rows and not 0 <= row.ms - rows[-1].ms <= 250:
            rows.clear()
        if row is None or rows and row.ms == rows[-1].ms:
            return
        rows.append(row)
        while rows[-1].ms - rows[0].ms > 600:
            rows.popleft()
        if not self.open:
            # In recorded drives two rows of a moving car were never equal.
            last = list(rows)[-3:]
            if len(last) == 3 and row.on and row.speed > 3 and all((old.speed, old.rpm) == (row.speed, row.rpm) for old in last):
                self.suspect()
            return
        span, first = row.ms - rows[0].ms, rows[0]
        started = any(not old.on for old in rows) and row.on
        pulls = span >= 400 and row.speed - first.speed >= 0.0072 * span and row.rpm - first.rpm >= 100       # 2 m/s2
        # Behind a menu the throttle key moves a selection and the car loses speed or stands still.
        held = span >= 500 and all(old.throttle > 0.3 for old in rows) and row.speed > max(3, first.speed)
        keyed = list(rows)[-6:]
        revs = (len(keyed) == 6 and all(old.throttle > 0.3 for old in keyed) and row.rpm - keyed[0].rpm >= 300 and row.speed >= keyed[0].speed
                and all(new.rpm >= old.rpm for old, new in zip(keyed, keyed[1:])))
        if started or row.on and first.on and (pulls or held or revs):
            self.open = False
            rows.clear()


class Gate:
    """Silence at once when the game loses focus, stops or changes the car. Sound returns after two fresh ticks and 160 ms."""

    def __init__(self):
        self.game, self.moved, self.resume, self.ticks, self.open = None, 0, 0, 0, False

    def close(self, now):
        self.game, self.ticks, self.resume, self.open = None, 0, now + RESUME_MS, False

    def step(self, now, row, allowed):
        if not allowed or row is None or self.game is not None and row.ms < self.game:
            self.close(now)
            return False
        if self.game is None:
            self.game, self.moved = row.ms, now
        elif row.ms > self.game:
            self.game, self.moved = row.ms, now
            self.ticks += now >= self.resume
            self.open = self.open or self.ticks >= 2
        if now - self.moved >= FROZEN_MS:
            self.close(now)
        return self.open


class Log:
    """Last complete line of the newest log of one game process."""

    def __init__(self, folder, pid):
        self.folder, self.pattern, self.path, self.look = Path(folder), f"engine-telemetry-{pid}-*.csv", None, 0

    def line(self, now):
        try:
            if now >= self.look:
                self.look = now + 1000
                self.path = max(self.folder.glob(self.pattern), key=lambda path: path.stat().st_mtime_ns, default=None)
            if self.path is None:
                return ""
            with self.path.open("rb") as stream:
                stream.seek(max(0, stream.seek(0, 2) - 1024))
                lines = stream.read().split(b"\n")
            return lines[-2].decode("ascii") if len(lines) > 1 else ""
        except (OSError, UnicodeError):
            return ""


class Format(c.Structure):
    _pack_ = 2
    _fields_ = [("tag", w.WORD), ("channels", w.WORD), ("rate", w.DWORD), ("average", w.DWORD), ("align", w.WORD), ("bits", w.WORD), ("extra", w.WORD)]


class Header(c.Structure):
    _fields_ = [("data", c.c_void_p), ("length", w.DWORD), ("recorded", w.DWORD), ("user", c.c_size_t), ("flags", w.DWORD), ("loops", w.DWORD),
                ("next", c.c_void_p), ("reserved", c.c_size_t)]


class _WaveCaps(c.Structure):
    """WAVEOUTCAPSW as returned by the existing WinMM playback backend."""
    _fields_ = [("manufacturer", w.WORD), ("product", w.WORD), ("version", w.DWORD),
                ("name", w.WCHAR * 32), ("formats", w.DWORD), ("channels", w.WORD),
                ("reserved", w.WORD), ("support", w.DWORD)]


def preview_devices(winmm=None):
    """Map unique output descriptions to current WinMM indices without opening a device.

    Windows can reorder the indices after a reconnect. Never persist one or
    silently route an explicit choice to a different device on ambiguity.
    """
    if winmm is None:
        if not hasattr(c, "WinDLL"):
            return {}
        winmm = c.WinDLL("winmm")
    found = {}
    for index in range(winmm.waveOutGetNumDevs()):
        caps = _WaveCaps()
        if winmm.waveOutGetDevCapsW(index, c.byref(caps), c.sizeof(caps)) or not caps.name:
            continue
        key = f"{caps.manufacturer}.{caps.product}.{caps.name}"
        found[key] = (index, caps.name) if key not in found else None
    return {key: pair for key, pair in found.items() if pair is not None}


class Output:
    """Queue of 10 ms buffers. It starts with five and grows by one after every dropout, so a busy PC gets a little more delay
    instead of gaps."""

    def __init__(self, depth=5, most=12, *, preview_device=""):
        self.winmm, self.device, self.depth = c.WinDLL("winmm"), c.c_void_p(), depth
        layout = Format(1, 2, RATE, RATE * 4, 4, 16, 0)
        device_id = -1
        if preview_device:
            choice = preview_devices(self.winmm).get(preview_device)
            if choice is None:
                raise OSError("Preview device unavailable. Choose an output in Settings > Audio.")
            device_id = choice[0]
        if self.winmm.waveOutOpen(c.byref(self.device), device_id, c.byref(layout), None, None, 0):
            raise OSError("No audio device")
        self.ring, self.index, self.streak, self.blocks, self.dropouts = [], 0, 0, 0, 0
        for _ in range(most):
            data = c.create_string_buffer(BLOCK * 4)
            header = Header(c.addressof(data), BLOCK * 4)
            if self.winmm.waveOutPrepareHeader(self.device, c.byref(header), c.sizeof(header)):
                self.close()
                raise OSError("The audio device refused a buffer")
            self.ring.append((data, header))

    def queued(self):
        return sum(bool(header.flags & 16) for _, header in self.ring)

    def ready(self):
        return self.queued() < self.depth and not self.ring[self.index][1].flags & 16

    def write(self, samples):
        if self.streak >= self.depth and not self.queued():
            self.dropouts += 1
            self.depth = min(self.depth + 1, len(self.ring))
        data, header = self.ring[self.index]
        data.raw = np.rint(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
        if self.winmm.waveOutWrite(self.device, c.byref(header), c.sizeof(header)):
            raise OSError("The audio device is gone")
        self.index, self.streak, self.blocks = (self.index + 1) % len(self.ring), self.streak + 1, self.blocks + 1

    def stop(self):
        self.winmm.waveOutReset(self.device)
        self.streak = 0

    def close(self):
        self.winmm.waveOutReset(self.device)
        for _, header in self.ring:
            self.winmm.waveOutUnprepareHeader(self.device, c.byref(header), c.sizeof(header))
        self.winmm.waveOutClose(self.device)


class Car:
    def __init__(self, sound):
        self.model, self.engine, self.control = sound["model"], Engine(sound), Control(sound)

    def reset(self):
        self.engine.reset()
        self.control.reset()

    def block(self, row):
        self.control.observe(row)
        return self.engine.step(**self.control.block())


class Session:
    """Decides for every moment what is heard. Whenever it is silence, the queued sound is thrown away."""

    def __init__(self, cars, output):
        self.cars, self.output = {car.model: car for car in cars}, output
        self.gate, self.menu, self.playing, self.sounding = Gate(), Menu(), None, False

    def step(self, now, line, focused, escape, pedals=None):
        """Returns the seconds to wait before the next call."""
        fields = line.split(",")
        car = self.cars.get(fields[3]) if len(fields) == 8 else None
        row = parse(line, now, car.model) if car else None
        if row is None:
            car = None
        elif focused and not escape and pedals:
            throttle, brake = pedals()
            row = replace(row, throttle=throttle, brake=brake)
        if len(fields) == 8 and fields[1].isdigit():
            self.menu.seat(int(fields[1]), fields[3] in self.cars)
        self.menu.step(row)
        if escape or not focused:
            self.menu.suspect()
        if car is not self.playing:
            self.gate.close(now)
        if not self.gate.step(now, row, not self.menu.open and car is self.playing):
            self.stop()
            self.playing = car
            return 0.008
        if not self.output.ready():
            return 0.002
        self.output.write(car.block(row))
        self.sounding = True
        return 0

    def stop(self):
        if self.sounding:
            self.output.stop()
            self.playing.reset()
        self.sounding = False


def run(pid, folder, sounds):
    """Play until the game process ends. Returns the number of blocks and dropouts."""
    cars, log, output = [Car(sound) for sound in sounds], Log(folder, pid), None
    kernel, user = c.WinDLL("kernel32", use_last_error=True), c.WinDLL("user32")
    kernel.OpenProcess.restype, kernel.GetTickCount64.restype = w.HANDLE, c.c_ulonglong
    kernel.WaitForSingleObject.argtypes, kernel.CloseHandle.argtypes = [w.HANDLE, w.DWORD], [w.HANDLE]
    kernel.CreateMutexW.restype, user.GetForegroundWindow.restype = w.HANDLE, w.HWND
    user.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    mutex = kernel.CreateMutexW(None, False, f"Local\\VehicleForgeEngineSound-{pid}")
    if not mutex or c.get_last_error() == 183:
        if mutex:
            kernel.CloseHandle(mutex)
        raise RuntimeError("Engine sound already plays for this game process")
    process = kernel.OpenProcess(0x100000, False, pid)                 # SYNCHRONIZE: enough to notice its end
    if not process:
        kernel.CloseHandle(mutex)
        raise RuntimeError("There is no such game process")
    def pedals():
        # Transient hints only while driving a selected car in the foreground. Never persisted.
        throttle = bool(user.GetAsyncKeyState(ord("W")) & 0x8000)
        brake = bool((user.GetAsyncKeyState(ord("S")) | user.GetAsyncKeyState(0x20)) & 0x8000)
        return float(throttle), brake

    c.WinDLL("winmm").timeBeginPeriod(1)
    try:
        c.WinDLL("avrt").AvSetMmThreadCharacteristicsW("Pro Audio", c.byref(w.DWORD()))      # the game keeps every core busy
    except OSError:
        pass
    try:
        output = Output()
        session = Session(cars, output)
        while kernel.WaitForSingleObject(process, 0) == 258:
            now, owner = kernel.GetTickCount64(), w.DWORD()
            user.GetWindowThreadProcessId(user.GetForegroundWindow(), c.byref(owner))
            focused = owner.value == pid
            escape = focused and bool(user.GetAsyncKeyState(0x1B) & 0x8001)
            wait = session.step(now, log.line(now), focused, escape, pedals)
            if wait:
                time.sleep(wait)
        session.stop()
        return output.blocks, output.dropouts
    finally:
        if output:
            output.close()
        c.WinDLL("winmm").timeEndPeriod(1)
        kernel.CloseHandle(process)
        kernel.CloseHandle(mutex)
