# SPDX-FileCopyrightText: (C) 2026 Intel Corporation
# SPDX-License-Identifier: Apache-2.0

"""Reader for ``kvbundle`` v1 (signed-permutation tables of GHA / RH, ``new-bundle-design/BUNDLE_FORMAT.md``).

A bundle holds ``signs`` (+-1) and ``perm`` per site (``k_pre_rope``, ``k_post_rope``, ``v``) in one of three layouts
(``shared`` [D], ``per_head`` [L, H, D], ``per_layer`` [L, F]); the rotation is ``y = H_block(x[perm] * signs)``.
:meth:`Bundle.fused_tables` turns the post-RoPE K site and the V site into the table layout the fused kvweave
kernels take (``bundle_mode`` 1 = per_head, 2 = per_layer):

* per_head : ``[layers * heads * 2, head_dim]``, row ``(layer * heads + head) * 2 + kv``
* per_layer: ``[layers * 2, heads * head_dim]``, row ``layer * 2 + kv``

which matches the fused ``[layer, token, NH, K|V, HS]`` layout the kernels read.
"""
from __future__ import annotations

import json
import os
import struct
from dataclasses import dataclass
from typing import Sequence

import numpy as np
import torch

SITES = ("k_pre_rope", "k_post_rope", "v")
_LAYOUT_NDIM = {"shared": 1, "per_head": 3, "per_layer": 2}
_ST_DTYPES = {"I8": "<i1", "I16": "<i2", "I32": "<i4", "I64": "<i8"}

BUNDLE_MODE_PER_HEAD = 1
BUNDLE_MODE_PER_LAYER = 2


class BundleError(ValueError):
    """The file is not a valid bundle, or does not fit the model it is used for."""


@dataclass(frozen=True)
class FusedTables:
    """Rotation tables for the fused attention kernels."""

    mode: int  # BUNDLE_MODE_PER_HEAD / BUNDLE_MODE_PER_LAYER
    block: int  # Hadamard block over the table width
    signs: torch.Tensor  # float32 [rows, width]
    perm: torch.Tensor  # int32 [rows, width]


def _pow2(n: int) -> bool:
    return isinstance(n, int) and n > 0 and n & (n - 1) == 0


def _read_safetensors(path: str) -> tuple[dict, dict[str, np.ndarray]]:
    with open(path, "rb") as f:
        (n,) = struct.unpack("<Q", f.read(8))
        header = json.loads(f.read(n))
        data = f.read()
    meta = header.pop("__metadata__", {})
    tensors = {}
    for key, info in header.items():
        if info["dtype"] not in _ST_DTYPES:
            raise BundleError(f"tensor {key!r}: unsupported dtype {info['dtype']}")
        begin, end = info["data_offsets"]
        tensors[key] = np.frombuffer(data[begin:end], dtype=_ST_DTYPES[info["dtype"]]).reshape(info["shape"])
    return meta, tensors


class Bundle:
    """A validated bundle (BUNDLE_FORMAT.md section 7 rules 1-6)."""

    def __init__(self, meta: dict, sites: dict[str, dict[str, np.ndarray]], path: str = ""):
        self.meta = meta
        self.sites = sites
        self.path = path

    @property
    def head_dim(self) -> int:
        return int(self.meta["head_dim"])

    def layout(self, site: str) -> str:
        return self.meta["sites"][site]["layout"]

    def block(self, site: str) -> int:
        return int(self.meta["sites"][site]["hadamard_block"])

    @classmethod
    def load(cls, path: str | os.PathLike) -> "Bundle":
        path = os.fspath(path)
        hm, tensors = _read_safetensors(path)
        if hm.get("format") != "kvbundle":
            raise BundleError(f"{path}: not a kvbundle file")
        try:
            version = int(hm.get("format_version", "0"))
        except ValueError as e:
            raise BundleError(f"{path}: format_version {hm['format_version']!r} is not an integer") from e
        if version > 1:
            raise BundleError(f"{path}: unsupported format_version {hm['format_version']}")
        meta = json.loads(hm["kvbundle_meta"])
        if "sites" not in meta or not all(k in meta for k in ("head_dim", "num_layers", "num_kv_heads")):
            raise BundleError(f"{path}: kvbundle_meta lacks sites/head_dim/num_layers/num_kv_heads")
        sites: dict[str, dict[str, np.ndarray]] = {}
        for key, arr in tensors.items():
            site, _, field = key.partition(".")
            if site not in SITES or field not in ("signs", "perm"):
                raise BundleError(f"{path}: unexpected tensor {key!r}")
            sites.setdefault(site, {})[field] = arr
        if set(meta["sites"]) != set(sites):
            raise BundleError(f"{path}: meta.sites does not match the tensors in the file")
        d = meta["head_dim"]
        if not _pow2(d):
            raise BundleError(f"{path}: head_dim {d} is not a power of two")
        for site, t in sites.items():
            layout = meta["sites"][site]["layout"]
            block = meta["sites"][site]["hadamard_block"]
            if layout not in _LAYOUT_NDIM:
                raise BundleError(f"{path}: site {site}: unknown layout {layout!r}")
            if set(t) != {"signs", "perm"}:
                raise BundleError(f"{path}: site {site} must hold exactly signs and perm")
            s, p = t["signs"], t["perm"]
            if s.shape != p.shape or s.ndim != _LAYOUT_NDIM[layout]:
                raise BundleError(f"{path}: site {site}: shapes {s.shape}/{p.shape} do not fit layout {layout}")
            if layout == "per_head" and s.shape[:2] != (meta["num_layers"], meta["num_kv_heads"]):
                raise BundleError(f"{path}: site {site}: per_head tables must be [num_layers, num_kv_heads, D]")
            if layout == "per_layer" and s.shape[0] != meta["num_layers"]:
                raise BundleError(f"{path}: site {site}: per_layer tables must have num_layers rows")
            width = s.shape[-1]
            if layout != "per_layer" and width != d:
                raise BundleError(f"{path}: site {site}: {layout} tables must have head_dim {d} entries")
            if width % d != 0 or not np.all(np.abs(s) == 1):
                raise BundleError(f"{path}: site {site}: signs must be +-1 with a width multiple of head_dim")
            if not np.all(np.sort(p, axis=-1) == np.arange(width)):
                raise BundleError(f"{path}: site {site}: perm is not a permutation")
            if not _pow2(block) or width % block != 0 or (layout != "per_layer" and block != d):
                raise BundleError(f"{path}: site {site}: invalid hadamard_block {block} for layout {layout}")
        return cls(meta, sites, path)

    # -- model fit ------------------------------------------------------------------------------------------------
    def check_model(self, *, head_dim: int, num_kv_heads: int, model_name: str | None = None,
                    model_revision: str | None = None) -> None:
        """Reject a bundle calibrated for another model (section 7 rule 7, as hard errors)."""
        if self.head_dim != head_dim:
            raise BundleError(f"{self.path}: bundle head_dim {self.head_dim} != model head_dim {head_dim}")
        if self.layout("v") != "shared" and int(self.meta["num_kv_heads"]) != num_kv_heads:
            # num_kv_heads is this rank's head count: per_head / per_layer tables are per head, so TP shards are rejected.
            raise BundleError(
                f"{self.path}: bundle num_kv_heads {self.meta['num_kv_heads']} != num_kv_heads {num_kv_heads} on this "
                "rank (per_head/per_layer bundles need every KV head of the model on one device)")
        for site in ("k_post_rope", "v"):
            if site not in self.sites:
                raise BundleError(f"{self.path}: bundle has no {site!r} site (the KV cache stores post-RoPE K and V)")
        if self.layout("k_post_rope") != self.layout("v") or self.block("k_post_rope") != self.block("v"):
            raise BundleError(f"{self.path}: the k_post_rope and v sites must share layout and hadamard_block")
        bundle_model = self.meta.get("model")
        if bundle_model and model_name is not None:
            norm = lambda s: os.path.basename(str(s).rstrip("/")).lower()  # noqa: E731
            if norm(bundle_model) != norm(model_name):
                raise BundleError(f"{self.path}: bundle was calibrated for {bundle_model!r}, serving {model_name!r}")
        bundle_rev = self.meta.get("model_revision")
        if bundle_rev and model_revision is not None and bundle_rev != model_revision:
            raise BundleError(
                f"{self.path}: bundle model_revision {bundle_rev} != serving model_revision {model_revision}")

    # -- tables for the kernels ---------------------------------------------------------------------------------
    def fused_tables(self, layer_ids: Sequence[int], num_kv_heads: int, *, head_offset: int = 0) -> FusedTables:
        """Tables for fused chunks of ``len(layer_ids)`` attention layers; ``layer_ids`` are decoder layer indices.

        ``num_kv_heads`` is the number of KV heads in the chunk (a tensor-parallel shard starts at ``head_offset``).
        ``per_layer`` permutations cross heads, so they need all KV heads of the model in the chunk.
        """
        layer_ids = [int(i) for i in layer_ids]
        k, v = self.sites["k_post_rope"], self.sites["v"]
        layout, block, d = self.layout("v"), self.block("v"), self.head_dim
        if not 32 <= block <= 1024:
            raise BundleError(f"{self.path}: hadamard_block {block} is outside the kernels' [32, 1024] range")
        if layout == "shared":
            if k["signs"].shape != (d,):
                raise BundleError("shared tables must have shape [head_dim]")
            rows = len(layer_ids) * num_kv_heads * 2
            signs = np.broadcast_to(np.stack([k["signs"], v["signs"]]), (rows // 2, 2, d)).reshape(rows, d)
            perm = np.broadcast_to(np.stack([k["perm"], v["perm"]]), (rows // 2, 2, d)).reshape(rows, d)
            mode = BUNDLE_MODE_PER_HEAD
        else:
            num_layers = int(self.meta["num_layers"])
            if not layer_ids or min(layer_ids) < 0 or max(layer_ids) >= num_layers:
                raise BundleError(f"layer ids {layer_ids} are outside the bundle's {num_layers} layers")
            total_heads = int(self.meta["num_kv_heads"])
            if layout == "per_head":
                if head_offset < 0 or head_offset + num_kv_heads > total_heads:
                    raise BundleError("KV head shard is outside the bundle's heads")
                sel = (layer_ids, slice(head_offset, head_offset + num_kv_heads))
                signs = np.stack([k["signs"][sel], v["signs"][sel]], axis=2).reshape(-1, d)  # [L, H, 2, D]
                perm = np.stack([k["perm"][sel], v["perm"][sel]], axis=2).reshape(-1, d)
                mode = BUNDLE_MODE_PER_HEAD
            else:
                if num_kv_heads != total_heads or head_offset != 0:
                    raise BundleError("a per_layer bundle permutes across KV heads and needs all of them on one device")
                width = k["signs"].shape[-1]
                signs = np.stack([k["signs"][layer_ids], v["signs"][layer_ids]], axis=1).reshape(-1, width)
                perm = np.stack([k["perm"][layer_ids], v["perm"][layer_ids]], axis=1).reshape(-1, width)
                mode = BUNDLE_MODE_PER_LAYER
        return FusedTables(
            mode=mode,
            block=block,
            signs=torch.from_numpy(np.ascontiguousarray(signs, dtype=np.float32)),
            perm=torch.from_numpy(np.ascontiguousarray(perm, dtype=np.int32)),
        )
