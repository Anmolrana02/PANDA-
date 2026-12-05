// Every value comes from an environment variable set by deploy.ps1 / deploy.sh,
// so no secret is on a command line or in a file.
using './main.bicep'

param location = readEnvironmentVariable('AZ_LOCATION', '')
param prefix = readEnvironmentVariable('AZ_PREFIX', 'panda')
param imageTag = readEnvironmentVariable('AZ_IMAGE_TAG', 'latest')

param representation = readEnvironmentVariable('PANDA_REPRESENTATION', '')
param enabledSources = readEnvironmentVariable('PANDA_ENABLED_SOURCES', '')
param geminiModel = readEnvironmentVariable('GEMINI_MODEL', '')
param langsmithTracing = readEnvironmentVariable('LANGSMITH_TRACING', 'false')
param langsmithProject = readEnvironmentVariable('LANGSMITH_PROJECT', 'panda')

param budgetEmail = readEnvironmentVariable('AZ_BUDGET_EMAIL', '')
param budgetAmount = int(readEnvironmentVariable('AZ_BUDGET_AMOUNT', '20'))
param budgetStart = readEnvironmentVariable('AZ_BUDGET_START', '')

param agentMinReplicas = int(readEnvironmentVariable('AZ_AGENT_MIN_REPLICAS', '0'))

param pgAdminPassword = readEnvironmentVariable('AZ_PG_ADMIN_PASSWORD', '')
param caseOpenerApiKey = readEnvironmentVariable('CASE_OPENER_API_KEY', '')
param geminiApiKey = readEnvironmentVariable('GEMINI_API_KEY', '')
param firecrawlApiKey = readEnvironmentVariable('FIRECRAWL_API_KEY', '')
param langsmithApiKey = readEnvironmentVariable('LANGSMITH_API_KEY', '')
