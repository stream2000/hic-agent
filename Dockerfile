# hic in a container. Each job runs as a sibling container on the host's Docker (its socket is mounted), so every path
# hic hands to Docker must be the same on the host: mount your folder at its own path and work there. On first use the
# entrypoint copies the asset set to <folder>/.hicagent/assets and keeps references and home under <folder>/.hicagent.
#
#   docker build -t hicagent .
#   docker run --rm -it -v /var/run/docker.sock:/var/run/docker.sock -v "$PWD:$PWD" -w "$PWD" \
#       --user "$(id -u):$(id -g)" --group-add "$(stat -c %g /var/run/docker.sock)" hicagent hic list
FROM docker.io/library/python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
COPY --from=docker.io/library/docker:29.1-cli@sha256:931f63d7100eb6734405d92d8bd9f4aa708c587510e5cc673bb9ac196a3d733f \
     /usr/local/bin/docker /usr/local/bin/docker
RUN pip install --no-cache-dir pyyaml==6.0.2
# only what runs: the launcher, the runtime and the asset set (.dockerignore keeps the rest of the context out too)
COPY bin /opt/hicagent/bin
COPY src /opt/hicagent/src
COPY assets /opt/hicagent/assets
COPY pyproject.toml LICENSE NOTICE /opt/hicagent/
ENV HICRUN_PYTHON=/usr/local/bin/python HICRUN_ENGINE=docker PATH=/opt/hicagent/bin:$PATH
ENTRYPOINT ["/bin/sh", "-c", "h=$PWD/.hicagent; mkdir -p $h/home; [ -d $h/assets ] || cp -r /opt/hicagent/assets $h/assets; export HOME=${HICAGENT_HOME:-$h/home} HICRUN_ASSETS=${HICRUN_ASSETS:-$h/assets} HICRUN_REFERENCES=${HICRUN_REFERENCES:-$h/references}; exec \"$@\"", "--"]
CMD ["hic", "--help"]
