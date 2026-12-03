# EN-4 MarkItDown local engine

## Implemented behavior

- PPTX is the registered default route; PDF, DOCX, XLSX, CSV and Markdown are registered non-default routes. Registration is engine-owned and dependency-gated. No parser fallback or remote/plugin conversion is used.
- PPTX isolates each slide using presentation relationships, preserving presentation order independently of slide-part filenames. Visible content uses `slide/part=visible`; nonempty notes use `slide/part=notes` and the draft heading `演讲者备注`. Empty notes produce only an `empty` segment. A slide/notes failure retains successful segments.
- Images emitted as embedded data URIs are decoded to content-addressed resources and enter the existing image binding pipeline. No image description/OCR is requested.
- PDF uses actual page locators, DOCX uses zero-based paragraph/table block locators, XLSX/CSV use sheet/logical-row locators, and Markdown uses original line locators.
- XLSX uses source cached formula values, reports unavailable caches without exposing formulas, and marks hidden regions. A text-value workbook adapts Excel display values (including `00123` and `2514.00`) before invoking MarkItDown's XLSX converter; the original uploaded bytes remain unchanged.
- Original converter output is saved as `__raw_result.json`; the common `__parsed_output.json` envelope supports deterministic replay without invoking the engine again.

## Actual notes experiment

Tested with `markitdown==0.1.9` in this worktree's Python 3.14 virtual environment:

| Input | Native MarkItDown result |
| --- | --- |
| `test-data/pptx/01-equipment-briefing.pptx` | Three notesSlide parts, no text; no `### Notes:` heading |
| `test-data/pptx/02-speaker-notes.pptx` | Two notes sections, including `EN4-NOTES-001` on slide 1 and `EN4-NOTES-003` on slide 3; slide 2 remains empty |

Native 0.1.9 includes these notes. The adapter uses OOXML body placeholders to disambiguate them and has a tested supplemental path if upstream output omits notes; the installed package is not modified. Slide numbers, header/footer placeholders and slide-image placeholders are excluded from speaker notes.

Reproduce the fixture with `backend/.venv/Scripts/python.exe test-data/pptx/generate_notes_fixture.py`. It changes notes only and updates its manifest entry.

## Verification boundary

`backend/tests/api/test_markitdown_uploads.py` sends actual repository sample bytes through the upload API, real isolated probes, local parser subprocess with the real MarkItDown dependencies, normalization, draft storage/read APIs and the version-bound original-file API. It verifies original-byte hashes, real engine identity, key fields, locators, notes, stored images, unapproved draft state and saved-output replay. These tests use SQLite and the existing fake object store; they do not claim a deployed PostgreSQL/MinIO/Celery/browser exercise or indexed QA acceptance.

All six format combinations have real-dependency smoke coverage. Non-default routes are not claimed to have universal parsing accuracy. Markdown same-batch relative images remain the separately owned RS-1 resource-binding work; this engine neither reads arbitrary local paths nor fetches remote images. Image-only PDF pages without extracted text are failed segments; scanned-page OCR belongs to EN-7.

Final local verification on 2026-10-27 after integrating EN-2: the full `tests/unit tests/api -q` suite passed **640 tests in 849.20 seconds**; dependency integrity, contract generation/check, fixture byte-for-byte reproduction and frontend build all passed. Vite reported its existing bundle-size warning. This verification includes the actual MarkItDown route smoke tests and malformed-slide partial-result test.

Commands (from repository root except pytest/pip):

```text
cd backend
.venv/Scripts/python.exe -c "import app,sys;print(app.__file__);print(sys.executable)"
.venv/Scripts/python.exe -m pip install -e ".[test]"
.venv/Scripts/python.exe -m pytest tests/unit tests/api -q
.venv/Scripts/python.exe -m pip check
cd ..
backend/.venv/Scripts/python.exe backend/scripts/export_contract.py
backend/.venv/Scripts/python.exe backend/scripts/export_contract.py --check
cd frontend
npm run build
```

## Dependency verification

New direct declarations are exactly pinned in `backend/pyproject.toml`:

| Dependency | Verified upstream |
| --- | --- |
| `markitdown[pptx,docx,xlsx,pdf]==0.1.9` | Microsoft: https://github.com/microsoft/markitdown ; official README installation/extras and release v0.1.9; PyPI publisher metadata Adam Fourney (`adamfo@microsoft.com`) agrees with upstream |
| `openpyxl==3.1.5` | https://openpyxl.readthedocs.io/en/stable/tutorial.html publishes `pip install openpyxl`; source https://foss.heptapod.net/openpyxl/openpyxl ; registry contact Charlie Clark |
| `defusedxml==0.7.1` | Christian Heimes: https://github.com/tiran/defusedxml publishes the `defusedxml.ElementTree` import; PyPI author/contact agrees |

MarkItDown's PyPI wheel has no provenance attestation available. Its official wheel SHA-256 is `52f59c48bea9cf887224c56247f648d68beb7aa7af5a12d414748210c83c20ea`; all 41 installed package Python files were compared to the official wheel and matched. Installation uses only `backend/.venv` in this worktree, not the shared environment.

Resolved packages newly introduced by this dependency closure relative to the initial EN-4 baseline (transitive packages follow upstream requirements; direct project requirements are pinned). During local integration EN-2 also declared the same `beautifulsoup4==4.15.0` directly; its declaration and tests are preserved:

| Package | Resolved version | Source |
| --- | --- | --- |
| `beautifulsoup4` | `4.15.0` | https://www.crummy.com/software/BeautifulSoup/bs4/download/ |
| `cobble` | `0.1.4` | http://github.com/mwilliamson/python-cobble |
| `cryptography` | `50.0.2` | https://github.com/pyca/cryptography |
| `defusedxml` | `0.7.1` | https://github.com/tiran/defusedxml |
| `et-xmlfile` | `2.0.0` | https://openpyxl.pages.heptapod.net/et_xmlfile/ |
| `flatbuffers` | `25.12.19` | https://github.com/google/flatbuffers |
| `lxml` | `6.1.3` | https://github.com/lxml/lxml |
| `magika` | `1.0.3` | https://github.com/google/magika |
| `mammoth` | `1.13.0` | https://github.com/mwilliamson/python-mammoth |
| `markdownify` | `1.2.3` | http://github.com/matthewwithanm/python-markdownify |
| `markitdown` | `0.1.9` | https://github.com/microsoft/markitdown#readme |
| `onnxruntime` | `1.31.0` | https://onnxruntime.ai |
| `openpyxl` | `3.1.5` | https://openpyxl.readthedocs.io/en/stable/ |
| `pdfminer-six` | `20260107` | https://github.com/pdfminer/pdfminer.six |
| `pdfplumber` | `0.11.10` | https://github.com/jsvine/pdfplumber |
| `pypdfium2` | `5.14.0` | https://github.com/pypdfium2-team/pypdfium2 |
| `python-pptx` | `1.0.2` | https://github.com/scanny/python-pptx |
| `soupsieve` | `3.0.4` | https://github.com/facelessuser/soupsieve |
| `xlsxwriter` | `3.3.0` | https://github.com/jmcnamara/XlsxWriter |
