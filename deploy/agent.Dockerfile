FROM ghcr.io/astral-sh/uv:0.14.0 AS uv
FROM python:3.14.7-slim-bookworm AS dependencies
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /app/apps/agent
COPY apps/agent/pyproject.toml apps/agent/uv.lock ./
RUN uv sync --frozen --no-dev --no-cache

FROM python:3.14.7-slim-bookworm AS ffmpeg
ARG TARGETARCH
RUN case "$TARGETARCH" in \
        amd64) artifact=linux64; sha256=a64f3171e6ad1f7d358d28890a907ee478c331d1177ec696a93418f79ac3f1f3 ;; \
        arm64) artifact=linuxarm64; sha256=2ea30086a637e3f0ad0f49a1b38db34121422b85e93cc82df2e01d9ee5200809 ;; \
        *) echo "Unsupported ffmpeg architecture: $TARGETARCH" >&2; exit 1 ;; \
    esac \
    && apt-get update && apt-get install -y --no-install-recommends curl xz-utils ca-certificates \
    && curl --fail --location --retry 3 \
    "https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-10-31-12-59/ffmpeg-n8.1.3-27-g8dca1586f4-${artifact}-lgpl-8.1.tar.xz" \
    --output /tmp/ffmpeg.tar.xz \
    && echo "$sha256  /tmp/ffmpeg.tar.xz" | sha256sum -c \
    && mkdir /opt/ffmpeg && tar -xJf /tmp/ffmpeg.tar.xz -C /opt/ffmpeg --strip-components=1

FROM python:3.14.7-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 10001 agent \
    && mkdir -p /var/lib/divineruin/media/audio /var/lib/divineruin/media/portraits /app/apps/agent/transcripts \
    && chown -R agent:agent /var/lib/divineruin/media /app/apps/agent/transcripts
COPY --from=dependencies /app/apps/agent/.venv /app/apps/agent/.venv
COPY --from=ffmpeg /opt/ffmpeg /opt/ffmpeg
ENV PATH="/app/apps/agent/.venv/bin:/opt/ffmpeg/bin:$PATH" \
    PYTHONUNBUFFERED=1
COPY apps/agent/*.py apps/agent/pyproject.toml /app/apps/agent/
COPY schema/ /app/schema/
COPY apps/mobile/assets/sounds/*.mp3 /app/apps/mobile/assets/sounds/
COPY apps/mobile/assets/sounds/textures/*.mp3 /app/apps/mobile/assets/sounds/textures/
COPY assets/audio/prologue.mp3 /app/assets/audio/prologue.mp3
WORKDIR /app/apps/agent
USER agent
RUN ffmpeg -version && ffprobe -version
ARG RELEASE_VERSION
ENV RELEASE_VERSION=$RELEASE_VERSION
CMD ["python", "agent.py", "start"]
