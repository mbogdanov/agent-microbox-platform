"""Finding the values a session knows in a text, however many they are.

A value counts only as a whole: where it begins or ends with a word character, the text has
none next to it. So both can be cut into words and single other characters, and a value is
in the text exactly where the text has the same pieces in a row. The values are kept as a tree of
pieces, and the time for a text does not grow with their number.
"""

import re
from collections.abc import Mapping
from typing import Any, cast

from amp_pii_service.turns import Steps

_PIECE = re.compile(r"\w+|\W")
#: The key, in a node of the tree, of the value that ends there. No piece is empty.
_END = ""
#: Pieces between two steps: well below a millisecond.
_PIECES_PER_STEP = 500

type _Node = dict[str, Any]


class KnownValues:
    """The values of a session and what replaces each. Built by :meth:`of`."""

    def __init__(self) -> None:
        self._tree: _Node = {}

    @classmethod
    def of(cls, replacements: Mapping[str, str]) -> Steps["KnownValues"]:
        known = cls()
        for value, replacement in replacements.items():
            node = known._tree
            for piece in _PIECE.findall(value):
                node = node.setdefault(piece, {})
            node[_END] = replacement
            yield
        return known

    def replace(self, text: str) -> Steps[str]:
        """``text`` with every known value replaced; of several at one place, the longest."""
        if not self._tree:
            return text
        result: list[str] = []
        position = 0
        for count, piece in enumerate(_PIECE.finditer(text), start=1):
            if count % _PIECES_PER_STEP == 0:
                yield
            if piece.start() < position or piece.group() not in self._tree:
                continue
            yield
            found = self._longest(text, piece.start())
            if found is not None:
                end, replacement = found
                result += (text[position : piece.start()], replacement)
                position = end
        result.append(text[position:])
        return "".join(result)

    def _longest(self, text: str, start: int) -> tuple[int, str] | None:
        """Where the longest value that begins at ``start`` ends, and its replacement."""
        node, position = self._tree, start
        found: tuple[int, str] | None = None
        while (piece := _PIECE.match(text, position)) is not None:
            following = node.get(piece.group())
            if following is None:
                break
            node, position = cast(_Node, following), piece.end()
            if _END in node:
                found = position, node[_END]
        return found
