FROM pgvector/pgvector:pg17
# HypoPG: lets the planner consider an index that does not exist.
RUN apt-get update \
 && apt-get install -y --no-install-recommends postgresql-17-hypopg \
 && rm -rf /var/lib/apt/lists/*
COPY . /opt/setup/
