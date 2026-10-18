ARG BASE_IMAGE=ugde-analysis:gmsh4.15.2-ccx2.21-su2.8.5.0
FROM ${BASE_IMAGE} AS material-build
COPY build-packages.lock /opt/composite-build-packages.lock
RUN apt-get update -qq && xargs -r apt-get install -y --no-install-recommends < /opt/composite-build-packages.lock
ADD --checksum=sha256:52a20ef7216c6e2de75eae460539915640e3140ec4a2f631a9301e01eda605ad https://www.dhondt.de/ccx_2.21.src.tar.bz2 /tmp/ccx.tar.bz2
RUN /opt/analysis/bin/python -c 'import tarfile; tarfile.open("/tmp/ccx.tar.bz2").extractall("/tmp",filter="data")'
COPY hashin /opt/hashin
WORKDIR /tmp/CalculiX/ccx_2.21/src
RUN /opt/analysis/bin/python -c 'from pathlib import Path; p=Path("Makefile"); s=p.read_text().replace("-I ../../../SPOOLES.2.2", "-I /usr/include/spooles").replace("FFLAGS = -Wall -O2", "FFLAGS = -O2 -fallow-argument-mismatch -fopenmp"); p.write_text(s)' \
    && gfortran -O2 -ffree-line-length-none -c /opt/hashin/umat_hashin3D_f90.f90 -o umat.o \
    && make -j2 ccx_2.21.a
RUN ./date.pl \
    && gcc -O2 -I/usr/include/spooles -DARCH=Linux -DSPOOLES -DARPACK -DMATRIXSTORAGE -DNETWORKOUT -fopenmp -c ccx_2.21.c \
    && gfortran -O2 -o /opt/ccx-hashin ccx_2.21.o ccx_2.21.a -lspooles -larpack -llapack -lblas -lpthread -lm -fopenmp \
    && /opt/ccx-hashin -v | grep 'Version 2.21'
COPY umat_bridge.f90 /opt/umat_bridge.f90
RUN gfortran -O2 -ffree-line-length-none -cpp -Dumat=hashin_umat -c /opt/hashin/umat_hashin3D_f90.f90 -o hashin_model.o \
    && gfortran -O2 -c /opt/umat_bridge.f90 -o umat.o \
    && ar r ccx_2.21.a umat.o hashin_model.o \
    && gfortran -O2 -o /opt/ccx-hashin ccx_2.21.o ccx_2.21.a -lspooles -larpack -llapack -lblas -lpthread -lm -fopenmp
FROM ${BASE_IMAGE}
COPY --from=material-build /opt/ccx-hashin /usr/local/bin/ccx
COPY hashin /opt/hashin
COPY umat_bridge.f90 /opt/hashin/umat_bridge.f90
RUN /usr/local/bin/ccx -v | grep 'Version 2.21'
RUN dpkg-query -W > /opt/os-packages.txt
