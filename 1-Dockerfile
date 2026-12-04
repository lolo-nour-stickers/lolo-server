FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg ca-certificates && rm -rf /var/lib/apt/lists/* && pip install --no-cache-dir -U yt-dlp
RUN useradd -m -u 1000 user
USER user
WORKDIR /home/user/app
COPY --chown=user server.py .
ENV PORT=7860
EXPOSE 7860
CMD ["python","server.py"]
