"""The helper's two pipes: the plan and cancel requests in, JSON lines out.

Plain os.read on fd 0 with our own buffer (no threads: python-apt forks while
installing). Cancel requests are polled at safe points, never waited for.
"""

from __future__ import annotations

import json
import os
import select

from karmel.helper.protocol import MAX_PLAN_BYTES, PlanRejected, encode_event


class Channel:
    def __init__(self, in_fd: int = 0, out_fd: int = 1, wait: float = 0):
        self._in = in_fd
        self._wait = wait  # test mode only: how long a poll waits for a cancel request, so a test can time one
        self._buffer = b""
        self._eof = False
        self._cancelled = False
        # Keep a private copy of stdout for our JSON, then point fd 1 at stderr so
        # whatever dpkg and maintainer scripts print can never corrupt the protocol.
        self._out = os.dup(out_fd)
        os.dup2(2, out_fd)
        self._open = True
        self.notes: list[str] = []  # said after the result's message (e.g. the History could not be written)

    def emit(self, event: str, **fields) -> None:
        if not self._open:
            return
        try:
            os.write(self._out, encode_event(event, **fields))
        except OSError:  # the window went away: keep going, the Operation must finish safely
            self._open = False

    def read_plan_line(self) -> bytes:
        """The first line on stdin, at most MAX_PLAN_BYTES; anything beyond is not a plan."""
        while b"\n" not in self._buffer:
            if len(self._buffer) > MAX_PLAN_BYTES:
                raise PlanRejected("The plan is too large.")
            if not self._fill(block=True):
                break
        line, _, self._buffer = self._buffer.partition(b"\n")
        if not line.strip() or len(line) > MAX_PLAN_BYTES:
            raise PlanRejected("There is no plan on stdin." if not line.strip() else "The plan is too large.")
        return line

    def cancel_requested(self) -> bool:
        """Poll without waiting: has the window asked to stop? Sticky once true."""
        while not self._cancelled:
            if b"\n" not in self._buffer:
                if len(self._buffer) > MAX_PLAN_BYTES:
                    self._buffer = b""  # a flood with no line ends is not a request
                if not self._fill(block=False):
                    break
                continue
            line, _, self._buffer = self._buffer.partition(b"\n")
            try:
                message = json.loads(line)
                # `is True`: in Python 1 == True, and {"cancel": 1} is not a request.
                self._cancelled = isinstance(message, dict) and message.get("cancel") is True
            except (ValueError, RecursionError):
                pass  # not a cancel request: ignored
        return self._cancelled

    def _fill(self, block: bool) -> bool:
        """Read more into the buffer; False at end of input or when nothing is waiting."""
        if self._eof:
            return False
        if not block and not select.select([self._in], [], [], self._wait)[0]:
            return False
        chunk = os.read(self._in, 65536)
        if not chunk:
            self._eof = True
            return False
        self._buffer += chunk
        return True
