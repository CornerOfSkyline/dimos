"""TASK08 autonomous camera evaluation: unchanged policy, 120 decisions/500 steps."""

from scripts.eval.configs.task08_camera_expert_cfg import eval_cfg as embodiment
from scripts.eval.configs.activevln_demo_cfg import eval_cfg as policy

eval_cfg = embodiment.model_copy(deep=True)
eval_cfg.task.task_name = "activevln_camera_task08"
eval_cfg.agent = policy.agent.model_copy(deep=True)
eval_cfg.agent.model_settings.update(
    max_turns=120, trajectory_diagnostics=True, save_request_images=True
)
