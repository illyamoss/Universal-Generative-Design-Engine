FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac
ENV DEBIAN_FRONTEND=noninteractive OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONUNBUFFERED=1
COPY os-packages-amd64.lock /opt/debian.lock
RUN apt-get update -qq && xargs -r apt-get install -y --no-install-recommends < /opt/debian.lock \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/analysis
COPY requirements.lock /opt/requirements.lock
RUN /opt/analysis/bin/pip install --no-cache-dir --require-hashes -r /opt/requirements.lock \
    && dpkg-query -W > /opt/os-packages.txt
ENV PATH=/opt/analysis/bin:$PATH
WORKDIR /work
ENTRYPOINT ["/usr/bin/timeout", "--signal=KILL", "180", "/opt/analysis/bin/python", "/worker/worker.py"]
