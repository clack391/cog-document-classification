#!/usr/bin/env bash
# Build and check this Cog on PowerShift (https://powershift.openteams.app),
# with no model: install it with pixi from its lock file, run every test, and
# replay the 11 saved live Qwen decisions (tests/fixtures/live-qwen-cpu).
#
# On PowerShift it runs as a job: template "jobs-command", engine "Bash
# script", size Medium, with this file as the command. One optional string
# parameter, `ref` (JAVO_PARAM_REF), names the branch, tag or commit to check;
# the default is main. It also runs anywhere with bash and pixi:
#
#     JAVO_PARAM_REF=main bash scripts/powershift-check.sh
#
# It works in a fresh folder under $TMPDIR and exits non-zero if anything fails.
set -euo pipefail
REF="${JAVO_PARAM_REF:-main}"
WORK="${TMPDIR:-/tmp}/cog-check-$$"
mkdir -p "$WORK" && cd "$WORK"
export PATH="$HOME/.pixi/bin:$PATH"

echo "== host"; uname -srm; nproc

if ! command -v pixi >/dev/null 2>&1; then
  echo "== installing pixi"
  curl -fsSL https://pixi.sh/install.sh | bash
fi
pixi --version
# PowerShift's job image has pixi but no git.
if ! command -v git >/dev/null 2>&1; then
  echo "== installing git with pixi"
  pixi global install --quiet git >/dev/null
fi
git --version

echo "== fetching $REF"
git clone --quiet https://github.com/clack391/cog-document-classification.git
cd cog-document-classification
git checkout --quiet "$REF"
git log --oneline -1
grep -m1 '^version' pixi.toml

echo "== install (locked)"
pixi install --locked

echo "== all tests"
# unittest writes its results to stderr; some tests print Guard reports to
# stdout. PowerShift's job environment asks for colour: turn it off, and strip
# any that is left, so the summary lines can be checked.
export NO_COLOR=1 PYTHON_COLORS=0
status=0; pixi run test > test.out 2> test.raw || status=$?
sed -E 's/\x1b\[[0-9;]*m//g' test.raw > test.err
grep -E "^(FAIL|ERROR): " test.err || true
grep -E "^Ran [0-9]+ tests? |^OK|^FAILED" test.err
if [ "$status" -ne 0 ] || grep -q "^FAILED" test.err || ! grep -q "^OK" test.err; then
  echo "== tests FAILED (exit $status); the end of the test results:"; tail -n 60 test.err; exit 1
fi

echo "== replay: the 11 saved live Qwen decisions"
pixi run python -m unittest tests.test_fixture_live_qwen_cpu 2>&1 | sed -E 's/\x1b\[[0-9;]*m//g' | tail -n 3

echo "== done: everything above passed"
