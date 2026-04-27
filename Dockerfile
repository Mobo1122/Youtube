FROM python:3.11-slim

# System dependencies: FFmpeg for video assembly, cron for scheduling,
# tzdata for the studio planner's per-channel scheduling timezones.
RUN apt-get update && \
    apt-get install -y --no-install-recommends ffmpeg cron tzdata && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Copy source and install (registers ytstudio + ytpipeline entry points)
COPY pyproject.toml .
COPY src/ src/
RUN pip install --no-cache-dir -e .

# Create directories for mounted volumes
RUN mkdir -p channels tokens studio/logs output assets/music

# Copy crontab and entrypoint
COPY deploy/crontab /etc/cron.d/ytstudio
RUN chmod 0644 /etc/cron.d/ytstudio && crontab /etc/cron.d/ytstudio

COPY deploy/entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]
