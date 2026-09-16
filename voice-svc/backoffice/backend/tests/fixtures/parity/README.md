# JS parity goldens (Task 0)

These are input/output goldens captured from the JavaScript implementation at commit `3721603`, before the Python port. The JS tests will be deleted. After that, these files are the reference that `domain\voice\`, `services\`, `generation\`, `evaluation\` and `worker\` must match.

- Captured with Node v24.14.1 on win32, `TZ=UTC`, no `.env`, and Fish/OpenAI keys unset. No network, no servers, no paid calls.
- The capture scripts were one-off scratch files and are not kept in the repo. The goldens are the artifact.
- A case name ending in `(test)` was taken from an existing JS test. All other cases were added edge or error cases.

## Layout

| Directory | JS source root |
|---|---|
| `voice-lab-lib\` | `voice-svc\voice-lab\lib\*.mjs` |
| `voice-lab-lib-internal\` | `voice-svc\voice-lab\lib\internal\*.mjs` |
| `voice-lab-generation\` | `voice-svc\voice-lab\generation\*.mjs`, plus `stages.json` for stage helpers |
| `voice-lab-evaluation\` | `voice-svc\voice-lab\evaluation\ab\*.mjs` (`ab-run`, `ab-tts`, `ab-cli`) |
| `voice-lab-runner\` | `voice-svc\voice-lab\runner\runner-lib.mjs` |
| `backoffice-backend\` | `voice-svc\backoffice\backend\{lib,adapters,services,store}` |
| `dry-run\` | `run-pipeline --dry-run` plan text for each config set. See `dry-run\index.json` for argv and exit codes, and for why the ab-batch dry-run was not captured. |

Each JSON file's `source` field holds the full path of the module it covers.

## File format

```json
{
  "source": "<full path of the JS module>",
  "source_commit": "3721603",
  "captured_with": { "node": "...", "tz": "UTC", "icu_locale": "...", "platform": "win32" },
  "notes": ["module-specific caveats"],
  "constants": { "<EXPORTED_CONST>": <value> },
  "functions": {
    "<name>": {
      "notes": ["optional"],
      "invariants": [ { "description": "...", ... } ],
      "cases": [
        { "name": "...", "input": [<arg0>, <arg1>, ...], "output": <value> },
        { "name": "...", "input": [...], "error": { "name": "Error", "message": "...", "<extra own props>": ... } }
      ]
    }
  }
}
```

- **`input`**
  - Automatic cases: the positional argument array, encoded **before** the call.
  - Explicit cases (constructors, closures, injected collaborators): a descriptive object. Examples: `{ "flags": ..., "load_state": {...} }` and `{ "args": [...], "random": {"$sequence": [0,1]} }`. The file's or function's `notes` explain it.
- **Mutating functions** such as `applyClipDecisions`, `applyPromotion`, `archiveEmotionRecord`, `prepareReclone`, `consumeBudget` and `markInactive`:
  - `output` is `{ "return": <value>, "mutated_args": { "<argIndex>": <post-call value> } }`.
  - Error cases carry the same `mutated_args` next to `error`. For example, `applyClipDecisions` applies earlier axes before it throws on a later unknown axis.
- **Scenario cases** (services driven by fakes, such as voice-publisher, voice-audition, the registry store, batch-run-store, ab-tts `send` and requestScriptGeneration):
  - `output` is `{ "outcome": { "return": ... } | { "error": ... }, "calls": [ { "method": "...", "args": [...] }, ... ] }`.
  - `calls` is the ordered call log across every fake, so it pins both call order and payloads.
- **`error`**: `name` and `message` exactly as thrown, plus enumerable own properties such as `status`, `upstream_status`, `outcome`, `publication_id` or `kind`, plus `cause` if present.
  - When `js_engine_message: true` is set, the error is a V8 `TypeError`/`ReferenceError`, for example reading a property of `undefined`. That message text is engine-specific. A Python port only needs to fail at that point and should not match the text.
- **`invariants`**: used where exact output can't be pinned (the crypto-random default in `chooseBlindMapping(s)`).

## Value encoding

JSON can't represent some JS values. Inputs and outputs use these tagged objects:

| Tag | Meaning |
|---|---|
| `{"$undefined": true}` | JS `undefined`. In **inputs** it appears wherever a key or argument is present but undefined, because validators check `!== undefined`. In **outputs**, undefined object properties are dropped and undefined array items become `null` (JSON.stringify semantics); only a bare top-level `undefined` return is tagged. |
| `{"$num": "NaN" \| "Infinity" \| "-Infinity" \| "-0"}` | Non-finite numbers and negative zero. |
| `{"$map": [[key, value], ...]}` | JS `Map`, in insertion order. |
| `{"$set": [value, ...]}` | JS `Set`, in insertion order. |
| `{"$date": "ISO-8601"}` | JS `Date` object (not a string). |
| `{"$bytes": "<base64>"}` | Buffer or Uint8Array. |
| `{"$stream": true}` | A web ReadableStream body. Only its presence is recorded. |
| `{"$fn": "<name>"}` | A function value, such as `CORPUS_ADAPTERS.ravdess.parse`. Documentation only. |
| `{"$regexp": "<source>", "flags": "..."}` | RegExp constants such as `REFERENCE_ID_PATTERN`. |
| `{"$error": {...}}` | An Error object used as a value, for example as `serializeError`'s input. |
| `{"$input_ref": N}` | The function returned **the same object** as argument `N`, not a copy. Examples: `validatePipelineConfig`, `validateVoiceSeed`, and `withCandidateAssets` when nothing changed. |
| `{"$sequence": [..]}` | Stub RNG passed as `random`. It returns the listed values in order and cycles. |

## Normalization

- **Clock.**
  - During capture, `new Date()` and `Date.now()` without arguments were pinned to `2001-02-03T04:05:06.789Z`.
  - Every occurrence of that instant in recorded strings is replaced by **`<NOW>`**. Examples: `created_at`, `decided_at`, `archived_at`, `deleted_at`, `updated_at`, `finished_at`.
  - Dates built from explicit arguments are left as they are, e.g. `new Date(0)` in `toModelRows` and the explicit `at` options.
  - A Python test should inject a clock and compare with `<NOW>` substituted.
- **Time zone.** `formatRunId` uses local-time getters and was captured under `TZ=UTC`.
- **Paths.** Functions that embed filesystem paths (`emotionStageDir`, `statePath`, `runDir`, `remapLegacyConfigPath`, `resolveConfigPath`, `workDirectory`, `acceptancePlan`, batch-run-store) have their outputs rewritten:
  - The absolute `voice-svc\voice-lab` root becomes `<PIPELINE_ROOT>`.
  - The absolute `voice-svc` root becomes `<VS>`.
  - A fake root `C:\fake` becomes `<ROOT>`.
  - The capture process cwd becomes `<CWD>`.
  - The capture scratch dir becomes `<SCRATCH>`.
  - All `\` become `/`.
  - The JS used `node:path` on win32, so `path.resolve()` added a drive letter and `join('/runs/r1', …)` produced a `\`-rooted path before normalization.
- **Randomness.**
  - `mulberry32(seed)` is deterministic, and the first 12 values per seed are recorded.
  - `buildCalibrationPairs` takes an explicit seed.
  - `chooseBlindMapping(s)` production randomness is `crypto.randomInt(0, 2)`, which can't be seeded. Exact cases inject `{"$sequence": ...}`, and the default path is covered by `invariants`.
- **Secrets.** Every key in inputs is a fake literal such as `fish-key-FAKE` or `fake-fish-key-0001`. `buildSnapshot`'s default `secrets` read unset env vars.

## JS semantics a port must reproduce (pinned by specific cases)

- **`Number.prototype.toFixed`** rounds exact binary ties **up**: `(0.03125).toFixed(4) === "0.0313"` and `roundMs(1.125) === 1.13`. Python's `format`/`round` round half-even. This affects `reanchorThreshold` reasons, `judgeEmotion` deltas, `roundMs`, and every `round()` in emotion-reference and acceptance.
- **String length and slicing use UTF-16 code units.** An emoji counts 2. This affects `speechCharCount`, `commonPrefixChars`, `bigramDice`, `safeFileId`, `.slice(0, N)`, and the `set_name` suffix.
- **`\p{L}\p{N}` Unicode classes** in `normalizeForCompare`. Python's `re` lacks them.
- **`String.prototype.localeCompare`** (ICU collation) in `buildRepetitionPairs`: `'10' < '9'` and `'A' < 'b'`.
- **Stable `Array.prototype.sort`**: ties keep insertion order (`pruneCandidates`, `bestActive`).
- **Coercions:**
  - `REFERENCE_ID_PATTERN.test(null)` is `true`, because it tests the string `"null"`.
  - `Number(" 2 ") === 2` and `Number("0x1") === 1` in `numberOption`.
  - `"5" >= 4` in `judgeContour`.
  - `>>> 0` seed coercion in `mulberry32`.
- **Nullish vs. falsy.** `??` vs `||` differences are pinned: `rounds: 0`, `temperature: 0`, `speaker_mean: 0`.

## Captured outside the listed modules, and extracted code

- `voice-lab-lib\registry.json`, `prosody-client.json`, `script-generation.json`, `acceptance-collect.json`, `batch-run-store.json` and `ffmpeg-client.json` cover operational modules imported by the pipeline and ab-batch. The arg builder lives in `ffmpeg-client.mjs`; `lib\internal\audio.mjs` holds only `LINE_GAP_SECONDS`.
- Some functions are **not exported** and were captured by evaluating their verbatim source text, without importing the module:
  - `cloneTitle` and `totalSeconds` from `generation\stages\30-emotion-loop.mjs`, in `voice-lab-generation\stages.json`.
  - `buildPayload` from `backoffice\backend\store\pg-voices.mjs`, in `backoffice-backend\pg-voices-build-payload.json`.
