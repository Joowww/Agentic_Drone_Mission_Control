# PREPARATION ONLY. No image was built or pulled during this sprint.
# Supply an audited digest-pinned base with /usr/bin/python3 (3.12), libseccomp.so.2,
# /bin/sleep and the nobody:nogroup identity. No dependencies downloaded implicitly.
ARG BASE_IMAGE
FROM ${BASE_IMAGE}
RUN test -x /usr/bin/python3 && /usr/bin/python3 -c "import ctypes; ctypes.CDLL('libseccomp.so.2')" \
    && install -d -o 65534 -g 65534 -m 0700 /tmp/tfg-analysis
USER 65534:65534
WORKDIR /tmp/tfg-analysis
ENTRYPOINT ["/bin/sleep", "120"]
