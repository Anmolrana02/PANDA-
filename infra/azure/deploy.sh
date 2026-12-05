#!/usr/bin/env bash
# Deploys PANDA to Azure (spec 07-infra Part E). Same steps as deploy.ps1.
#   az login
#   bash infra/azure/deploy.sh
# Settings come from infra/azure/azure.env, read as text and never executed.
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
ENV_FILE="$HERE/azure.env"
IMAGE="ghcr.io/anmolrana02/panda-agent"
SEED_FILES="gold_.csv caqh_.csv trust.csv"
NAMES="AZ_LOCATION AZ_RESOURCE_GROUP AZ_PREFIX AZ_BUDGET_EMAIL AZ_BUDGET_AMOUNT
AZ_BUDGET_START AZ_AGENT_MIN_REPLICAS AZ_PG_ADMIN_PASSWORD CASE_OPENER_API_KEY
PANDA_REPRESENTATION PANDA_ENABLED_SOURCES GEMINI_API_KEY GEMINI_MODEL
FIRECRAWL_API_KEY LANGSMITH_TRACING LANGSMITH_API_KEY LANGSMITH_PROJECT"

fail() {
  echo "error: $*" >&2
  exit 1
}

# --- 1. settings ---

[ -f "$ENV_FILE" ] || fail "copy azure.env.example to azure.env and fill it in"
for name in $NAMES; do unset "$name"; done
while IFS= read -r line || [ -n "$line" ]; do
  line="${line%$'\r'}"
  case "$line" in '' | '#'*) continue ;; esac
  name="${line%%=*}"
  value="${line#*=}"
  for known in $NAMES; do
    if [ "$name" = "$known" ] && [ -n "$value" ]; then export "$name=$value"; fi
  done
done <"$ENV_FILE"

export AZ_BUDGET_AMOUNT="${AZ_BUDGET_AMOUNT:-20}"
export AZ_AGENT_MIN_REPLICAS="${AZ_AGENT_MIN_REPLICAS:-0}"
export LANGSMITH_TRACING="${LANGSMITH_TRACING:-false}"
export LANGSMITH_PROJECT="${LANGSMITH_PROJECT:-panda}"

need() {
  for name in "$@"; do
    [ -n "${!name:-}" ] || fail "set $name in azure.env"
  done
}

need AZ_LOCATION AZ_RESOURCE_GROUP AZ_PREFIX AZ_BUDGET_EMAIL AZ_BUDGET_START \
  AZ_PG_ADMIN_PASSWORD CASE_OPENER_API_KEY PANDA_REPRESENTATION PANDA_ENABLED_SOURCES
[[ "$AZ_PREFIX" =~ ^[a-z][a-z0-9]{2,10}$ ]] || fail "AZ_PREFIX: 3 to 11 lower-case letters and digits"
[[ "$AZ_BUDGET_START" =~ ^[0-9]{4}-[0-9]{2}-01$ ]] || fail "AZ_BUDGET_START must look like 2026-12-01"
[ "${#AZ_PG_ADMIN_PASSWORD}" -ge 16 ] || fail "AZ_PG_ADMIN_PASSWORD needs at least 16 characters"
[ "${#CASE_OPENER_API_KEY}" -ge 16 ] || fail "CASE_OPENER_API_KEY needs at least 16 characters"
case "$PANDA_ENABLED_SOURCES" in
  *provider_website* | *google_search*) need GEMINI_API_KEY GEMINI_MODEL FIRECRAWL_API_KEY ;;
esac
if [ "$LANGSMITH_TRACING" = "true" ]; then need LANGSMITH_API_KEY; fi
for file in $SEED_FILES; do
  [ -f "$ROOT/data_plane/seed/$file" ] || fail "data_plane/seed/$file is missing"
done

# --- 2. login and image, before anything is created ---

az account show --output none || fail "run: az login"
commit="$(git -C "$ROOT" rev-parse HEAD)"
export AZ_IMAGE_TAG="${commit:0:7}"
docker manifest inspect "$IMAGE:$AZ_IMAGE_TAG" >/dev/null ||
  fail "$IMAGE:$AZ_IMAGE_TAG is not there: push to main, wait for the images workflow, and make the package public"

# --- 3. deploy ---

echo "creating resource group $AZ_RESOURCE_GROUP in $AZ_LOCATION"
az group create --name "$AZ_RESOURCE_GROUP" --location "$AZ_LOCATION" --output none
echo "deploying (the database takes several minutes)"
az deployment group create --resource-group "$AZ_RESOURCE_GROUP" --name panda \
  --parameters "$HERE/main.bicepparam" --output none
storage="$(az deployment group show --resource-group "$AZ_RESOURCE_GROUP" --name panda \
  --query properties.outputs.storageAccountName.value --output tsv | tr -d '\r')"

# --- 4. the client CSVs (only the three the agent reads) ---

AZURE_STORAGE_KEY="$(az storage account keys list --resource-group "$AZ_RESOURCE_GROUP" \
  --account-name "$storage" --query '[0].value' --output tsv | tr -d '\r')"
export AZURE_STORAGE_KEY # in the environment, not on a command line
for file in $SEED_FILES; do
  echo "uploading $file"
  az storage file upload --account-name "$storage" --share-name seed \
    --source "$ROOT/data_plane/seed/$file" --path "$file" --output none --no-progress
done
unset AZURE_STORAGE_KEY

# --- 5. restart, so the agent starts with the files in place ---

revision="$(az containerapp revision list --resource-group "$AZ_RESOURCE_GROUP" --name agent \
  --query '[0].name' --output tsv | tr -d '\r')"
az containerapp revision restart --resource-group "$AZ_RESOURCE_GROUP" --name agent \
  --revision "$revision" --output none ||
  echo "could not restart $revision (it may be asleep); it reads the files when it starts"

echo "done. The agent has no public address. Its log:"
echo "  az containerapp logs show --resource-group $AZ_RESOURCE_GROUP --name agent --follow"
