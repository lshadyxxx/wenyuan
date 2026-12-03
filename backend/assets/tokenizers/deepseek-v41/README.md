# DeepSeek V4.1 diagnostic tokenizer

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

`app/integrations/models/deepseek_count.py` adapts the plain-text subset of
`deepseek-recipe-encoding/src/v4/dsv41.rs` and `src/tokenizer.rs` from that recipe
commit. It uses the existing pinned `tokenizers==0.23.3`; the official recipe
wheel is not a runtime dependency. Every count checks the asset bytes. Added
tokens are removed only from the in-memory plain tokenizer; template control
tokens use explicit added-token IDs. Plain user spellings remain plain text.

The cloud alias `deepseek-flash` is mapped to local `DeepSeek-V4.1-Flash` for
diagnostics only. There is no immutable cloud preprocessing revision binding;
finite official-binding/cloud matches do not grant provider-exact counting.
`exact=false` and production budget rejection remain mandatory.
