FROM python:3.12-slim
WORKDIR /app
COPY server.py ./
COPY static ./static
ENV BOOKSHELF_DATA=/data \
    BOOKSHELF_PORT=9090 \
    PYTHONUNBUFFERED=1
VOLUME ["/data"]
EXPOSE 9090
HEALTHCHECK --interval=60s --timeout=5s CMD python -c "import socket,os;socket.create_connection(('127.0.0.1',int(os.environ['BOOKSHELF_PORT'])),3)"
CMD ["python", "server.py"]
