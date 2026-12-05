// PANDA on Azure (spec 07-infra Part E). Resource group scope.
// Only the agent for now: the api and web apps wait for the portal code.
// Values come from main.bicepparam, which reads environment variables.
targetScope = 'resourceGroup'

@description('Azure region; students may use only a few.')
param location string
@minLength(3)
@maxLength(11)
@description('Lower-case letters and digits; the start of resource names.')
param prefix string
@description('Short commit hash of the agent image on ghcr.io.')
param imageTag string

param representation string
param enabledSources string
param geminiModel string = ''
@allowed([ 'true', 'false' ])
param langsmithTracing string = 'false'
param langsmithProject string = 'panda'

param budgetEmail string
param budgetAmount int = 20
@description('First day of a month, YYYY-MM-01. Keep it the same on later deploys.')
param budgetStart string

@minValue(0)
@maxValue(1)
param agentMinReplicas int = 0

@secure()
param pgAdminPassword string
@secure()
param caseOpenerApiKey string
@secure()
param geminiApiKey string = ''
@secure()
param firecrawlApiKey string = ''
@secure()
param langsmithApiKey string = ''

var suffix = uniqueString(resourceGroup().id)
var pgAdmin = 'pandaadmin'

// --- logs and the Container Apps environment ---

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${prefix}-logs'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    // Keeps the cost near zero.
    workspaceCapping: { dailyQuotaGb: json('0.1') }
  }
}

resource environment 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: '${prefix}-env'
  location: location
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

// --- PostgreSQL ---

resource postgres 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: '${prefix}-pg-${suffix}'
  location: location
  sku: { name: 'Standard_B1ms', tier: 'Burstable' }
  properties: {
    version: '16'
    administratorLogin: pgAdmin
    administratorLoginPassword: pgAdminPassword
    storage: { storageSizeGB: 32 }
    backup: { backupRetentionDays: 7, geoRedundantBackup: 'Disabled' }
    highAvailability: { mode: 'Disabled' }
  }
}

// "Allow Azure services". SSL is required by default and every URL asks for it.
resource allowAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2024-08-01' = {
  parent: postgres
  name: 'AllowAzureServices'
  properties: { startIpAddress: '0.0.0.0', endIpAddress: '0.0.0.0' }
}

// One after the other: the server refuses changes while it is busy.
resource portalDatabase 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: postgres
  name: 'panda'
  dependsOn: [ allowAzure ]
}

resource checkpointDatabase 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: postgres
  name: 'panda_checkpoints'
  dependsOn: [ portalDatabase ]
}

var pgBase = 'postgresql://${pgAdmin}:${uriComponent(pgAdminPassword)}@${postgres.properties.fullyQualifiedDomainName}:5432'
var databaseUrl = '${pgBase}/panda?sslmode=require'
var checkpointUrl = '${pgBase}/panda_checkpoints?sslmode=require'

// --- the client CSVs: a file share, mounted read-only ---

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('${prefix}${suffix}', 24)
  location: location
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
  }
}

resource files 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource seedShare 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: files
  name: 'seed'
  properties: { shareQuota: 1 }
}

resource seedStorage 'Microsoft.App/managedEnvironments/storages@2024-03-01' = {
  parent: environment
  name: 'seed'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: seedShare.name
      accessMode: 'ReadOnly'
    }
  }
}

// --- the agent ---

// A Container Apps secret can't be empty, so unused keys are left out.
var secrets = concat(
  [
    { name: 'database-url', value: databaseUrl }
    { name: 'checkpoint-url', value: checkpointUrl }
    { name: 'case-opener-api-key', value: caseOpenerApiKey }
  ],
  empty(geminiApiKey) ? [] : [ { name: 'gemini-api-key', value: geminiApiKey } ],
  empty(firecrawlApiKey) ? [] : [ { name: 'firecrawl-api-key', value: firecrawlApiKey } ],
  empty(langsmithApiKey) ? [] : [ { name: 'langsmith-api-key', value: langsmithApiKey } ]
)

var agentEnv = concat(
  [
    { name: 'DATABASE_URL', secretRef: 'database-url' }
    { name: 'CHECKPOINT_POSTGRES_URL', secretRef: 'checkpoint-url' }
    { name: 'CHECKPOINT_BACKEND', value: 'postgres' }
    { name: 'CASE_OPENER_API_KEY', secretRef: 'case-opener-api-key' }
    { name: 'PANDA_SEED_DIR', value: '/data/seed' }
    { name: 'PANDA_CACHE_DIR', value: '/app/.cache/panda' }
    { name: 'PANDA_REPRESENTATION', value: representation }
    { name: 'PANDA_ENABLED_SOURCES', value: enabledSources }
    { name: 'GEMINI_MODEL', value: geminiModel }
    { name: 'LANGSMITH_TRACING', value: langsmithTracing }
    { name: 'LANGSMITH_PROJECT', value: langsmithProject }
    // Never changed by a setting (CLAUDE.md).
    { name: 'LANGSMITH_HIDE_INPUTS', value: 'true' }
    { name: 'LANGSMITH_HIDE_OUTPUTS', value: 'true' }
  ],
  empty(geminiApiKey) ? [] : [ { name: 'GEMINI_API_KEY', secretRef: 'gemini-api-key' } ],
  empty(firecrawlApiKey) ? [] : [ { name: 'FIRECRAWL_API_KEY', secretRef: 'firecrawl-api-key' } ],
  empty(langsmithApiKey) ? [] : [ { name: 'LANGSMITH_API_KEY', secretRef: 'langsmith-api-key' } ]
)

resource agent 'Microsoft.App/containerApps@2024-03-01' = {
  name: 'agent'
  location: location
  dependsOn: [ checkpointDatabase ]
  properties: {
    managedEnvironmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      secrets: secrets
      // Internal only: no public address.
      ingress: {
        external: false
        targetPort: 8100
        transport: 'auto'
      }
    }
    template: {
      // The agent never creates the reports table (the teammate's migration will
      // own it). Until then this runs the shared SQL file, which is safe to repeat.
      initContainers: [
        {
          name: 'schema'
          image: 'postgres:16-alpine'
          command: [ 'sh', '-c', 'printf "%s" "$SCHEMA_SQL" | psql "$DATABASE_URL" -v ON_ERROR_STOP=1' ]
          env: [
            { name: 'DATABASE_URL', secretRef: 'database-url' }
            { name: 'SCHEMA_SQL', value: loadTextContent('../../data_plane/stores/sql/validation_reports.sql') }
          ]
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
        }
      ]
      containers: [
        {
          name: 'agent'
          image: 'ghcr.io/anmolrana02/panda-agent:${imageTag}'
          env: agentEnv
          resources: { cpu: json('0.5'), memory: '1Gi' }
          volumeMounts: [ { volumeName: 'seed', mountPath: '/data/seed' } ]
        }
      ]
      volumes: [ { name: 'seed', storageType: 'AzureFile', storageName: seedStorage.name } ]
      scale: { minReplicas: agentMinReplicas, maxReplicas: 1 }
    }
  }
}

// --- spending alert ---

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = {
  name: '${prefix}-budget'
  properties: {
    category: 'Cost'
    amount: budgetAmount
    timeGrain: 'Monthly'
    timePeriod: { startDate: budgetStart }
    notifications: {
      at50: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 50, contactEmails: [ budgetEmail ] }
      at80: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 80, contactEmails: [ budgetEmail ] }
      at100: { enabled: true, operator: 'GreaterThanOrEqualTo', threshold: 100, contactEmails: [ budgetEmail ] }
    }
  }
}

output storageAccountName string = storage.name
// The portal API will use this as CASE_OPENER_URL.
output agentUrl string = 'https://${agent.properties.configuration.ingress.fqdn}'
