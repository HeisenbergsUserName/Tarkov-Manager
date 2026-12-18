# T32 — M6 local image Item Scanner CLI

## Goal

Implement privacy-first recognition of an explicitly supplied local image, with Catalog candidate enrichment, reversible corrections and redacted diagnostics. Do not implement live capture or overlay behavior.

## Base and dependencies

- Branch from `M3_ACCEPTED_BASE`.
- Read requirement 5, product design section 14, decisions S-01～S-16 and scanner safe-threshold golden.
- RatScanner is behavior inspiration only; do not copy its code, models, assets, hooks or release data.

## Exclusive write scope

- new `scanner_*` provider/domain/application/repository/presenter/command fragments;
- independently sourced/generated OCR resources and manifests;
- synthetic/public fixtures, tests and M6 docs;
- module migration fragment/proposal.

Do not edit shared `cli.py`, central migration registry, Catalog/Economy writers, desktop/hotkey code or global status; T40 integrates shared files.

## Required commands

```text
scan image FILE
scan correction add|list|remove
scan diagnostics export
```

## Recognition contract

- v1 is OCR-first; icon provider is an optional future port and cannot be advertised unless implemented/accepted;
- accepted/ambiguous/not_found thresholds belong to a versioned resource/model profile;
- candidate output includes stable item ID, score/evidence, ambiguity and Catalog/Economy enrichment;
- locale and presentation cannot change candidate identity;
- missing Catalog/Economy evidence remains explicit;
- corrections are local, reversible, bounded and tied to resource/calibration/feature identity.

## Privacy and safety

- only the explicit file is read; no screen capture, process hook, global hotkey or game interaction;
- original image and crops are not persisted by default;
- diagnostics default to metadata, timing, hashes and redacted logs with no image/path/basename;
- any optional ROI inclusion requires a separate explicit flag and safe destination;
- errors must not echo absolute paths.

## Dependencies

If OCR/image packages are needed, verify current official Windows/Python support and licenses, document binary/model size and offline behavior, and obtain required install/download approval. Do not download RatScanner assets or user-private screenshots as fixtures.

## Tests

Synthetic/public normal/ambiguous/not-found images, Unicode text, corrupted/oversized/unsupported input, deterministic candidates, correction invalidation, resource mismatch, no-persistence checks, redacted diagnostics and local performance on the supported machine.

## Completion definition

All three command fragments, resources and repositories pass privacy/static/golden/focused tests; M6 acceptance draft and T40 migration/registration instructions are ready. Future desktop features remain absent.
