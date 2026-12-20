# Contributing to LoreLock Studio

Thank you for your interest in contributing to LoreLock Studio!

## Legal & Scope Policy

LoreLock Studio is strictly a **Bring-Your-Own-Files (BYO)** local translation workstation and reader for content you legally own, authored, or hold rights to translate.

Pull requests that add or reintroduce any of the following will **not** be accepted:
- Automated site scrapers, web novel downloaders, or site-specific extractors.
- Paywall, DRM, login, or anti-bot / CAPTCHA circumvention.
- Copyrighted novels, raw manuscripts, chapters, or proprietary story summaries/bios.

Shareable glossaries and starter packs must remain glossary-only (term mappings and generic genre tiers, with zero prose, recaps, or character bios).

## Contributor License Grant

LoreLock Studio (v1.3.0+) is dual-licensed under the **PolyForm Noncommercial License 1.0.0 (including the Anthropic Exclusion & TDM Reservation Addendum)** (see [LICENSE](LICENSE)) and separate commercial licenses (see [COMMERCIAL_LICENSE.md](COMMERCIAL_LICENSE.md)).

By submitting a pull request or other contribution to this repository, you grant the project maintainer (`hairo786`) a perpetual, worldwide, non-exclusive, royalty-free, irrevocable license to use, modify, distribute, and relicense your contribution under both the PolyForm Noncommercial License 1.0.0 (including the Anthropic Exclusion & TDM Reservation Addendum) and any commercial licenses offered by the maintainer.

## Development Setup

1. Create a virtual environment and install dependencies:

   ```bash
   python -m venv .venv
   # Windows PowerShell:
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   # macOS / Linux:
   source .venv/bin/activate && pip install -r requirements.txt
   ```

2. Run the automated tests and frontend syntax checks before opening a pull request:

   ```bash
   # Run Python unit & integration tests
   python -m unittest discover -s tests -p "test_*.py" -q

   # Check Web Studio JS syntax (Node.js)
   find web/js -name '*.js' -print0 | xargs -0 -n1 node --check
   ```

   On Windows PowerShell:

   ```powershell
   .\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py" -q
   Get-ChildItem web\js -Recurse -Filter *.js | ForEach-Object { node --check $_.FullName }
   ```

## Security & Privacy Checks

- Never commit `.env`, API keys, tokens, `catalog.json`, `raw/`, `work/`, `library/`, or log files.
- Keep unit tests self-contained in temporary directories (`tempfile.TemporaryDirectory`) with fictional sample data and mocked LLM/HTTP clients.
