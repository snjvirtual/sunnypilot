# Research note on custom driving policies: checked against this code

Source: the file `Useful Information` in the repository root, added by the owner on 2026-12-05. It is an AI-generated summary with web references (Reddit, sunnypilot community and wiki pages). Treat it as input, not as fact. Below: each claim that matters for this plan, and what we could verify. Verified items cite files.

## What the note says

1. Selectable driving models are either archived comma.ai releases or sunnypilot's own policies (frozen comma vision encoder + trained policy head, reprojective simulator, distilled world model, imitation + DAgger + RL)
2. A policy can be fine-tuned on a single consumer GPU if the vision model is frozen and only the policy head is trained on one's own drive logs (50-200+ hours suggested)
3. A retrained policy can take new inputs: IMU, map attributes, junction flags, navigation route features. Existing inputs: desire, traffic convention, curvature/speed state, and "in nav-enabled architectures" compressed route features
4. Practical advice: ego-relative inputs only, mask new inputs randomly in training, use manual-driving logs, test cautiously on a test branch

## What we verified in this repository

| Claim | Result |
| :-- | :-- |
| Policy inputs today | `openpilot/sunnypilot/modeld_v2/modeld.py` feeds `desire`, `traffic_convention`, `lateral_control_params`, `action_t`, `speed_limit` to the model (line ~175). **No navigation or route input** |
| "Nav-enabled architectures" consume route features | **Not true for this runner.** The old `navModel` message is deprecated in `cereal/log.capnp`. Other bundles might differ: VERIFY per bundle with `get_model_metadata.py` |
| New inputs need runner changes | True: `modeld_v2/modeld.py`, `model_adapters.py` (input contract), `compile_modeld.py` (shapes) would change |
| Desire and lane-turn inputs exist | True (`desire_helper.py`, `lane_turn_desire.py`, `ModelDataV2SP.laneTurnDirection`) |
| A `speed_limit` input exists | True, a precedent for map scalars entering the policy |

## What stays unverified (VERIFY before relying on it)

- Training feasibility numbers (16 GB VRAM, hours to days, 50-200 h of data): plausible, not tested
- That comma's vision encoder can be frozen and its embeddings reused for a new head with our bundle format
- That a retrained policy runs at 20 Hz on this device with the extra inputs (compute is already tight: see `PLAN.md`)
- The sunnypilot training write-up referenced by the note: read it before designing the pipeline

## How it fits the plan

It becomes **Track B** in `PLAN.md` (slide "Track B"): a learned policy with route inputs, to be decided after enough route-logged driving data exists. `BACKLOG.md` F-080 to F-083 hold the work items; F-080 (dataset logging) starts with M0 so shadow-mode data doubles as training data.

## A note on this file

The original note contains the owner's city and hardware (a public repository). Consider trimming or moving it to a private place before the branch is shared widely.
