# SPDX-License-Identifier: MIT
"""Offline RGBA surface damage model with bounded tile updates."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Update:
    rectangles: tuple
    geometry_changed: bool


class Surface:
    """One surface cache bound to one synthetic session object."""

    def __init__(self, session):
        self._session = session
        self._frame = None

    def invalidate(self, session):
        self._check_owner(session)
        self._frame = None

    def _check_owner(self, session):
        if session is not self._session:
            raise LookupError("Surface unavailable")

    def submit(self, session, pixels, width, height, *, x=0, y=0):
        self._check_owner(session)
        if (type(width) is not int or type(height) is not int
                or not 1 <= width <= 2048 or not 1 <= height <= 2048
                or type(x) is not int or type(y) is not int
                or not isinstance(pixels, (bytes, bytearray))
                or len(pixels) != width * height * 4):
            raise ValueError("Expected bounded RGBA data and integer geometry")
        pixels = memoryview(pixels).tobytes()
        geometry = (x, y, width, height)
        old_geometry, old = self._frame or (None, None)
        if old_geometry is None or old_geometry[2:] != geometry[2:]:
            damage = ((0, 0, width, height),)
        elif old == pixels:
            damage = ()
        else:
            damage = self._damage(old, pixels, width, height)
        self._frame = geometry, pixels
        return Update(damage, geometry != old_geometry)

    @staticmethod
    def _damage(old, new, width, height):
        rectangles = []
        stride = width * 4
        for top in range(0, height, 32):
            for left in range(0, width, 32):
                bottom, right = min(top + 32, height), min(left + 32, width)
                for y in range(top, bottom):
                    row = slice(y * stride + left * 4, y * stride + right * 4)
                    if old[row] != new[row]:
                        rectangles.append((left, top, right - left, bottom - top))
                        break
                if len(rectangles) > 64:
                    return ((0, 0, width, height),)
        return tuple(rectangles)
