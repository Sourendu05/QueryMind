#!/usr/bin/env bash
# Runs on the AWS server, as root: gets the newest code and settings, then (re)starts the app.
#   bash /opt/querymind/deploy/deploy.sh
set -euo pipefail

main() {  # read completely before it runs, because "git pull" can replace this file
  export PATH="$PATH:/snap/bin"
  cd "$(dirname "$0")/.."
  git pull --ff-only
  umask 077  # only root may read the settings
  aws ssm get-parameter --name /querymind/env --with-decryption --query Parameter.Value \
    --output text --region "${AWS_REGION:-ap-northeast-1}" | cat > .env.new
  # "| cat" is needed: the snap version of aws writes nothing straight into a file here.
  [ "$(wc -c < .env.new)" -gt 1 ] || { echo "The settings from AWS are empty."; exit 1; }
  echo "GRAFANA_BIND=0.0.0.0:3000" >> .env.new  # the firewall (infra/main.tf) decides who may open it
  mv .env.new .env  # only after it worked, so a failure keeps the old settings
  umask 022

  docker compose build
  docker compose up -d --wait db
  # setup.sh erases all data, so it runs only once. This login is the last thing it makes.
  if [ "$(docker compose exec -T db psql -U postgres -tAc \
          "SELECT count(*) FROM pg_roles WHERE rolname = 'sp08_replica'")" = 0 ]; then
    docker compose exec -T db bash /opt/setup/setup.sh
  fi
  docker compose up -d
  docker compose exec -T api python -m app.rag ingest ||
    echo "The runbooks were not loaded: check GOOGLE_API_KEY. The rest works."
  docker image prune -f > /dev/null  # old versions would fill the disk
  docker compose ps
}

main
exit
