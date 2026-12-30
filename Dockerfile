# One image for the api and tests containers. The web page has its own, in ui/.
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app

# Packages first, so a code change does not reinstall them.
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Amazon's certificates, to check that an RDS server is the real one.
RUN mkdir -p /opt/certs
ADD --chmod=644 https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /opt/certs/rds-global-bundle.pem

COPY . .
# Do not run the app as root.
RUN useradd --create-home appuser
USER appuser
