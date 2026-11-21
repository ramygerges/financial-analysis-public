# The app, for the Docker demo (docker-compose.yml). Two stages: Node compiles
# the Tailwind CSS - static/css/app.css is gitignored, so it is built here
# rather than copied - and a slim Python image runs the app with that one file
# carried over. Node goes no further than the first stage.

FROM node:20-slim AS css
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
# Everything, so Tailwind finds every class name wherever it is written, as
# it does when the CSS is built on a laptop.
COPY . .
RUN npm run build:css


FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# The dependencies alone, read from pyproject.toml, in a layer of their own so
# a change to the code does not reinstall them. The app itself is run from
# /app rather than installed: `python -m app.cli migrate` finds migrations/
# beside app/, which it would not from site-packages.
COPY pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml', 'rb'))['project']['dependencies']))" \
        > /tmp/requirements.txt \
    && pip install -r /tmp/requirements.txt

COPY . .
COPY --from=css /build/static/css/app.css static/css/app.css

RUN useradd --create-home --uid 1000 demo && chmod +x docker/entrypoint.sh
USER demo

EXPOSE 8000
ENTRYPOINT ["docker/entrypoint.sh"]
