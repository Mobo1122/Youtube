# syntax=docker/dockerfile:1.7
FROM python:3.11-slim

# System dependencies: FFmpeg for video assembly, cron for scheduling,
# tzdata for the studio planner's per-channel scheduling timezones.
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg cron tzdata && \
    rm -rf /var/lib/apt/lists/*

# Kokoro-82M TTS weights (Apache-2.0) for free local narration.
# Pinned by checksum so a changed upstream file fails the build loudly.
ADD --checksum=sha256:6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb \
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/kokoro-v1.0.int8.onnx \
    /opt/kokoro/kokoro-v1.0.int8.onnx
ADD --checksum=sha256:bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d \
    https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/voices-v1.0.bin \
    /opt/kokoro/voices-v1.0.bin

WORKDIR /app

# Copy source and install (registers ytstudio + ytpipeline entry points)
COPY pyproject.toml .
COPY src/ src/
COPY scripts/ scripts/
RUN pip install --no-cache-dir -e .

# Create directories for mounted volumes
RUN mkdir -p channels tokens studio/logs output assets/music

# Copy crontab and entrypoint
COPY deploy/crontab /etc/cron.d/ytstudio
RUN chmod 0644 /etc/cron.d/ytstudio && crontab /etc/cron.d/ytstudio

COPY deploy/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
