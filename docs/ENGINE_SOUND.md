# Engine sound

## Native profiles in Studio

Open **Engine Sound → In-game audio**. Use **Restore donor sound** for the game default or **Compare sounds…** for an independent native voice. The default may be generic for an independent model. Sound changes leave the structural donor, seats, gears and handling in place.

Studio checks the original `audio.rpf` and `packs.rpf` metadata. The supported game build exposes 180 road profiles. Search by vehicle or effect route. Filter combustion, electric, dual, turbo, intake or supercharger routes and click a heading to sort. An audio route describes the sound configuration. It cannot establish the physical equipment on a car.

The recommendation explains matches to the source reference, shared audio links, vehicle class and available drive data such as gears and inertia. Geometry has no weight. Tied candidates stay equal and a dash indicates missing information. Choose **Use profile**, save, compile and install, then restart through Vise Forge. **Use default sound** removes the choice on the next compile and install. The package stores the voice ID. Startup checks the names and both original vehicle indices before staging private audio metadata.

## Listen and compare

1. Select the profile and use **Open…** for short, authorized local vehicle effects. You can also choose a local directory in **Settings → Audio → Local engine samples**. Use the exact profile ID as a file stem or subfolder. For example, put `idle.wav` and `start.wav` in the subfolder named for that ID.
2. Select a clip. **Play**, **Pause**, **Stop**, **Loop** and volume control the Studio preview. With several clips you can listen to two layers starting together at equal gain. The mix does not reproduce the game's scheduling.
3. **Pin A** keeps one profile and its current layers for comparison. Select another clip or profile and use **Play A** and **Play B**. Choosing an audition clip never changes the vehicle. Only **Use profile** applies a voice.

The supported archive reader identifies profiles and effect routes. It cannot supply an isolated recording for each voice or reconstruct the game's RPM, pitch and load transitions. A local recording is a listening reference. Without one you can still select every supported voice. There is no synthesized substitute for a missing recording. Local clip selections stay in the comparison window. Neither audio nor decoder paths enter the project or package.

PCM WAV works directly. Choose **Settings → Audio → Choose FFmpeg…** only if you need supported XMA2 in WAVE or Ogg Opus. Review your installed program and confirm its identity. Studio checks that same executable again before decoding and uses memory pipes. If you update FFmpeg, select the new build again. Studio includes no FFmpeg executable or game recordings. Preview limits are 30 seconds, 32 MiB per file and 256 listed effects per profile.

The optional reader also accepts compatible individual mono effects in exposed AWC banks. It reads PCM or asks the selected decoder for XMA2 or Opus. The Opus wrapper assumes 312 samples of encoder delay. Use original Ogg Opus or PCM WAV for accurate starts when a bank uses another delay. XMA2 support depends on the bank layout and the selected decoder. Encrypted, music and multichannel streaming banks are outside this preview path.

Format references for the local reader include the [ViceRPF format notes](https://projects.ethanaldrich.net/vicerpf/FORMAT.txt.html), the [XMA2 header](https://docs.xbox.com/reference/audio/xma2defs/structs/xma2waveformatex), [Ogg pages](https://www.rfc-editor.org/rfc/rfc3533), [Opus packet duration](https://www.rfc-editor.org/rfc/rfc6716) and [Ogg Opus timing](https://www.rfc-editor.org/rfc/rfc7845).

## Experimental engine sound in Studio

Choose **Engine Sound → Qurt23 synth → Edit engine & preview…** for [Qurt23’s optional simulator](https://github.com/zexrox/vehicle-forge/pull/40). Each project keeps its native voice when switching modes. Undo and redo apply to the choice and accepted settings.

- **Source** marks supported, unambiguous engine data in imported project metadata or glTF engine extras. Studio never treats a model name, gear count, top speed, drive force or engine inertia as a cylinder count or measured redline.
- **Estimate** marks a starting value. With no engine data, the editable starting point is an inline four, 2 L and 6,500 RPM. Missing displacement is estimated at 0.5 L per cylinder. Qurt23’s engine model supplies the other defaults. **Project** marks values that differ from source and automatic settings. **Reset to source and estimates** restores these inputs. Cancel leaves the project unchanged.
- Windows preview uses the optional local engine_synth library. Start at low volume. You can change RPM and throttle, accelerate, decelerate, return to idle or switch listening position while playing. Changing engine parameters stops playback. Start again to hear the updated engine. The interactive draft runs before the slower torque and loudness calibration used by the command-line tool.
- Save, compile and install to store a validated engine recipe with this vehicle. **Inspect compiled dependencies** checks the installed recipe and native selection. Switching back to **In-game audio** keeps the editable engine settings in the project and omits the recipe from subsequent packages.

The scope shows samples sent to the output, current playback state, peak and RMS in dBFS and clipping. The synthesis view also shows RPM. Use the scope menu to adjust time and display gain or switch to spectrum or peak hold. Display gain leaves playback volume unchanged.

**In-game synthesis is experimental.** The session requires a verified Vise Forge audio interface, supported voice routes and an available output device. The native voice remains the fallback. A Studio preview alone cannot confirm in-game replacement. The separate historical telemetry experiment below needs its own development plugin. Neither ordinary Studio playback nor the embedded route requires that experiment.

## Create a calibrated sound outside Studio

The optional command-line tool accepts the saved project, an exported vehicle archive, or the installed `package.json` of a vehicle containing an experimental engine recipe. It writes one small sound file without recorded samples. Normal Studio use and donor playback need no audio build tools.

For offline synthesis, activate a Python environment with the existing NumPy and mmh3 dependencies. The optional build
requires CMake 3.20+ and a C++20 compiler. In an x64 Windows developer shell run

~~~powershell
cmake -S . -B build/runtime -A x64 -DENGINE_SOUND=ON
cmake --build build/runtime --config Release
ctest --test-dir build/runtime -C Release --output-on-failure
~~~

For Linux omit `-A x64` and pass `-DCMAKE_BUILD_TYPE=Release`. Live playback requires Windows.

Alternatively, use a separate JSON request with the installed add-on's exact `model` and a `config.engine` object. Keep generated sound files outside the installation. Cylinders, displacement and redline are required. The output lists estimates for omitted engine data
and for gear ratios, limiter, start and RPM scale. A sample request follows.

~~~json
{
  "model": "my_car",
  "config": {
    "engine": {
      "cylinders": 8,
      "displacement_l": 5.0,
      "redline_rpm": 7400,
      "layout": "v",
      "torque_nm": 560,
      "exhaust": "sport"
    }
  }
}
~~~

| Field | Values |
| --- | --- |
| `cylinders`, `layout` | `inline` 3, 4, 5, 6; `flat` 4, 6; `v` 6, 8, 10, 12; `v-flat-plane` 8 |
| `displacement_l` | 0.6 to 9 |
| `redline_rpm` | 4000 to 10500 |
| `idle_rpm` | 450 to 1600 |
| `torque_nm` | 50 to 1600, the peak torque |
| `aspiration` | `naturally_aspirated` or `turbocharged` |
| `boost_bar` | 0.1 to 2.8, turbocharged engines only |
| `engine_position` | `front`, `mid`, `rear` |
| `exhaust` | `road`, `sport`, `race` |

~~~powershell
python -m engine_sound create my_car.json my_car.sound.json
python -m engine_sound preview my_car.sound.json my_car.wav
~~~

`create` accepts a project JSON file or an exported `.vehicle` archive and takes up to a minute. It refuses a sound that clips,
has a hole in the rev range, or misses the stated torque by more than about 15 % once everything is tuned. `preview` writes a WAV with start, idle, revs, a pull with a gear
change, a lift and the overrun. No game is needed for either.

## Isolated playback experiment

**The verified six-component player excludes additional plugins.** Never add this module to a normal runner, original
installation or approved profile. The experiment requires a separate, explicitly authorized development host and a matching
external VISE SDK. If those are unavailable, stop at offline preview. Leave the normal startup checks in place.

1. For a development build only, repeat the CMake configuration with `-DVISE_INCLUDE_DIR=<path-to-matching-headers>`,
   build and rerun CTest. This adds a synthetic host test on Windows. The SDK and plugin binaries are excluded from the source ZIP.
2. Select a fresh, writable folder in the workspace, separate from the runner. Use that profile's generated `catalog.json`.
   Create the car list and include one or more sound files in the same order for both commands.

~~~powershell
python -m engine_sound cars <folder> my_car.sound.json --catalog <catalog.json>
~~~

3. In the approved test copy only, use the matching `vehicle_engine_telemetry.asi` with the host's supported plugin workflow.
   Set `VEHICLE_FORGE_ENGINE_TELEMETRY` to the absolute folder for that process only. Start the isolated game.
4. Start the external player with the game process ID.

~~~powershell
python -m engine_sound play <pid> <folder> my_car.sound.json --catalog <catalog.json>
~~~

The CLI checks model IDs and hashes against the supplied catalog at startup. Up to 256 distinct installed add-ons are
supported by the list. Unknown, duplicate or stale selections fail before playback. The player processes just the selected
car being driven. It clears queued audio when switching vehicles or leaving a car. No native audio files are replaced.
Outputs require unused filenames. After installing, updating or removing vehicles, stop the test and regenerate the list
in a fresh folder against the current catalog. The catalog is a selection filter and does not authorize a plugin or game.

To stop, close the player or quit the game normally. Remove only the test module, session variable and generated files
from the isolated setup after shutdown. The local CSV grows during a session and may be discarded afterward.
It contains process-relative telemetry and timestamps. No keyboard states are saved.

### Pause menu

The VISE headers document no call that tells whether the pause menu is open, and the player does not guess with an undocumented
one. It is silent as long as the menu **may** be open:

- Silence starts at once with Escape, with a lost focus, when the game timer stops, and when speed and RPM of a moving car stop
  changing.
- Sound returns when the car is driven: it accelerates by at least 2 m/s² for 0.4 s, or its speed or RPM climbs while the throttle
  key is held, or the engine is started, or the player gets into the car.

So after a menu or Alt+Tab the engine stays silent until you accelerate. With a gamepad or a remapped key, which the telemetry
does not see, gentle acceleration is not enough. Two cases remain open: a menu opened by another key or a
gamepad while the car **stands** cannot be seen if the game timer goes on, and a car that rolls down a steep hill behind a menu
that does not stop the game can bring the sound back.

### Isolated game test

Use only the authorized development environment described above. Include two installed add-ons and a stock vehicle as a control.

1. Compare normal donor audio and the optional overlay. Confirm stock vehicles never trigger the overlay.
2. Before driving, open the newest `engine-telemetry-*.csv` in the folder. In the car, the fourth column must be the vehicle ID and
   the last one must follow the RPM. If not, stop: the plugin does not fit this setup.
3. Check in this order: engine start, idle, pull through the gears, lift, braking to a stop.
4. While driving, press Escape, release it and wait ten seconds in the menu; walk through the menu with W and S; close it. It must
   be silent until you accelerate. Repeat with Alt+Tab and with the menu opened by a gamepad.
5. Switch cars and check that each has its own sound. Leave the car and quit. Verify silence and inspect the dropout count.
6. Remove the plugin file, the log folder and the environment variable.

The donor engine remains audible underneath. This module does not mute it.

## How it works

~~~text
engine data -> design.py -> sound file -> player.py -> synth.py -> enginesynth.cpp -> Windows audio
                                             ^
game -> telemetry.cpp -> CSV -> control.py --+
~~~

- `native/enginesynth.cpp` calculates cylinder pressure, valve flow, and pressure waves in the intake and exhaust pipes, and
  what reaches a listener behind the car. Turbocharger, starter motor, limiter and exhaust pops are part of the model.
- `design.py` starts from one of three templates, which were tuned against measurements of recorded engines; the repository
  contains no recording. It scales the template to the engine, then runs the engine to find its idle, torque and
  loudness. All cars end at the same loudness.
- `control.py` fills in what the game does not report. Rows arrive about every 60 ms and contain speed, RPM and engine state.
  Gear changes, load and the throttle of an unobserved control are **estimates**.
- `telemetry.cpp` only reads. It calls game timer, player, vehicle, speed, engine state and RPM natives of title 1.0.2.1.

## Evidence and limits

| Claim | Evidence |
| --- | --- |
| Synthesis, engine data, control layer, file checks | Offline, `tests/test_engine_sound.py`. Windows and Linux workflows include these checks |
| Silence in the pause menu | Offline, with made-up telemetry of a frozen game and of a game that goes on |
| Telemetry plugin life cycle and rows | Offline, **local only**: the `engine_telemetry` test with a synthetic host. Public CI cannot build it, because the native headers are external inputs |
| Generic telemetry plugin and this player in the game | **Not tested** |
| Linux | Synthesis testing is configured. Playback needs Windows |

- The external player samples W, S and Space in memory only for a focused game and fresh selected vehicle. Gamepad or remapped controls rely on estimated load.
- The RPM scale of a donor is learned while driving, so the first pull to the limiter can be pitched too low or too high.
- Only the car driven by the local player is heard, always from behind and without surroundings.
- The simulation approximates the described engine. It does not import GTA V audio.
