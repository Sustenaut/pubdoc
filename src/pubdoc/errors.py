"""What stops a command: a message, and the kind of failure it is, which gives the exit code
(pubcli's RULES.md, CLI-09). Each module's own error is one of these, with the kind most of its
messages have; one that differs names its own. The command line turns it into pubcli's."""

from __future__ import annotations

import sys

from pubcli import Failure, No


class Stopped(Exception):
    kind: type[Failure] = No

    def __init__(self, said: str, kind: type[Failure] | None = None):
        super().__init__(said)
        if kind:
            self.kind = kind

    def failure(self) -> Failure:
        """Its first line, as pubcli prints one; any others, such as what a tool said, go before it."""
        said, _, more = str(self).partition("\n")
        if more:
            print(more, file=sys.stderr, flush=True)
        return self.kind(said)
