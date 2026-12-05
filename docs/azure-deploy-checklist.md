# Azure deploy checklist

Follow this when you have your Azure details. Background:
`docs/specs/07-infra.md` Part E. Written 2026-12-05; **no real deploy has been
tried yet**.

**Never** put keys or passwords in this file, in git or in a chat.

## What to collect

| Item | Where to find it |
|---|---|
| Allowed region | Azure portal > Policy > Assignments > "Allowed resource deployment regions" |
| Budget email | the address that should get spending alerts |
| Database password | make one up: 16+ characters with upper case, lower case and digits |
| Case opener key | make one up: 16+ characters; give your teammate the same value |
| Gemini key and model, Firecrawl key | the ones in your `.env` |
| LangSmith key | only if you turn tracing on |

## Once

- [ ] Merge the Part E pull request into `main`.
- [ ] Install the Azure CLI, then run `az login`.
- [ ] Copy `infra/azure/azure.env.example` to `infra/azure/azure.env` and fill it
      in (one `NAME=value` per line, no quotes). Git ignores `azure.env`.
- [ ] Set `AZ_BUDGET_START` to the first day of the month you deploy in, for
      example `2026-12-01`. Keep the same value for later deploys.
- [ ] On GitHub, check the `images` workflow has run on `main`, then make the
      `panda-agent` package public (package settings > change visibility).
- [ ] Check that you are allowed to put the client's provider data in your Azure
      subscription. The deploy uploads `gold_.csv`, `caqh_.csv` and `trust.csv`.

## Deploy

- [ ] Start Docker Desktop (the script uses it to check the image exists).
- [ ] `git switch main` and `git pull`; wait for the `images` workflow to finish.
- [ ] For the first deploy set `AZ_AGENT_MIN_REPLICAS=1`, so you can see it run.
- [ ] Windows: `powershell -ExecutionPolicy Bypass -File infra\azure\deploy.ps1`
      (macOS: `bash infra/azure/deploy.sh`). It takes several minutes.
- [ ] Read the log with the command the script prints.
- [ ] Set `AZ_AGENT_MIN_REPLICAS=0` and deploy again, so it sleeps when unused.

## Take it down

- [ ] `powershell -ExecutionPolicy Bypass -File infra\azure\down.ps1`
      (macOS: `bash infra/azure/down.sh`), then type the resource group name.
      This deletes everything, including the database.

## Good to know

- The agent has no public address. Without the portal API and web app there is
  no page to open yet.
- The 20 USD budget only emails you at 50, 80 and 100%. It does not stop
  spending.
- If the deploy fails, copy the error line (check it holds no key) and ask.
  Likely first-run problems: the region is not allowed, a student quota limit,
  or the package is still private.
