FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Europe/Moscow \
    MESH_BROWSER=1 \
    MESH_CHROMIUM=/usr/bin/chromium \
    PORT=10000 \
    HOME=/home/user

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata chromium fonts-dejavu-core \
    && test -x /usr/bin/chromium \
    && rm -rf /var/lib/apt/lists/*

RUN useradd -m -u 1000 user

WORKDIR /home/user/app

COPY --chown=user requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=user bot ./bot

RUN mkdir -p data logs && chown -R user:user /home/user/app

USER user

EXPOSE 10000

CMD ["python", "-m", "bot.main"]
