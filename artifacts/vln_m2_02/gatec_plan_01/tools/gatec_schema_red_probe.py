"""RED probe: does the current schema v0.1 accept an incomplete motion record?

It should NOT (review R3), but v0.1 has no stage-conditional requirements.
Run before implementing the v0.2 fail-closed schema; archive the output.
"""
import json
from pathlib import Path

import jsonschema

D = Path(__file__).resolve().parents[1]
schema = json.loads((D / "GATE_C_DATA_SCHEMA.json").read_text())
rec = json.loads((D / "tools/fixtures/incomplete_motion_v01.json").read_text())
jsonschema.Draft7Validator(schema).validate(rec)
print("RED: schema v0.1 ACCEPTED an incomplete motion record")
print("missing: operators, stage authorization, stop_mode, containment evidence,")
print("         control-network isolation, all raw traces, non-empty manifest,")
print("         coverage/max-gap, and C1/S1/P1/E1 pass results")
