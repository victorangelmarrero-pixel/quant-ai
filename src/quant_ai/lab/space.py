"""Parameter spaces: enumeration, constraints, stable IDs and deterministic configuration hashes."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import product

import numpy as np


@dataclass(frozen=True)
class Space:
    """A finite grid. A configuration is its flat C-order index, so ties always break the same way."""

    names: tuple[str, ...]
    values: tuple[tuple, ...]
    constraint: Callable[[dict], bool] | None = field(default=None, compare=False)

    def __post_init__(self):
        if len(self.names) != len(self.values) or not all(len(set(v)) == len(v) > 0 for v in self.values):
            raise ValueError("each parameter needs at least one value and no repeats")

    @property
    def shape(self) -> tuple[int, ...]:
        return tuple(len(v) for v in self.values)

    @property
    def size(self) -> int:
        return int(np.prod(self.shape))

    def config(self, index: int) -> dict:
        if not 0 <= index < self.size:
            raise IndexError(index)
        at = np.unravel_index(int(index), self.shape)
        return {n: v[i] for n, v, i in zip(self.names, self.values, at, strict=True)}

    def index(self, config: dict) -> int:
        at = [v.index(config[n]) for n, v in zip(self.names, self.values, strict=True)]
        return int(np.ravel_multi_index(at, self.shape))

    def genes(self, index) -> np.ndarray:
        return np.stack(np.unravel_index(np.asarray(index), self.shape), axis=-1)

    def flat(self, genes) -> np.ndarray:
        return np.ravel_multi_index(tuple(np.moveaxis(np.asarray(genes), -1, 0)), self.shape)

    def valid(self, index: int) -> bool:
        return self.constraint is None or bool(self.constraint(self.config(index)))

    def valid_indices(self) -> np.ndarray:
        if self.constraint is None:
            return np.arange(self.size)
        rows = (dict(zip(self.names, row, strict=True)) for row in product(*self.values))
        return np.flatnonzero(np.fromiter((self.constraint(r) for r in rows), bool, self.size))

    def neighbours(self, index: int, radius: int = 1) -> np.ndarray:
        """Valid configurations that differ by up to `radius` grid steps in exactly one ordered parameter."""
        base, out = self.genes(index), []
        for k, values in enumerate(self.values):
            ordered = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in values)
            for step in range(-radius, radius + 1) if ordered else ():
                g = base.copy()
                g[k] += step
                if step and 0 <= g[k] < len(values) and self.valid(int(self.flat(g))):
                    out.append(int(self.flat(g)))
        return np.array(sorted(out), int)

    def to_dict(self) -> dict:
        return {n: list(v) for n, v in zip(self.names, self.values, strict=True)}


def config_hash(family: str, version: str, dataset: str, instrument: dict, config: dict) -> str:
    """Same strategy, code version, data, costs and parameters give the same ID on any machine."""
    payload = json.dumps(
        [family, version, dataset, instrument, config], sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(payload.encode()).hexdigest()[:20]


def tenths(count: int, step: int) -> tuple[float, ...]:
    """count values step/10, 2*step/10, ... without floating-point drift."""
    return tuple(step * k / 10 for k in range(1, count + 1))
