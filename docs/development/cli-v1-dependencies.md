# CLI v1 dependency, license and offline-asset record

Date: 2026-10-05. Source of versions is `projects/cli/uv.lock`; license expressions are installed distribution metadata, with classifier fallback where the expression was absent.

## Runtime and build boundary

- Published package runtime dependencies: **none** (`project.dependencies = []`).
- Supported runtime: Python 3.12+ on the accepted local Windows machine.
- Build backend: Hatchling 1.27.0, MIT licensed; it is fixed in both the build requirement and development lock, and is not installed with the wheel.
- The wheel performs no dependency download and was installed into a clean environment with `uv pip install --offline`.

## Frozen development/test lock

| Package | Version | Declared license |
|---|---:|---|
| ast-serialize | 0.11.2 | MIT |
| colorama | 0.4.6 | BSD classifier |
| coverage | 7.16.1 | Apache-2.0 |
| hatchling | 1.27.0 | MIT classifier |
| iniconfig | 2.3.0 | MIT |
| librt | 0.15.0 | MIT |
| mypy | 2.3.1 | MIT |
| mypy-extensions | 1.1.0 | MIT |
| packaging | 26.3 | Apache-2.0 OR BSD-2-Clause |
| pathspec | 1.1.1 | MPL-2.0 classifier |
| pluggy | 1.6.0 | MIT |
| Pygments | 2.21.0 | BSD-2-Clause |
| pytest | 9.1.1 | MIT |
| pytest-cov | 7.1.0 | MIT |
| Ruff | 0.16.8 | MIT |
| trove-classifiers | 2026.9.21.13 | Apache classifier |
| typing-extensions | 4.16.0 | PSF-2.0 |

`tarkov-optimizer-cli` itself is private. The table is a dependency record, not a substitute for third-party license texts when distributing the development toolchain; the released runtime wheel has no third-party package dependency.

## Bundled offline runtime assets

| Wheel path | Purpose | Integrity behavior |
|---|---|---|
| `tarkov_optimizer_cli/ritual_assets/manifest.json` | Ritual asset manifest | binds reviewed rules by content hash |
| `tarkov_optimizer_cli/ritual_assets/reviewed_rules_v1.json` | warning/unverified planning rules | validated and seeded into schema v18; no automatic network refresh |
| `tarkov_optimizer_cli/scanner_resources/manifest.json` | Scanner resource manifest | binds the OCR resource and threshold evidence |
| `tarkov_optimizer_cli/scanner_resources/ocr-name-bitmap-v1.json` | bounded English bitmap-name OCR resource | hash/threshold validation fails closed; no external model or cache |

Wheel inspection confirmed both domain assets and the `tarkov` console entry point are present. No legacy file, external model, browser asset, GUI asset or network client is included.
