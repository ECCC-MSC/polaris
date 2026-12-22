SHELL := /bin/bash

export DOCKER_BUILDKIT := 1
export COMPOSE_DOCKER_CLI_BUILD := 1
# Optional: DOCKER_HOST for rootless Docker (set in the environment).

# Load site.local.yaml into PIXI_SSM / GDPS_FST_DIR when present.
-include /dev/null
PIXI_SSM ?=
COMPOSE = docker compose

.PHONY: pixi-docker build stop logs ps

# Resolve pixi env on the host (needs conda.modular.com for max/mojo).
pixi-docker:
	@if [[ -z "$${PIXI_SSM}" ]]; then \
	  if [[ -f site.local.yaml ]]; then set -a; . scripts/site_env.sh; set +a; fi; \
	fi; \
	if [[ -n "$${PIXI_SSM}" ]]; then . r.load.dot "$${PIXI_SSM}"; fi; \
	command -v pixi >/dev/null || { echo "pixi not on PATH; set PIXI_SSM / pixi_ssm" >&2; exit 1; }; \
	pixi install --locked

build: pixi-docker
	$(COMPOSE) up -d --build --remove-orphans --force-recreate

stop:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f

ps:
	docker ps --filter name=polaris
