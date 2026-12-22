FROM python:3.12-slim

COPY pyproject.toml README.md LICENSE /src/
COPY src /src/src
COPY scenarios /src/scenarios
RUN pip install --no-cache-dir "/src[mcp]" && rm -rf /src

RUN useradd --create-home --uid 10001 memcanary
USER memcanary
WORKDIR /home/memcanary

ENTRYPOINT ["memcanary"]
CMD ["--help"]
