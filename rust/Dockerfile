# syntax=docker/dockerfile:1.7

FROM rust:1-slim-bookworm AS builder

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    pkg-config \
    && rm -rf /var/lib/apt/lists/*

# Cache workspace dependency compilation
COPY rust/Cargo.toml rust/Cargo.lock* ./rust/
COPY rust/crates/olmoearth/Cargo.toml ./rust/crates/olmoearth/
COPY rust/crates/trass/Cargo.toml ./rust/crates/trass/
COPY rust/crates/server/Cargo.toml ./rust/crates/server/
RUN mkdir -p rust/crates/olmoearth/src rust/crates/trass/src rust/crates/server/src && \
    touch rust/crates/olmoearth/src/lib.rs rust/crates/trass/src/lib.rs rust/crates/server/src/lib.rs && \
    echo "fn main() {}" > rust/crates/server/src/main.rs && \
    cargo build --release --manifest-path rust/Cargo.toml -p water-monitor-server || true

# Build actual workspace binary
COPY rust/crates/olmoearth/src ./rust/crates/olmoearth/src
COPY rust/crates/trass/src ./rust/crates/trass/src
COPY rust/crates/server/src ./rust/crates/server/src
RUN touch rust/crates/olmoearth/src/lib.rs rust/crates/trass/src/lib.rs rust/crates/server/src/main.rs rust/crates/server/src/lib.rs && \
    cargo build --release --manifest-path rust/Cargo.toml -p water-monitor-server

FROM debian:bookworm-slim AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --create-home --uid 10001 appuser

WORKDIR /opt/app

COPY --from=builder /build/rust/target/release/water-monitor-server /usr/local/bin/water-monitor-server
COPY frontend /opt/app/frontend

ENV HOST=0.0.0.0 \
    PORT=8081 \
    WATER_MONITOR_BASE_DIR=/opt/app \
    STATIC_DIR=/opt/app/frontend \
    HOME_TEMPLATE_PATH=/opt/app/frontend/index.html \
    LOG_FORMAT=json

EXPOSE 8081

USER appuser

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=5 \
    CMD curl --fail --silent http://127.0.0.1:8081/api/health/ || exit 1

CMD ["/usr/local/bin/water-monitor-server"]
