FROM python:3.13-slim
RUN pip install --no-cache-dir numpy pandas scipy statsmodels matplotlib openpyxl
RUN useradd -m runner
COPY server.py /srv/server.py
USER runner
CMD ["python", "/srv/server.py"]
