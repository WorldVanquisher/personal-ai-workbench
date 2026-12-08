# claude -p result lines from a real runner (replay fixture)

`night-runs.jsonl.gz`: 551 runs of `claude -p --output-format stream-json`, as the NAS runner kept them between
2026-12-03 and 2026-12-07 (local time). One JSON object per run, oldest first:

    {"run": "r001", "exit": 0, "attempt": 1, "events": 4, "last_event_type": "result", "results": [ ... ]}

`results` holds every `type: "result"` line of that run, in the order claude wrote them, cut down to structure and
numbers: `subtype`, `is_error`, `terminal_reason`, `stop_reason`, `api_error_status`, `api_error_type`, `num_turns`,
`duration_ms`, `total_cost_usd`, `usage` (the four token counts), `modelUsage` (per model: `costUSD`, `inputTokens`,
`outputTokens`), `permission_denials` (a count), `queued_turn_count`, `result_index`, and `session` (`s001`...,
replacing the real session id; the same session keeps the same name). `exit` is the runner's exit code for the run
(`null` when it did not record one); `attempt` is the runner's attempt number for the job (`null` when not recorded);
`events` is how many stream lines the run had and `last_event_type` the type of the last one.

Left out on purpose: the `result` text, every other event, prompts, commands, paths and the real session ids. Nothing
in the file is text a model wrote.

This is the runner's stream-json output, which can hold several result lines per run. `pai round launch --headless`
now runs `claude -p --output-format stream-json --verbose` too (the runner's arguments), so the "several results, take
the last" tests check how `result_in` reads the output PAI itself receives. PAI's own path was never run with a real
claude; the shape is the runner's. Runs made before that left a single JSON result object in `<run>.json`, which
`result_in` still reads.

Made by a one-off export script from the runner's own records (not kept in this repository), then compressed (`gzip
-9`, no timestamp). Read it with `tools/replay_results.py swarm/tests/fixtures/claude_results/night-runs.jsonl.gz`.
