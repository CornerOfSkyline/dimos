"""TASK08 camera-only official replay with the frozen Aliengo-matched viewpoint."""

import json
import os
from scripts.eval.configs.flash_camera_render_taa_cfg import eval_cfg as base

eval_cfg = base.model_copy(deep=True)
eval_cfg.task.task_name = "task08_camera_expert"
eval_cfg.task.scene.scene_asset_path = ""
eval_cfg.task.task_settings["max_step"] = 500
eval_cfg.task.robot.robot_settings.update(
    camera_position=[0.36861270546913194, 0.0, 0.5028191751507858],
    camera_orientation=[0.5, 0.5, -0.5, -0.5],
    camera_horizontal_fov=90.0,
)
eval_cfg.agent.model_settings["actions"] = json.loads(
    os.environ.get("TASK03_ACTIONS", "[0]")
)
eval_cfg.env.env_settings["render_diagnostics"] = False
eval_cfg.eval_settings["post_stop_frames"] = 0
