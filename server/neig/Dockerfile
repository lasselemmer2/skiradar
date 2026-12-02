# Steilheits-Kacheln für die MetaSnow-Karte (zentral gerechnet, auf Platte zwischengespeichert)
FROM python:3.12-slim
RUN pip install --no-cache-dir numpy pillow pmtiles
WORKDIR /app
COPY neig.py .
USER 1000
EXPOSE 8790
CMD ["python", "-u", "neig.py"]
