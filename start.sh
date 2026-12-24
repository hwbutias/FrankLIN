#!/bin/sh
# Sets up FrankLIN on first use and starts it.
set -eu
cd "$(dirname "$0")"

fail() { echo "$1" >&2; exit 1; }
command -v docker >/dev/null || fail "Install Docker Desktop first: https://www.docker.com/products/docker-desktop/"
docker info >/dev/null 2>&1 || fail "Docker is installed but not running. Start it and try again."
command -v ollama >/dev/null || fail "Install Ollama first: https://ollama.com/download"
ollama list >/dev/null 2>&1 || fail "Ollama is installed but not running. Start it and try again."

[ -f .env ] || cp .env.example .env
if ! grep -q '^FRANKLIN_API_TOKEN=.' .env; then
  token=$(od -An -N32 -tx1 /dev/urandom | tr -d ' \n')
  sed "s/^FRANKLIN_API_TOKEN=.*/FRANKLIN_API_TOKEN=$token/" .env > .env.new && mv .env.new .env
fi
if ! grep -q '^FRANKLIN_PASSWORD=.' .env; then
  password=$(LC_ALL=C tr -dc 'abcdefghjkmnpqrstuvwxyz23456789' </dev/urandom | head -c 16 | sed 's/..../&-/g; s/-$//')
  sed "s/^FRANKLIN_PASSWORD=.*/FRANKLIN_PASSWORD=$password/" .env > .env.new && mv .env.new .env
fi
grep -q '^FRANKLIN_PASSWORD=.' .env || fail "Add a line to .env: FRANKLIN_PASSWORD=your password"
chmod 600 .env

model=$(sed -n 's/^FRANKLIN_LOCAL_MODEL=//p' .env)
for m in "${model:-qwen3:4b-instruct}" nomic-embed-text; do
  ollama show "$m" >/dev/null 2>&1 || ollama pull "$m"
done

docker compose up -d --build
echo "FrankLIN is ready: http://localhost:3000"
echo "Password: $(sed -n 's/^FRANKLIN_PASSWORD=//p' .env)"
