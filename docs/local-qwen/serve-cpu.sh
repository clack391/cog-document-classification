#!/usr/bin/env bash
# Serve cog-qwen's pinned model on the CPU, mirroring serve.sh (the CUDA
# version) and cog-qwen's `pixi run serve-model`: the same checksum check,
# model file, alias, loopback port, context size, chat template options,
# backend token and 3,000-token cap on thinking. The difference is the
# llama.cpp build: the same version (b10751), compiled here with
# GGML_NATIVE=ON, so it uses this CPU's AVX2/AVX-512 code, which conda-forge's
# cpu_mkl build lacks. Run with COG_QWEN_BACKEND_TOKEN set.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
qwen=$(cd "$here/../cog-qwen" && pwd)

(cd "$qwen" && pixi run --quiet python scripts/model.py check) | grep -q '"ok": true' \
  || { echo "cog-qwen's model check failed" >&2; exit 1; }

token=${COG_QWEN_BACKEND_TOKEN:-}
if [ ${#token} -lt 32 ] || [[ $token == *$'\n'* || $token == *$'\r'* ]]; then
  echo "Set COG_QWEN_BACKEND_TOKEN to a random token of at least 32 characters." >&2
  exit 1
fi

exec env -i PATH="$PATH" HOME="$HOME" LANG="${LANG:-C.UTF-8}" LLAMA_API_KEY="$token" \
  LD_LIBRARY_PATH="$here/build/bin:$here/.pixi/envs/default/lib" \
  "$here/build/bin/llama-server" \
  --model "$qwen/models/model.gguf" --alias qwen3-4b-q4_k_m \
  --host 127.0.0.1 --port 8080 --ctx-size 8192 --jinja \
  --chat-template-kwargs '{"enable_thinking":false}' \
  --reasoning-budget 3000 --reasoning-budget-message "Time to give the answer now."
