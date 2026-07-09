FROM python:3.12-slim

# runtime libs for lxml (belt-and-suspenders; wheels usually suffice)
RUN apt-get update && apt-get install -y --no-install-recommends \
        libxml2 libxslt1.1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

EXPOSE 4242

# One worker on purpose: export jobs are tracked in an in-memory dict and run
# in background threads, so they must live in a single process. Threads handle
# concurrent status polling.
CMD ["gunicorn", "-w", "1", "--threads", "8", "--timeout", "600", "-b", "0.0.0.0:4242", "app:app"]
