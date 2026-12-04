# M3-02C — ActiveVLN weights-use position

- **Task**: M3-02C-ACTIVEVLN-POLICY-INTEGRATION (Issue #29)
- **Date**: 2026-12-04
- **Selected model**: `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` @
  `160987313e3e869705f42400d1b8f28177044518`
- **Status**: `RESEARCH_POSITION_RECORDED`
- **Real fixture inference (C-03)**: **NOT AUTHORIZED in this execution**;
  no model request was made.

## 1. License layers

| Layer | Finding | Evidence |
|---|---|---|
| ActiveVLN project code | **Apache-2.0** (`LICENSE` present) | `arvillion/ActiveVLN` @ `3a0c63b00e4f42c828cc74c3554afce17641da60` |
| RL checkpoint repository `Arvil/Qwen2.5-VL-3B_rl_r2r_4000` | **No license declared** (HF API `cardData.license` absent; no LICENSE file in the local snapshot) | HF metadata in M3-02A evidence; local snapshot listing |
| SFT ancestor `Arvil/Qwen2.5-VL-3B_sft_r2r_envdrop_multiturn` | **No license declared** (HF API `cardData.license` absent) | HF API metadata query |
| Base model `Qwen/Qwen2.5-VL-3B-Instruct` @ `66285546d2b821cf421d4f5eb2576359d3770cd3` | **`qwen-research` license** (research terms) | HF model-card YAML `license_name: qwen-research` + Qwen LICENSE link |
| Training data lineage | R2R, R2R-EnvDrop, RxR; the upstream README states the RxR data used for SFT was collected by StreamVLN and converted to the R2R action space | ActiveVLN upstream README |

The Apache-2.0 project-code license does **not** establish a license for the
model weights. The checkpoint publisher declares no separate weight license,
and the base model is research-licensed. No permission from a rights holder
beyond those terms has been documented.

## 2. Operator position recorded

The operator has recorded the following engineering position for this project:

- The model is used only for **internal, non-commercial research validation**
  of the Dimos-VLN integration.
- **No weight redistribution** and **no commercial deployment** are permitted
  from this project.
- The missing explicit checkpoint license is a **residual legal risk**; an
  operator engineering authorization does not replace permission from the
  rights holder.
- Any real inference (C-03) requires a separate explicit authorization after
  this position is confirmed for that run.

## 3. Effect on C-03

C-03 is **not authorized** in this execution. No request, response, mock
substitute or fabricated inference record was produced. If the operator later
authorizes C-03, the authorization must explicitly reference this rights
position and accept the residual risk; otherwise the correct status remains
`RIGHTS_BLOCKED`.
