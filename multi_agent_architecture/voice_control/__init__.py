"""Voice commands for Sky-Drive human-in-the-loop participants.

The package has two parts that can be used separately:

* :mod:`voice_control.commands` turns a transcribed sentence such as
  "turn on the left blinker" into a :class:`VoiceCommand`. It is pure Python
  and does not need CARLA, a microphone or any speech library.
* :mod:`voice_control.listener` runs speech-to-text on a background thread
  and puts parsed commands on a queue for the simulation loop to apply.
"""

from .commands import Intent, VoiceCommand, VoiceCommandParser, vocabulary
from .listener import VoiceListener, available_backends

__all__ = [
    "Intent",
    "VoiceCommand",
    "VoiceCommandParser",
    "VoiceListener",
    "available_backends",
    "vocabulary",
]
