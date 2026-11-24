# Split-plan examples (`pai-agents-split/1`)

<!-- doc_check: pending pai agents -->

Toy inputs for `pai agents plan`; see [docs/AGENTS-PLAN.md](../../docs/AGENTS-PLAN.md). Nothing here is a
real project's instruction file.

| Folder | What |
| --- | --- |
| `b1/` | The 25-line toy file from the R7 design (`AGENTS.source.md`), its hand-written plan `AGENTS-SPLIT.json` (7 segments: 3 constitution, 1 delete, 2 contract with one edited, 1 lane) and the generated view `AGENTS-SPLIT.view.md`. |

The source is named `AGENTS.source.md`, not `AGENTS.md`, so that no agent loads the toy rules as
instructions for this repository. Try it:

```sh
python3 -B swarm/agents_plan.py --check examples/agents-split/b1/AGENTS-SPLIT.json examples/agents-split/b1/AGENTS.source.md --schema
python3 -B swarm/agents_plan.py --render examples/agents-split/b1/AGENTS-SPLIT.json examples/agents-split/b1/AGENTS.source.md /tmp/b1-rendered
```
