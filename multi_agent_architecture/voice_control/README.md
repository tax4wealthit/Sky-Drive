# 🎙️ Voice commands for Sky-Drive participants

`voice_control` lets a human participant control the simulation by speaking,
so their hands can stay on the steering wheel (cockpit) or controllers (VR).
It plugs into `manual_control_with_websocket.py` with one flag: `--voice`.

Voice is used for **discrete, high-level actions only**. Steering, throttle
and braking stay on the wheel, pedals or keyboard, because speech recognition
takes roughly half a second or more and can mishear. The one exception is
**"stop"**, which works as an emergency stop.

## Quick start

```bash
cd multi_agent_architecture

# Offline recognition (recommended for the lab: no internet, low latency)
pip install vosk sounddevice
# Optional: download a model once and point to it with --voice-model.
# Without --voice-model, Vosk downloads its small English model on first run.
wget https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip
unzip vosk-model-small-en-us-0.15.zip

python manual_control_with_websocket.py --voice --voice-model vosk-model-small-en-us-0.15

# No microphone? Type commands in the terminal instead:
python manual_control_with_websocket.py --voice --voice-backend text
```

Press **F2** in the simulator window to mute or unmute voice commands.
Every recognized command is shown on the HUD.

## What you can say

The grammar is flexible about wording ("please turn on the left blinker"
works as well as "left blinker"). Say **"help"** to show the key and voice
help overlay.

| Command | Example phrases | Effect |
| --- | --- | --- |
| Emergency stop | "stop", "brake", "emergency stop" | Turns off autopilot and cruise, holds full brake and hand brake |
| Resume | "go", "resume", "release brake" | Releases a voice stop (pressing the throttle also releases it) |
| Autopilot on/off | "autopilot on", "you drive" / "autopilot off", "take over", "I have control" | Toggles CARLA autopilot (useful for take-over studies) |
| Cruise speed | "cruise at forty", "set speed to 60" | Constant velocity mode at that speed in km/h (capped by `--voice-max-speed`) |
| Cruise off | "cruise off", "cancel cruise control" | Leaves constant velocity mode |
| Gear | "reverse", "back up" / "drive", "forward" | Reverse or forward gear |
| Blinkers | "left blinker", "indicate right", "hazard lights", "blinker off" | Turn signals and hazards |
| Headlights | "lights on", "lights off", "high beam on/off", "fog lights", "interior light" | Vehicle lights |
| Doors | "open doors", "close doors" | All doors |
| Camera | "next camera", "change view", "next sensor" | Same as TAB / N |
| Weather | "next weather", "previous weather" | Same as C / Shift+C |
| Overlays | "show info", "radar", "help" | Same as F1 / G / H |
| Recording | "start recording", "stop recording" | CARLA recorder (same as Ctrl+R) |
| New vehicle | "respawn", "new vehicle" | Same as Backspace |

Commands that need a vehicle (lights, autopilot, ...) are ignored with a HUD
message when the participant is a pedestrian.

## Options

| Flag | Default | Meaning |
| --- | --- | --- |
| `--voice` | off | Turn voice commands on |
| `--voice-backend` | `vosk` | `vosk` (offline), `google` (online, `pip install SpeechRecognition pyaudio`) or `text` (type in the terminal) |
| `--voice-model PATH` | auto-download | Vosk model folder |
| `--voice-device DEVICE` | system default | Microphone index or name (`python -m sounddevice` lists them) |
| `--voice-wake-word WORD` | none | Only act on speech that contains this word, e.g. `--voice-wake-word carla` then "Carla, autopilot on". Use it when the participant talks to the researcher during a run. |
| `--voice-max-speed KMH` | 130 | Highest cruise speed a participant can ask for |
| `--voice-log FILE` | none | Append every transcript, its time and its command to a CSV file |

## Data for research

Each applied command is also sent to the Socket.IO server as a
`voice-command` event and shown on `website.html` under the participant's
card:

```json
{"id": 231, "intent": "cruise_set", "value": 40, "text": "cruise at forty",
 "timestamp": 1766296500.12, "applied": true}
```

With `--voice-log`, a CSV records everything the recognizer heard, including
speech that was not a command:

```
timestamp,backend,transcript,intent,value
1766296500.120,vosk,cruise at forty,cruise_set,40
1766296504.871,vosk,that was close,,
```

## Extending the grammar

Commands are defined in `commands.py`:

1. Add a value to `Intent`.
2. Add a regex rule to `_RULES`. The first matching rule wins, so put specific
   phrases before general ones.
3. Add example phrases to `EXAMPLES`. They feed the help text, the offline
   recognizer's vocabulary and the tests.
4. Handle the intent in `KeyboardControl._apply_voice_command()` in
   `manual_control_with_websocket.py`.

Run the tests (no CARLA or microphone needed):

```bash
pip install pytest
python -m pytest tests/test_voice_control.py
```
