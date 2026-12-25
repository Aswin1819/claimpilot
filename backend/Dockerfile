FROM python:3.11-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY backend/requirements.txt /app/backend/requirements.txt
RUN pip install --no-cache-dir -r /app/backend/requirements.txt
# Pre-download the embedding + reranker models at build time so the container starts offline.
RUN python -c "from fastembed import TextEmbedding; from fastembed.rerank.cross_encoder import TextCrossEncoder; TextEmbedding('BAAI/bge-small-en-v1.5'); TextCrossEncoder('Xenova/ms-marco-MiniLM-L-6-v2')" || echo "model prefetch failed; app will fall back to the hash embedder"
COPY backend /app/backend
COPY data/patients /app/data/patients
COPY data/policies /app/data/policies
WORKDIR /app/backend
EXPOSE 8103
CMD ["uvicorn", "claimpilot.api:app", "--host", "0.0.0.0", "--port", "8103"]
