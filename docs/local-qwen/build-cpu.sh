#!/usr/bin/env bash
# Build llama.cpp b10751, the version cog-qwen locks, for this machine's CPU.
# conda-forge's only CPU build of that version (cpu_mkl) has no AVX2 code.
# Run in llama-cpu/ in the suite workspace, next to cog-qwen/, after copying
# this file and pixi-cpu.toml (as pixi.toml) there. The compilers come from
# the pixi environment; nothing is installed system-wide.
set -euo pipefail
cd "$(dirname "$0")"
pixi install
curl -fsSL --retry 5 --retry-all-errors -o b10751.tar.gz \
  https://github.com/ggml-org/llama.cpp/archive/refs/tags/b10751.tar.gz
echo "1149a0f1476ccc54a7dd0b5850ab91261b6488fa2d47e48c0108238e809f0d28  b10751.tar.gz" | sha256sum -c
rm -rf src build && mkdir src && tar -xzf b10751.tar.gz -C src --strip-components 1
# GGML_NATIVE: this CPU's instructions (AVX2, FMA, AVX-512 where present).
# No web UI: the source archive lacks its built assets, and we don't use it.
pixi run cmake -S src -B build -G Ninja -DCMAKE_BUILD_TYPE=Release -DGGML_NATIVE=ON \
  -DLLAMA_CURL=OFF -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=ON \
  -DLLAMA_BUILD_UI=OFF -DLLAMA_USE_PREBUILT_UI=OFF -DLLAMA_BUILD_APP=OFF
pixi run cmake --build build --target llama-server -j "$(nproc)"
