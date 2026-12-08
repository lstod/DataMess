# Why this exists, and why in Docker: the reviewer asked for DocMess's vision extraction to be compared
# with an OCR engine and named Tesseract as one choice, and Liam chose Tesseract (Gate 1, 2026-12-07).
# requirements.txt bans system-binary dependencies, so the engine never touches the host: it runs here,
# in an image whose base is pinned by digest and whose apt packages are pinned by version, with no
# network at run time. Azure Document Intelligence is costed from list prices and not run.
FROM debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tesseract-ocr=5.5.0-1+b1 tesseract-ocr-eng=1:4.1.0-2 \
 && rm -rf /var/lib/apt/lists/*
ENV OMP_THREAD_LIMIT=1
COPY ocr-page.sh /usr/local/bin/ocr-page
USER nobody
ENTRYPOINT ["/usr/local/bin/ocr-page"]
