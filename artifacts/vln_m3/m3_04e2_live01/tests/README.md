# M3-04E2-LIVE-01 local tests

Command:
  cd dimos
  PYTHONPATH=<worktree>/dimos .venv/bin/python -m pytest \
    dimos/navigation/experimental/active_vln/test_m3_04e2_live01_blueprint.py \
    dimos/navigation/experimental/active_vln/test_m3_04e2_live01_reference_skill.py \
    dimos/agents/test_m3_04e2_llm_budget.py \
    dimos/agents/test_m3_04e2_reference_agent_integration.py \
    dimos/navigation/experimental/active_vln/test_m3_04e2_agent_supervised.py -q

Result: 34 passed (16 LIVE-01 + 18 M3-04E2).

Regressions:
  - ActiveVLN: 114 passed
  - Runtime / Isaac observation: 93 passed

No real Agent LLM, task30, vLLM, Isaac GPU or robot operation.
