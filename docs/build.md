# Build from source

Use a new working copy with Python 3.12, uv, Node 24.18.1 or newer, rustup and macOS
developer tools. Run in a disposable environment without personal data.

## Development packages

From the repository root, set `VERSION` to the intended version without a
leading v. For example, run the following to build the current commit.

~~~sh
VERSION=0.1.0-beta.4.2 FORMAT=both bash packaging/build_macos_dev.sh
~~~

Choose `FORMAT=zip` (local default), `FORMAT=dmg` or `FORMAT=both`.
Both formats contain the same signed `incake Development.app`, so you can
install it alongside the release build. Extract the ZIP or open the DMG,
then drag `incake Development.app` to Applications.

The script exports Git HEAD to a temporary directory, so commit any changes
you want to test first. It downloads and verifies the standalone Python
archive and builds the app without an earlier incake installation. It checks
the arm64 binaries, verifies each packaged app against the original and
mounts any DMG read-only to check its contents and Applications link. The
printed artifact directory contains the selected packages, SOURCE_COMMIT
and SHA256SUMS. Run `shasum -a 256 -c SHA256SUMS`
there to check the files. Remove the temporary build directory after saving
the artifacts.

On GitHub, choose **Actions → macOS Development Build → Run workflow**,
select the branch, version and format (default `both`). Download the artifact from the run
within seven days. This manual workflow uses the same script. The ad hoc
signed app uses the separate `incake Development` data folder. It does not
include the optional MCP companion or qualify as a paired release.

## Manual build steps

Use the stripped arm64 CPython 3.12.16 archive from the 20261026 release
listed in [source locations](../packaging/notice_sources/SOURCE-LOCATIONS.txt). Verify its SHA-256
before extracting. Set `ARCHIVE` to its absolute file path. Run these commands in Bash from the repository root.

~~~sh
: "${VERSION:?Set the intended version without a v prefix}"
set -eu
work=$(mktemp -d)
mkdir "$work/python"
echo "353d5f1b4fd2715e7053f12f068435d5bbad16b91e057006b5d01e0925709a7e  $ARCHIVE" | shasum -a 256 -c -
tar -xf "$ARCHIVE" --strip-components 1 -C "$work/python"
(cd web && npm ci --ignore-scripts && npm run build)
rustup toolchain install 1.90.0 --profile minimal --target wasm32-unknown-unknown
RUSTUP_TOOLCHAIN=1.90.0 python3 -ISB packaging/csv_wasm/build.py
uv venv --python 3.12 "$work/env"
py="$work/env/bin/python"
uv pip install --python "$py" --only-binary :all: PyYAML==6.0.3
uv build --python "$py" --wheel --out-dir "$work/wheel" vendor/china_bean_importers
uv pip install --python "$py" --link-mode copy --target "$work/site" --only-binary :all: --no-binary proxy-tools --python-platform aarch64-apple-darwin --python-version 3.12 -r packaging/runtime.txt "$work/wheel/"*.whl
"$py" -IB packaging/mac_release.py stage "$work/site" "$work/selected"
"$py" -B packaging/_macos_runtime.py --python-prefix "$work/python" --site-packages "$work/selected" --output "$work/runtime" --check-native
"$py" -IB tools/check_distribution_deps.py --root . --site-packages "$work/runtime/lib/python3.12/site-packages"
"$py" -B packaging/mac_release.py build "$work/runtime" "$work/incake.app" "$VERSION"
~~~

The source inventory pins application inputs before building. Recreate the
inventory for intentionally modified code. The default build uses ad hoc signing and a separate incake Development folder.
The distributed build adds `--release` to the last command to select the release data directory.
The original app, source tree and runtime are separate from the user data
directory. Keep the exact pre-upgrade backup and newer data separately.
Recover the complete old snapshot to its original location before reverting.
Never point the previous application at a partially processed batch.

The macOS CSV reader requires the exact WebAssembly digest pinned in
`core/adapters/csv_service.py`. The build uses Cargo.lock and a 128 MiB linear
memory limit. Ship the notices from `packaging/csv_wasm/NOTICES.txt` with the app.
A logged-in desktop session is required to exercise the signed XPC service.

## Release checks

Each Mac release must include a matching optional MCP companion. Follow the [paired release checklist](release-pair.md). Both packages must pass the same release gate before publication.

## Continuous integration

**CI** checks the tracked files against `packaging/mac-source-sha256.json` on
every pull request, push to `main` and manual run. Update the affected entries
when changing tracked files. For pull requests, the selected jobs depend on the
changed paths (excluding the checksum file).

| Changes | Required tests |
| --- | --- |
| Only `README.md` or `docs/` | Source checks only |
| Only `web/` or `tests/frontend_*.test.mjs`, optionally with docs | Frontend Tests |
| Other changes, checksum-only updates, pushes to `main` and manual runs | Frontend Tests, Backend Tests and macOS Native Tests |

The frontend job builds the app and runs Chrome tests. The backend job runs
pytest on Linux with synthetic PDFs. The Apple Silicon job builds the signed
CSV service and tests XPC isolation, desktop recovery, statement imports and
MCP binding. **CI Gate** fails if a required job fails or is skipped.
Run **Release Verification** separately for the upstream CSV trials,
Intel reader checks and full upgrade and rollback matrix.

## Synthetic checks

In a separate clean source copy, set up a Python 3.12 environment and run
these commands. The production runtime uses the spreadsheet fallback directly.
Pandas is used only in the test environment for comparisons.

~~~sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-test.txt ./vendor/china_bean_importers pandas==2.3.3
.venv/bin/python -B -m tests.fixtures.build_pdfs
# macOS only, with the Rust wasm32-unknown-unknown target and the pinned toolchain
.venv/bin/python -B packaging/csv_wasm/build.py
.venv/bin/python -ISB tools/prepare_csv_xpc.py
.venv/bin/python -B -m pytest -q tests
~~~

For the first-statement browser test on macOS, build the UI and point LEDGER_TEST_BROWSER at the Chromium executable in a test environment.

~~~sh
npm --prefix web ci --ignore-scripts
npm --prefix web run build
uv pip install --python .venv/bin/python playwright==1.66.0
.venv/bin/python -m playwright install chromium
export LEDGER_TEST_BROWSER="$(.venv/bin/python -c 'from playwright.sync_api import sync_playwright; p=sync_playwright().start(); print(p.chromium.executable_path); p.stop()')"
PYTHONPATH="$PWD" .venv/bin/python -B tests/first-statement-browser.py scripts/webstatic/app build/statement-checks
~~~
