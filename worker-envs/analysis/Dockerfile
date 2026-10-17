FROM ghcr.io/su2code/su2/build-su2@sha256:8dc6f035de165a1e7c2e62c33e274ede60947d8a204b9dd2ae806fa12ccb9a72 AS su2-build
RUN git clone --depth 1 --branch v8.5.0 https://github.com/su2code/SU2.git /tmp/SU2 \
    && test "$(git -C /tmp/SU2 rev-parse HEAD)" = "12eb826f049ef7f67df974dfcb44cf36ee07c0f8"
WORKDIR /tmp/SU2
RUN python3 meson.py setup build --optimization=2 -Ddebug=false \
    -Dwith-mpi=disabled -Dwith-omp=false -Denable-tecio=false -Denable-cgns=false \
    -Denable-pywrapper=false -Denable-autodiff=true -Denable-directdiff=false \
    -Dcpu-arch=x86-64 --prefix=/opt/su2 \
    && ./ninja -C build install \
    && test -x /opt/su2/bin/SU2_CFD_AD \
    && test -x /opt/su2/bin/SU2_DOT_AD \
    && test -x /opt/su2/bin/SU2_DEF \
    && printf 'SU2 8.5.0\nSource commit: 12eb826f049ef7f67df974dfcb44cf36ee07c0f8\nDiscrete adjoint: enabled\n' > /opt/su2/version.txt

FROM ubuntu:24.04@sha256:68ee22004a9109b44973313b02ff7b1de250f1de0f5ecb628d73f579aaff33ac
ENV DEBIAN_FRONTEND=noninteractive OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 PYTHONUNBUFFERED=1
COPY --from=su2-build /opt/su2/bin/SU2_CFD /opt/su2/bin/SU2_CFD
COPY --from=su2-build /opt/su2/bin/SU2_CFD_AD /opt/su2/bin/SU2_CFD_AD
COPY --from=su2-build /opt/su2/bin/SU2_DOT_AD /opt/su2/bin/SU2_DOT_AD
COPY --from=su2-build /opt/su2/bin/SU2_DEF /opt/su2/bin/SU2_DEF
COPY --from=su2-build /opt/su2/version.txt /opt/su2/version.txt
COPY os-packages-amd64.lock /opt/debian.lock
RUN apt-get update -qq && xargs -r apt-get install -y --no-install-recommends < /opt/debian.lock \
    && rm -rf /var/lib/apt/lists/*
RUN python3 -m venv /opt/analysis
COPY requirements.lock /opt/requirements.lock
RUN /opt/analysis/bin/pip install --no-cache-dir --require-hashes -r /opt/requirements.lock \
    && dpkg-query -W > /opt/os-packages.txt
ENV PATH=/opt/analysis/bin:/opt/su2/bin:$PATH
WORKDIR /work
ENTRYPOINT ["/usr/bin/timeout", "--signal=KILL", "600", "/opt/analysis/bin/python", "/worker/worker.py"]
