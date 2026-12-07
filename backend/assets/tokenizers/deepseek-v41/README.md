# DeepSeek V4.1 local tokenizer

`tokenizer.json` retains the original bytes of
[`deepseek-ai/deepseek-recipe`](https://github.com/deepseek-ai/deepseek-recipe/blob/935817c66f5d6e64838f419692545f06787e485f/static/tokenizers/v41/tokenizer.json),
commit `935817c66f5d6e64838f419692545f06787e485f`, Git blob
`3abdf13e3488acc65e11e6a57f073f6673175c3a`.

- SHA-256: `81f64d1248a68ce3663e07ab3ee48b851e5df0e32d27cb98e4c9a268151e8d99`
- Size: 6,367,247 bytes.
- MIT tokenizer notice: `LICENSE.tokenizer` (Copyright 2023 DeepSeek).
- MIT encoding notice: `LICENSE.recipe` (Copyright 2026 DeepSeek).

The recipe identifies this asset as a modified copy of
`deepseek-ai/DeepSeek-V4-Flash-Vision-Exp`, compared at Hugging Face revision
`6821d6ad3681a4b137b066b76094fa82ebd0a380`: token 129264 is reassigned to
`<｜image｜>` with `special=true`. Its original import revision was not recorded.
This product does not support images in the diagnostic counter.

`app/integrations/models/deepseek_count.py` adapts the text and OpenAI Chat
Completions function-tool rendering from `deepseek-recipe-encoding/src/v4/dsv41.rs`,
its tool instructions from `src/v4/mod.rs`, and the explicit special-token
encoding from `src/tokenizer.rs` at the pinned recipe commit. The port covers
DSML tool definitions and calls, tool result ordering, assistant reasoning in
tool history, and the JSON response-format templates represented in the replay.
The port is covered by `LICENSE.recipe`. It uses the existing pinned
`tokenizers==0.23.3`. The first use of the bundled asset verifies the checksum
and caches the plain tokenizer and added-token IDs for the process. The plain
tokenizer has its added tokens removed in memory. Template control tokens use
explicit added-token IDs, while their spellings in user text remain plain text.

The cloud alias `deepseek-flash` maps to local `DeepSeek-V4.1-Flash` for offline
diagnostics and opt-in `tokenizer` budget admission. Local counts carry
`exact=false`. Admission adds a configurable margin and switches back to the
byte guard when the request shape is unsupported or the process detects drift.
