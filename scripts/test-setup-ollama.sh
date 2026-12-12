#!/bin/bash
# setup.sh --ollama points Hermes, LightRAG and the embedder at the
# OLLAMA_CHAT_MODEL and OLLAMA_EMBED_MODEL that ollama-pull fetches: the
# defaults on a fresh .env, and the user's own when they were set already.
set -eu

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=lib/testkit.sh
. "${ROOT}/scripts/lib/testkit.sh"
# shellcheck source=lib/env.sh
. "${ROOT}/scripts/lib/env.sh"

log() { :; }
load_fns "${ROOT}/scripts/setup.sh" set_env_if_missing setup_ollama_profile

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
cd "$tmp"

check() { # KEY WANT
  got="$(env_get "$1")"
  [ "$got" = "$2" ] || fail "$1=$got, want $2"
}

: >.env
setup_ollama_profile
check OLLAMA_CHAT_MODEL qwen2.5:7b-instruct
check LLM_MODEL qwen2.5:7b-instruct
check LIGHTRAG_LLM_MODEL qwen2.5:7b-instruct
check EMBEDDING_MODEL nomic-embed-text

printf 'OLLAMA_CHAT_MODEL=llama3\nOLLAMA_EMBED_MODEL=mxbai-embed-large\nLLM_MODEL=other\n' >.env
setup_ollama_profile
check OLLAMA_CHAT_MODEL llama3
check LLM_MODEL llama3
check LIGHTRAG_LLM_MODEL llama3
check OLLAMA_EMBED_MODEL mxbai-embed-large
check EMBEDDING_MODEL mxbai-embed-large

echo "ok: setup.sh --ollama uses the OLLAMA_* models"
