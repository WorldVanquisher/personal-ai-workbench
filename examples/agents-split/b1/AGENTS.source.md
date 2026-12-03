# Project rules

## Safety
- Agents never push, open pull requests or deploy.
- Agents run no AWS or Terraform command.

## Definition of done
- `make test` passes.
- The handoff lists every changed path and each check's exit code.

## Current stage
Round 4 delivered the export endpoint on 2026-11-02 (see /home/alice/notes/r4.md).

## Extraction
- Extraction prompts are versioned as `knowledge_extraction_v1`.
- The extractor never writes to the entries table.
- After any change under internal/extractor/, run `go test ./internal/extractor/...`.

## Speaking
- Out of scope: speech processing.
- Transcription uses local Whisper in tools/speaking/.

## This round: lane extraction
- Goal: add the v3 prompt.
- Change only internal/extractor/.
