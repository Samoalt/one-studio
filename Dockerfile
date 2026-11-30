# 2.0: the exact source commit is recorded in the image (shown with every compiled draft); the stage is discarded
FROM python:3.13-slim AS revision
COPY . /src
RUN python -c "import pathlib as p;g=p.Path('/src/.git');h=(g/'HEAD').read_text().strip() if (g/'HEAD').is_file() else '';r=h[5:] if h.startswith('ref: ') else '';c=((g/r).read_text().strip() if r and (g/r).is_file() else next((l.split()[0] for l in ((g/'packed-refs').read_text().splitlines() if (g/'packed-refs').is_file() else []) if l.endswith(' '+r)),'') if r else h);p.Path('/BUILD_COMMIT').write_text((c or 'unknown')+' '+(r.split('/')[-1] if r else ''))"

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# build 5: LibreOffice Writer renders the prepared forms and technical documents to PDF for Submission Studio
RUN apt-get update && apt-get install -y --no-install-recommends libreoffice-writer fonts-dejavu-core fonts-liberation && rm -rf /var/lib/apt/lists/*
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY --from=revision /BUILD_COMMIT ./BUILD_COMMIT
COPY tests ./tests
COPY independent_assurance ./independent_assurance
COPY scripts ./scripts
EXPOSE 8096
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8096"]
