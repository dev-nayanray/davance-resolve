# Phase 11: full integration — plan

From the approved plan: *one complete studio.* Depends on Phases 1 to 10.

| Approved item | How it is done here |
|---|---|
| Full Sendai Nature Documentary | The Sendai sample is not here yet (decision 10), so a stand-in documentary made of generated clips with sound ("interview_ranger", "forest_morning", "river_birds") goes from brief to approved delivery. The real sample stays NOT VERIFIED until you send it. |
| Full photo project | Generated photos (landscape, warm light, portrait, dark) from intake to the delivery ZIP. |
| Both at once | Both projects share one studio: the moves of the two projects alternate between two workers. |
| Failure tests: power, network, disk, Resolve | Power: a worker dies in the middle of a step (in the tests, and for real on the running stack: the worker process is killed and started again). Network: the whole run with every connection outside this computer refused. Disk: "no space left on device" in the middle of an export. Resolve: Resolve closes in the middle of a photo export. Each must end with a clear reason, nothing delivered by mistake, and the project finishing after the problem is gone. |
| Check cost totals against provider bills | No paid provider is used (decision 6). A priced stand-in provider keeps its own invoice; the spending ledger, the Cost page and the invoice must agree to the cent. Real provider bills stay NOT VERIFIED. |

**Test:** end-to-end runs in all four modes (AUTO, MANUAL, HYBRID, CUSTOM), for both projects.

**Acceptance:** both projects finish from brief to approved delivery with nothing skipped: every step of the
project's own pipeline succeeded or was approved, every agent step has its result, every gate has a decision, the
owner-only gates were decided by the owner in every mode, the originals are unchanged, and the delivery is there.

Everything a person does is done through the API, as the owner does in the dashboard. Every approval is a test
approval in a throwaway database.
