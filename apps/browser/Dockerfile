# SupremeAI Browser - lightweight Gemini cookie relay (no browser, ~30MB RAM)
FROM python:3.12-slim

WORKDIR /app

# Audit 2026-11-19 (#6): never run the relay as root.
RUN addgroup --system supremeai && adduser --system supremeai --ingroup supremeai

# বাংলা মন্তব্য: Preview Browser-এ JS-rendered পেজ ও stealth fetch-এর জন্য
# হালকা Rust headless browser Obscura v0.2.9 (~75MB, কোনো Chromium নয়) যুক্ত করা হলো।
ARG OBSCURA_VERSION=v0.2.9
# বাংলা মন্তব্য: supply-chain রক্ষা (#2756) — release artifact-এর প্রকৃত sha256 (v0.2.9, 2026-12-26 গণনাকৃত, 75,880,732 bytes)।
# ভার্সন বাম্প করলে এই hash অবশ্যই নতুন করে গণনা করে হালনাগাদ করতে হবে — ভুল hash হলে নিচের যাচাই fail-closed পথে build থামবে।
ARG OBSCURA_SHA256=4404ed0ca6f96152a1f57aae2dc3dd41e138da16ac5182d03cdec97a2de28d2f
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates \
    && curl -LsSf "https://github.com/h4ckf0r0day/obscura/releases/download/${OBSCURA_VERSION}/obscura-x86_64-linux-stealth.tar.gz" -o /tmp/obscura.tar.gz \
    && echo "${OBSCURA_SHA256}  /tmp/obscura.tar.gz" | sha256sum -c - \
    && tar -xzf /tmp/obscura.tar.gz -C /tmp \
    && mv /tmp/obscura /usr/local/bin/obscura \
    && chmod +x /usr/local/bin/obscura \
    && rm -rf /tmp/obscura.tar.gz /var/lib/apt/lists/*

ENV OBSCURA_BIN=/usr/local/bin/obscura

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# Live remote browser: install only Chromium headless shell, not a full Chrome.
# The path is shared and readable by the non-root runtime user.
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
RUN mkdir -p /ms-playwright \
    && python -m patchright install --with-deps --only-shell chromium \
    && chmod -R a+rX /ms-playwright \
    && rm -rf /var/lib/apt/lists/*

COPY --chown=supremeai:supremeai *.py ./

ENV PYTHONUNBUFFERED=1
ENV PORT=8080

USER supremeai
EXPOSE 8080

# Audit 2026-11-19 (#6) + #1070: Give Render an in-image liveness verdict honoring dynamic ${PORT:-8080}.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8080\")}/health', timeout=4)" || exit 1

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8080}"]
