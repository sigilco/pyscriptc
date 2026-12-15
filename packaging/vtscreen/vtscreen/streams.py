"""vtscreen.streams - the input facade.

``Stream`` pairs a parser with a screen; ``feed`` pushes input through
the state machine. The shape mirrors pyte's use pattern so consumers
port mechanically, but the internals are the explicit pull-based
machine - no generator protocol anywhere.
"""

from .parser import Parser
from .screens import Screen


class Stream:
    parser: Parser

    def __init__(self, screen: Screen) -> None:
        self.parser = Parser(screen)

    def feed(self, data: str) -> None:
        self.parser.feed(data)
