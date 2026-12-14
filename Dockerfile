FROM debian:bookworm-slim AS mbelib-builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential ca-certificates cmake curl && rm -rf /var/lib/apt/lists/*
WORKDIR /build
COPY dmr_ambe33_to_wav.c ./
COPY scripts/build_neo.sh scripts/
RUN mkdir -p sources classic && curl -fsSL \
    https://codeload.github.com/szechyjs/mbelib/tar.gz/9a04ed5c78176a9965f3d43f7aa1b1f5330e771f \
    -o sources/mbelib.tar.gz \
    && echo "c7d6ebbbf3ca44bc10ee0755dede7f74fd65c31d1568d4174f29a68ae2f92278  sources/mbelib.tar.gz" | sha256sum -c - \
    && tar -xzf sources/mbelib.tar.gz -C classic --strip-components=1 \
    && cmake -S classic -B build -DCMAKE_BUILD_TYPE=Release -DDISABLE_TEST=ON \
    && cmake --build build --target mbe-static --parallel 2 \
    && gcc -O2 -Wall -Wextra -Iclassic -o dmr_ambe33_to_wav dmr_ambe33_to_wav.c build/libmbe.a -lm \
    && NEO_ARCHIVES=/build/sources bash scripts/build_neo.sh \
    && cp classic/COPYRIGHT sources/mbelib-COPYRIGHT \
    && tar -xOzf sources/mbelib-neo.tar.gz --wildcards '*/LICENSE' > sources/mbelib-neo-LICENSE

# The DMR executable must not link TETRA. Keep its unused codebook data
# out of the source bundle as well. The empty unit keeps CMake builds working.
RUN nm dmr_ambe33_to_wav_neo > symbols && ! grep -qi tetra symbols \
    && mkdir sources/mbelib-neo \
    && tar -xzf sources/mbelib-neo.tar.gz --strip-components=1 -C sources/mbelib-neo \
       --exclude='*/src/tetra/tetra_acelp_codebooks.c' \
    && touch sources/mbelib-neo/src/tetra/tetra_acelp_codebooks.c \
    && rm sources/mbelib-neo.tar.gz

FROM python:3.11-slim-bookworm

ARG WHISPER_MODEL=base

ENV PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    LD_LIBRARY_PATH=/usr/local/lib \
    HF_HOME=/opt/huggingface \
    XDG_CACHE_HOME=/opt/cache \
    WHISPER_MODEL=${WHISPER_MODEL} \
    BM_APP_DIR=/app \
    BM_RECORDINGS_DIR=/data/recordings \
    BM_STATE_DIR=/data/state \
    BM_LOG_DIR=/data/logs \
    BM_ROUTES_CONFIG=/config/bm_direct_routes.json \
    BM_AMBE_DECODER=/usr/local/bin/dmr_ambe33_to_wav

ENV PATH="/opt/venv/bin:${PATH}"

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        curl \
        ffmpeg \
        openssh-client \
        sshpass \
    && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

COPY pyproject.toml uv.lock* ./
RUN uv sync --frozen --no-dev

# Preload the default Faster-Whisper model into the image so runtime startup does
# not depend on downloading it from Hugging Face. Override at build time with:
#   docker build --build-arg WHISPER_MODEL=small -t dmrlogger:latest .
RUN /opt/venv/bin/python -c "import os; from faster_whisper import WhisperModel; WhisperModel(os.environ.get('WHISPER_MODEL', 'base'), device='cpu', compute_type='int8')"

COPY --from=mbelib-builder /build/dmr_ambe33_to_wav /build/dmr_ambe33_to_wav_neo /usr/local/bin/
COPY --from=mbelib-builder /build/sources/ /usr/share/dmrlogger/sources/
COPY dmr_ambe33_to_wav.c Dockerfile LICENSE /usr/share/dmrlogger/sources/
COPY scripts/build_neo.sh /usr/share/dmrlogger/sources/scripts/
COPY bm_hbp_listen.py bm_hbp_recorder.py cleanup_recordings.py daily_dmr_summary.py \
    decode_direct_recordings.py dmr_audio.py dmr_speech.py healthcheck.py post_direct_recordings_telegram.py ./
COPY run_cleanup.sh run_daily_summary.sh run_direct_poster.sh run_direct_recorder.sh ./
COPY scripts/fetch_pistar_password.sh scripts/
RUN chmod +x /app/run_direct_recorder.sh /app/run_direct_poster.sh /app/run_daily_summary.sh /app/run_cleanup.sh /app/healthcheck.py /app/scripts/fetch_pistar_password.sh \
    && mkdir -p /data/recordings /data/state /data/logs /config

VOLUME ["/data", "/config"]

CMD ["./run_direct_poster.sh"]
