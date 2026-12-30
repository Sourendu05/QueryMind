FROM pgvector/pgvector:pg17
# HypoPG: lets the planner consider an index that does not exist.
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-17-hypopg \
 && rm -rf /var/lib/apt/lists/*
# Amazon's certificates, to check that an RDS server is the real one.
RUN mkdir -p /opt/certs
ADD --chmod=644 https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /opt/certs/rds-global-bundle.pem
COPY . /opt/setup/
