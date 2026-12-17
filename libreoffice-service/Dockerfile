# Debian 13 (trixie). Debian 12's LibreOffice 7.4.7 has CVE-2026-63278 (a
# document link expands environment variables into a URL LibreOffice fetches)
# and no fixed Debian 12 package exists. The first trixie fix is DSA-6512-1;
# the build fails below if the installed libreoffice-core is older.
FROM python:3.12-slim-trixie

RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
        tini \
        libreoffice-core \
        libreoffice-writer \
        libreoffice-calc \
        libreoffice-impress \
        libreoffice-draw \
        fonts-dejavu \
        fonts-liberation \
        fonts-noto-cjk \
    && dpkg --compare-versions "$(dpkg-query -W -f='${Version}' libreoffice-core)" ge '4:25.2.3-2+deb13u7' \
    || { echo "libreoffice-core $(dpkg-query -W -f='${Version}' libreoffice-core) lacks the CVE-2026-63278 fix" >&2; exit 1; } \
    && rm -rf /var/lib/apt/lists/*

RUN useradd --create-home --shell /usr/sbin/nologin appuser
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY main.py lockdown.py ./

ENV PORT=8002 HOST=0.0.0.0 ENV=production PYTHONUNBUFFERED=1
EXPOSE 8002
USER appuser

HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8002/health')" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8002"]
