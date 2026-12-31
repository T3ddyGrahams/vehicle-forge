"""Read exposed vehicle sound effects into bounded, temporary preview buffers.

No archive traversal, registry mounts or files written. The association of a
loose folder with a voice belongs to the local listener, never to the package.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import threading
import time
import wave

import numpy as np

from .synth import BLOCK, RATE
from .player import Output
from .levels import PCMFeed

MAX_SECONDS = 30
MAX_BYTES = 32 * 1024 * 1024
MAX_FILES = 256
MASK = (1 << 28) - 1
SUFFIXES = {".wav", ".xma", ".opus", ".ogg", ".awc"}


@dataclass(frozen=True)
class Clip:
    file: Path
    stamp: tuple
    title: str
    encoding: str
    offset: int = 0
    size: int = 0
    frames: int = 0
    rate: int = 0

    @property
    def compressed(self):
        return self.encoding in {"Opus", "XMA2", "AWC XMA2", "AWC Opus"}

    @property
    def label(self):
        return self.title + " · " + self.encoding


def stamp(path):
    if not path.is_absolute() or path.is_symlink() or str(path).startswith(("//", "\\\\")):
        raise ValueError("Choose a local sound file.")
    s = path.stat()
    if not stat.S_ISREG(s.st_mode) or not 0 < s.st_size <= MAX_BYTES:
        raise ValueError("Use a nonempty local sound effect up to 32 MiB.")
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _name(path):
    return re.sub(r"[_-]+", " ", path.stem)[:100].strip() or "Sound effect"


def _bank(file, fingerprint):
    """ADAT sound records only. Exclude streamed/music layouts and unrecognized flags."""
    bad = ValueError("Use an exposed, uncompressed sound bank or its individual WAV files.")
    with file.open("rb") as stream:
        raw = stream.read(16)
        if len(raw) != 16:
            raise bad
        magic, flags, count, end = struct.unpack("<4sIII", raw)
        if (magic != b"ADAT" or flags not in (0xFF020001, 0xFF210001, 0xFF610001)
                or not 0 < count <= 2048 or not 16 < end <= min(256*1024, fingerprint[2])):
            raise bad
        raw += stream.read(end - 16)
        pos = 16 + (4 if flags & (1 << 22) else 0)
        if len(raw) != end:
            raise bad
        indices = None
        if flags & (1 << 16):
            if pos + 2 * count > end:
                raise bad
            indices = struct.unpack_from(f"<{count}H", raw, pos)
            pos += 2 * count
        if flags & (1 << 21):
            pos += 4 * (count + 1)
        if pos + 4*count > end:
            raise bad
        sounds = struct.unpack_from(f"<{count}I", raw, pos)
        pos += 4*count
        if pos + 8*sum(word >> 29 for word in sounds) != end:
            raise bad
        out, seen, first = [], set(), 0
        for number, word in enumerate(sounds):
            tags = {}
            if indices is not None and indices[number] != first:
                raise bad
            for _ in range(word >> 29):
                tag = struct.unpack_from("<Q", raw, pos)[0]
                first += 1
                pos += 8
                kind, length, at = tag >> 56, (tag >> 28) & MASK, tag & MASK
                if kind in tags or kind == 0x48 or at < end or at + length > fingerprint[2]:
                    raise bad
                tags[kind] = at, length
            if 0x76 not in tags or 0x55 not in tags:
                continue
            at, length = tags[0x76]
            if length != 32:
                raise bad
            stream.seek(at)
            info = stream.read(32)
            if len(info) != 32:
                raise bad
            frames, _, rate = struct.unpack_from("<IIH", info)
            data, size = tags[0x55]
            codec = info[28]
            stream_id = word & 0x1FFFFFFF
            if stream_id in seen or not (size and 8000 <= rate and frames):
                raise bad
            seen.add(stream_id)
            if codec == 11:
                rate = 48000
            if codec not in (0, 5, 11) or frames > MAX_SECONDS*rate:
                continue
            if (codec == 0 and size != 2*frames) or (codec == 5 and size % 2048):
                raise bad
            out.append(Clip(file, fingerprint, f"{_name(file)} · {stream_id:08x}",
                            {0:"AWC PCM",5:"AWC XMA2",11:"AWC Opus"}[codec], data, size, frames, rate))
        if not out:
            raise ValueError("No supported short effects in this bank. Use individual PCM WAVs or Ogg Opus.")
        return out


def inspect(path):
    path = Path(path)
    fingerprint = stamp(path)
    ext = path.suffix.casefold()
    if ext == ".awc":
        return _bank(path, fingerprint)
    encoding = {".wav":"WAV", ".xma":"XMA2", ".opus":"Opus", ".ogg":"Opus"}.get(ext)
    if not encoding:
        raise ValueError("Choose WAV, XMA2, Ogg Opus or an exposed AWC sound bank.")
    return [Clip(path, fingerprint, _name(path), encoding)]


def library(directory, voice):
    """Exact local folder or filename only. No fuzzy profile assignment."""
    if not directory or not isinstance(voice,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", voice):
        return (), ()
    root = Path(directory)
    if not root.is_absolute() or str(root).startswith(("//", "\\\\")):
        raise ValueError("Choose a local engine sound folder.")
    root = root.resolve(strict=True)
    folder = root / voice
    choices, errors = [], []
    sources = [root / (voice + ext) for ext in sorted(SUFFIXES)]
    if folder.is_dir() and folder.resolve(strict=True).parent == root and not folder.is_symlink():
        for i, name in enumerate(folder.iterdir()):
            if i>=MAX_FILES:
                errors.append(f"Subfolder limited to {MAX_FILES} entries.")
                break
            if name.suffix.casefold() in SUFFIXES:
                sources.append(name)
    for path in sorted(sources):
        try:
            if not path.is_file() or not path.resolve(strict=True).is_relative_to(root):
                continue
            choices.extend(inspect(path))
            if len(choices)>=MAX_FILES:
                break
        except (ValueError, OSError) as exc:
            errors.append(f"{path.name} · {exc}")
    return tuple(choices[:MAX_FILES]), tuple(errors)


def _pcm(data):
    with wave.open(io.BytesIO(data), "rb") as f:
        channels, width, rate, count, compression, _ = f.getparams()
        if (compression != "NONE" or channels not in (1,2) or width not in (1,2,3,4)
                or not 8000 <= rate <= 192000 or not 0 < count <= MAX_SECONDS * rate):
            raise ValueError("Use a mono or stereo PCM WAV up to 30 seconds.")
        raw = f.readframes(count)
    if len(raw) != channels*width*count:
        raise ValueError("Truncated WAV data.")
    if width == 3:
        t = np.frombuffer(raw, np.uint8).reshape(-1,3)
        samples = t[:,2].view(np.int8).astype(np.int32)*65536 + t[:,1].astype(np.int32)*256 + t[:,0]
    elif width == 1:
        samples = np.frombuffer(raw, np.uint8).astype(np.int16)-128
    else:
        samples = np.frombuffer(raw, "<i"+str(width))
    return samples.astype(np.float32).reshape(-1,channels) / float(1 << (width*8-1)), rate


def _xma_wave(clip, data):
    # A single mono sound as a linear stream, no playback loop or seek points.
    if clip.frames<=0 or not 8000<=clip.rate<=65535:
        raise ValueError("Invalid XMA2 sample timing.")
    speed = round(len(data)*clip.rate/clip.frames)
    if not 0 < speed < (1 << 32):
        raise ValueError("Unsupported XMA2 data rate.")
    fmt = struct.pack("<HHIIHHH", 0x166,1,clip.rate,speed,2,16,34)
    fmt += struct.pack("<H7IBBH", 1,4,clip.frames,len(data),0,clip.frames,0,0,0,4,1)
    body = b"WAVEfmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I",len(data)) + data
    return b"RIFF" + struct.pack("<I",len(body)) + body


def _opus_frames(packet):
    """Read duration from an Opus TOC, in the container's 48 kHz clock (RFC 6716)."""
    if not packet:
        raise ValueError("Missing Opus packet.")
    config = packet[0] >> 3
    code = packet[0] & 3
    if config < 12:
        samples = (480,960,1920,2880)[config & 3]
    elif config < 16:
        samples = (480,960)[config & 1]
    else:
        samples = (120,240,480,960)[config & 3]
    frames = (1,2,2,(packet[1]&63 if len(packet)>1 else 0))[code]
    if not 0 < samples*frames <= 5760:
        raise ValueError("Invalid Opus duration.")
    return samples*frames


def _ogg_crc_table():
    table = []
    for value in range(256):
        crc = value << 24
        for _ in range(8):
            crc = (crc << 1) ^ (0x04c11db7 if crc & 0x80000000 else 0)
        table.append(crc & 0xffffffff)
    return table


def _wrap_opus(data, frames, stop):
    """Wrap a loose mono vehicle effect in RAM, one complete packet per page.

    Sound layout per ViceRPF's AWC format notes, container per RFCs 3533/7845.
    The pre-skip is the common encoder delay. Playback is a local reference.
    """
    if not 0 < frames <= MAX_SECONDS*48000:
        raise ValueError("Invalid sound duration.")
    table = _ogg_crc_table()
    result = bytearray()

    def page(payload, seq, position, flags=0):
        runs, end = divmod(len(payload),255)
        header = struct.pack("<4sBBQIIIB",b"OggS",0,flags,position,1,seq,0,runs+1)
        raw = bytearray(header+bytes([255])*runs+bytes([end])+payload)
        crc=0
        for n in raw:
            crc=((crc << 8)&0xffffffff) ^ table[(crc >> 24)^n]
        struct.pack_into("<I",raw,22,crc)
        result.extend(raw)

    delay = 312
    page(b"OpusHead"+struct.pack("<BBHIhB",1,1,delay,48000,0,0),0,0,2)
    page(b"OpusTags"+struct.pack("<II",0,0),1,0)
    position,seq = 0,2
    for start in range(0,len(data),2048):
        if stop.is_set():
            raise ValueError("Sound decoding stopped.")
        buf = data[start:start+2048]
        at = 0
        while at+2<=len(buf):
            size, = struct.unpack_from("<H",buf,at)
            at += 2
            if not size or at+size>len(buf):
                break
            packet = buf[at:at+size]
            at += size
            position += _opus_frames(packet)
            last = position >= frames + delay
            page(packet,seq,min(position,frames+delay),4 if last else 0)
            if last:
                return bytes(result)
            seq += 1
    raise ValueError("Incomplete Opus sound effect.")


def decoder_id(path):
    """Only an explicitly selected local FFmpeg installation may decode these clips."""
    tool = Path(path)
    if (not tool.is_absolute() or tool.name.casefold() not in ("ffmpeg.exe","ffmpeg")
            or str(tool).startswith(("//","\\\\")) or not tool.is_file() or tool.is_symlink()
            or not 0 < tool.stat().st_size <= 512*1024*1024):
        raise ValueError("Choose a trusted, installed FFmpeg executable on a local drive.")
    with tool.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _decode_external(clip, data, decoder, stop):
    if not decoder or not decoder[0] or not decoder[1]:
        raise ValueError("For XMA2 or Opus, select a trusted FFmpeg in Audio settings or use a PCM WAV.")
    exe, identity = decoder
    if decoder_id(exe) != identity:
        raise ValueError("The chosen FFmpeg changed. Review it in Audio settings.")
    if clip.encoding == "AWC XMA2":
        data = _xma_wave(clip, data)
    if clip.encoding == "AWC Opus":
        data = _wrap_opus(data,clip.frames,stop)
    opus = clip.encoding in ("AWC Opus","Opus")
    if opus:
        if data[:4] != b"OggS" or b"OpusHead" not in data[:256]:
            raise ValueError("Expected Ogg Opus.")
    elif data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("Expected XMA2 in a WAVE container.")
    # Pipe input and PCM output only. No file/URL protocols, playlists, user
    # arguments or implicit executable discovery in a project directory.
    args = [exe, "-hide_banner", "-loglevel", "error", "-nostdin", "-protocol_whitelist", "pipe",
            "-threads", "1", "-f", "ogg" if opus else "wav", "-i", "pipe:0",
            "-map", "0:a:0", "-vn", "-sn", "-dn", "-t", str(MAX_SECONDS),
            "-ac", "2", "-ar", str(RATE), "-f", "s16le", "pipe:1"]
    if stop.is_set():
        return np.empty((0,2),np.float32)
    with subprocess.Popen(args,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          cwd=str(Path(exe).parent),creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)) as proc:
        deadline = time.monotonic() + 8.
        while True:
            try:
                pcm = proc.communicate(input=data,timeout=.1)[0]
                break
            except subprocess.TimeoutExpired:
                data = None
                if stop.is_set() or time.monotonic() >= deadline:
                    proc.kill()
                    proc.communicate()
                    raise ValueError("Sound decoding stopped.")
        if proc.returncode or not pcm or len(pcm)%4 or len(pcm)>MAX_SECONDS*RATE*4:
            raise ValueError("This FFmpeg could not decode the selected clip. Try PCM WAV.")
    return np.frombuffer(pcm,"<i2").astype(np.float32).reshape(-1,2)/32768.


def decode(clip, decoder=None, stop=None):
    if stamp(clip.file) != clip.stamp:
        raise ValueError("The sound effect changed. Select it again.")
    with clip.file.open("rb") as stream:
        stream.seek(clip.offset)
        raw = stream.read(clip.size or clip.stamp[2])
    if len(raw)!=(clip.size or clip.stamp[2]) or stamp(clip.file)!=clip.stamp:
        raise ValueError("The sound effect changed during playback setup.")
    if clip.compressed:
        return _decode_external(clip,raw,decoder,stop or threading.Event())
    if clip.encoding == "AWC PCM":
        samples, rate = np.frombuffer(raw,"<i2").astype(np.float32)[:,None]/32768., clip.rate
    else:
        try:
            samples, rate = _pcm(raw)
        except (wave.Error, EOFError, struct.error, OverflowError) as exc:
            raise ValueError("Use an uncompressed PCM WAV sound effect.") from exc
    if rate!=RATE:
        indices = np.arange(max(1, round(len(samples)*RATE/rate)), dtype=float) * (rate/RATE)
        pos = np.arange(len(samples))
        samples = np.column_stack([np.interp(indices,pos,c).astype(np.float32) for c in samples.T])
    return np.repeat(samples,2,axis=1) if samples.shape[1]==1 else samples

class Playback:
    """A single disposable reader/WinMM writer for the browser's current A or B.

    Decode away from Qt. No resource is kept between plays. A device is opened
    only after every requested layer is ready and closed on every exit path.
    """
    def __init__(self, clips, *, gain, loop=False, device="", decoder=None):
        self.clips = tuple(clips)
        if not 1 <= len(self.clips) <= 2:
            raise ValueError("Select one sound or two layers.")
        self.stop_event = threading.Event()
        self.thread = threading.Thread(target=self._play,name="Sound effect preview",daemon=True)
        self.levels = PCMFeed(RATE)
        self.gain, self.loop, self.device, self.decoder = gain, loop, device, decoder
        self.paused = False
        self.position = self.frames = 0
        self.error = ""

    def start(self):
        self.thread.start()

    def cancel(self):
        self.stop_event.set()

    def close(self):
        self.cancel()
        if self.thread.ident is not None:
            self.thread.join(timeout=.045)

    def _play(self):
        status = "stopped"
        try:
            tracks = []
            for clip in self.clips:
                if self.stop_event.is_set():
                    return
                tracks.append(decode(clip,self.decoder,self.stop_event))
            if self.stop_event.is_set():
                return
            self.frames = max(map(len, tracks))
            if self.frames < 1:
                raise ValueError("The clip has no playable samples.")
            out = Output(preview_device=self.device)
            try:
                gain = 0.
                deadline = time.monotonic() + 2.
                while not self.stop_event.is_set():
                    if self.paused:
                        if self.levels.status != "paused":
                            pos = max(0, self.position - out.queued()*BLOCK)
                            out.stop()
                            self.position = pos
                            gain = 0.
                            self.levels.set_status("paused")
                        self.stop_event.wait(.01)
                        deadline = time.monotonic() + 2.
                        continue
                    if self.position >= self.frames and not self.loop:
                        if not out.queued():
                            status = "ended"
                            break
                        ready = False
                    else:
                        ready = out.ready()
                    if not ready:
                        if time.monotonic()>deadline:
                            raise ValueError("Audio output stopped responding.")
                        self.stop_event.wait(.002)
                        continue
                    deadline = time.monotonic()+2.
                    if self.position >= self.frames:
                        self.position = 0
                    block = np.zeros((BLOCK,2),np.float32)
                    used = 0
                    while used < BLOCK:
                        count = min(BLOCK-used, self.frames-self.position)
                        for track in tracks:
                            part = track[self.position:self.position+count]
                            block[used:used+len(part)] += part
                        self.position += count
                        used += count
                        if self.position == self.frames:
                            if not self.loop:
                                break
                            self.position = 0
                    target = min(1.,max(0.,float(self.gain))) / len(tracks)
                    if gain != target:
                        block *= np.linspace(gain,target,BLOCK,dtype=np.float32)[:,None]
                        gain = target
                    else:
                        block *= gain
                    out.write(block)
                    self.levels.push(block)
                    self.levels.set_status("playing")
            finally:
                out.close()
        except (OSError,ValueError,TypeError,RuntimeError,AttributeError,OverflowError,struct.error) as error:
            if not self.stop_event.is_set():
                self.error = str(error) or "No sound output available."
                status = "error"
        finally:
            self.levels.set_status(status)
