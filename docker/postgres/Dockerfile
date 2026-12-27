# PostgreSQL 18 with HypoPG. Used for both the app and sandbox instances.
FROM postgres:18.7

# PGDG keeps only the latest package build, so pin the minor series rather
# than an exact build. The installed version is recorded in environment_id.
RUN apt-get update \
    && apt-get install -y --no-install-recommends "postgresql-18-hypopg=1.4.*" \
    && rm -rf /var/lib/apt/lists/*
