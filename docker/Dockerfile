# Build environment: the JieLi Linux toolchain (x86-64) is mounted at /opt/jieli at run time.
FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends make python3 python3-crcmod lame ca-certificates \
 && rm -rf /var/lib/apt/lists/*
