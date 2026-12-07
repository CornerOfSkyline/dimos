#!/usr/bin/env python3
"""CPU-only pxr/USD rebuild test (run in the Isaac Python environment).

No AppLauncher/Kit/CUDA.  This test is skipped in the general DimOS venv
(no pxr); run it with the pxr extcache path and LD_LIBRARY_PATH documented in
M3_04E1_REPORT.md.
"""

from __future__ import annotations

import hashlib
import math
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[4]
TOOLS = ROOT / "artifacts/vln_m3/m3_04e1_forensics/tools"
sys.path.insert(0, str(TOOLS))

pxr = pytest.importorskip("pxr")
from pxr import Usd, UsdGeom  # noqa: E402

import forensics_common as common  # noqa: E402
import usd_attribute as ua  # noqa: E402

SCENE = Path("/home/zjf/models/task30/vlnverse_scenes/kujiale_0047/"
             "start_result_navigation.usd")


def test_usd_rebuild_matches_runtime_map_and_blame_is_bedding() -> None:
    if not SCENE.exists():
        pytest.skip("kujiale USD scene is unavailable")
    saved = common.load_map()
    chunk = common.load_chunk(2)
    blocked = [item for item in chunk["result"]["plan"]["collision_checks"]
               if item["reason"]][0]
    end = blocked["end"]
    stage = Usd.Stage.Open(str(SCENE))
    cache = UsdGeom.XformCache(Usd.TimeCode.Default())
    obs, sup, origin, meshes, triangles = ua._rasterize_map(
        stage, cache, saved["resolution"])
    assert meshes == 1343
    assert triangles == 605225
    assert tuple(origin) == saved["origin"]
    assert np.array_equal(obs, saved["obstacle"])
    assert np.array_equal(sup, saved["support"])
    assert hashlib.sha256(obs.tobytes() + sup.tobytes()).hexdigest() == \
        hashlib.sha256(saved["obstacle"].tobytes()
                       + saved["support"].tobytes()).hexdigest()
    first = common.cells_in_footprint(
        saved["obstacle"], saved["support"], saved["origin"],
        saved["resolution"], saved["footprint"], end["x"], end["y"],
        math.radians(end["yaw_deg"]), 0.01)
    cells = {(cell["row"], cell["col"])
             for cell in first["occupied_cells"]}
    assert cells == {(380, 389)}
    hits, info = ua._attribute_cells(
        stage, cache, cells=cells, origin=saved["origin"],
        resolution=saved["resolution"])
    paths = hits[(380, 389)]
    assert paths == {
        "/Root/Meshes/bedroom_730/bedding_0000/Meshes/bedding_0000/"
        "mesh_0001/SM_Clutter_0006_Part_0000_282"}
    path = next(iter(paths))
    assert info[path]["room"] == "bedroom_730"
    assert info[path]["bbox_min"][2] < 0.55
    assert info[path]["bbox_max"][2] > 0.06