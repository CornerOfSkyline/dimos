"""Read-only: validate the Gate B CLI config tokens against the blueprint parser.

Does NOT start anything. Loads the real blueprint (same import-time selection
the CLI does) and parses the exact token list the Gate B launcher will use.
"""
import os
import sys

from dimos.core.global_config import global_config

global_config.update(simulation="mujoco", vln_policy="activevln",
                     zenoh_scout_addr="224.0.0.230:7446", zenoh_domain="gateb_probe")

from dimos.core.coordination.blueprint_config.parser import BlueprintConfigParser
from dimos.robot.unitree.go2.blueprints.agentic.unitree_go2_agentic_activevln import (
    unitree_go2_agentic_activevln as bp,
)

TOKENS = [
    "--mcpserver.port", "9991",
    "--activevlnskill.base-url", "http://localhost:8003/v1",
    "--activevlnskill.model", "activevln",
    "--activevlnskill.drive-hz", "50",
    "--activevlnskill.execution-mode", "supervised",
    "--activevlnskill.recovery-enabled", "true",
    "--activevlnskill.recovery-time-budget-s", "180",
    "--activevlnskill.recovery-no-progress-turn-budget", "5",
]
try:
    parsed = BlueprintConfigParser(bp).parse(TOKENS, config_path=None, environ=os.environ,
                                             global_overrides={})
except Exception as e:
    print("PARSE-FAIL", type(e).__name__, e)
    sys.exit(1)
mc = parsed._module_config_values if hasattr(parsed, "_module_config_values") else {}
print("PARSE-OK")
for name in sorted(mc):
    if name in ("mcpserver", "activevlnskill"):
        print(name, dict(mc[name]))
