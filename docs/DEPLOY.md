# Deploying Simulacra Americana

https://simulacraamericana.com. The page is a static SvelteKit build on
Vercel. The simulation API runs on AWS ECS Fargate at
api.simulacraamericana.com, which the page reaches through a same-origin
Vercel rewrite of `/api/simulacra/*`. The robot assets and portraits come
from CloudFront at assets.simulacraamericana.com. The census-derived data
stays in a private S3 bucket and on EFS. one AWS account (set as `aws_account_id`), us-east-1.

```
simulacraamericana.com, www (Vercel DNS)
  └─ Vercel project: static build on Vercel's CDN
       └─ rewrite /api/simulacra/:path* → https://api.simulacraamericana.com/api/simulacra/:path*
api.     CNAME → ALB (ACM) → ECS service simulacra-api (1 task, ARM64; Node + Python worker)
                              EFS /state: bundles, sessions, runs, whatifs, configs, cache
                              Secrets Manager simulacra/prod: ANTHROPIC_API_KEY, SIMULACRA_ACCESS_KEYS
assets.  CNAME → CloudFront (ACM, OAC) → private S3 simulacra-americana-assets
private S3 simulacra-americana-data: cache/, seed/, backups/
```

Everything on the AWS side is Terraform in `infra/`, with state in
`s3://simulacra-americana-tfstate`. DNS is at Vercel: `infra/vercel-dns.sh`
lists every record. Nothing here touches the Partyhat stacks. The only shared
object is the account's GitHub OIDC provider, which this stack reads but
doesn't manage.

## Why one task

Several things assume a single process:
- Run state is an in-process `Map`.
- The per-IP rate limits are counted in process.
- The worker lock (`sessions/intake.lock`) is a PID file, and PIDs aren't
  unique across containers.
- Each process runs one worker.

Two tasks would run two workers on the same EFS queue. So the service runs
`desiredCount 1` with `minimumHealthyPercent 0` and `maximumPercent 100`:
the old task stops before the new one starts. That gives a few seconds of
503s per deploy. The deployment circuit breaker rolls back a revision that
never becomes healthy. Don't scale this service out until the lock and run
state move off the process (to DynamoDB conditional writes, or `flock` on
EFS).

## State on EFS

The harness derives every path from its own location. `intake.py` also writes
`ROOT/serve/bundles` whatever `SIMULACRA_BUNDLES` says. So the image has no
state of its own. Instead, `/app/{runs,sessions,whatifs,configs}` and
`/app/serve/bundles` are symlinks onto the EFS mount at `/state`, and the
census cache is at `/state/cache` (`SIMHARNESS_CACHE`).

Production diverges from git as soon as the worker models anything: it
republishes bundles and edits `configs/live-<year>.json`. EFS is the record
from then on, backed up daily by AWS Backup (35 days). A code deploy never
overwrites state. To bring a git change to configs or whatifs into
production, copy it onto EFS on purpose.

## Stand-up (once)

Steps marked (production) change production. Review the plan or dry-run output before running them.

1. `infra/bootstrap.sh` creates the state bucket.
2. `cd infra && terraform init && terraform plan`.
3. (production) Certificates first: `terraform apply -target=aws_acm_certificate.api -target=aws_acm_certificate.assets -target=aws_ecr_repository.api`.
4. (production) DNS for the certificates: `infra/vercel-dns.sh certs`, then
   `--apply`. This adds the `amazon.com` CAA record (without it ACM never
   issues; the zone allows only pki.goog, sectigo and letsencrypt) and the two
   validation CNAMEs.
5. The first image: build and push `linux/arm64` to
   `<ecr>/simulacra-api:<sha>`, either locally (`docker buildx build
   --platform linux/arm64 --push`) or from the workflow's build step.
6. Put the secret value, which never goes through Terraform:
   `aws secretsmanager put-secret-value --secret-id simulacra/prod --secret-string '{"ANTHROPIC_API_KEY":"…","SIMULACRA_ACCESS_KEYS":"{}"}'`.
   Both fields must exist or the task can't start; `"{}"` means no keys yet,
   so ledger lines carry no key names. Visitors can still queue text, within
   the dollar caps (see "Access keys").
   Terraform creates the empty secret in step 7. If you want the value in
   place before the task first starts, run
   `terraform apply -target=aws_secretsmanager_secret.prod` first.
7. (production) `terraform apply -var image=<ecr>/simulacra-api:<sha>`. This waits for
   the certificates to issue, then creates everything else, including the
   bill-monthly items: ALB, EFS, CloudFront. Pass `-var image` on the very
   apply that FIRST creates `aws_ecs_task_definition.api`: the task def
   ignores later container changes, so a revision created with the
   placeholder image stays a placeholder. If that happens, roll a real
   revision with `Deploy API` (as with this stack: revision 1 was busybox, and
   revision 2 was rendered from the template and rolled by hand).
8. Seed state:
   - `scripts/sync-data.sh upload-cache` (270 objects, 15 MB).
   - `scripts/sync-data.sh upload-seed`.
   - `scripts/sync-data.sh seed`. It refuses if the volume is already seeded.

   The service's task exits with "not seeded" until this has run. ECS keeps
   retrying, so seed right after step 7.
9. Assets: `python3 scripts/mirror-portraits.py --out ../simulacra-assets`,
   then `scripts/publish-assets.sh`.
10. (production) DNS for the endpoints: `infra/vercel-dns.sh endpoints`, then `--apply`.
11. Confirm the SNS subscription email to cam@partyhat.ai. Until it's
    confirmed, alarms reach nobody.
12. Free reproducibility check on the server: a one-off task running
    `python -m simharness.run dryrun --year 1920` should plan without errors.
    New run ids mean the cache bytes differ from the laptop's.

## CI setup

1. Create `partyhat-ai/synthetic-voters-toy` and push.
2. The deploy role trusts exactly one `sub`, `var.github_oidc_sub`: this
   repo's main branch. For this org the claim carries numeric ids, so it is
   `repo:<owner>@<owner-id>/<repo>@<repo-id>:ref:refs/heads/main`;
   the documented `repo:owner/name:...` silently never matches. The prefix
   comes from `gh api repos/partyhat-ai/synthetic-voters-toy/actions/oidc/customization/sub`.
   The variable refuses a wildcard. A workflow on any other branch, a tag, a
   pull request or an environment gets a different `sub` and can't assume
   the role.
3. Set the repo variables from Terraform's outputs:
   ```
   gh variable set AWS_DEPLOY_ROLE_ARN -b "$(terraform -chdir=infra output -raw deploy_role_arn)"
   gh variable set TASKDEF_VARS -b "$(terraform -chdir=infra output -json taskdef_vars)"
   ```
4. A `workflow_dispatch` workflow can only be dispatched once its file is on
   the default branch.
5. Merges are squash-only (repo settings: merge commits and rebase merges
   off). Branch protection and rulesets need GitHub Team or Pro for a private
   repo, and this org is on the free plan, so nothing yet stops a direct push
   to main or a merge with CI red. The deploy gate below holds regardless:
   only a main SHA with a green CI run ships.

## Deploying

**API** (manual only; a merge never ships):
```
gh workflow run "Deploy API" -R partyhat-ai/synthetic-voters-toy --ref main -f confirm=DEPLOY
```
The workflow:
- refuses any ref but main, and any SHA without a successful CI push run
  (`ci.yml`) for that exact commit;
- renders the task definition from `infra/taskdef.json.tftpl` and fails if
  any variable, required env var or secret is missing;
- builds on an ARM runner and tags the image with the full commit SHA;
- registers the revision, updates the service and waits until it's stable;
- fails if the circuit breaker rolled back;
- checks through the load balancer: `/healthz` returns 200, and
  `/api/simulacra/elections/1920` is `simulated: true` with slices.

To change an env var or secret, edit the template; that is the only place
it's defined.

**Web:** the Vercel project is `simulacra-americana` in scope
`camerons-projects-2a650f0d`, deployed from the CLI (`vercel deploy`, then
`vercel promote <url>`). `vercel.json` holds the build, the SPA fallback and
the same-origin rewrite to `api.`. `PUBLIC_ASSET_BASE` is a project env var
(production and preview). `www.` redirects 308 to the apex as a domain
setting (`vercel api /v9/projects/simulacra-americana/domains/www.simulacraamericana.com -X PATCH`).
Once the repo is connected to Vercel's Git integration, Vercel builds a preview from every push. Promoting to production is
manual (`vercel promote <url>`) and needs the owner's sign-off. After a promotion,
check that the site loads, a year opens through the rewrite, and the robot
loads from `assets.`.

## Rolling back

- **API:** run `aws ecs update-service --cluster simulacra --service simulacra-api --task-definition simulacra-api:<previous>`.
  Every revision was rendered from the full template, so an older revision
  still carries its env and secrets. This is unlike the auth server's
  derive-from-running deploys. An image's revision can be redeployed as long
  as ECR keeps the image (the last 30).
- **Web:** `vercel rollback`, or "Instant Rollback" to a previous production
  deployment in the dashboard.
- **State (EFS):**
  1. In AWS Backup, open vault `simulacra-state` and restore a recovery point
     to a new directory on the same filesystem.
  2. Stop the service (`desired-count 0`) and swap the directories.
  3. Start the service again.

  An EFS restore puts the files in `aws-backup-restore_<ts>/` at the
  filesystem root, outside the access point. Move them with a one-off task
  that mounts the root.
- **Bundles only:** the repo's committed `serve/bundles` and the tarballs in
  `s3://simulacra-americana-data/backups/<date>/` are the fallbacks. Copy the
  year's `<year>.json` onto `/state/bundles`. The router reloads it by mtime
  without a restart.

## Assets

Edit or add assets in the assets folder outside the repo, then run
`scripts/publish-assets.sh`, which uploads them and invalidates `/*`.

The robot files are copied, never moved, from the shared Partyhat bucket.
Only what the page loads is copied: `models/atlas-09-americana.glb` and
`models/atlas-09-americana-rerun/`.

The page versions assets with `?v=`, and CloudFront's cache key includes the
query string, so a new `?v=` takes effect immediately.

## Portraits and credits

`scripts/mirror-portraits.py` resolves each portrait through the Commons API
and writes `portraits/credits.json` with the author, licence and licence URL
taken from the API. 76 of the 77 are public domain. One
needs attribution: `roosevelt2`, CC BY 2.0, Leon Perskie. The About sources
must show that credit.

## Rotating the Anthropic key

1. Create a new key in the Anthropic console.
2. Replace the one field, keeping `SIMULACRA_ACCESS_KEYS`:
   ```
   cur=$(aws secretsmanager get-secret-value --secret-id simulacra/prod --query SecretString --output text)
   aws secretsmanager put-secret-value --secret-id simulacra/prod \
     --secret-string "$(jq -c --arg k "<new>" '.ANTHROPIC_API_KEY=$k' <<<"$cur")"
   ```
3. Force a new deployment so the task picks up the key:
   `aws ecs update-service --cluster simulacra --service simulacra-api --force-new-deployment`.
   This brings a few seconds of 503s, and it kills a running worker, whose
   what-if is retried.
4. Revoke the old key once the new task is healthy.
5. Move the console usage alert to the new key.

## Access keys

Reading is open: every year, every precomputed what-if and every combination
of them is free to serve. Only text the page doesn't recognise costs money
(compile, web research, staging, interviews). The API queues it for every
visitor, with or without an access key; a key (`Authorization: Bearer <key>`)
only puts its name on that text's lines in the spend ledger.

Keys live in the secret's `SIMULACRA_ACCESS_KEYS` field: a JSON object, as a
string, of name → key. Names are lowercase (`[a-z0-9_-]`, up to 40); keys
are 24–128 characters of `[A-Za-z0-9_-]`. The name is what the spend ledger
records. To add one:
```
key=$(openssl rand -base64 36 | tr '+/' '-_' | tr -d '=')
cur=$(aws secretsmanager get-secret-value --secret-id simulacra/prod --query SecretString --output text)
aws secretsmanager put-secret-value --secret-id simulacra/prod --secret-string "$(
  jq -c --arg name "<name>" --arg key "$key" \
    '.SIMULACRA_ACCESS_KEYS = ((.SIMULACRA_ACCESS_KEYS // "{}" | fromjson) + {($name): $key} | tojson)' <<<"$cur")"
aws ecs update-service --cluster simulacra --service simulacra-api --force-new-deployment
echo "https://simulacraamericana.com/#key=$key"
```
The link sets the key for that browser tab (the page keeps it in
`sessionStorage` and drops it from the address bar; a fragment never reaches
a server log). To revoke a key, delete its name the same way and redeploy.

## Spend

**Two dollar caps bound the intake, counted across every visitor together:**
`SIMULACRA_DAILY_USD` per UTC day (20 in the task definition) and
`SIMULACRA_MONTHLY_USD` per UTC calendar month (200). The worker records each
stage in `/state/sessions/spend.jsonl` (priced before it is sent and recorded
after, with the access key's name when the request carried one; every line
counts toward the caps, keyed or not).

- **Before queuing** (`serve/guard.ts`, `checkCaps`): once today's or this
  month's recorded spend reaches its cap, POST /runs queues nothing and the
  run answers at once with `unknownWhy` saying the budget is spent.
- **Before each text** (`simharness/intake.py`, `left`): the worker checks the
  same ledger. With nothing left, the text is settled as `over-cap` in
  `queue-done.jsonl` and the waiting page is told why.
- **During a text** (`intake.Budget`): the text runs with what is left as its
  ceiling and stops at the first stage that reaches it. A stage is priced when
  it finishes, so a cap can be passed by at most the one stage that crosses
  it (at most about $2, the cost of one text's interviews).

A text that fails is retried once. After two failures it is settled as
`gave-up` and copied to `/state/sessions/queue-dead.jsonl`, so a text that
always fails is billed at most twice and never holds up the texts behind it.

To change a cap, edit its value in `infra/taskdef.json.tftpl` and deploy.

The research agent (`simharness/agent.py`) models typed what-ifs in production:
the task definition sets `SIMULACRA_AGENT=1`. When it publishes, the review agent
(`simharness/review.py`, read-only) reviews the built bundle first. Both spend
under the same caps and `Budget`; their model turns are recorded in the ledger
as stages `agent` and `review`. The task definition also sets
`SIMULACRA_AGENT_PUBLISH=ask`, so **nothing the agent builds goes live until a
person approves it** (next section). Traces are in `/state/sessions/traces/`.
Setting `SIMULACRA_ENCODER_URL` (not set in the task definition) adds a content
screen before an opt-in `gate` publish: the bundle's new visitor-facing text, the
reader's words in its keywords included, is sent to that Safety Encoder endpoint.
A flagged text or a failed screen holds the bundle in `pending-publish/`.
See `simharness/screen.py` for the request it sends and the other variables.
A model call that still fails after the client's retries ends the text with status
`error` in its trace. The queue then retries it like any other stop.

The per-IP limits (`serve/simulacra.ts`, `DEFAULT_LIMITS`): 1,200
requests per 10 minutes, 120 runs per 10 minutes, and 10 queued texts an
hour; past the last, POST /runs answers 429. The rate limits read the
visitor's address from `X-Forwarded-For` two proxies deep (`TRUST_PROXY_HOPS`:
Vercel, then the ALB). A request sent to the ALB directly can forge that
header, so the per-IP limits can be dodged; the dollar caps can't, since they
count every visitor together. To stop the spending at once,
remove or revoke the Anthropic key, or stop the service
(`aws ecs update-service --cluster simulacra --service simulacra-api --desired-count 0`).

Session logs (`requests.jsonl` and the queue files) keep 7 days of lines
(`SIMULACRA_RETAIN_DAYS`), pruned at start and hourly while no worker runs.
`spend.jsonl` keeps every line, but drops a line's `note` (the visitor's
words) after the same 7 days. The worker's `intake.log` is emptied past 20 MB (CloudWatch keeps its
copy). To read them, run a one-off task, or download the latest AWS Backup
recovery point.

AWS can't see Anthropic spend. Set a usage alert on the production key in the
Anthropic console.

## Approving what the agent built

Every bundle the research agent builds waits in
`/state/sessions/pending-publish/<trace>.json` with its checks, the what-ifs it
would put live (`adds`) and the review agent's verdict and findings. The
visitor who typed the text is told it goes live once it has been reviewed. The
precomputed what-ifs and every year already served are unaffected.

An operator approves or rejects with `scripts/held.sh`, which runs
`python -m simharness.run <held|trace|approve|reject>` as a one-off ECS task of
the `simulacra-api` task definition (the deployed code, the same EFS state)
and prints its output from CloudWatch:

```
export AWS_ACCOUNT_ID=<account>            # the script checks the caller is in it
scripts/held.sh list                       # what is held: reason, adds, checks, the review's findings
scripts/held.sh trace <trace>              # both agents' steps, refusals and dollars for one text
scripts/held.sh approve <trace>            # checks again against what is served now; live if they pass
scripts/held.sh approve <trace> --force    # live even if a check fails now (say why in the commit log or DISCLOSURES)
scripts/held.sh reject <trace> "<why>"     # dropped; its what-if leaves configs/live-<year>.json
```

- **Authentication is AWS IAM.** The caller needs `ecs:RunTask` on the
  `simulacra-api` task definition, `iam:PassRole` on its execution and task
  roles, and `logs:GetLogEvents` on `/ecs/simulacra` (what `scripts/sync-data.sh`
  needs, plus reading the log). The router has no approval endpoint, ECS Exec
  stays off, and no agent has a tool that approves: `approve` is a tier no
  agent holds (`agent.TIER_OF`, `Agent.outside_tier`). approve and reject record
  the caller's ARN in the trace.
- **Approve re-runs the checks** against what is served at that moment. One of
  them, `adds-only-this-what-if`, fails when the bundle would also put live a
  what-if registered by an earlier text that is still held. Work oldest first
  (`list` is in that order): once the older one is approved, the newer one adds
  only its own what-if and passes. If the older one is rejected instead, the
  newer bundle still carries it; reject the newer one too (`--force` would put
  the rejected what-if live). The newer what-if's spec stays in `whatifs/`, so
  the next text the compiler matches to it is rebuilt without the rejected one
  and held again. (The same words typed again are not re-modelled for 7 days:
  the queue has settled them.)
- **Reject** moves the record to `pending-publish/rejected/` and takes the
  what-if out of the year's config, so no later bundle carries it. Its spec
  stays in `whatifs/`; a later text that matches it is held for approval again.
- The router reloads the served bundle by mtime, so an approval takes effect
  without a restart. The serve is a copy then a rename, so the router never
  reads half a file.
- Each one-off task takes about a minute to start on Fargate. It runs only the
  Python command; the service keeps serving and its worker keeps running.

The deploy workflow refuses a task definition without `SIMULACRA_AGENT=1` and
`SIMULACRA_AGENT_PUBLISH=ask`, and a test (`tests/test_review.py`) checks the
template. To let bundles go live without a person (`gate`: live when the checks
pass and the review reported no concerns), change both on purpose. Without
`SIMULACRA_AGENT=1` the worker runs the fixed intake stages, which publish
without holding; the deploy refuses that too.

## Census data

The NHGIS/IPUMS extracts and the derived `population/*_nhgis.csv` files are
not for redistribution. They live only in `s3://simulacra-americana-data/cache/`
(the derived part, everything except `*/raw/`) and on EFS. They are never in
git, an image, Vercel or the assets bucket.

The 1920 inputs in `data/1920/` are different: they are transcribed from the census
volumes (public domain) or come from CC0 datasets, plus one CC BY-SA returns file, and are
committed so the 1920 results can be rerun from the repo (`data/1920/PROVENANCE.md`).

To re-sync after rebuilding the cache on a laptop, run
`scripts/sync-data.sh upload-cache`, then `scripts/sync-data.sh cache`. Run
ids hash the cache manifest, so a changed cache means new run ids.

## Alarms

All alarms go to SNS `simulacra-alarms`, which emails cam@partyhat.ai:
- no healthy target for 3 minutes;
- more than 5 target 5xx in 5 minutes;
- more than 10 ELB 5xx in 5 minutes;
- any worker STOP, refusal or traceback (the entrypoint echoes worker lines
  to the log with a `[worker]` prefix);
- the AWS Budget forecast passing 80%, and actual spend passing 100% of $150
  a month. The budget filters on the `project` cost-allocation tag. AWS can
  take up to 24 hours to see a new tag, so activating it may fail on the
  first apply; re-apply the next day.

## Cost estimate (us-east-1, October 2026 list prices)

| Item | Basis | ~/month |
|---|---|---|
| ALB | $16.43 base plus about 1 LCU | $22 |
| Fargate | 1 vCPU, 4 GB, ARM, 24/7 | $34 |
| Public IPv4 | Task plus 2 ALB addresses at $3.65 each | $11 |
| EFS (elastic) | About 1–2 GB, growing 5–7 MB per new what-if, plus I/O | $1–3 |
| AWS Backup | EFS warm storage | <$1 |
| CloudFront | About 19 MB per first-time visitor; inside the 1 TB/month free tier up to about 50k visitors | $0 |
| S3, ECR, logs, alarms, Secrets Manager | | $3–5 |
| **AWS total** | | **≈ $75–80** |
| Vercel | Hobby is $0, but its terms exclude commercial use; Pro is $20 per member | $0–20 |
| Anthropic | $0.74–$1.91 per new typed what-if, from any visitor, plus the review agent (Sonnet 5.5, low effort, at most $0.40; about $0.02–0.10 estimated). Repeats and precomputed combinations are free | At most $200, by the monthly cap ($20 a day) |

The Anthropic line dominates. The daily and monthly caps (Spend, above) bound it.
