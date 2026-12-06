"""Native single-task navigation using the released ActiveVLN checkpoint."""

import os
from scripts.eval.configs.flash_camera_smoke_cfg import (
    eval_cfg as smoke_cfg,
    PROJECT,
    OUTPUT,
)
from vlnverse.configs.agent import AgentCfg

eval_cfg = smoke_cfg.model_copy(deep=True)
eval_cfg.task.task_name = "activevln_demo"
eval_cfg.task.task_settings["max_step"] = 100
eval_cfg.agent = AgentCfg(
    model_name="activevln",
    ckpt_path=os.environ.get(
        "ACTIVEVLN_REMOTE_MODEL", str(PROJECT / "assets/models/activevln_r2r_rl")
    ),
    server_host="127.0.0.1",
    server_port=8027,
    model_settings={
        "activevln_root": str(PROJECT / "workspace/ActiveVLN"),
        "base_url": os.environ.get("ACTIVEVLN_BASE_URL", "http://127.0.0.1:8013/v1"),
        "result_path": str(OUTPUT / "policy"),
        "max_pixels": 76800,
        "max_turns": 8,
    },
)
