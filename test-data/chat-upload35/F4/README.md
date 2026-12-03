# F4 synthetic containers

All originals are generated locally by `generate_samples.py`; there is no customer data or remote resource fetch. Set this worktree's `backend` as `PYTHONPATH` and use the approved existing Python interpreter. `manifest.json` fixes original and decoded-member SHA-256 identities and independent expected chapter/topic text. `expected-output.json` and the per-original `.source-manifest.json` files pin actual extraction and derived artifact hashes for replay checks.

- `ordered-chapters.epub`: EPUB 3.0, two XHTML chapters whose physical ZIP and OPF manifest order differ from spine order, a relative chapter link, table, and 160 x 90 inline PNG.
- `mime-inline.mhtml`: multipart/related, image physically first, `start` selects the GB18030 quoted-printable main HTML; UTF-8 base64 secondary HTML is retained without mixing into the main body. CID and Content-Location references bind the same decoded PNG.
- `modern-two-sheets.xmind`: actual ZIP content.json sheet/rootTopic schema; two sheets; attached, grandchild and detached topics, labels/plain notes, safe resource image and omitted external link.
- `legacy-hierarchy.xmind`: actual ZIP content.xml namespace/version 2.0; attached/grandchild/detached topics, notes and a namespaced XHTML image.
- `unsafe-html.mhtml`: same MIME structure with scripts, iframe, javascript link, uncaptured remote image and escaped markup.
- `empty.*`: structurally valid files with no usable main text.
- corrupt/spoof/encrypted/traversal/expansion samples exercise rejection. `encrypted.epub` carries ZIP encrypted flags; it is intentionally not a valid decryptable ciphertext sample.

The unit/API fixtures validate real container bytes and content, not desktop XMind application interoperability or live service acceptance. F5 owns shared registration/source preview; F6 still owns actual service upload/worker/browser/indexing/model QA/citation acceptance. Inline raster images are retained but not OCRed; active SVG is not rendered.
