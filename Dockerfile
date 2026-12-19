# Packs the LaneSure claims assistant and LaneSure's data into one container for Google Cloud Run or any host.
FROM python:3.12-slim

# Tesseract is the fallback OCR for scans when no vision model answers.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /srv
ENV PYTHONUNBUFFERED=1 HF_HOME=/models TRANSFORMERS_NO_ADVISORY_WARNINGS=1

# CPU-only PyTorch keeps the image small (the default CUDA build is several GB).
COPY app/requirements.txt app/requirements.txt
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r app/requirements.txt

# Download the embedding and reranker models at build time, so a cold start never fetches them.
ARG EMBED_MODEL=BAAI/bge-small-en-v1.5
ARG RERANK_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2
ENV EMBED_MODEL=${EMBED_MODEL} RERANK_MODEL=${RERANK_MODEL}
RUN python -c "from sentence_transformers import SentenceTransformer, CrossEncoder; \
SentenceTransformer('${EMBED_MODEL}'); CrossEncoder('${RERANK_MODEL}')"

COPY . .

# Keys (GROQ_API_KEY, GEMINI_API_KEY, OPENROUTER_API_KEY) are set on the host as environment variables or secrets,
# never in this file. Cloud Run sets PORT.
CMD ["python", "app/app.py"]
