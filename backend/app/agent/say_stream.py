"""Pulls the "say" text out of a JSON object while it streams, one sentence (or long clause) at a time.

So speech can start before the model has finished the whole reply.
"""

import json
import re

_KEY = re.compile(r'"say"\s*:\s*"')
_SENTENCE_END = re.compile(r"[.?!](?=\s)")
# A long sentence, such as the read-back, is spoken clause by clause: waiting for all of it left seconds of silence.
_CLAUSE_END = re.compile(r"(?<=.{25})[,;:](?=\s)", re.DOTALL)


class SayReader:
    def __init__(self) -> None:
        self._raw = ""
        self._start: int | None = None  # index in _raw where the say string begins
        self._pos = 0  # next unread index inside the say string
        self._text = ""  # decoded say text so far
        self._emitted = 0  # characters of _text already returned
        self.done = False

    def feed(self, chunk: str) -> list[str]:
        self._raw += chunk
        if self.done:
            return []
        if self._start is None:
            m = _KEY.search(self._raw)
            if not m:
                return []
            self._start = self._pos = m.end()
        self._decode()
        return self._sentences(final=self.done)

    def flush(self) -> list[str]:
        """Whatever is left of the say text, once the stream has ended."""
        return self._sentences(final=True)

    def _decode(self) -> None:
        raw, i = self._raw, self._pos
        while i < len(raw):
            ch = raw[i]
            if ch == "\\":
                if i + 1 >= len(raw):
                    break  # escape split across chunks: wait for more
                if raw[i + 1] == "u":
                    if i + 6 > len(raw):
                        break
                    self._text += json.loads(f'"{raw[i : i + 6]}"')
                    i += 6
                    continue
                self._text += json.loads(f'"{raw[i : i + 2]}"')
                i += 2
                continue
            if ch == '"':
                self.done = True
                i += 1
                break
            self._text += ch
            i += 1
        self._pos = i

    def _sentences(self, final: bool) -> list[str]:
        pending = self._text[self._emitted :]
        out = []
        while m := min(
            filter(None, (_SENTENCE_END.search(pending), _CLAUSE_END.search(pending))),
            key=lambda m: m.end(),
            default=None,
        ):
            sentence = pending[: m.end()].strip()
            if sentence:
                out.append(sentence)
            self._emitted += m.end()
            pending = self._text[self._emitted :]
        if final and pending.strip():
            out.append(pending.strip())
            self._emitted = len(self._text)
        return out
