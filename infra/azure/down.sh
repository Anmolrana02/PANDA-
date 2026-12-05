#!/usr/bin/env bash
# Deletes everything the deploy made, to stop all cost (spec 07-infra E3).
set -euo pipefail

ENV_FILE="$(cd "$(dirname "$0")" && pwd)/azure.env"
[ -f "$ENV_FILE" ] || { echo "error: no azure.env" >&2; exit 1; }
group="$(sed -n 's/^AZ_RESOURCE_GROUP=//p' "$ENV_FILE" | tr -d '\r')"
[ -n "$group" ] || { echo "error: set AZ_RESOURCE_GROUP in azure.env" >&2; exit 1; }

echo "This deletes the resource group '$group': database, files and apps."
printf 'Type the resource group name to confirm: '
read -r answer || answer=""
if [ "${answer%$'\r'}" != "$group" ]; then
  echo "not the same name; nothing was deleted"
  exit 1
fi
az group delete --name "$group" --yes
echo "deleted $group"
