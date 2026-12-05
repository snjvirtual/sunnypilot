# C3XL route-driven driving (experimental): start here

This folder is the hand-over for a new session (or the owner, later) to start the experiment **from scratch**, with no other context.

| File | What it is |
| :-- | :-- |
| `PLAN.md` | The plan as a deck (21 slides, separated by `---`): the six wishes, feasibility, architecture, shadow mode first, gates, milestones |
| `deck.html` | The same deck as one self-contained page: open it in a browser (arrow keys, `P` to print). Rebuild: `python3 docs/fsd/build_deck.py` |
| `CONTEXT.md` | Project, branch roles, owner rules, how the device is reached and deployed, testing, lessons, message slots |
| `BACKLOG.md` | Work items with steps and acceptance, from M0 |
| `RESEARCH_NOTES.md` | The owner's research note on training a custom policy (file `Useful Information` in the repo root), checked against this code: what holds, what is unverified |

## In five lines

1. **Goal of this branch**: route-aware speed and turns, nudge-confirmed maneuvers, towards a supervised A-to-B drive, with a **shadow mode** that proves every piece before it actuates. The daily-driver branch `c3xl-sp-dev` stays reliable and separate
2. **Biggest facts**: navigation data is read only by the screen today; the driving model has no route input; the panda allows no transmit path to the turn signal; unsupervised self-driving is not a goal on this hardware
3. **Do first**: M0 (replay harness, route-horizon extractor) then shadow mode, before any planning code
4. **Never**: push to `c3xl-sp-dev` (it is auto-deployed), commit secrets or personal data, change panda firmware without the owner's approval, actuate without a passed gate
5. **Ask the owner for**: device access (their Remote Control session), a recent drive's logs or report, the first road type to target

## Branch

`c3xl-fsd-experimental`, created from the daily branch at 197bed7 on 2026-12-05 (then called `c3xl-sp-dev-next`, now retired). The daily branch `c3xl-sp-dev` keeps moving; merge or rebase from it when you need its fixes (no force-pushes of shared branches).

## Not in this repository (ask the owner)

Drive logs, device and PC addresses, remote-session ids, the owner's earlier project notes, the Mapbox token.
