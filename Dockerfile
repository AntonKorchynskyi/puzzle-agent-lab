# One image for the app, the A2A reviewer and the MCP tool server. Compose picks the command.
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /lab
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY app app
COPY fixtures fixtures
COPY rulebook rulebook
COPY tests tests

# Run as an unprivileged user. Compose mounts the workspace volume at /lab/workspaces.
RUN useradd --create-home --uid 10001 lab && mkdir workspaces && chown lab workspaces
USER lab

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
