FROM python:3.14-slim
WORKDIR /demo
COPY pyproject.toml server.py seed.sql ./
RUN pip install --no-cache-dir .
EXPOSE 8766
CMD ["python", "server.py"]
