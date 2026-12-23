# User guide

DAVANCE RESOLVE AI is a studio of agents that prepares your videos and photos in DaVinci Resolve. **You stay in
control**: nothing is rendered for delivery, delivered or published without your approval.

## Signing in and the people who use it

Open the dashboard in a browser and sign in. There are three roles:

| Role | Can do |
|---|---|
| Owner (you) | Everything, including every decision, the final approvals and publishing. |
| Editor | Make choices and changes, start and retry steps. Cannot give the final approvals. |
| Viewer | Look only. |

## A project, step by step

1. **New project** (Projects, then New). Choose the type: a video type (for example *documentary*) or *photo*. Give it
   a brief: the topic, the platforms and the length.
2. **Point it at a folder**: the folder with your footage or photos. The originals are only read, never changed.
   Every file is fingerprinted, so any change to an original is noticed.
3. **Licences**: on the project's Assets page, mark each file's rights (your own, licensed, ...). A file without a
   cleared licence blocks the render.
4. The steps run:
   - **Video, 24 steps:** intake, scan, rights, footage analysis, editing plan, timeline in Resolve, colour, Fusion,
     audio, the final rights review, checks before and after the render, render, thumbnail, SEO, the publishing
     package, publishing, delivery.
   - **Photos, 12 steps:** intake and plan, rights, colour, retouching, compositing, design, export, QC, delivery.
5. **Your decisions** wait on the Approvals page, and on the project's pages (Plan, Edit, Finish, Photos,
   Publishing). For each one you can approve it, ask for changes (with your words), or reject it. A revision makes a
   new version; you can compare versions.

## The four modes

Set the mode on the project (and, in CUSTOM, per agent on the Agents page).

| Mode | What happens |
|---|---|
| AUTO | Steps start by themselves. A creative approval (plan, colour, audio, photo plan, photo edit) is given automatically **only when the result has no warnings**; otherwise it waits for you. |
| HYBRID | Steps start by themselves; every approval waits for you. |
| MANUAL | You start every step and decide every approval. |
| CUSTOM | Each agent follows its own mode (set on the Agents page); the rest follow the project. |

In **every** mode these always wait for you, and are never automatic:
- the final rights review;
- the final render;
- the publishing package and publishing;
- the final photo approval.

## When a step stops

A stopped step shows its reason on the project page, in plain words. Then:

| What you see | What to do |
|---|---|
| "the disk is full" | Free some space (see the storage report below), then press **Try again**. |
| "the computer ran out of memory" | Close other programs; for renders, `FFMPEG_THREADS=2` in the settings helps. Then **Try again**. |
| "interrupted: the worker stopped" | The power went or the app was closed during a render. Nothing to fix: the step was given back and makes a new version by itself. |
| "resolve ..." | Open DaVinci Resolve, then **Try again**. A cut-off export is kept as it was; the new one goes to a new folder. |
| A licence or rights message | Fix the licence on the Assets page, then **Try again** (or start again from the rights step). |

Nothing from a failed attempt is ever delivered. Old versions are kept, never overwritten.

## Costs

The Costs page shows what AI calls cost, per project and per month, against your monthly limit. Until you choose a
paid AI provider, the app uses its built-in rules and costs nothing.

## Keeping it safe

See [MAINTENANCE.md](MAINTENANCE.md):
- **daily**: a backup;
- **weekly**: the storage report;
- **monthly**: a restore drill and the dependency audits.

The commands are in that file. A backup made with `--with-media` holds your project files too. It can be restored
onto a new machine and a new, empty folder.
