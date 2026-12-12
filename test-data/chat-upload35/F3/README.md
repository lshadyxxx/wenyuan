# F3 reproducible Office corpus

This directory owns F3 copies and mutations; `../P0-O` remains a read-only input. `fixture-manifest.json` records SHA256 and byte length for all sample files. `generate_samples.py` reproduces the copies and bounded synthetic variants with fixed ZIP member timestamps. It needs the current backend on PYTHONPATH and isolated xlrd 2.0.2.

- `minimal.*`: real Office/ODF/RTF bytes copied without alteration from P0-O. These assert key text, tables/sheets/slides, hidden regions and speaker notes. They are small fixtures, not a representative production corpus.
- `stale-cache.*`, `missing-cache.*`, `empty-cache.xls`: original P0-O cache cases, including numeric cached 999 for formula 1+2. No recalculation is allowed.
- `nested-repeat.ods`, `partial.ods`, `partial.xls`, `partial.pptm`, `budget.ods`, `empty.*`: F3 structural, partial-content and budget mutations. `partial.pptm` is rejected by the upload probe; its parser recovery test explicitly simulates corruption after a previous successful probe.
- `active-external.xlsm`, `opaque-vba.docm`, `opaque-vba.pptm`: executable/external-reference removal. The latter two carry the exact opaque Excel-authored VBA bytes with valid container relationships; they do not claim that this VBA executes in Word or PowerPoint. The tests never execute a macro.

Third-party origin/license records are retained at `../P0-O/evidence/upstream/`: `index.json`, `encryption-index.json`, `xlrd-license-official.txt`, `xlsxwriter-license-api.txt`, `msoffcrypto-license.txt`. P0-O's actual VBA binary SHA256 is `0ced1464b3677e98f5e3a8c5d80135e18dc98dca39299f1a8cfd2a00999fbf9f`. Negative encrypted and malformed inputs are read directly from `../P0-O/negative`; F3 never alters those inputs.

## Reproduce

Run from this worktree on Windows PowerShell:

```powershell
& test-data/chat-upload35/F3/run.ps1
# Fresh checkout: supply the official xlrd 2.0.2 wheel, SHA verified before installation.
& test-data/chat-upload35/F3/run.ps1 -XlrdWheel C:/path/to/xlrd-2.0.2-py2.py3-none-any.whl
# Build only a disposable verification image, then exercise actual app+UNO and isolation.
& test-data/chat-upload35/F3/run.ps1 -BuildImage -Docker
```

The script reuses the main Python interpreter but asserts `app.__file__` is this worktree. Only ticket-local `.venv` receives xlrd; no shared installs occur. The wheel SHA256 must be `ea762c3d29f4cca48d82df517b6d89fbce4db3107f9d78713e48cd321d5c9aa9`. Download/install provenance and dependency decisions are in `docs/implementation/chat-upload-35/{P0-O,F3}.md`. `.venv` is not committed.

`Dockerfile.verify` extends the locally available app Python3.13 image only for verification. It is not the production Dockerfile. The current worktree backend is mounted read-only into `/workspace`; all containers run UID10001, network none, read-only root, no capabilities, no-new-privileges, and bounded memory/CPU/processes/tmpfs. Linux sandbox enforcement also runs inside the actual production conversion child. Rebuilding may obtain newer distro package patches; inspect the recorded image IDs and actual adapter version rather than assuming byte-reproducible LibreOffice output.

## Evidence

- `evidence/pytest.log`: final host regression. `pytest-unit.log` and `pytest-probes.log`: focused passing suites.
- `evidence/app313-full.json` and `full-<ext>.output.json`: ten real formats through the actual current application, original identity, frozen manifest, serialization and normalization. Source-code SHA256 values and Python/dependency versions are recorded.
- `evidence/sandbox.json`: exact worker network/filesystem restrictions, 1-second timeout and no surviving Office children.
- `evidence/uno-real.json`, `minimal.<old>.<modern>`: standalone real UNO conversion in the existing docreader image. Host unit tests replace only transport when reusing these real derived bytes; this is distinct from the full application container evidence.
- `evidence/app313.json`: seven native formats in the pre-existing Python3.13 app image without UNO; legacy formats correctly report unavailable.
- `evidence/environment.json`, `file-hashes.json`: environment and artifact inventory. Hashes describe recorded runs; Office ZIP timestamps make later conversion hashes legitimately differ.

These artifacts establish extraction/provenance and isolation in disposable containers. They do not establish deployed HTTP upload, database/storage lifecycle, browser preview, indexing, OCR quality or model answers; those belong to F5/F6 and later acceptance.
