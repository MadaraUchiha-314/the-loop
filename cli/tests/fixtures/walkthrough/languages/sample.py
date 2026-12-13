"""A fixture module with one declaration of every kind."""

from dataclasses import dataclass
from enum import Enum

__all__ = ["LIMIT", "Colour", "Shape", "area"]

LIMIT = 10
_SECRET_FACTOR = 2

Pair = tuple  # a plain alias: the `type` statement is tested inline


class Colour(Enum):
    RED = "red"
    BLUE = "blue"


@dataclass
class Shape:
    side: int

    def area(self) -> int:
        return _square(self.side)

    def _hidden(self) -> int:
        return 0


def area(shape: Shape) -> int:
    return shape.area() * _SECRET_FACTOR


def _square(n: int) -> int:
    return n * n
