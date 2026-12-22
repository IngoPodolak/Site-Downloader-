ARG BUILD_FROM=alpine:3.23
FROM ${BUILD_FROM}

ENV PYTHONUNBUFFERED=1
# Chromium und Xvfb: Anmelde-Fenster; ffmpeg: Videos zusammensetzen
RUN apk add --no-cache \
        python3 py3-aiohttp py3-paho-mqtt py3-pillow py3-numpy \
        ffmpeg chromium xvfb font-noto tzdata ca-certificates tini \
    && adduser -D -H -s /sbin/nologin sdbrowser

COPY rootfs /

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD wget -q -O /dev/null http://127.0.0.1:8099/style.css || exit 1

WORKDIR /opt/sd
CMD ["/sbin/tini", "--", "python3", "-m", "sd"]
