#!/usr/bin/env bash
set -euo pipefail

image=localhost/reviewx:dev
# Podman defaults to OCI, which drops the Docker HEALTHCHECK instruction.
BUILDAH_FORMAT=docker docker build -t "$image" .
docker image inspect --format '{{json .Config.Healthcheck.Test}}' "$image" | grep -q '/health'
container=$(docker run --rm --detach --read-only --network none "$image")
trap 'docker stop "$container" >/dev/null || true' EXIT

if ! docker exec -i "$container" python - <<'PY'
import json
import os
import time
from urllib.request import urlopen

assert os.geteuid() != 0
for attempt in range(30):
    try:
        with urlopen("http://127.0.0.1:8000/health", timeout=2) as response:
            assert response.status == 200
            assert json.load(response) == {"status": "ok"}
            assert response.headers["X-Request-ID"]
        break
    except OSError:
        if attempt == 29:
            raise
        time.sleep(0.5)

with urlopen("http://127.0.0.1:8000/openapi.json", timeout=3) as response:
    assert "post" in json.load(response)["paths"]["/api/review"]
PY
then
    docker logs "$container"
    exit 1
fi
