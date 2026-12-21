"""Turn transcribed speech into simulator commands.

This module has no dependency on CARLA or on any speech library, so the
grammar can be tested and extended on any machine.

Voice is used here for *discrete, high-level* actions (autopilot, cruise speed,
lights, blinkers, camera, weather, recording, emergency stop). Continuous
steering and throttle stay on the wheel, pedals or keyboard: speech-to-text has
a latency of roughly half a second or more, which is too slow and too
error-prone for moment-to-moment vehicle control.

Example::

    >>> parser = VoiceCommandParser()
    >>> parser.parse("please turn on the left blinker").intent
    <Intent.LEFT_BLINKER: 'left_blinker'>
    >>> parser.parse("cruise at forty five").value
    45
"""

import enum
import re
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Pattern, Tuple


class Intent(enum.Enum):
    """Every action a voice command can trigger."""

    # Driving
    STOP = "stop"                      # full brake + hand brake, cancels autopilot and cruise
    RESUME = "resume"                  # release a voice stop
    AUTOPILOT_ON = "autopilot_on"
    AUTOPILOT_OFF = "autopilot_off"
    CRUISE_SET = "cruise_set"          # value: target speed in km/h
    CRUISE_OFF = "cruise_off"
    GEAR_REVERSE = "gear_reverse"
    GEAR_DRIVE = "gear_drive"

    # Lights
    LEFT_BLINKER = "left_blinker"
    RIGHT_BLINKER = "right_blinker"
    HAZARDS = "hazards"
    BLINKERS_OFF = "blinkers_off"
    LIGHTS_ON = "lights_on"
    LIGHTS_OFF = "lights_off"
    HIGH_BEAM_ON = "high_beam_on"
    HIGH_BEAM_OFF = "high_beam_off"
    FOG_LIGHTS = "fog_lights"          # toggle
    INTERIOR_LIGHT = "interior_light"  # toggle

    # Vehicle
    OPEN_DOORS = "open_doors"
    CLOSE_DOORS = "close_doors"
    RESPAWN = "respawn"

    # View and simulation
    NEXT_CAMERA = "next_camera"
    NEXT_SENSOR = "next_sensor"
    NEXT_WEATHER = "next_weather"
    PREVIOUS_WEATHER = "previous_weather"
    TOGGLE_RADAR = "toggle_radar"
    TOGGLE_INFO = "toggle_info"
    TOGGLE_HELP = "toggle_help"
    RECORD_START = "record_start"
    RECORD_STOP = "record_stop"


#: Intents that only make sense when the participant controls a vehicle.
VEHICLE_ONLY_INTENTS = frozenset({
    Intent.STOP, Intent.RESUME, Intent.AUTOPILOT_ON, Intent.AUTOPILOT_OFF,
    Intent.CRUISE_SET, Intent.CRUISE_OFF, Intent.GEAR_REVERSE, Intent.GEAR_DRIVE,
    Intent.LEFT_BLINKER, Intent.RIGHT_BLINKER, Intent.HAZARDS, Intent.BLINKERS_OFF,
    Intent.LIGHTS_ON, Intent.LIGHTS_OFF, Intent.HIGH_BEAM_ON, Intent.HIGH_BEAM_OFF,
    Intent.FOG_LIGHTS, Intent.INTERIOR_LIGHT, Intent.OPEN_DOORS, Intent.CLOSE_DOORS,
})


@dataclass(frozen=True)
class VoiceCommand:
    """A parsed voice command.

    Attributes:
        intent: What to do.
        text: The normalized transcript the command was parsed from.
        value: Optional argument, e.g. the cruise speed in km/h.
        timestamp: Wall-clock time (``time.time()``) when it was recognized.
    """

    intent: Intent
    text: str
    value: Optional[int] = None
    timestamp: float = field(default_factory=time.time)

    def describe(self) -> str:
        """Short human-readable label for the HUD."""
        label = self.intent.value.replace("_", " ")
        if self.intent is Intent.CRUISE_SET and self.value is not None:
            return "cruise %d km/h" % self.value
        return label


# ---------------------------------------------------------------------------
# Number words
# ---------------------------------------------------------------------------

_UNITS = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
NUMBER_WORDS = tuple(_UNITS) + tuple(_TENS) + ("hundred",)


def words_to_number(text: str) -> Optional[int]:
    """Return the first number spoken in ``text`` (digits or English words).

    Handles 0-199, which covers every sensible speed in km/h.

    >>> words_to_number("set speed to forty five")
    45
    >>> words_to_number("cruise at 30")
    30
    >>> words_to_number("one hundred twenty")
    120
    >>> words_to_number("no number here") is None
    True
    """
    digits = re.search(r"\b(\d{1,3})\b", text)
    if digits:
        return int(digits.group(1))

    total, current, found = 0, 0, False
    for word in text.split():
        if word in _UNITS:
            current += _UNITS[word]
            found = True
        elif word in _TENS:
            current += _TENS[word]
            found = True
        elif word == "hundred" and found:
            current = max(current, 1) * 100
        elif word == "hundred":
            current, found = 100, True
        elif word == "and" and found:
            continue
        elif found:
            break
    total += current
    return total if found else None


# ---------------------------------------------------------------------------
# Normalization
# ---------------------------------------------------------------------------

# Applied in order, on lower-case text with punctuation removed.
_SYNONYMS: List[Tuple[str, str]] = [
    (r"\bauto pilot\b", "autopilot"),
    (r"\bself driving( mode)?\b", "autopilot"),
    (r"\bautonomous( mode| driving)?\b", "autopilot"),
    (r"\bturn signals?\b", "blinker"),
    (r"\b(indicators?|blinkers|signals?)\b", "blinker"),
    (r"\bhazard( lights?| blinkers?)?s?\b", "hazards"),
    (r"\bhead ?lights?\b", "lights"),
    (r"\bhigh ?beams?\b", "highbeam"),
    (r"\bfull beams?\b", "highbeam"),
    (r"\bfog ?lights?\b", "foglight"),
    (r"\b(interior|cabin|dome) lights?\b", "interiorlight"),
    (r"\bcam\b", "camera"),
    (r"\b(kph|kmh|km h|kilometers per hour|kilometres per hour)\b", ""),
]

_FILLER = re.compile(r"\b(please|the|a|an|now|could you|can you|would you|just|my)\b")


def normalize(text: str) -> str:
    """Lower-case, strip punctuation and filler words, and unify synonyms."""
    text = text.lower().replace("-", " ")
    text = re.sub(r"[^a-z0-9 ]+", " ", text)
    text = _FILLER.sub(" ", text)
    for pattern, replacement in _SYNONYMS:
        text = re.sub(pattern, replacement, text)
    return re.sub(r"\s+", " ", text).strip()


# ---------------------------------------------------------------------------
# Grammar
# ---------------------------------------------------------------------------

_ON = r"(on|enable|engage|activate|start)"
_OFF = r"(off|disable|disengage|deactivate|cancel|stop|end)"

Rule = Tuple[Intent, Pattern[str], Optional[Callable[[str], Optional[int]]]]


def _rule(intent: Intent, pattern: str,
          value: Optional[Callable[[str], Optional[int]]] = None) -> Rule:
    return intent, re.compile(pattern), value


# Order matters: the first rule that matches wins, so specific phrases
# ("stop recording", "autopilot off") come before the bare "stop".
_RULES: List[Rule] = [
    # Recording (before STOP, because of "stop recording")
    _rule(Intent.RECORD_STOP, r"\b(%s|pause) record(ing|er)?\b|\brecord(ing|er)? %s\b" % (_OFF, _OFF)),
    _rule(Intent.RECORD_START, r"\b(%s|begin) record(ing|er)?\b|\brecord(ing|er)? %s\b|^record$" % (_ON, _ON)),

    # Autopilot
    _rule(Intent.AUTOPILOT_OFF,
          r"\b%s autopilot\b|\bautopilot %s\b|\btake over\b|\bi have control\b"
          r"|\bmanual (mode|driving|control)\b" % (_OFF, _OFF)),
    _rule(Intent.AUTOPILOT_ON,
          r"\b(%s|turn on) autopilot\b|\bautopilot( %s)?$|\bautopilot %s\b"
          r"|\byou (drive|have control)\b|\bdrive (for me|yourself)\b" % (_ON, _ON, _ON)),

    # Cruise control
    _rule(Intent.CRUISE_OFF,
          r"\b(%s|turn off) cruise\b|\bcruise( control)? %s\b" % (_OFF, _OFF)),
    _rule(Intent.CRUISE_SET,
          r"\b(cruise|set speed|speed to|keep speed|hold speed|drive at|go at)\b.*\b(\d{1,3}|%s)\b"
          % "|".join(NUMBER_WORDS),
          words_to_number),

    # Blinkers and lights (before STOP, because of "cancel blinker" etc.)
    _rule(Intent.BLINKERS_OFF,
          r"\b(%s|turn off) (all )?(blinker|hazards)\b|\b(blinker|hazards) %s\b"
          r"|\bno blinker\b" % (_OFF, _OFF)),
    _rule(Intent.HAZARDS, r"\bhazards\b"),
    _rule(Intent.LEFT_BLINKER, r"\bleft blinker\b|\bblinker left\b|\bindicate left\b|\bsignal left\b"),
    _rule(Intent.RIGHT_BLINKER, r"\bright blinker\b|\bblinker right\b|\bindicate right\b|\bsignal right\b"),
    _rule(Intent.HIGH_BEAM_OFF, r"\b(%s|turn off|dip|lower) highbeam\b|\bhighbeam %s\b" % (_OFF, _OFF)),
    _rule(Intent.HIGH_BEAM_ON, r"\bhighbeam\b"),
    _rule(Intent.FOG_LIGHTS, r"\bfoglight\b"),
    _rule(Intent.INTERIOR_LIGHT, r"\binteriorlight\b"),
    _rule(Intent.LIGHTS_OFF, r"\b(%s|turn off|kill) lights\b|\blights %s\b" % (_OFF, _OFF)),
    _rule(Intent.LIGHTS_ON, r"\b(%s|turn on|switch on) lights\b|^lights( %s)?$|\blights %s\b" % (_ON, _ON, _ON)),

    # Doors
    _rule(Intent.OPEN_DOORS, r"\bopen( all)? doors?\b"),
    _rule(Intent.CLOSE_DOORS, r"\b(close|shut)( all)? doors?\b"),

    # Gears
    _rule(Intent.GEAR_REVERSE, r"\breverse\b|\bback up\b|\bgo backwards?\b"),
    _rule(Intent.GEAR_DRIVE, r"\b(drive|forward) gear\b|\bgear (drive|forward)\b|^(drive|forward)$|\bgo forward\b"),

    # Resume (before STOP, because of "release brake") and emergency stop
    _rule(Intent.RESUME, r"\b(resume|continue|release brake|let s go|lets go|go ahead|carry on)\b|^go$"),
    _rule(Intent.STOP, r"\b(emergency )?stop\b|\bhalt\b|\bbrake\b|\bfreeze\b|\bwhoa\b"),

    # View
    _rule(Intent.NEXT_SENSOR, r"\b(next|change|switch) sensor\b"),
    _rule(Intent.NEXT_CAMERA, r"\b(next|change|switch) (camera|view)\b|\b(camera|view) (next|change)\b"),
    _rule(Intent.PREVIOUS_WEATHER, r"\b(previous|last|back) weather\b|\bweather back\b"),
    _rule(Intent.NEXT_WEATHER, r"\b(next|change|switch) weather\b|\bweather (next|change)\b"),
    _rule(Intent.TOGGLE_RADAR, r"\b(toggle |show |hide )?radar\b"),
    _rule(Intent.TOGGLE_HELP, r"\b(show |hide |toggle )?help\b|\bwhat can i say\b"),
    _rule(Intent.TOGGLE_INFO, r"\b(show|hide|toggle) (info|hud|dashboard)\b"),

    # Vehicle
    _rule(Intent.RESPAWN, r"\b(respawn|new vehicle|change vehicle|new car|change car|restart)\b"),
]


#: Example phrases for each intent. Used for the help text, the offline
#: recognizer's vocabulary and the tests.
EXAMPLES = {
    Intent.STOP: ["stop", "emergency stop", "brake", "halt"],
    Intent.RESUME: ["resume", "go", "continue", "release brake"],
    Intent.AUTOPILOT_ON: ["autopilot on", "turn on autopilot", "enable self driving", "you drive"],
    Intent.AUTOPILOT_OFF: ["autopilot off", "turn off autopilot", "take over", "manual mode", "i have control"],
    Intent.CRUISE_SET: ["cruise at forty", "set speed to sixty", "cruise thirty kilometers per hour"],
    Intent.CRUISE_OFF: ["cruise off", "cancel cruise control"],
    Intent.GEAR_REVERSE: ["reverse", "back up"],
    Intent.GEAR_DRIVE: ["drive", "forward", "drive gear"],
    Intent.LEFT_BLINKER: ["left blinker", "indicate left", "left turn signal"],
    Intent.RIGHT_BLINKER: ["right blinker", "indicate right", "right indicator"],
    Intent.HAZARDS: ["hazard lights", "hazards on"],
    Intent.BLINKERS_OFF: ["blinker off", "cancel signal", "hazards off"],
    Intent.LIGHTS_ON: ["lights on", "turn on headlights"],
    Intent.LIGHTS_OFF: ["lights off", "turn off headlights"],
    Intent.HIGH_BEAM_ON: ["high beam on", "high beams"],
    Intent.HIGH_BEAM_OFF: ["high beam off", "dip high beams"],
    Intent.FOG_LIGHTS: ["fog lights"],
    Intent.INTERIOR_LIGHT: ["interior light", "cabin light"],
    Intent.OPEN_DOORS: ["open doors", "open all doors"],
    Intent.CLOSE_DOORS: ["close doors", "shut doors"],
    Intent.RESPAWN: ["respawn", "new vehicle", "change car"],
    Intent.NEXT_CAMERA: ["next camera", "change view"],
    Intent.NEXT_SENSOR: ["next sensor", "change sensor"],
    Intent.NEXT_WEATHER: ["next weather", "change weather"],
    Intent.PREVIOUS_WEATHER: ["previous weather", "weather back"],
    Intent.TOGGLE_RADAR: ["radar", "show radar"],
    Intent.TOGGLE_INFO: ["show info", "hide info", "toggle hud"],
    Intent.TOGGLE_HELP: ["help", "what can i say"],
    Intent.RECORD_START: ["start recording", "record"],
    Intent.RECORD_STOP: ["stop recording", "recording off"],
}


class VoiceCommandParser:
    """Parse free-form transcripts into :class:`VoiceCommand` objects.

    Args:
        wake_word: If set (e.g. ``"carla"``), only utterances that contain the
            wake word are parsed, and only the words after it. This avoids
            acting on conversation between the participant and the researcher.
        max_speed_kmh: Upper bound for cruise speed requests; larger values
            are clamped.
    """

    def __init__(self, wake_word: Optional[str] = None, max_speed_kmh: int = 130):
        self.wake_word = normalize(wake_word) if wake_word else None
        self.max_speed_kmh = max_speed_kmh

    def parse(self, transcript: str) -> Optional[VoiceCommand]:
        """Return the command in ``transcript``, or ``None`` if there is none."""
        text = normalize(transcript)
        if not text:
            return None

        if self.wake_word:
            match = re.search(r"\b%s\b" % re.escape(self.wake_word), text)
            if not match:
                return None
            text = text[match.end():].strip()
            if not text:
                return None

        for intent, pattern, extract in _RULES:
            if not pattern.search(text):
                continue
            value = None
            if extract is not None:
                value = extract(text)
                if value is None:
                    continue
                if intent is Intent.CRUISE_SET:
                    value = max(0, min(int(value), self.max_speed_kmh))
            return VoiceCommand(intent=intent, text=text, value=value)
        return None


def vocabulary(wake_word: Optional[str] = None) -> List[str]:
    """All words the grammar understands, for constraining an offline recognizer.

    Restricting the recognizer to this vocabulary makes recognition much more
    accurate in a noisy lab and stops it from inventing unrelated words.
    """
    words = set(NUMBER_WORDS)
    extra = """please the turn on off enable disable activate cancel start stop end
        switch toggle show hide set speed to at cruise control kilometers per hour
        mode lights light signal signals indicator indicators blinkers hazard
        head beam beams high full fog interior cabin dome camera view sensor
        weather previous next change back record recording recorder all auto pilot
        kilometres km""".split()
    words.update(extra)
    for phrases in EXAMPLES.values():
        for phrase in phrases:
            words.update(phrase.split())
    if wake_word:
        words.update(wake_word.lower().split())
    return sorted(words)


def help_lines() -> List[str]:
    """One line per intent with example phrases, for the console and HUD."""
    return ["  %-18s: %s" % (intent.value.replace("_", " "), ", ".join('"%s"' % p for p in phrases[:3]))
            for intent, phrases in EXAMPLES.items()]
