"""Tests for voice_control. Run from multi_agent_architecture/:

    python -m pytest tests/test_voice_control.py

They need neither CARLA, a microphone nor any speech library.
"""

import csv
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from voice_control import Intent, VoiceCommandParser, VoiceListener, vocabulary  # noqa: E402
from voice_control.commands import EXAMPLES, normalize, words_to_number  # noqa: E402


@pytest.fixture
def parser():
    return VoiceCommandParser()


@pytest.mark.parametrize("intent,phrase", [(i, p) for i, ps in EXAMPLES.items() for p in ps])
def test_every_example_phrase_maps_to_its_intent(parser, intent, phrase):
    command = parser.parse(phrase)
    assert command is not None, phrase
    assert command.intent is intent


def test_every_intent_has_examples():
    assert set(EXAMPLES) == set(Intent)


@pytest.mark.parametrize("phrase,intent", [
    ("Please turn on the left blinker.", Intent.LEFT_BLINKER),
    ("Stop!", Intent.STOP),
    ("stop the autopilot", Intent.AUTOPILOT_OFF),
    ("stop recording", Intent.RECORD_STOP),
    ("release brake", Intent.RESUME),
    ("let's go", Intent.RESUME),
    ("turn off the hazard lights", Intent.BLINKERS_OFF),
    ("switch to self-driving mode", Intent.AUTOPILOT_ON),
    ("could you turn the headlights off", Intent.LIGHTS_OFF),
])
def test_natural_variations(parser, phrase, intent):
    assert parser.parse(phrase).intent is intent


@pytest.mark.parametrize("phrase", ["", "turn left", "hello there", "how fast am i going", "brake lights"])
def test_non_commands_are_ignored(parser, phrase):
    command = parser.parse(phrase)
    assert command is None or command.intent is not Intent.LIGHTS_ON


@pytest.mark.parametrize("phrase,kmh", [
    ("cruise at forty five", 45),
    ("set speed to 30", 30),
    ("cruise at one hundred and ten kilometers per hour", 110),
    ("hold speed sixty km/h", 60),
])
def test_cruise_speed_values(parser, phrase, kmh):
    command = parser.parse(phrase)
    assert command.intent is Intent.CRUISE_SET
    assert command.value == kmh


def test_cruise_speed_is_clamped():
    assert VoiceCommandParser(max_speed_kmh=50).parse("cruise at 90").value == 50


def test_cruise_without_number_is_not_a_speed(parser):
    command = parser.parse("cruise")
    assert command is None or command.intent is not Intent.CRUISE_SET


def test_wake_word_required_when_set():
    parser = VoiceCommandParser(wake_word="carla")
    assert parser.parse("autopilot on") is None
    assert parser.parse("carla") is None
    assert parser.parse("Carla, autopilot on").intent is Intent.AUTOPILOT_ON


def test_words_to_number():
    assert words_to_number("twenty") == 20
    assert words_to_number("seventy five") == 75
    assert words_to_number("hundred") == 100
    assert words_to_number("nothing") is None


def test_normalize_unifies_synonyms():
    assert normalize("Turn-signal LEFT, please!") == "blinker left"
    assert normalize("auto pilot") == "autopilot"


def test_vocabulary_covers_examples_and_wake_word():
    words = set(vocabulary("carla"))
    assert "carla" in words
    for phrases in EXAMPLES.values():
        for phrase in phrases:
            assert set(phrase.split()) <= words


def test_listener_queues_commands_and_logs(tmp_path):
    log = tmp_path / "voice.csv"
    heard = []
    listener = VoiceListener(backend="text", log_path=str(log),
                             on_transcript=lambda text, cmd: heard.append((text, cmd)))
    assert listener.handle_transcript("autopilot on").intent is Intent.AUTOPILOT_ON
    assert listener.handle_transcript("what a nice day") is None
    listener.handle_transcript("cruise at 40")

    commands = listener.get_commands()
    assert [c.intent for c in commands] == [Intent.AUTOPILOT_ON, Intent.CRUISE_SET]
    assert listener.get_commands() == []
    assert len(heard) == 3

    with open(log) as handle:
        rows = list(csv.DictReader(handle))
    assert [r["intent"] for r in rows] == ["autopilot_on", "", "cruise_set"]
    assert rows[2]["value"] == "40"


def test_listener_pause_drops_speech():
    listener = VoiceListener(backend="text")
    assert listener.toggle_pause() is True
    assert listener.handle_transcript("stop") is None
    assert listener.get_commands() == []
    assert listener.toggle_pause() is False
    assert listener.handle_transcript("stop").intent is Intent.STOP


def test_unknown_backend_rejected():
    with pytest.raises(ValueError):
        VoiceListener(backend="nope")
