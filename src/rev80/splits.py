"""Split trees: how a page is divided into frames. Plain data, no dearpygui.

A node is `None` (one frame) or a `Split`: a direction, one ratio for each
child, and the children. `H` puts the children side by side (a horizontal
split: the new frame goes to the right); `V` stacks them (the new frame goes
below). Frames are numbered in depth-first order, left to right and top to
bottom.

A tree is kept in normal form: a split has at least two children, and a
child split never has the direction of its parent (it is merged into the
parent, at the same sizes). So one arrangement of frames has one tree, and
a tree can be compared with a preset (`matches()`).

Stored form (`to_list()`): a frame is `null`; a split is
`[direction, [ratio, ...], [child, ...]]`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

H = 'h'
V = 'v'
DIRECTIONS = (H, V)
#: Two trees match when each ratio share differs by less than this.
RATIO_TOLERANCE = 1e-3
#: Decimal places of a stored ratio share.
RATIO_DIGITS = 4


@dataclass(frozen=True)
class Split:
    direction: str
    ratios: tuple
    children: tuple

    def __post_init__(self):
        if self.direction not in DIRECTIONS:
            raise ValueError(f'unknown split direction {self.direction!r}')
        ratios = tuple(float(r) for r in self.ratios)
        children = tuple(self.children)
        if len(children) < 2 or len(ratios) != len(children):
            raise ValueError('a split needs two or more children, one ratio for each')
        if not all(math.isfinite(r) and r > 0 for r in ratios):
            raise ValueError(f'split ratios must be finite and above 0: {ratios}')
        for c in children:
            if c is not None and not isinstance(c, Split):
                raise ValueError(f'a split child must be a frame or a split: {c!r}')
        object.__setattr__(self, 'ratios', ratios)
        object.__setattr__(self, 'children', children)


def n_frames(node) -> int:
    if node is None:
        return 1
    return sum(n_frames(c) for c in node.children)


def from_rows(rows) -> Split | None:
    """The tree of a preset: rows of (row ratio, (column ratio, ...))."""
    def row(cols):
        return None if len(cols) == 1 else Split(H, cols, (None,) * len(cols))
    if len(rows) == 1:
        return row(rows[0][1])
    return Split(V, tuple(r for r, _ in rows), tuple(row(cols) for _, cols in rows))


def normalized(node):
    """`node` in normal form: one-child splits collapsed, same-direction children merged."""
    if node is None:
        return None
    ratios, children = [], []
    for r, c in zip(node.ratios, node.children):
        c = normalized(c)
        if isinstance(c, Split) and c.direction == node.direction:
            total = sum(c.ratios)
            ratios += [r * cr / total for cr in c.ratios]
            children += list(c.children)
        else:
            ratios.append(r)
            children.append(c)
    if len(children) == 1:
        return children[0]
    return Split(node.direction, tuple(ratios), tuple(children))


def _shares(ratios) -> list[float]:
    total = sum(ratios)
    return [r / total for r in ratios]


def matches(a, b) -> bool:
    """True when `a` and `b` have the same frames at the same sizes."""
    if a is None or b is None:
        return a is None and b is None
    if a.direction != b.direction or len(a.children) != len(b.children):
        return False
    if any(abs(x - y) >= RATIO_TOLERANCE for x, y in zip(_shares(a.ratios), _shares(b.ratios))):
        return False
    return all(matches(x, y) for x, y in zip(a.children, b.children))


def _locate(node: Split, frame: int) -> tuple[int, int]:
    """(child index, frame index inside that child) of `frame` in `node`."""
    start = 0
    for i, c in enumerate(node.children):
        n = n_frames(c)
        if frame < start + n:
            return i, frame - start
        start += n
    raise IndexError(f'no frame {frame}')


def split_frame(node, frame: int, direction: str):
    """`frame` split in two in `direction`; the new frame is `frame + 1`.

    In a split of the same direction, the new frame is a sibling and the
    two share the old frame's size. Otherwise the frame becomes a split of
    two equal halves.
    """
    if direction not in DIRECTIONS:
        raise ValueError(f'unknown split direction {direction!r}')
    if not 0 <= frame < n_frames(node):
        raise IndexError(f'no frame {frame}')
    return normalized(_split(node, frame, direction))


def _split(node, frame, direction):
    if node is None:
        return Split(direction, (1, 1), (None, None))
    i, inner = _locate(node, frame)
    child = node.children[i]
    if child is None and node.direction == direction:
        half = node.ratios[i] / 2
        ratios = node.ratios[:i] + (half, half) + node.ratios[i + 1:]
        children = node.children[:i] + (None, None) + node.children[i + 1:]
        return Split(direction, ratios, children)
    children = list(node.children)
    children[i] = _split(child, inner, direction)
    return Split(node.direction, node.ratios, tuple(children))


def close_frame(node, frame: int):
    """`frame` removed; its size goes to the frame before it (the first: after it).

    ValueError for the only frame of a page.
    """
    if node is None:
        raise ValueError('the only frame of a page cannot be closed')
    if not 0 <= frame < n_frames(node):
        raise IndexError(f'no frame {frame}')
    return normalized(_close(node, frame))


def _close(node: Split, frame: int):
    i, inner = _locate(node, frame)
    child = node.children[i]
    if child is not None:
        children = list(node.children)
        children[i] = _close(child, inner)
        return Split(node.direction, node.ratios, tuple(children))
    ratios = list(node.ratios)
    children = list(node.children)
    heir = i - 1 if i > 0 else 1
    ratios[heir] += ratios[i]
    del ratios[i], children[i]
    if len(children) == 1:
        return children[0]
    return Split(node.direction, tuple(ratios), tuple(children))


def node_at(node, path: tuple):
    for i in path:
        node = node.children[i]
    return node


def with_ratios(node, path: tuple, ratios) -> Split:
    """The split at `path` (child indices from the root) with new `ratios`."""
    if not path:
        if not isinstance(node, Split) or len(ratios) != len(node.children):
            raise ValueError('ratios do not fit the split')
        return Split(node.direction, tuple(ratios), node.children)
    children = list(node.children)
    children[path[0]] = with_ratios(children[path[0]], path[1:], ratios)
    return Split(node.direction, node.ratios, tuple(children))


def to_list(node):
    if node is None:
        return None
    return [node.direction, [round(s, RATIO_DIGITS) for s in _shares(node.ratios)],
            [to_list(c) for c in node.children]]


def from_list(raw):
    """The tree of a stored list, in normal form. ValueError for a bad entry."""
    if raw is None:
        return None
    if not isinstance(raw, (list, tuple)) or len(raw) != 3:
        raise ValueError(f'a split must be [direction, ratios, children]: {raw!r}')
    direction, ratios, children = raw
    if not isinstance(ratios, (list, tuple)) or not isinstance(children, (list, tuple)):
        raise ValueError(f'a split must be [direction, ratios, children]: {raw!r}')
    try:
        ratios = tuple(float(r) for r in ratios)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'bad split ratios {ratios!r}') from exc
    return normalized(Split(direction, ratios, tuple(from_list(c) for c in children)))
