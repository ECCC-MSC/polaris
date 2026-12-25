# syntax=docker/dockerfile:1.4
# Pixi env is resolved on the build host (`make pixi-docker`) using published
# conda packages (boreal-*, aether) from fortiers / max-nightly / conda-forge.
FROM ghcr.io/prefix-dev/pixi:0.83.0

EXPOSE 8741

WORKDIR /app

COPY .pixi/envs/default/ .pixi/envs/default/
COPY pixi.toml pixi.lock ./
COPY backend ./backend
COPY frontend ./frontend
COPY data ./data

ENV PATH="/app/.pixi/envs/default/bin:${PATH}"
ENV PYTHONPATH=/app
ENV POLARIS_HOST=0.0.0.0
ENV POLARIS_PORT=8741
ENV POLARIS_WEIGHTS=/var/cache/polaris/gdps_0p5.parquet
# GDPS_FST_DIR must be supplied at runtime (compose / -e). No absolute default.

CMD ["python", "-m", "backend", "--host", "0.0.0.0", "--port", "8741"]
