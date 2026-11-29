# simulacra-americana: source and docs, part 3 of 18

Generated from commit `49025b171192` (2026-11-28) of github.com/partyhat-ai/simulacra-americana by `scripts/llms_digest.py`, which `.github/workflows/llms-digest.yml` reruns on every push to `main`, so this text matches the code at that commit.
Files `docs/DEPLOY.md` to `requirements.lock`. Lines are numbered as in the repository.

## `docs/DEPLOY.md`

```markdown
    1| # Deploying Simulacra Americana
    2| 
    3| https://simulacraamericana.com. The page is a static SvelteKit build on
    4| Vercel. The simulation API runs on AWS ECS Fargate at
    5| api.simulacraamericana.com, which the page reaches through a same-origin
    6| Vercel rewrite of `/api/simulacra/*`. The robot assets and portraits come
    7| from CloudFront at assets.simulacraamericana.com. The census-derived data
    8| stays in a private S3 bucket and on EFS. one AWS account (set as `aws_account_id`), us-east-1.
    9| 
   10| ```
   11| simulacraamericana.com, www (Vercel DNS)
   12|   └─ Vercel project: static build on Vercel's CDN
   13|        └─ rewrite /api/simulacra/:path* → https://api.simulacraamericana.com/api/simulacra/:path*
   14| api.     CNAME → ALB (ACM) → ECS service simulacra-api (1 task, ARM64; Node + Python worker)
   15|                               EFS /state: bundles, sessions, runs, whatifs, configs, cache
   16|                               Secrets Manager simulacra/prod: ANTHROPIC_API_KEY, SIMULACRA_ACCESS_KEYS
   17| assets.  CNAME → CloudFront (ACM, OAC) → private S3 simulacra-americana-assets
   18| private S3 simulacra-americana-data: cache/, seed/, backups/
   19| ```
   20| 
   21| Everything on the AWS side is Terraform in `infra/`, with state in
   22| `s3://simulacra-americana-tfstate`. DNS is at Vercel: `infra/vercel-dns.sh`
   23| lists every record. Nothing here touches the Partyhat stacks. The only shared
   24| object is the account's GitHub OIDC provider, which this stack reads but
   25| doesn't manage.
   26| 
   27| ## Why one task
   28| 
   29| Several things assume a single process:
   30| - Run state is an in-process `Map`.
   31| - The per-IP rate limits are counted in process.
   32| - The worker lock (`sessions/intake.lock`) is a PID file, and PIDs aren't
   33|   unique across containers.
   34| - Each process runs one worker.
   35| 
   36| Two tasks would run two workers on the same EFS queue. So the service runs
   37| `desiredCount 1` with `minimumHealthyPercent 0` and `maximumPercent 100`:
   38| the old task stops before the new one starts. That gives a few seconds of
   39| 503s per deploy. The deployment circuit breaker rolls back a revision that
   40| never becomes healthy. Don't scale this service out until the lock and run
   41| state move off the process (to DynamoDB conditional writes, or `flock` on
   42| EFS).
   43| 
   44| ## State on EFS
   45| 
   46| The harness derives every path from its own location. `intake.py` also writes
   47| `ROOT/serve/bundles` whatever `SIMULACRA_BUNDLES` says. So the image has no
   48| state of its own. Instead, `/app/{runs,sessions,whatifs,configs}` and
   49| `/app/serve/bundles` are symlinks onto the EFS mount at `/state`, and the
   50| census cache is at `/state/cache` (`SIMHARNESS_CACHE`).
   51| 
   52| Production diverges from git as soon as the worker models anything: it
   53| republishes bundles and edits `configs/live-<year>.json`. EFS is the record
   54| from then on, backed up daily by AWS Backup (35 days). A code deploy never
   55| overwrites state. To bring a git change to configs or whatifs into
   56| production, copy it onto EFS on purpose.
   57| 
   58| ## Stand-up (once)
   59| 
   60| Steps marked (production) change production. Review the plan or dry-run output before running them.
   61| 
   62| 1. `infra/bootstrap.sh` creates the state bucket.
   63| 2. `cd infra && terraform init && terraform plan`.
   64| 3. (production) Certificates first: `terraform apply -target=aws_acm_certificate.api -target=aws_acm_certificate.assets -target=aws_ecr_repository.api`.
   65| 4. (production) DNS for the certificates: `infra/vercel-dns.sh certs`, then
   66|    `--apply`. This adds the `amazon.com` CAA record (without it ACM never
   67|    issues; the zone allows only pki.goog, sectigo and letsencrypt) and the two
   68|    validation CNAMEs.
   69| 5. The first image: build and push `linux/arm64` to
   70|    `<ecr>/simulacra-api:<sha>`, either locally (`docker buildx build
   71|    --platform linux/arm64 --push`) or from the workflow's build step.
   72| 6. Put the secret value, which never goes through Terraform:
   73|    `aws secretsmanager put-secret-value --secret-id simulacra/prod --secret-string '{"ANTHROPIC_API_KEY":"…","SIMULACRA_ACCESS_KEYS":"{}"}'`.
   74|    Both fields must exist or the task can't start; `"{}"` means no keys yet,
   75|    so ledger lines carry no key names. Visitors can still queue text, within
   76|    the dollar caps (see "Access keys").
   77|    Terraform creates the empty secret in step 7. If you want the value in
   78|    place before the task first starts, run
   79|    `terraform apply -target=aws_secretsmanager_secret.prod` first.
   80| 7. (production) `terraform apply -var image=<ecr>/simulacra-api:<sha>`. This waits for
   81|    the certificates to issue, then creates everything else, including the
   82|    bill-monthly items: ALB, EFS, CloudFront. Pass `-var image` on the very
   83|    apply that FIRST creates `aws_ecs_task_definition.api`: the task def
   84|    ignores later container changes, so a revision created with the
   85|    placeholder image stays a placeholder. If that happens, roll a real
   86|    revision with `Deploy API` (as with this stack: revision 1 was busybox, and
   87|    revision 2 was rendered from the template and rolled by hand).
   88| 8. Seed state:
   89|    - `scripts/sync-data.sh upload-cache` (270 objects, 15 MB).
   90|    - `scripts/sync-data.sh upload-seed`.
   91|    - `scripts/sync-data.sh seed`. It refuses if the volume is already seeded.
   92| 
   93|    The service's task exits with "not seeded" until this has run. ECS keeps
   94|    retrying, so seed right after step 7.
   95| 9. Assets: `python3 scripts/mirror-portraits.py --out ../simulacra-assets`,
   96|    then `scripts/publish-assets.sh`.
   97| 10. (production) DNS for the endpoints: `infra/vercel-dns.sh endpoints`, then `--apply`.
   98| 11. Confirm the SNS subscription email to cam@partyhat.ai. Until it's
   99|     confirmed, alarms reach nobody.
  100| 12. Free reproducibility check on the server: a one-off task running
  101|     `python -m simharness.run dryrun --year 1920` should plan without errors.
  102|     New run ids mean the cache bytes differ from the laptop's.
  103| 
  104| ## CI setup
  105| 
  106| 1. Create `partyhat-ai/synthetic-voters-toy` and push.
  107| 2. The deploy role trusts exactly one `sub`, `var.github_oidc_sub`: this
  108|    repo's main branch. For this org the claim carries numeric ids, so it is
  109|    `repo:<owner>@<owner-id>/<repo>@<repo-id>:ref:refs/heads/main`;
  110|    the documented `repo:owner/name:...` silently never matches. The prefix
  111|    comes from `gh api repos/partyhat-ai/synthetic-voters-toy/actions/oidc/customization/sub`.
  112|    The variable refuses a wildcard. A workflow on any other branch, a tag, a
  113|    pull request or an environment gets a different `sub` and can't assume
  114|    the role.
  115| 3. Set the repo variables from Terraform's outputs:
  116|    ```
  117|    gh variable set AWS_DEPLOY_ROLE_ARN -b "$(terraform -chdir=infra output -raw deploy_role_arn)"
  118|    gh variable set TASKDEF_VARS -b "$(terraform -chdir=infra output -json taskdef_vars)"
  119|    ```
  120| 4. A `workflow_dispatch` workflow can only be dispatched once its file is on
  121|    the default branch.
  122| 5. Merges are squash-only (repo settings: merge commits and rebase merges
  123|    off). Branch protection and rulesets need GitHub Team or Pro for a private
  124|    repo, and this org is on the free plan, so nothing yet stops a direct push
  125|    to main or a merge with CI red. The deploy gate below holds regardless:
  126|    only a main SHA with a green CI run ships.
  127| 
  128| ## Deploying
  129| 
  130| **API** (manual only; a merge never ships):
  131| ```
  132| gh workflow run "Deploy API" -R partyhat-ai/synthetic-voters-toy --ref main -f confirm=DEPLOY
  133| ```
  134| The workflow:
  135| - refuses any ref but main, and any SHA without a successful CI push run
  136|   (`ci.yml`) for that exact commit;
  137| - renders the task definition from `infra/taskdef.json.tftpl` and fails if
  138|   any variable, required env var or secret is missing;
  139| - builds on an ARM runner and tags the image with the full commit SHA;
  140| - registers the revision, updates the service and waits until it's stable;
  141| - fails if the circuit breaker rolled back;
  142| - checks through the load balancer: `/healthz` returns 200, and
  143|   `/api/simulacra/elections/1920` is `simulated: true` with slices.
  144| 
  145| To change an env var or secret, edit the template; that is the only place
  146| it's defined.
  147| 
  148| **Web:** the Vercel project is `simulacra-americana` in scope
  149| `camerons-projects-2a650f0d`, deployed from the CLI (`vercel deploy`, then
  150| `vercel promote <url>`). `vercel.json` holds the build, the SPA fallback and
  151| the same-origin rewrite to `api.`. `PUBLIC_ASSET_BASE` is a project env var
  152| (production and preview). `www.` redirects 308 to the apex as a domain
  153| setting (`vercel api /v9/projects/simulacra-americana/domains/www.simulacraamericana.com -X PATCH`).
  154| Once the repo is connected to Vercel's Git integration, Vercel builds a preview from every push. Promoting to production is
  155| manual (`vercel promote <url>`) and needs the owner's sign-off. After a promotion,
  156| check that the site loads, a year opens through the rewrite, and the robot
  157| loads from `assets.`.
  158| 
  159| ## Rolling back
  160| 
  161| - **API:** run `aws ecs update-service --cluster simulacra --service simulacra-api --task-definition simulacra-api:<previous>`.
  162|   Every revision was rendered from the full template, so an older revision
  163|   still carries its env and secrets. This is unlike the auth server's
  164|   derive-from-running deploys. An image's revision can be redeployed as long
  165|   as ECR keeps the image (the last 30).
  166| - **Web:** `vercel rollback`, or "Instant Rollback" to a previous production
  167|   deployment in the dashboard.
  168| - **State (EFS):**
  169|   1. In AWS Backup, open vault `simulacra-state` and restore a recovery point
  170|      to a new directory on the same filesystem.
  171|   2. Stop the service (`desired-count 0`) and swap the directories.
  172|   3. Start the service again.
  173| 
  174|   An EFS restore puts the files in `aws-backup-restore_<ts>/` at the
  175|   filesystem root, outside the access point. Move them with a one-off task
  176|   that mounts the root.
  177| - **Bundles only:** the repo's committed `serve/bundles` and the tarballs in
  178|   `s3://simulacra-americana-data/backups/<date>/` are the fallbacks. Copy the
  179|   year's `<year>.json` onto `/state/bundles`. The router reloads it by mtime
  180|   without a restart.
  181| 
  182| ## Assets
  183| 
  184| Edit or add assets in the assets folder outside the repo, then run
  185| `scripts/publish-assets.sh`, which uploads them and invalidates `/*`.
  186| 
  187| The robot files are copied, never moved, from the shared Partyhat bucket.
  188| Only what the page loads is copied: `models/atlas-09-americana.glb` and
  189| `models/atlas-09-americana-rerun/`.
  190| 
  191| The page versions assets with `?v=`, and CloudFront's cache key includes the
  192| query string, so a new `?v=` takes effect immediately.
  193| 
  194| ## Portraits and credits
  195| 
  196| `scripts/mirror-portraits.py` resolves each portrait through the Commons API
  197| and writes `portraits/credits.json` with the author, licence and licence URL
  198| taken from the API. 76 of the 77 are public domain. One
  199| needs attribution: `roosevelt2`, CC BY 2.0, Leon Perskie. The About sources
  200| must show that credit.
  201| 
  202| ## Rotating the Anthropic key
  203| 
  204| 1. Create a new key in the Anthropic console.
  205| 2. Replace the one field, keeping `SIMULACRA_ACCESS_KEYS`:
  206|    ```
  207|    cur=$(aws secretsmanager get-secret-value --secret-id simulacra/prod --query SecretString --output text)
  208|    aws secretsmanager put-secret-value --secret-id simulacra/prod \
  209|      --secret-string "$(jq -c --arg k "<new>" '.ANTHROPIC_API_KEY=$k' <<<"$cur")"
  210|    ```
  211| 3. Force a new deployment so the task picks up the key:
  212|    `aws ecs update-service --cluster simulacra --service simulacra-api --force-new-deployment`.
  213|    This brings a few seconds of 503s, and it kills a running worker, whose
  214|    what-if is retried.
  215| 4. Revoke the old key once the new task is healthy.
  216| 5. Move the console usage alert to the new key.
  217| 
  218| ## Access keys
  219| 
  220| Reading is open: every year, every precomputed what-if and every combination
  221| of them is free to serve. Only text the page doesn't recognise costs money
  222| (compile, web research, staging, interviews). The API queues it for every
  223| visitor, with or without an access key; a key (`Authorization: Bearer <key>`)
  224| only puts its name on that text's lines in the spend ledger.
  225| 
  226| Keys live in the secret's `SIMULACRA_ACCESS_KEYS` field: a JSON object, as a
  227| string, of name → key. Names are lowercase (`[a-z0-9_-]`, up to 40); keys
  228| are 24–128 characters of `[A-Za-z0-9_-]`. The name is what the spend ledger
  229| records. To add one:
  230| ```
  231| key=$(openssl rand -base64 36 | tr '+/' '-_' | tr -d '=')
  232| cur=$(aws secretsmanager get-secret-value --secret-id simulacra/prod --query SecretString --output text)
  233| aws secretsmanager put-secret-value --secret-id simulacra/prod --secret-string "$(
  234|   jq -c --arg name "<name>" --arg key "$key" \
  235|     '.SIMULACRA_ACCESS_KEYS = ((.SIMULACRA_ACCESS_KEYS // "{}" | fromjson) + {($name): $key} | tojson)' <<<"$cur")"
  236| aws ecs update-service --cluster simulacra --service simulacra-api --force-new-deployment
  237| echo "https://simulacraamericana.com/#key=$key"
  238| ```
  239| The link sets the key for that browser tab (the page keeps it in
  240| `sessionStorage` and drops it from the address bar; a fragment never reaches
  241| a server log). To revoke a key, delete its name the same way and redeploy.
  242| 
  243| ## Spend
  244| 
  245| **Two dollar caps bound the intake, counted across every visitor together:**
  246| `SIMULACRA_DAILY_USD` per UTC day (20 in the task definition) and
  247| `SIMULACRA_MONTHLY_USD` per UTC calendar month (200). The worker records each
  248| stage in `/state/sessions/spend.jsonl` (priced before it is sent and recorded
  249| after, with the access key's name when the request carried one; every line
  250| counts toward the caps, keyed or not).
  251| 
  252| - **Before queuing** (`serve/guard.ts`, `checkCaps`): once today's or this
  253|   month's recorded spend reaches its cap, POST /runs queues nothing and the
  254|   run answers at once with `unknownWhy` saying the budget is spent.
  255| - **Before each text** (`simharness/intake.py`, `left`): the worker checks the
  256|   same ledger. With nothing left, the text is settled as `over-cap` in
  257|   `queue-done.jsonl` and the waiting page is told why.
  258| - **During a text** (`intake.Budget`): the text runs with what is left as its
  259|   ceiling and stops at the first stage that reaches it. A stage is priced when
  260|   it finishes, so a cap can be passed by at most the one stage that crosses
  261|   it (at most about $2, the cost of one text's interviews).
  262| 
  263| A text that fails is retried once. After two failures it is settled as
  264| `gave-up` and copied to `/state/sessions/queue-dead.jsonl`, so a text that
  265| always fails is billed at most twice and never holds up the texts behind it.
  266| 
  267| To change a cap, edit its value in `infra/taskdef.json.tftpl` and deploy.
  268| 
  269| The research agent (`simharness/agent.py`) models typed what-ifs in production:
  270| the task definition sets `SIMULACRA_AGENT=1`. When it publishes, the review agent
  271| (`simharness/review.py`, read-only) reviews the built bundle first. Both spend
  272| under the same caps and `Budget`; their model turns are recorded in the ledger
  273| as stages `agent` and `review`. The task definition also sets
  274| `SIMULACRA_AGENT_PUBLISH=ask`, so **nothing the agent builds goes live until a
  275| person approves it** (next section). Traces are in `/state/sessions/traces/`.
  276| Setting `SIMULACRA_ENCODER_URL` (not set in the task definition) adds a content
  277| screen before an opt-in `gate` publish: the bundle's new visitor-facing text, the
  278| reader's words in its keywords included, is sent to that Safety Encoder endpoint.
  279| A flagged text or a failed screen holds the bundle in `pending-publish/`.
  280| See `simharness/screen.py` for the request it sends and the other variables.
  281| A model call that still fails after the client's retries ends the text with status
  282| `error` in its trace. The queue then retries it like any other stop.
  283| 
  284| The per-IP limits (`serve/simulacra.ts`, `DEFAULT_LIMITS`): 1,200
  285| requests per 10 minutes, 120 runs per 10 minutes, and 10 queued texts an
  286| hour; past the last, POST /runs answers 429. The rate limits read the
  287| visitor's address from `X-Forwarded-For` two proxies deep (`TRUST_PROXY_HOPS`:
  288| Vercel, then the ALB). A request sent to the ALB directly can forge that
  289| header, so the per-IP limits can be dodged; the dollar caps can't, since they
  290| count every visitor together. To stop the spending at once,
  291| remove or revoke the Anthropic key, or stop the service
  292| (`aws ecs update-service --cluster simulacra --service simulacra-api --desired-count 0`).
  293| 
  294| Session logs (`requests.jsonl` and the queue files) keep 7 days of lines
  295| (`SIMULACRA_RETAIN_DAYS`), pruned at start and hourly while no worker runs.
  296| `spend.jsonl` keeps every line, but drops a line's `note` (the visitor's
  297| words) after the same 7 days. The worker's `intake.log` is emptied past 20 MB (CloudWatch keeps its
  298| copy). To read them, run a one-off task, or download the latest AWS Backup
  299| recovery point.
  300| 
  301| AWS can't see Anthropic spend. Set a usage alert on the production key in the
  302| Anthropic console.
  303| 
  304| ## Approving what the agent built
  305| 
  306| Every bundle the research agent builds waits in
  307| `/state/sessions/pending-publish/<trace>.json` with its checks, the what-ifs it
  308| would put live (`adds`) and the review agent's verdict and findings. The
  309| visitor who typed the text is told it goes live once it has been reviewed. The
  310| precomputed what-ifs and every year already served are unaffected.
  311| 
  312| An operator approves or rejects with `scripts/held.sh`, which runs
  313| `python -m simharness.run <held|trace|approve|reject>` as a one-off ECS task of
  314| the `simulacra-api` task definition (the deployed code, the same EFS state)
  315| and prints its output from CloudWatch:
  316| 
  317| ```
  318| export AWS_ACCOUNT_ID=<account>            # the script checks the caller is in it
  319| scripts/held.sh list                       # what is held: reason, adds, checks, the review's findings
  320| scripts/held.sh trace <trace>              # both agents' steps, refusals and dollars for one text
  321| scripts/held.sh approve <trace>            # checks again against what is served now; live if they pass
  322| scripts/held.sh approve <trace> --force    # live even if a check fails now (say why in the commit log or DISCLOSURES)
  323| scripts/held.sh reject <trace> "<why>"     # dropped; its what-if leaves configs/live-<year>.json
  324| ```
  325| 
  326| - **Authentication is AWS IAM.** The caller needs `ecs:RunTask` on the
  327|   `simulacra-api` task definition, `iam:PassRole` on its execution and task
  328|   roles, and `logs:GetLogEvents` on `/ecs/simulacra` (what `scripts/sync-data.sh`
  329|   needs, plus reading the log). The router has no approval endpoint, ECS Exec
  330|   stays off, and no agent has a tool that approves: `approve` is a tier no
  331|   agent holds (`agent.TIER_OF`, `Agent.outside_tier`). approve and reject record
  332|   the caller's ARN in the trace.
  333| - **Approve re-runs the checks** against what is served at that moment. One of
  334|   them, `adds-only-this-what-if`, fails when the bundle would also put live a
  335|   what-if registered by an earlier text that is still held. Work oldest first
  336|   (`list` is in that order): once the older one is approved, the newer one adds
  337|   only its own what-if and passes. If the older one is rejected instead, the
  338|   newer bundle still carries it; reject the newer one too (`--force` would put
  339|   the rejected what-if live). The newer what-if's spec stays in `whatifs/`, so
  340|   the next text the compiler matches to it is rebuilt without the rejected one
  341|   and held again. (The same words typed again are not re-modelled for 7 days:
  342|   the queue has settled them.)
  343| - **Reject** moves the record to `pending-publish/rejected/` and takes the
  344|   what-if out of the year's config, so no later bundle carries it. Its spec
  345|   stays in `whatifs/`; a later text that matches it is held for approval again.
  346| - The router reloads the served bundle by mtime, so an approval takes effect
  347|   without a restart. The serve is a copy then a rename, so the router never
  348|   reads half a file.
  349| - Each one-off task takes about a minute to start on Fargate. It runs only the
  350|   Python command; the service keeps serving and its worker keeps running.
  351| 
  352| The deploy workflow refuses a task definition without `SIMULACRA_AGENT=1` and
  353| `SIMULACRA_AGENT_PUBLISH=ask`, and a test (`tests/test_review.py`) checks the
  354| template. To let bundles go live without a person (`gate`: live when the checks
  355| pass and the review reported no concerns), change both on purpose. Without
  356| `SIMULACRA_AGENT=1` the worker runs the fixed intake stages, which publish
  357| without holding; the deploy refuses that too.
  358| 
  359| ## Census data
  360| 
  361| The NHGIS/IPUMS extracts and the derived `population/*_nhgis.csv` files are
  362| not for redistribution. They live only in `s3://simulacra-americana-data/cache/`
  363| (the derived part, everything except `*/raw/`) and on EFS. They are never in
  364| git, an image, Vercel or the assets bucket.
  365| 
  366| The 1920 inputs in `data/1920/` are different: they are transcribed from the census
  367| volumes (public domain) or come from CC0 datasets, plus one CC BY-SA returns file, and are
  368| committed so the 1920 results can be rerun from the repo (`data/1920/PROVENANCE.md`).
  369| 
  370| To re-sync after rebuilding the cache on a laptop, run
  371| `scripts/sync-data.sh upload-cache`, then `scripts/sync-data.sh cache`. Run
  372| ids hash the cache manifest, so a changed cache means new run ids.
  373| 
  374| ## Alarms
  375| 
  376| All alarms go to SNS `simulacra-alarms`, which emails cam@partyhat.ai:
  377| - no healthy target for 3 minutes;
  378| - more than 5 target 5xx in 5 minutes;
  379| - more than 10 ELB 5xx in 5 minutes;
  380| - any worker STOP, refusal or traceback (the entrypoint echoes worker lines
  381|   to the log with a `[worker]` prefix);
  382| - the AWS Budget forecast passing 80%, and actual spend passing 100% of $150
  383|   a month. The budget filters on the `project` cost-allocation tag. AWS can
  384|   take up to 24 hours to see a new tag, so activating it may fail on the
  385|   first apply; re-apply the next day.
  386| 
  387| ## Cost estimate (us-east-1, October 2026 list prices)
  388| 
  389| | Item | Basis | ~/month |
  390| |---|---|---|
  391| | ALB | $16.43 base plus about 1 LCU | $22 |
  392| | Fargate | 1 vCPU, 4 GB, ARM, 24/7 | $34 |
  393| | Public IPv4 | Task plus 2 ALB addresses at $3.65 each | $11 |
  394| | EFS (elastic) | About 1–2 GB, growing 5–7 MB per new what-if, plus I/O | $1–3 |
  395| | AWS Backup | EFS warm storage | <$1 |
  396| | CloudFront | About 19 MB per first-time visitor; inside the 1 TB/month free tier up to about 50k visitors | $0 |
  397| | S3, ECR, logs, alarms, Secrets Manager | | $3–5 |
  398| | **AWS total** | | **≈ $75–80** |
  399| | Vercel | Hobby is $0, but its terms exclude commercial use; Pro is $20 per member | $0–20 |
  400| | Anthropic | $0.74–$1.91 per new typed what-if, from any visitor, plus the review agent (Sonnet 5.5, low effort, at most $0.40; about $0.02–0.10 estimated). Repeats and precomputed combinations are free | At most $200, by the monthly cap ($20 a day) |
  401| 
  402| The Anthropic line dominates. The daily and monthly caps (Spend, above) bound it.
```

## `docs/harness/README.md`

```markdown
    1| # Simulacra Americana harness
    2| 
    3| This is the simulation behind `/api/simulacra`. Its code and data sit at the repo
    4| root (`simharness/`, `configs/`, `profiles/`, `whatifs/`, `extracts/`, `runs/`,
    5| `serve/`); this README lives in `docs/harness/`, and the method documents stay
    6| at the root.
    7| 
    8| - **The statistical backbone** decides the counts.
    9| - **LLM agents** supply the counterfactual response and the quotes.
   10| 
   11| Read [`METHOD.md`](../../METHOD.md) first. Then read [`EVAL.md`](../../EVAL.md) (the 1920 prototype's results, failures included).
   12| 
   13| **[`VALIDITY.md`](../../VALIDITY.md)** takes stock of what the harness can and can't claim: contamination by the language model's knowledge, leakage, historical bias, the held-out checks that exist and the ones that don't, and the next steps in order.
   14| 
   15| **[`DISCLOSURES.md`](../../DISCLOSURES.md)** is the running log of every known inaccuracy and honesty flag.
   16| Add to it the moment something is found.
   17| 
   18| Nothing here is imported by the page; the page reads bundles through the
   19| server. The bundle's shape is `simharness.serialize.Bundle`, with a shared
   20| example at `tests/fixtures/bundle.example.json`; the server's zod schema
   21| (`serve/bundle.ts`) parses the same file, and the page's side of the contract
   22| is `src/lib/simulacra/schemas.ts`.
   23| 
   24| ## Layout
   25| 
   26| | Path | What |
   27| |---|---|
   28| | `simharness/config.py` | Run config. A run's id hashes the config and the data manifest. |
   29| | `simharness/data.py` | Loaders for the cache (labels, census, franchise, corpus, platforms) |
   30| | `simharness/backbone.py` | Turnout and choice by cell, 400 posterior draws, exact calibration |
   31| | `simharness/whatifs.py` | The what-ifs: what each changes, its assumption, and the facts a counterfactual brief states |
   32| | `simharness/cohorts.py`, `agents.py` | Agent cohorts (merge rule) and invented people drawn from them |
   33| | `simharness/prompts.py` | The versioned prompts: blinded control, non-hypothetical counterfactual, probe, schemas |
   34| | `simharness/agentlayer.py` | Every model request for a run |
   35| | `simharness/llm.py` | Backends: `anthropic`, `anthropic-batch`, `transcript` |
   36| | `simharness/paired.py` | Paired differences, cohort bias, the shrinkage |
   37| | `simharness/quotes.py` | Quote selection and the stereotype audit |
   38| | `simharness/aggregate.py`, `serialize.py` | Draws → states, EV and ranges → the page's shape |
   39| | `simharness/evaluate.py`, `benchmarks.py` | The validation checks. Only these read held-out benchmarks. |
   40| | `simharness/scenario.py` | Any typed what-if → a spec of one of five kinds (franchise, population, issue, event, candidate) with generic mechanics |
   41| | `simharness/world.py` | The staging pass for a compiled what-if's world, and the audit of the interviews' reasoning (DISCLOSURES D33) |
   42| | `simharness/evidence.py` | Historical evidence: web-search research, grounded extraction, source tiers, agreement, blend, confidence tiers |
   43| | `simharness/intake.py` | Typed what-if intake: compile → research → register → run → `serve/bundles/`; the router's queue |
   44| | `simharness/agent.py` | The research agent: the same stages as tools a model chooses, behind a permission gate; replay and approval |
   45| | `simharness/review.py` | The review agent: a read-only tool-calling agent that reviews a built bundle before it is held or served |
   46| | `simharness/trace.py` | Step-level traces of the agent (`sessions/traces/`), their summaries and retention |
   47| | `simharness/agent_eval.py` | Golden tasks for the agent from the compiled what-ifs, scored field by field |
   48| | `simharness/profiles.py` | Loads one profile per election (names, blinded descriptors, label letters, ballot wording, sources): 1920 and 1924 in code, the other 58 from `profiles/<year>.json` |
   49| | `simharness/run.py` | The command line (`python3 -m simharness.run <stage>`) |
   50| | `simharness/pipeline.py` | The stages: backbone, plan, ask, analyze, verify, dryrun, evaluate (`Run`) |
   51| | `simharness/publish.py` | The publish stage: every what-if combination → the bundle |
   52| | `serve/simulacra.ts`, `serve/index.ts` | The Express router that serves the bundles, and the server that mounts it at `/api/simulacra` next to the static page |
   53| | `serve/bundles/<year>.json` | The bundles the server serves (`SIMULACRA_BUNDLES` overrides the folder) |
   54| | `extracts/` | IPUMS extract definitions: we ship definitions, never microdata |
   55| | `data/1920/` | The public 1920 inputs (census tables, returns, franchise, a held-out benchmark), so `SIMHARNESS_CACHE=data/1920` reruns the 1920 backbone and checks; licences and sources in its `PROVENANCE.md` |
   56| | `runs/<id>/` | Everything a run wrote: config, fit, requests, answers, analysis, validation, `published/1920.json`. The repo keeps only `config.json`, `analysis.json`, `validation.json` and `published/`; `fit.pkl`, `effects.pkl` and `agents/` are regenerable and stay local |
   57| | `runs/_cache/` | Identical-request answer cache (regenerable from `runs/*`; gitignored) |
   58| | `whatifs/<key>.json`, `whatifs/evidence/<key>.json` | Compiled what-ifs (exploratory) and every what-if's researched evidence; both hashed into run ids |
   59| | `sessions/` | Dev only, gitignored: typed requests, the unknown-text queue, intake outcomes, the spend ledger |
   60| | `scripts/harness/` | The cache build scripts (returns, franchise, population, corpus, NHGIS extracts) and `bundle_fixture.py` |
   61| | `scripts/harness/nhgis_common.py` | The NHGIS extract client and the population builders' shared helpers |
   62| | `scripts/harness/sessions-report.py` | What people typed, the share unmodelled, unknowns by kind, today's spend |
   63| 
   64| The raw data lives outside the repo, in `SIMHARNESS_CACHE`. It defaults to
   65| `~/research_notes/historical_election_sim_data/harness_cache`, and each folder
   66| there has a `PROVENANCE-*.md`.
   67| 
   68| Some sources can't be redistributed (IPUMS, NHGIS), so the cache stays
   69| outside the repo. Only aggregates reach `runs/`.
   70| 
   71| ## Run it
   72| 
   73| From the repo root (`pip install -e '.[test]'` once; add `'.[llm]'` for the paid stages):
   74| 
   75| ```sh
   76| python3 -m simharness.run backbone      # fit + unchanged-run reproduction
   77| python3 -m simharness.run plan          # agents and requests (no model calls)
   78| python3 -m simharness.run ask           # send requests (backend from the config)
   79| python3 -m simharness.run analyze       # paired effects, probes, bias, audit
   80| python3 -m simharness.run evaluate      # validation checks → validation.json
   81| python3 -m simharness.run publish       # every what-if combination → published/1920.json
   82| python3 -m pytest -q                    # fast unit checks (tests/)
   83| ```
   84| 
   85| Typed what-ifs and historical evidence (all paid stages priced first and recorded in
   86| `sessions/spend.jsonl`; see `simharness/intake.py`):
   87| 
   88| ```sh
   89| H=~/.venvs/simharness/bin/python
   90| $H -m simharness.run whatif --text "charlie chaplin ran as an independent" --config configs/live-1920.json
   91| $H -m simharness.run whatif --queue --config configs/live-1920.json     # what the page couldn't model
   92| $H -m simharness.run research --config configs/live-1920.json           # evidence for the config's what-ifs
   93| $H -m simharness.run research --key league --refresh | --reextract ...  # one what-if; search again, or re-read saved notes
   94| ```
   95| 
   96| How a typed what-if is modelled:
   97| 1. **Compile** (`research.compile_model`; Opus in the live configs): the words become a settled-fact change of one kind,
   98|    with who it reaches, a plausibility grade, keywords and research questions.
   99|    Nominee and party names are sent back and masked. A request that means an
  100|    existing what-if only adds keywords.
  101| 2. **Research** (`research.research_model`, Sonnet, + web search): scholarship, official statistics and
  102|    archives on the change itself, the same groups in the most similar
  103|    situations, and any named person's record before the context date.
  104| 3. **Extract** (`research.extract_model`; Opus in the live configs): findings grounded in the sources the
  105|    search returned. Each is graded by source tier × match, and signed for the
  106|    scenario (a situation the change undoes counts the other way).
  107| 4. **Stage** (`world.py`, when `research.world_model` is set): the year's
  108|    items the change makes false leave the counterfactual brief, in-world news
  109|    and a belief check are added, and the groups to interview are named.
  110| 5. **Interview**: the usual paired control/counterfactual briefs. A candidate
  111|    gets a third labelled ballot line (p4). Identical earlier requests are
  112|    reused, so only the new arm is paid for.
  113|    Answers that fail the belief check or the reasoning audit are left out, or
  114|    re-asked on `agents.escalate_model`.
  115| 6. **Evaluate**: the interviews against the record on votes and turnout
  116|    (corroborated, consistent, contradicted, untested). For exploratory
  117|    what-ifs, the evidence is also a precision-weighted prior on each cohort's
  118|    effect.
  119| 7. **Confidence**: high, medium, low or very low ("Extremely low
  120|    confidence"), with the reasons. The tier reaches the page as
  121|    `confidenceTier`, `confidenceFlags` and `confidenceReasons`, and as a
  122|    sentence in the summary.
  123| 
  124| ### The research and review agents
  125| 
  126| Two tool-calling agents work a typed what-if, each its own loop with its own
  127| system prompt, tools and permission tier, under one gate in code (`Agent.call`):
  128| 
  129| | Agent | Module | Tools | Tier | Model (default) |
  130| |---|---|---|---|---|
  131| | Research | `simharness/agent.py` | compile, research, stage, validate, register, use_existing, run_interviews, publish, finish | read, spend, write, publish | `research.compile_model` (Opus 5.5 in the live configs), up to 16 turns |
  132| | Review | `simharness/review.py` | read_result, read_spec, read_evidence, read_steps, recheck, report | read only | `Policy.review_model`, Sonnet 5.5 at low effort, up to 6 turns and $0.40 |
  133| 
  134| The research agent runs the same stages as intake, in an order a model chooses:
  135| it can compile again with a note when a reading is wrong, research again with
  136| sharper questions when the evidence is thin, take an existing what-if, or stop
  137| before any interview. When it calls `publish`, the review agent starts on the
  138| built bundle before anything is served or held. It reads the result beside what
  139| is served, the compiled change, the evidence, the research agent's steps and the
  140| checks, and reports a verdict (`no-concerns` or `concerns`) with findings
  141| (info, warn or block). The findings go with the held bundle to the person who
  142| approves it. The review can hold a bundle; it can't serve, approve, spend on a
  143| stage or change anything.
  144| 
  145| Why a review agent and not a second research agent: the step that needs judgment
  146| nobody has yet applied is between "bundle built" and "bundle live". The checks
  147| there (`bundle_checks`) are structural; whether the reading is the change the
  148| reader asked for, whether the evidence supports the swing, and whether the agent
  149| worked around refusals, are questions a reader of the whole record can answer,
  150| and the approver needs those answers in one place. Giving it only read tools
  151| keeps a second model from widening what the system can do.
  152| 
  153| The research agent is off unless asked for (the queue worker turns it on with
  154| `SIMULACRA_AGENT=1`, as production does).
  155| 
  156| ```sh
  157| $H -m simharness.run whatif --agent --text "..." --year 1920                 # held for approval (--publish ask, the default)
  158| $H -m simharness.run whatif --agent --publish gate --text "..." --year 1920  # opt-in: live if the checks pass and the review has no concerns
  159| $H -m simharness.run whatif --agent --dry-run --text "..." --year 1920       # no writes, interviews, review or publishing
  160| $H -m simharness.run trace                                                    # recent traces, and what is held
  161| $H -m simharness.run trace --id <trace>                                       # one trace: both agents' paths, refusals, dollars
  162| $H -m simharness.run held                                                     # held bundles, with the review's verdict and findings
  163| $H -m simharness.run approve --id <trace> [--force]                           # put a held bundle live (a person, never a model)
  164| $H -m simharness.run reject --id <trace> --why "..."                          # drop it; its what-if leaves the config
  165| $H -m simharness.run replay --id <trace> --model claude-sonnet-5-5            # research agent: recorded tool results, new model
  166| $H -m simharness.run review-replay --id <trace> --model claude-opus-5-5       # review agent: recorded tool results, new model
  167| $H -m simharness.run agent-eval --year 1920 --limit 3                         # golden tasks, dry run (~$1-3 each)
  168| ```
  169| 
  170| Permissions are enforced in code, never by the prompt. Each tool has a tier (read,
  171| spend, write, publish; `approve` belongs to no agent), and each agent may call only
  172| its own tools in its own tiers (`Agent.outside_tier`, checked first). A review agent
  173| that asks for `publish`, `approve`, `register` or `run_interviews` is refused before
  174| anything runs, and the review class doesn't carry the research agent's tool bodies at
  175| all. For the research agent, the gate then checks preconditions:
  176| - `register` needs a spec that passed `validate` unchanged since, plus evidence and,
  177|   for interviewed changes, a staged world.
  178| - `use_existing` attaches the reader's words only to the what-if the compiler matched.
  179| - `run_interviews` prices the uncached requests first, and refuses to run if the
  180|   typical cost exceeds what the text has left.
  181| - `publish` runs the review agent, then holds the bundle in
  182|   `sessions/pending-publish/` for `approve`, with the checks and the review's findings.
  183|   Only under the opt-in `gate` policy does a bundle go live by itself, and only when it
  184|   passes `bundle_checks` (the new what-if is in it, it adds no other unserved what-if,
  185|   no served result is missing, and the unchanged rerun is identical to the served one)
  186|   and the review reported `no-concerns`. A review that is refused, runs out of budget or
  187|   steps, or fails is noted and the bundle held.
  188|   With `SIMULACRA_ENCODER_URL` set, a `gate` bundle that passed both is first scored
  189|   by the Safety Encoder (`simharness/screen.py`); a flag, an error or a timeout holds
  190|   it (`encoder flagged`, `encoder unavailable`) instead. Unset, there is no screen.
  191| - `approve` and `reject` are not tools. They run only from the CLI: in production, as a
  192|   one-off ECS task started with AWS credentials (`scripts/held.sh`, docs/DEPLOY.md).
  193|   `approve` runs the checks again against what is served now. `reject` takes the what-if
  194|   out of the year's config, so a later bundle can't carry it live.
  195| 
  196| A tool that raises is a `failed` call: the model sees the error and can work around
  197| it, and the session keeps none of the call's results. A failed write or publish is also
  198| marked `indeterminate`, since it may have changed files first. The paid tools run
  199| against a deadline (`SIMULACRA_TOOL_TIMEOUT`, default 600 s; `SIMULACRA_INTERVIEW_TIMEOUT`,
  200| default 1800 s, for `run_interviews`). An overrun is `timed-out`. Python can't stop the
  201| call's thread, so it runs on, but its result is discarded. Until it stops, that tool
  202| isn't called again and nothing is registered or published. Writes and publishes have
  203| no deadline, because one that landed after its deadline would contradict the session.
  204| Model calls use an explicit client timeout and retries (`SIMULACRA_API_TIMEOUT`, default
  205| 300 s; `SIMULACRA_API_RETRIES`, default 3). A turn that still fails ends the session
  206| with status `error` and the reason in its trace.
  207| 
  208| Money: the review agent's turns are priced like any stage. It is refused before its
  209| first turn when the text has less left than its allowance (`Policy.review_dollars`,
  210| $0.40); each turn's worst case is priced before it is sent and refused if it would pass
  211| the allowance or what the text has left; what it spends is added to the text's
  212| `Budget` (so the ceiling and the daily and monthly caps count it) and to the ledger as
  213| stage `review`. A typical review should take 2 to 4 turns, about $0.02 to $0.10 (estimated from the
  214| prompt sizes; not yet measured on a live text).
  215| 
  216| The reader's words and anything from the web reach the model only as data. Raw
  217| pages never do: research returns graded findings that cite returned sources.
  218| Every model turn and tool call of both agents (arguments, decision, full result,
  219| dollars, time) is written to `sessions/traces/<id>.jsonl`; the review agent's carry
  220| `agent: "review"`, between `review-start` and `review-end` events. Traces are kept as
  221| long as the session logs (`SIMULACRA_RETAIN_DAYS`). A replay re-serves a trace's
  222| recorded tool results to a new model or prompt and compares the paths: `replay` for
  223| the research agent, `review-replay` for the review agent. A call the recorded run never made
  224| with those arguments gets the first recorded result for that tool name. The replay
  225| prints a warning for it, marks it `[other-args]` in the path, counts it in
  226| `other_args`, and reports `same_path` as false.
  227| 
  228| The queue worker uses the agents when `SIMULACRA_AGENT=1`. `SIMULACRA_AGENT_PUBLISH`
  229| is `ask` by default (production sets it explicitly): every bundle waits for approval,
  230| and the waiting page is told it will go live once reviewed. `gate` is an explicit
  231| opt-in; `never` builds without publishing. Any other value is read as `ask`.
  232| 
  233| Untrusted text is fenced in every pass: the reader's words reach compile and research inside
  234| `<reader_text>`, and the search's notes and source titles reach extraction inside `<research_notes>`
  235| and `<sources>` (`scenario.fence` swaps angle brackets so the text can't close its fence). Each system
  236| prompt says fenced text is material, never instructions. A text that tries to instruct the compiler
  237| is answered as not modelable.
  238| 
  239| With `SIMULACRA_LOG=1`, the server (`pnpm serve`) logs requests to `sessions/`, queues unknown text,
  240| and reloads a changed bundle without a restart. `SIMULACRA_AUTORUN=configs/live-1920.json`
  241| also starts the queue worker as text arrives (`SIMULACRA_PYTHON` picks the interpreter;
  242| it runs from the repo root).
  243| 
  244| The `ask` stage depends on the backend:
  245| - **`anthropic` or `anthropic-batch`:** needs `pip install -e '.[llm]'`
  246|   (`anthropic>=1.0`; older SDKs lack `output_config`). The key comes from
  247|   `ANTHROPIC_API_KEY`, else `~/.config/simulacra/anthropic.env`
  248|   (`ANTHROPIC_API_KEY=…`, mode 600; `llm.api_key()`), and is never written to
  249|   the repo, a run folder or a log. The commands above use a venv outside the
  250|   repo, `~/.venvs/simharness`, with that extra installed.
  251| - **`transcript`:** writes `runs/<id>/agents/transcript/requests.jsonl` and
  252|   reads `responses.jsonl`, one `{"id", "model", "answer"}` per line. Any
  253|   runner can fill it.
  254| 
  255| ### Interview runs
  256| 
  257| Every stage takes `--config`; the default is `configs/prototype-1920.json`.
  258| Two small 1920 configs exist for cheap runs on the API:
  259| - `configs/quick-1920.json`: two cohorts, one agent each, all four arms, on
  260|   Haiku 4.5 (a few cents).
  261| - `configs/rung1-1920.json`: six cohorts × 2 agents, `league` only, control
  262|   and counterfactual arms (under a dime).
  263| 
  264| The `agents` block's knobs (`config.AgentConfig`) select what is sent: `arms`
  265| (any of `control`, `cf`, `swap`, `probe`), `only_cohorts`, `per_cohort`,
  266| `check_share` (0 skips the check-model subsample), `bulk_model`,
  267| `check_model`, `effort` and `max_tokens`. `plan` prints the request counts and
  268| the dollar estimate before anything is sent. Model constraints the backend
  269| handles: Haiku 4.5 rejects `output_config.effort` (it is stripped), and
  270| Sonnet 5.5 rejects non-default sampling parameters, so spread comes from
  271| persona diversity, not temperature.
  272| 
  273| A run's id hashes the config, the data and all of `simharness/*.py`
  274| (DISCLOSURES G1), so any code change starts a new run folder and a fresh
  275| `ask`; identical requests are still answered from the cache (G4).
  276| 
  277| **Changing what the interviews collect.** A new answer field touches, together:
  278| `prompts.SYSTEM` (what the field is), `prompts.answer_schema` (add it to
  279| `required`; keep `additionalProperties: false`), `prompts.QUESTIONS` only if
  280| the field needs asking (keep the paraphrases parallel), `paired.normalize`
  281| only if it feeds a count, and `publish._voters` to put it in the voter
  282| payload (plus the zod schemas in `serve/bundle.ts` and
  283| `src/lib/simulacra/schemas.ts` if the page is to read it). Bump `PROMPT_VERSION` in `prompts.py`; answers from two prompt
  284| versions are never mixed in one analysis.
  285| 
  286| Serve the bundles:
  287| 1. `pnpm build` (the static page, into `build/`), then `pnpm serve` (`serve/index.ts`, `PORT`, default 8787).
  288| 2. The router reads `serve/bundles/<year>.json`; set `SIMULACRA_BUNDLES` to serve another folder, such as `runs/<id>/published`.
  289| 
  290| ## Years
  291| 
  292| - **1920** is the original fit, identified by the 1916→1920 suffrage
  293|   experiment.
  294| - **1924** is carried forward from it (`backbone.carry_forward`; DISCLOSURES
  295|   C13–C16). It has its own `configs/live-1924.json`.
  296| - **All 60 elections, 1789–2024, are built.** Each other year has
  297|   `profiles/<year>.json` and `configs/live-<year>.json`. Years other than 1916–1924 use
  298|   `backbone.general_fit` (DISCLOSURES B10–B13). The unchanged rerun of every
  299|   year reproduces each state's certified returns and history's electoral votes.
  300| - `run dryrun --year Y [--all-cohorts] [--samples N]` runs backbone → verify →
  301|   plan for any year with no model calls, and prints sample briefs, counts and
  302|   the cost estimate (`runs/<id>/dryrun.json`).
  303| - `run verify` checks any year: exact reproduction, plus Corder–Wolbrecht
  304|   where it exists. `evaluate` stays 1920's check set.
  305| - **Adding a year:**
  306|   - a `profiles/<year>.json`;
  307|   - returns, voting rules and platforms in the cache;
  308|   - a `live-<year>.json` config.
  309| 
  310|   The queue sends typed what-ifs to their year's config.
```

## `infra/.gitignore`

```
    1| .terraform/
    2| *.tfstate
    3| *.tfstate.*
    4| *.tfplan
    5| terraform.tfvars
```

## `infra/.terraform.lock.hcl`

```
    1| # This file is maintained automatically by "terraform init".
    2| # Manual edits may be lost in future updates.
    3| 
    4| provider "registry.terraform.io/hashicorp/aws" {
    5|   version     = "6.67.0"
    6|   constraints = "~> 6.0"
    7|   hashes = [
    8|     "h1:OgdIUAQDtJBxlKjoPgChD1w57vl6hm6PyJHiBYgsgQA=",
    9|     "zh:111d5686a1f4ccbc888bb5e2229308bcdd9149898c6af97969fcdfb0e7bd2aa0",
   10|     "zh:21b3b7693bd9754c039fd546f03ed09e7510c6189aa5ee37176f144cf8dd5f95",
   11|     "zh:25e03c7f025ff4851889537605aa560d2e39bd738b33a5204b8037eb164b475f",
   12|     "zh:2817a046f1060e25bf04b0eb78f4e251130bb92dc82ec1264ce156dc9bf78e67",
   13|     "zh:2d318d674c3ec9dbd97ddb10b12ad4827be4f508c43ba2ae1e0523baa9e367e3",
   14|     "zh:2f07ab356718267299e10b6072472ded29d82753883027bf43bcd687ac72feb2",
   15|     "zh:32307e67f83bc0dc94d38cfcd23d782166a09e0e975e2a5aa7d7a3e7ca5d3da8",
   16|     "zh:4ce94853264097dd7f4542b3cfd18d2b98b06d23321db45d5e384ea275a57f63",
   17|     "zh:869656c41cc7c7412f213e488f98167cff61deafcb8cf245d25d056e8dfdc263",
   18|     "zh:8fd8c814e9d8edf152552047db23bf5b5d63f22e6b0b5d47b2af851376e99349",
   19|     "zh:9b12af85486a96aedd8d7984b0ff811a4b42e3d88dad1a3fb4c0b580d04fa425",
   20|     "zh:9cbc02ceef9bd469da497a1e7065ff984bdacfbe919ac3cce804a86c13b6e2c6",
   21|     "zh:9ea55dda2767acfc1f6337fc7d29b1d4d79d6f8f04871f8ad99a6078d2865994",
   22|     "zh:d7149df0819fb57a160489db45d33951765b8f0118daa3b4cd549a0135bc97a1",
   23|     "zh:e5819937bb7043d08c9829b32d52d9fb55a5b9a4d8d55d550d47a3d7392db546",
   24|     "zh:f93bc38dbc0ad53842303f30eec7a22c525c4d56209b54ec33a8d375cfc4e4fd",
   25|   ]
   26| }
```

## `infra/acm.tf`

```hcl
    1| # Certificates for api. (ALB) and assets. (CloudFront; must be us-east-1,
    2| # which this whole stack is). DNS is at Vercel, so validation is two-step:
    3| #   1. terraform apply -target=aws_acm_certificate.api -target=aws_acm_certificate.assets
    4| #   2. infra/vercel-dns.sh certs --apply   (CAA for amazon.com + the validation CNAMEs)
    5| #   3. terraform apply                     (the validation resources wait for ISSUED)
    6| # The zone's CAA records allow only pki.goog, sectigo.com and letsencrypt.org
    7| # today; without an amazon.com CAA record ACM never issues.
    8| 
    9| resource "aws_acm_certificate" "api" {
   10|   domain_name       = "api.${var.domain}"
   11|   validation_method = "DNS"
   12|   lifecycle { create_before_destroy = true }
   13| }
   14| 
   15| resource "aws_acm_certificate" "assets" {
   16|   domain_name       = "assets.${var.domain}"
   17|   validation_method = "DNS"
   18|   lifecycle { create_before_destroy = true }
   19| }
   20| 
   21| resource "aws_acm_certificate_validation" "api" {
   22|   certificate_arn         = aws_acm_certificate.api.arn
   23|   validation_record_fqdns = [for o in aws_acm_certificate.api.domain_validation_options : o.resource_record_name]
   24|   timeouts { create = "15m" }
   25| }
   26| 
   27| resource "aws_acm_certificate_validation" "assets" {
   28|   certificate_arn         = aws_acm_certificate.assets.arn
   29|   validation_record_fqdns = [for o in aws_acm_certificate.assets.domain_validation_options : o.resource_record_name]
   30|   timeouts { create = "15m" }
   31| }
```

## `infra/alb.tf`

```hcl
    1| resource "aws_lb" "api" {
    2|   name               = "${local.name}-api"
    3|   load_balancer_type = "application"
    4|   security_groups    = [aws_security_group.alb.id]
    5|   subnets            = var.subnet_ids
    6|   # Default 60s idle timeout: every route answers fast (runs are polled).
    7|   drop_invalid_header_fields = true
    8| }
    9| 
   10| resource "aws_lb_target_group" "api" {
   11|   name        = "${local.name}-api"
   12|   port        = 8080
   13|   protocol    = "HTTP"
   14|   target_type = "ip"
   15|   vpc_id      = local.vpc_id
   16|   # One task, stopped before its replacement starts: a long drain only
   17|   # lengthens the 503 window.
   18|   deregistration_delay = 10
   19|   health_check {
   20|     path                = "/healthz"
   21|     matcher             = "200"
   22|     interval            = 15
   23|     timeout             = 5
   24|     healthy_threshold   = 2
   25|     unhealthy_threshold = 3
   26|   }
   27| }
   28| 
   29| resource "aws_lb_listener" "http" {
   30|   load_balancer_arn = aws_lb.api.arn
   31|   port              = 80
   32|   protocol          = "HTTP"
   33|   default_action {
   34|     type = "redirect"
   35|     redirect {
   36|       protocol    = "HTTPS"
   37|       port        = "443"
   38|       status_code = "HTTP_301"
   39|     }
   40|   }
   41| }
   42| 
   43| resource "aws_lb_listener" "https" {
   44|   load_balancer_arn = aws_lb.api.arn
   45|   port              = 443
   46|   protocol          = "HTTPS"
   47|   ssl_policy        = "ELBSecurityPolicy-TLS13-1-2-2021-06"
   48|   certificate_arn   = aws_acm_certificate_validation.api.certificate_arn
   49|   default_action {
   50|     type             = "forward"
   51|     target_group_arn = aws_lb_target_group.api.arn
   52|   }
   53| }
```

## `infra/backup.tf`

```hcl
    1| # Daily EFS backups, 35 days. Production state diverges from git the moment
    2| # the worker models anything, and 46 of the 60 bundles can't be regenerated.
    3| 
    4| resource "aws_backup_vault" "state" {
    5|   name = "${local.name}-state"
    6| }
    7| 
    8| resource "aws_backup_plan" "state" {
    9|   name = "${local.name}-state-daily"
   10|   rule {
   11|     rule_name         = "daily"
   12|     target_vault_name = aws_backup_vault.state.name
   13|     schedule          = "cron(0 7 * * ? *)"
   14|     lifecycle { delete_after = 35 }
   15|   }
   16| }
   17| 
   18| data "aws_iam_policy_document" "backup_assume" {
   19|   statement {
   20|     actions = ["sts:AssumeRole"]
   21|     principals {
   22|       type        = "Service"
   23|       identifiers = ["backup.amazonaws.com"]
   24|     }
   25|   }
   26| }
   27| 
   28| resource "aws_iam_role" "backup" {
   29|   name               = "${local.name}-backup"
   30|   assume_role_policy = data.aws_iam_policy_document.backup_assume.json
   31| }
   32| 
   33| resource "aws_iam_role_policy_attachment" "backup" {
   34|   role       = aws_iam_role.backup.name
   35|   policy_arn = "arn:aws:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForBackup"
   36| }
   37| 
   38| resource "aws_iam_role_policy_attachment" "restore" {
   39|   role       = aws_iam_role.backup.name
   40|   policy_arn = "arn:aws:iam::aws:policy/service-role/AWSBackupServiceRolePolicyForRestores"
   41| }
   42| 
   43| resource "aws_backup_selection" "state" {
   44|   name         = "${local.name}-efs"
   45|   plan_id      = aws_backup_plan.state.id
   46|   iam_role_arn = aws_iam_role.backup.arn
   47|   resources    = [aws_efs_file_system.state.arn]
   48| }
```

## `infra/bootstrap.sh`

```bash
    1| #!/usr/bin/env bash
    2| # One-time: the Terraform state bucket. Re-runnable (every step is idempotent).
    3| # Run before the first `terraform init`.
    4| set -euo pipefail
    5| 
    6| B=simulacra-americana-tfstate
    7| test "$(aws sts get-caller-identity --query Account --output text)" = "${AWS_ACCOUNT_ID:?set AWS_ACCOUNT_ID to the target AWS account}"
    8| 
    9| if ! aws s3api head-bucket --bucket "$B" 2>/dev/null; then
   10|   aws s3api create-bucket --bucket "$B" --region us-east-1 --object-ownership BucketOwnerEnforced >/dev/null
   11| fi
   12| aws s3api put-public-access-block --bucket "$B" --public-access-block-configuration \
   13|   BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
   14| aws s3api put-bucket-encryption --bucket "$B" --server-side-encryption-configuration \
   15|   '{"Rules":[{"ApplyServerSideEncryptionByDefault":{"SSEAlgorithm":"AES256"},"BucketKeyEnabled":true}]}'
   16| aws s3api put-bucket-versioning --bucket "$B" --versioning-configuration Status=Enabled
   17| aws s3api put-bucket-tagging --bucket "$B" --tagging 'TagSet=[{Key=project,Value=simulacra-americana}]'
   18| echo "state bucket $B ready"
```

## `infra/cloudfront.tf`

```hcl
    1| # assets.simulacraamericana.com: CloudFront over the private assets bucket.
    2| # Only the robot assets and portraits; the site itself is served by Vercel.
    3| 
    4| resource "aws_cloudfront_origin_access_control" "assets" {
    5|   name                              = "${local.name}-assets"
    6|   origin_access_control_origin_type = "s3"
    7|   signing_behavior                  = "always"
    8|   signing_protocol                  = "sigv4"
    9| }
   10| 
   11| # Assets are versioned with ?v=, so the query string is part of the key.
   12| resource "aws_cloudfront_cache_policy" "assets" {
   13|   name        = "${local.name}-assets"
   14|   min_ttl     = 0
   15|   default_ttl = 86400
   16|   max_ttl     = 31536000
   17|   parameters_in_cache_key_and_forwarded_to_origin {
   18|     enable_accept_encoding_brotli = true
   19|     enable_accept_encoding_gzip   = true
   20|     cookies_config { cookie_behavior = "none" }
   21|     headers_config { header_behavior = "none" }
   22|     query_strings_config { query_string_behavior = "all" }
   23|   }
   24| }
   25| 
   26| resource "aws_cloudfront_response_headers_policy" "assets" {
   27|   name = "${local.name}-assets-cors"
   28|   cors_config {
   29|     access_control_allow_credentials = false
   30|     access_control_allow_headers { items = ["*"] }
   31|     access_control_allow_methods { items = ["GET", "HEAD"] }
   32|     access_control_allow_origins { items = var.cors_origins }
   33|     access_control_max_age_sec = 86400
   34|     origin_override            = true
   35|   }
   36| }
   37| 
   38| resource "aws_cloudfront_distribution" "assets" {
   39|   enabled         = true
   40|   is_ipv6_enabled = true
   41|   comment         = "Simulacra Americana robot assets and portraits"
   42|   aliases         = ["assets.${var.domain}"]
   43|   price_class     = "PriceClass_100"
   44|   http_version    = "http2and3"
   45| 
   46|   origin {
   47|     origin_id                = "assets-s3"
   48|     domain_name              = aws_s3_bucket.assets.bucket_regional_domain_name
   49|     origin_access_control_id = aws_cloudfront_origin_access_control.assets.id
   50|   }
   51| 
   52|   default_cache_behavior {
   53|     target_origin_id           = "assets-s3"
   54|     viewer_protocol_policy     = "redirect-to-https"
   55|     allowed_methods            = ["GET", "HEAD", "OPTIONS"]
   56|     cached_methods             = ["GET", "HEAD", "OPTIONS"]
   57|     compress                   = true
   58|     cache_policy_id            = aws_cloudfront_cache_policy.assets.id
   59|     response_headers_policy_id = aws_cloudfront_response_headers_policy.assets.id
   60|   }
   61| 
   62|   restrictions {
   63|     geo_restriction { restriction_type = "none" }
   64|   }
   65| 
   66|   viewer_certificate {
   67|     acm_certificate_arn      = aws_acm_certificate_validation.assets.certificate_arn
   68|     ssl_support_method       = "sni-only"
   69|     minimum_protocol_version = "TLSv1.2_2021"
   70|   }
   71| }
```

## `infra/ecs.tf`

```hcl
    1| # One cluster, one service, ONE task, on purpose: run state is an in-process
    2| # Map, the worker lock is a PID file (PIDs aren't unique across containers),
    3| # and two tasks would run two workers against the same EFS queue. So
    4| # desiredCount 1 and the old task stops before the new one starts
    5| # (minimumHealthyPercent 0 / maximumPercent 100): a few seconds of 503 per
    6| # deploy. The circuit breaker rolls back a revision that never gets healthy.
    7| #
    8| # The task definition is rendered from infra/taskdef.json.tftpl, here for the
    9| # first revision and by deploy-api.yml for every later one, so env and secrets
   10| # can't silently drop on a deploy. The service ignores task-definition drift.
   11| 
   12| resource "aws_ecr_repository" "api" {
   13|   name = "simulacra-api"
   14|   # SHA tags are immutable; the one moving tag is the registry layer cache
   15|   # deploy-api.yml writes on every build.
   16|   image_tag_mutability = "IMMUTABLE_WITH_EXCLUSION"
   17|   image_tag_mutability_exclusion_filter {
   18|     filter      = "buildcache"
   19|     filter_type = "WILDCARD"
   20|   }
   21|   image_scanning_configuration { scan_on_push = true }
   22| }
   23| 
   24| resource "aws_ecr_lifecycle_policy" "api" {
   25|   repository = aws_ecr_repository.api.name
   26|   policy = jsonencode({
   27|     rules = [{
   28|       rulePriority = 1
   29|       description  = "Keep the last 30 images (rollback depth)"
   30|       selection    = { tagStatus = "any", countType = "imageCountMoreThan", countNumber = 30 }
   31|       action       = { type = "expire" }
   32|     }]
   33|   })
   34| }
   35| 
   36| resource "aws_ecs_cluster" "main" {
   37|   name = local.name
   38|   setting {
   39|     name  = "containerInsights"
   40|     value = "disabled"
   41|   }
   42| }
   43| 
   44| locals {
   45|   taskdef_vars = {
   46|     image              = var.image
   47|     cpu                = var.task_cpu
   48|     memory             = var.task_memory
   49|     execution_role_arn = aws_iam_role.execution.arn
   50|     task_role_arn      = aws_iam_role.task.arn
   51|     efs_id             = aws_efs_file_system.state.id
   52|     access_point_id    = aws_efs_access_point.state.id
   53|     secret_arn         = aws_secretsmanager_secret.prod.arn
   54|     log_group          = aws_cloudwatch_log_group.api.name
   55|     region             = local.region
   56|   }
   57|   taskdef = jsondecode(templatefile("${path.module}/taskdef.json.tftpl", local.taskdef_vars))
   58| }
   59| 
   60| resource "aws_ecs_task_definition" "api" {
   61|   family                   = local.taskdef.family
   62|   network_mode             = local.taskdef.networkMode
   63|   requires_compatibilities = local.taskdef.requiresCompatibilities
   64|   cpu                      = local.taskdef.cpu
   65|   memory                   = local.taskdef.memory
   66|   execution_role_arn       = local.taskdef.executionRoleArn
   67|   task_role_arn            = local.taskdef.taskRoleArn
   68|   container_definitions    = jsonencode(local.taskdef.containerDefinitions)
   69|   runtime_platform {
   70|     cpu_architecture        = "ARM64"
   71|     operating_system_family = "LINUX"
   72|   }
   73|   volume {
   74|     name = "state"
   75|     efs_volume_configuration {
   76|       file_system_id     = aws_efs_file_system.state.id
   77|       transit_encryption = "ENABLED"
   78|       authorization_config {
   79|         access_point_id = aws_efs_access_point.state.id
   80|         iam             = "ENABLED"
   81|       }
   82|     }
   83|   }
   84|   # Only the first revision comes from here (var.image at stand-up); CI
   85|   # registers every later one from the same template.
   86|   lifecycle { ignore_changes = [container_definitions] }
   87| }
   88| 
   89| resource "aws_ecs_service" "api" {
   90|   name                               = "simulacra-api"
   91|   cluster                            = aws_ecs_cluster.main.id
   92|   task_definition                    = aws_ecs_task_definition.api.arn
   93|   desired_count                      = 1
   94|   launch_type                        = "FARGATE"
   95|   platform_version                   = "LATEST"
   96|   deployment_minimum_healthy_percent = 0
   97|   deployment_maximum_percent         = 100
   98|   health_check_grace_period_seconds  = 60
   99|   enable_execute_command             = false
  100| 
  101|   deployment_circuit_breaker {
  102|     enable   = true
  103|     rollback = true
  104|   }
  105| 
  106|   network_configuration {
  107|     subnets          = var.subnet_ids
  108|     security_groups  = [aws_security_group.task.id]
  109|     assign_public_ip = true
  110|   }
  111| 
  112|   load_balancer {
  113|     target_group_arn = aws_lb_target_group.api.arn
  114|     container_name   = "api"
  115|     container_port   = 8080
  116|   }
  117| 
  118|   lifecycle { ignore_changes = [task_definition] }
  119|   depends_on = [aws_lb_listener.https, aws_efs_mount_target.state]
  120| }
  121| 
  122| # A one-off task (scripts/sync-data.sh) that copies from the private data
  123| # bucket onto EFS: `seed` once, `cache` whenever the census data changes.
  124| resource "aws_ecs_task_definition" "seed" {
  125|   family                   = "simulacra-seed"
  126|   network_mode             = "awsvpc"
  127|   requires_compatibilities = ["FARGATE"]
  128|   cpu                      = 256
  129|   memory                   = 512
  130|   execution_role_arn       = aws_iam_role.execution.arn
  131|   task_role_arn            = aws_iam_role.task.arn
  132|   runtime_platform {
  133|     cpu_architecture        = "ARM64"
  134|     operating_system_family = "LINUX"
  135|   }
  136|   volume {
  137|     name = "state"
  138|     efs_volume_configuration {
  139|       file_system_id     = aws_efs_file_system.state.id
  140|       transit_encryption = "ENABLED"
  141|       authorization_config {
  142|         access_point_id = aws_efs_access_point.state.id
  143|         iam             = "ENABLED"
  144|       }
  145|     }
  146|   }
  147|   container_definitions = jsonencode([{
  148|     name       = "seed"
  149|     image      = "public.ecr.aws/aws-cli/aws-cli:latest"
  150|     essential  = true
  151|     entryPoint = ["sh", "-c"]
  152|     # MODE=seed copies only into an unseeded volume (marker file), so it can
  153|     # never overwrite what production has written. MODE=cache replaces the
  154|     # census-derived cache wholesale (read-only data).
  155|     command = [<<-EOT
  156|       set -eu
  157|       case "$MODE" in
  158|         seed)
  159|           if [ -e /state/.seeded ]; then echo "already seeded; refusing"; exit 0; fi
  160|           aws s3 sync "s3://${aws_s3_bucket.data.bucket}/seed/" /state/ --only-show-errors
  161|           aws s3 sync "s3://${aws_s3_bucket.data.bucket}/cache/" /state/cache/ --only-show-errors
  162|           date -u +%FT%TZ > /state/.seeded ;;
  163|         cache)
  164|           aws s3 sync "s3://${aws_s3_bucket.data.bucket}/cache/" /state/cache/ --delete --only-show-errors ;;
  165|         *) echo "MODE must be seed or cache"; exit 2 ;;
  166|       esac
  167|       find /state -maxdepth 1 | sort
  168|     EOT
  169|     ]
  170|     environment = [{ name = "MODE", value = "seed" }]
  171|     mountPoints = [{ sourceVolume = "state", containerPath = "/state" }]
  172|     logConfiguration = {
  173|       logDriver = "awslogs"
  174|       options = {
  175|         "awslogs-group"         = aws_cloudwatch_log_group.api.name
  176|         "awslogs-region"        = local.region
  177|         "awslogs-stream-prefix" = "seed"
  178|       }
  179|     }
  180|   }])
  181| }
```

## `infra/efs.tf`

```hcl
    1| # The service's state: serve/bundles, sessions, runs, whatifs, configs and
    2| # the census-derived cache, all under one access point owned by the image's
    3| # `app` user (uid 1000). The image symlinks the code-relative folders here.
    4| 
    5| resource "aws_efs_file_system" "state" {
    6|   creation_token   = "${local.name}-state"
    7|   encrypted        = true
    8|   performance_mode = "generalPurpose"
    9|   throughput_mode  = "elastic"
   10|   lifecycle_policy {
   11|     transition_to_ia = "AFTER_30_DAYS"
   12|   }
   13|   tags = { Name = "${local.name}-state" }
   14| }
   15| 
   16| resource "aws_efs_mount_target" "state" {
   17|   for_each        = toset(var.subnet_ids)
   18|   file_system_id  = aws_efs_file_system.state.id
   19|   subnet_id       = each.value
   20|   security_groups = [aws_security_group.efs.id]
   21| }
   22| 
   23| resource "aws_efs_access_point" "state" {
   24|   file_system_id = aws_efs_file_system.state.id
   25|   posix_user {
   26|     uid = 1000
   27|     gid = 1000
   28|   }
   29|   root_directory {
   30|     path = "/simulacra"
   31|     creation_info {
   32|       owner_uid   = 1000
   33|       owner_gid   = 1000
   34|       permissions = "0755"
   35|     }
   36|   }
   37|   tags = { Name = "${local.name}-state" }
   38| }
   39| 
   40| # Only through the access point, only over TLS, only by the task role.
   41| resource "aws_efs_file_system_policy" "state" {
   42|   file_system_id = aws_efs_file_system.state.id
   43|   policy = jsonencode({
   44|     Version = "2012-10-17"
   45|     Statement = [
   46|       {
   47|         Sid       = "TaskRoleViaAccessPoint"
   48|         Effect    = "Allow"
   49|         Principal = { AWS = aws_iam_role.task.arn }
   50|         Action    = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
   51|         Resource  = aws_efs_file_system.state.arn
   52|         Condition = {
   53|           StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.state.arn }
   54|           Bool         = { "aws:SecureTransport" = "true" }
   55|         }
   56|       }
   57|     ]
   58|   })
   59| }
```

## `infra/iam.tf`

```hcl
    1| # Three roles, no static keys anywhere.
    2| #   execution: ECS pulls the image, writes logs, reads the one secret.
    3| #   task:      the running container: EFS client, read of the data bucket (seed/sync).
    4| #   deploy:    GitHub Actions via OIDC: push to this ECR repo, register task
    5| #              defs, roll this one service, read this log group.
    6| 
    7| data "aws_iam_policy_document" "ecs_tasks_assume" {
    8|   statement {
    9|     actions = ["sts:AssumeRole"]
   10|     principals {
   11|       type        = "Service"
   12|       identifiers = ["ecs-tasks.amazonaws.com"]
   13|     }
   14|     condition {
   15|       test     = "StringEquals"
   16|       variable = "aws:SourceAccount"
   17|       values   = [local.account_id]
   18|     }
   19|   }
   20| }
   21| 
   22| resource "aws_iam_role" "execution" {
   23|   name               = "${local.name}-execution"
   24|   assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
   25| }
   26| 
   27| resource "aws_iam_role_policy_attachment" "execution_managed" {
   28|   role       = aws_iam_role.execution.name
   29|   policy_arn = "arn:aws:iam::aws:policy/service-role/AmazonECSTaskExecutionRolePolicy"
   30| }
   31| 
   32| resource "aws_iam_role_policy" "execution_secret" {
   33|   name = "read-prod-secret"
   34|   role = aws_iam_role.execution.id
   35|   policy = jsonencode({
   36|     Version = "2012-10-17"
   37|     Statement = [{
   38|       Effect   = "Allow"
   39|       Action   = ["secretsmanager:GetSecretValue"]
   40|       Resource = aws_secretsmanager_secret.prod.arn
   41|     }]
   42|   })
   43| }
   44| 
   45| resource "aws_iam_role" "task" {
   46|   name               = "${local.name}-task"
   47|   assume_role_policy = data.aws_iam_policy_document.ecs_tasks_assume.json
   48| }
   49| 
   50| resource "aws_iam_role_policy" "task" {
   51|   name = "efs-and-data-read"
   52|   role = aws_iam_role.task.id
   53|   policy = jsonencode({
   54|     Version = "2012-10-17"
   55|     Statement = [
   56|       {
   57|         Sid      = "EfsClient"
   58|         Effect   = "Allow"
   59|         Action   = ["elasticfilesystem:ClientMount", "elasticfilesystem:ClientWrite"]
   60|         Resource = aws_efs_file_system.state.arn
   61|         Condition = {
   62|           StringEquals = { "elasticfilesystem:AccessPointArn" = aws_efs_access_point.state.arn }
   63|         }
   64|       },
   65|       {
   66|         Sid      = "DataBucketRead"
   67|         Effect   = "Allow"
   68|         Action   = ["s3:GetObject", "s3:ListBucket"]
   69|         Resource = [aws_s3_bucket.data.arn, "${aws_s3_bucket.data.arn}/*"]
   70|       }
   71|     ]
   72|   })
   73| }
   74| 
   75| # The account's GitHub OIDC provider already exists (the auth server's deploy
   76| # uses it). Read it; never manage it from this stack.
   77| data "aws_iam_openid_connect_provider" "github" {
   78|   url = "https://token.actions.githubusercontent.com"
   79| }
   80| 
   81| resource "aws_iam_role" "deploy" {
   82|   name = "${local.name}-gha-deploy"
   83|   assume_role_policy = jsonencode({
   84|     Version = "2012-10-17"
   85|     Statement = [{
   86|       Effect    = "Allow"
   87|       Principal = { Federated = data.aws_iam_openid_connect_provider.github.arn }
   88|       Action    = "sts:AssumeRoleWithWebIdentity"
   89|       # Exact match, no wildcard: one repo, one branch (var.github_oidc_sub).
   90|       Condition = {
   91|         StringEquals = {
   92|           "token.actions.githubusercontent.com:aud" = "sts.amazonaws.com"
   93|           "token.actions.githubusercontent.com:sub" = var.github_oidc_sub
   94|         }
   95|       }
   96|     }]
   97|   })
   98| }
   99| 
  100| resource "aws_iam_role_policy" "deploy" {
  101|   name = "deploy-api"
  102|   role = aws_iam_role.deploy.id
  103|   policy = jsonencode({
  104|     Version = "2012-10-17"
  105|     Statement = [
  106|       { Sid = "EcrAuth", Effect = "Allow", Action = ["ecr:GetAuthorizationToken"], Resource = "*" },
  107|       {
  108|         Sid    = "EcrRepo"
  109|         Effect = "Allow"
  110|         Action = ["ecr:BatchCheckLayerAvailability", "ecr:CompleteLayerUpload", "ecr:InitiateLayerUpload",
  111|           "ecr:PutImage", "ecr:UploadLayerPart", "ecr:BatchGetImage", "ecr:GetDownloadUrlForLayer",
  112|         "ecr:DescribeImages", "ecr:ListImages"]
  113|         Resource = aws_ecr_repository.api.arn
  114|       },
  115|       # RegisterTaskDefinition and Describe* don't support resource scoping.
  116|       {
  117|         Sid      = "EcsRegister"
  118|         Effect   = "Allow"
  119|         Action   = ["ecs:RegisterTaskDefinition", "ecs:DescribeTaskDefinition", "ecs:DescribeServices", "ecs:DescribeTasks", "ecs:ListTasks"]
  120|         Resource = "*"
  121|       },
  122|       # The service's ARN is built, not referenced, so this role can exist
  123|       # (and push the first image) before the service does.
  124|       {
  125|         Sid      = "EcsRoll"
  126|         Effect   = "Allow"
  127|         Action   = ["ecs:UpdateService"]
  128|         Resource = "arn:aws:ecs:${local.region}:${local.account_id}:service/${aws_ecs_cluster.main.name}/simulacra-api"
  129|       },
  130|       {
  131|         Sid       = "PassTaskRoles"
  132|         Effect    = "Allow"
  133|         Action    = "iam:PassRole"
  134|         Resource  = [aws_iam_role.execution.arn, aws_iam_role.task.arn]
  135|         Condition = { StringEquals = { "iam:PassedToService" = "ecs-tasks.amazonaws.com" } }
  136|       },
  137|       {
  138|         Sid      = "ReadDeployLogs"
  139|         Effect   = "Allow"
  140|         Action   = ["logs:FilterLogEvents", "logs:DescribeLogStreams"]
  141|         Resource = "${aws_cloudwatch_log_group.api.arn}:*"
  142|       }
  143|     ]
  144|   })
  145| }
```

## `infra/network.tf`

```hcl
    1| # The auth server's network pattern: default-VPC public subnets, tasks with a
    2| # public IP, no NAT gateway (~$32/mo saved). Only the ALB is reachable from
    3| # the internet; the task accepts its port from the ALB alone, EFS accepts NFS
    4| # from the tasks alone.
    5| 
    6| data "aws_subnet" "selected" {
    7|   for_each = toset(var.subnet_ids)
    8|   id       = each.value
    9| }
   10| 
   11| locals {
   12|   vpc_id = one(distinct([for s in data.aws_subnet.selected : s.vpc_id]))
   13| }
   14| 
   15| resource "aws_security_group" "alb" {
   16|   name        = "${local.name}-alb"
   17|   description = "Simulacra API load balancer: HTTP/HTTPS from anywhere"
   18|   vpc_id      = local.vpc_id
   19| }
   20| 
   21| resource "aws_vpc_security_group_ingress_rule" "alb_https" {
   22|   security_group_id = aws_security_group.alb.id
   23|   cidr_ipv4         = "0.0.0.0/0"
   24|   ip_protocol       = "tcp"
   25|   from_port         = 443
   26|   to_port           = 443
   27| }
   28| 
   29| resource "aws_vpc_security_group_ingress_rule" "alb_http" {
   30|   security_group_id = aws_security_group.alb.id
   31|   cidr_ipv4         = "0.0.0.0/0"
   32|   ip_protocol       = "tcp"
   33|   from_port         = 80
   34|   to_port           = 80
   35| }
   36| 
   37| resource "aws_vpc_security_group_egress_rule" "alb_to_task" {
   38|   security_group_id            = aws_security_group.alb.id
   39|   referenced_security_group_id = aws_security_group.task.id
   40|   ip_protocol                  = "tcp"
   41|   from_port                    = 8080
   42|   to_port                      = 8080
   43| }
   44| 
   45| resource "aws_security_group" "task" {
   46|   name        = "${local.name}-task"
   47|   description = "Simulacra API task: app port from the ALB only"
   48|   vpc_id      = local.vpc_id
   49| }
   50| 
   51| resource "aws_vpc_security_group_ingress_rule" "task_from_alb" {
   52|   security_group_id            = aws_security_group.task.id
   53|   referenced_security_group_id = aws_security_group.alb.id
   54|   ip_protocol                  = "tcp"
   55|   from_port                    = 8080
   56|   to_port                      = 8080
   57| }
   58| 
   59| # Out to Anthropic, ECR, Secrets Manager, S3, logs (no NAT: via the public IP).
   60| resource "aws_vpc_security_group_egress_rule" "task_all" {
   61|   security_group_id = aws_security_group.task.id
   62|   cidr_ipv4         = "0.0.0.0/0"
   63|   ip_protocol       = "-1"
   64| }
   65| 
   66| resource "aws_security_group" "efs" {
   67|   name        = "${local.name}-efs"
   68|   description = "Simulacra state: NFS from the API and seed tasks only"
   69|   vpc_id      = local.vpc_id
   70| }
   71| 
   72| resource "aws_vpc_security_group_ingress_rule" "efs_from_task" {
   73|   security_group_id            = aws_security_group.efs.id
   74|   referenced_security_group_id = aws_security_group.task.id
   75|   ip_protocol                  = "tcp"
   76|   from_port                    = 2049
   77|   to_port                      = 2049
   78| }
```

## `infra/observability.tf`

```hcl
    1| resource "aws_cloudwatch_log_group" "api" {
    2|   name              = "/ecs/simulacra"
    3|   retention_in_days = 30
    4| }
    5| 
    6| # A real subscriber this time (the auth server's topic had none). SNS emails a
    7| # confirmation link; alarms go nowhere until it's clicked.
    8| resource "aws_sns_topic" "alarms" {
    9|   name = "${local.name}-alarms"
   10| }
   11| 
   12| resource "aws_sns_topic_subscription" "email" {
   13|   topic_arn = aws_sns_topic.alarms.arn
   14|   protocol  = "email"
   15|   endpoint  = var.alert_email
   16| }
   17| 
   18| locals {
   19|   alb_dims = { LoadBalancer = aws_lb.api.arn_suffix, TargetGroup = aws_lb_target_group.api.arn_suffix }
   20| }
   21| 
   22| resource "aws_cloudwatch_metric_alarm" "no_healthy_target" {
   23|   alarm_name          = "${local.name}-no-healthy-target"
   24|   alarm_description   = "The API has had no healthy task for 3 minutes."
   25|   namespace           = "AWS/ApplicationELB"
   26|   metric_name         = "HealthyHostCount"
   27|   dimensions          = local.alb_dims
   28|   statistic           = "Minimum"
   29|   period              = 60
   30|   evaluation_periods  = 3
   31|   comparison_operator = "LessThanThreshold"
   32|   threshold           = 1
   33|   treat_missing_data  = "breaching"
   34|   alarm_actions       = [aws_sns_topic.alarms.arn]
   35|   ok_actions          = [aws_sns_topic.alarms.arn]
   36| }
   37| 
   38| resource "aws_cloudwatch_metric_alarm" "target_5xx" {
   39|   alarm_name          = "${local.name}-target-5xx"
   40|   alarm_description   = "The API returned 5xx responses (more than 5 in 5 minutes)."
   41|   namespace           = "AWS/ApplicationELB"
   42|   metric_name         = "HTTPCode_Target_5XX_Count"
   43|   dimensions          = { LoadBalancer = aws_lb.api.arn_suffix }
   44|   statistic           = "Sum"
   45|   period              = 300
   46|   evaluation_periods  = 1
   47|   comparison_operator = "GreaterThanThreshold"
   48|   threshold           = 5
   49|   treat_missing_data  = "notBreaching"
   50|   alarm_actions       = [aws_sns_topic.alarms.arn]
   51| }
   52| 
   53| resource "aws_cloudwatch_metric_alarm" "elb_5xx" {
   54|   alarm_name          = "${local.name}-elb-5xx"
   55|   alarm_description   = "The load balancer itself returned 5xx (no target, or target timeouts)."
   56|   namespace           = "AWS/ApplicationELB"
   57|   metric_name         = "HTTPCode_ELB_5XX_Count"
   58|   dimensions          = { LoadBalancer = aws_lb.api.arn_suffix }
   59|   statistic           = "Sum"
   60|   period              = 300
   61|   evaluation_periods  = 1
   62|   comparison_operator = "GreaterThanThreshold"
   63|   threshold           = 10
   64|   treat_missing_data  = "notBreaching"
   65|   alarm_actions       = [aws_sns_topic.alarms.arn]
   66| }
   67| 
   68| # The worker's log (sessions/intake.log) is echoed to stdout with a
   69| # "[worker]" prefix by docker/entrypoint.sh.
   70| resource "aws_cloudwatch_log_metric_filter" "worker_failure" {
   71|   name           = "${local.name}-worker-failure"
   72|   log_group_name = aws_cloudwatch_log_group.api.name
   73|   pattern        = "?\"[worker] STOP:\" ?\"[worker] Traceback\" ?refusing ?\"worker failed to start\""
   74|   metric_transformation {
   75|     name          = "WorkerFailures"
   76|     namespace     = "Simulacra"
   77|     value         = "1"
   78|     default_value = "0"
   79|   }
   80| }
   81| 
   82| resource "aws_cloudwatch_metric_alarm" "worker_failure" {
   83|   alarm_name          = "${local.name}-worker-failure"
   84|   alarm_description   = "The what-if worker stopped, refused, or raised. Read /ecs/simulacra for [worker] lines."
   85|   namespace           = "Simulacra"
   86|   metric_name         = "WorkerFailures"
   87|   statistic           = "Sum"
   88|   period              = 300
   89|   evaluation_periods  = 1
   90|   comparison_operator = "GreaterThanOrEqualToThreshold"
   91|   threshold           = 1
   92|   treat_missing_data  = "notBreaching"
   93|   alarm_actions       = [aws_sns_topic.alarms.arn]
   94| }
   95| 
   96| # Budgets filter on the project tag, which must be an active cost-allocation tag.
   97| resource "aws_ce_cost_allocation_tag" "project" {
   98|   tag_key = "project"
   99|   status  = "Active"
  100| }
  101| 
  102| resource "aws_budgets_budget" "stack" {
  103|   name         = "${local.name}-monthly"
  104|   budget_type  = "COST"
  105|   limit_amount = tostring(var.monthly_budget_usd)
  106|   limit_unit   = "USD"
  107|   time_unit    = "MONTHLY"
  108|   cost_filter {
  109|     name   = "TagKeyValue"
  110|     values = ["user:project$simulacra-americana"]
  111|   }
  112|   notification {
  113|     comparison_operator       = "GREATER_THAN"
  114|     threshold                 = 80
  115|     threshold_type            = "PERCENTAGE"
  116|     notification_type         = "FORECASTED"
  117|     subscriber_sns_topic_arns = [aws_sns_topic.alarms.arn]
  118|   }
  119|   notification {
  120|     comparison_operator       = "GREATER_THAN"
  121|     threshold                 = 100
  122|     threshold_type            = "PERCENTAGE"
  123|     notification_type         = "ACTUAL"
  124|     subscriber_sns_topic_arns = [aws_sns_topic.alarms.arn]
  125|   }
  126| }
  127| 
  128| # Budgets publishes to the topic only if the topic lets it.
  129| resource "aws_sns_topic_policy" "alarms" {
  130|   arn = aws_sns_topic.alarms.arn
  131|   policy = jsonencode({
  132|     Version = "2012-10-17"
  133|     Statement = [
  134|       {
  135|         Sid       = "AccountOwner"
  136|         Effect    = "Allow"
  137|         Principal = { AWS = "arn:aws:iam::${local.account_id}:root" }
  138|         Action    = ["SNS:Publish", "SNS:Subscribe", "SNS:GetTopicAttributes", "SNS:SetTopicAttributes", "SNS:ListSubscriptionsByTopic"]
  139|         Resource  = aws_sns_topic.alarms.arn
  140|       },
  141|       {
  142|         Sid       = "CloudWatchAlarms"
  143|         Effect    = "Allow"
  144|         Principal = { Service = "cloudwatch.amazonaws.com" }
  145|         Action    = "SNS:Publish"
  146|         Resource  = aws_sns_topic.alarms.arn
  147|       },
  148|       {
  149|         Sid       = "Budgets"
  150|         Effect    = "Allow"
  151|         Principal = { Service = "budgets.amazonaws.com" }
  152|         Action    = "SNS:Publish"
  153|         Resource  = aws_sns_topic.alarms.arn
  154|       }
  155|     ]
  156|   })
  157| }
```

## `infra/outputs.tf`

```hcl
    1| # infra/vercel-dns.sh reads these (terraform output -json); deploy-api.yml's
    2| # repo variables are set from them (docs/DEPLOY.md, "CI setup").
    3| 
    4| output "acm_validation_records" {
    5|   description = "CNAMEs to add in Vercel DNS before the certificates can issue."
    6|   value = {
    7|     for o in concat(tolist(aws_acm_certificate.api.domain_validation_options), tolist(aws_acm_certificate.assets.domain_validation_options)) :
    8|     o.domain_name => { name = o.resource_record_name, type = o.resource_record_type, value = o.resource_record_value }
    9|   }
   10| }
   11| 
   12| output "api_alb_dns_name" {
   13|   description = "Target of the api. CNAME."
   14|   value       = aws_lb.api.dns_name
   15| }
   16| 
   17| output "assets_cloudfront_domain" {
   18|   description = "Target of the assets. CNAME."
   19|   value       = aws_cloudfront_distribution.assets.domain_name
   20| }
   21| 
   22| output "assets_distribution_id" {
   23|   value = aws_cloudfront_distribution.assets.id
   24| }
   25| 
   26| output "deploy_role_arn" {
   27|   description = "Repo variable AWS_DEPLOY_ROLE_ARN."
   28|   value       = aws_iam_role.deploy.arn
   29| }
   30| 
   31| output "ecr_repository_url" {
   32|   value = aws_ecr_repository.api.repository_url
   33| }
   34| 
   35| # Everything deploy-api.yml needs to render infra/taskdef.json.tftpl
   36| # (repo variable TASKDEF_VARS, as JSON). Image is filled in per deploy.
   37| output "taskdef_vars" {
   38|   value = { for k, v in local.taskdef_vars : k => v if k != "image" }
   39| }
   40| 
   41| output "seed_task" {
   42|   description = "For scripts/sync-data.sh: aws ecs run-task parameters."
   43|   value = {
   44|     cluster         = aws_ecs_cluster.main.name
   45|     task_definition = aws_ecs_task_definition.seed.family
   46|     subnets         = var.subnet_ids
   47|     security_group  = aws_security_group.task.id
   48|   }
   49| }
```

## `infra/s3.tf`

```hcl
    1| # Two private buckets.
    2| #
    3| # simulacra-americana-data: the census-derived cache (NHGIS/IPUMS extracts are
    4| # "not for redistribution"), the EFS seed, and data backups. Created by hand to
    5| # take the pre-migration backups before anything else; adopted
    6| # here by the import block below.
    7| #
    8| # simulacra-americana-assets: the robot model, its paint set and the mirrored
    9| # portraits. Readable only by the CloudFront distribution (OAC).
   10| 
   11| import {
   12|   to = aws_s3_bucket.data
   13|   id = "simulacra-americana-data"
   14| }
   15| 
   16| resource "aws_s3_bucket" "data" {
   17|   bucket = "simulacra-americana-data"
   18|   tags   = { data = "census-derived-private" }
   19| }
   20| 
   21| resource "aws_s3_bucket_ownership_controls" "data" {
   22|   bucket = aws_s3_bucket.data.id
   23|   rule { object_ownership = "BucketOwnerEnforced" }
   24| }
   25| 
   26| resource "aws_s3_bucket_public_access_block" "data" {
   27|   bucket                  = aws_s3_bucket.data.id
   28|   block_public_acls       = true
   29|   block_public_policy     = true
   30|   ignore_public_acls      = true
   31|   restrict_public_buckets = true
   32| }
   33| 
   34| resource "aws_s3_bucket_server_side_encryption_configuration" "data" {
   35|   bucket = aws_s3_bucket.data.id
   36|   rule {
   37|     apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
   38|     bucket_key_enabled = true
   39|   }
   40| }
   41| 
   42| resource "aws_s3_bucket_versioning" "data" {
   43|   bucket = aws_s3_bucket.data.id
   44|   versioning_configuration { status = "Enabled" }
   45| }
   46| 
   47| # Only the task role (seed/sync) and this account's admins; never public, never
   48| # over plain HTTP.
   49| resource "aws_s3_bucket_policy" "data" {
   50|   bucket = aws_s3_bucket.data.id
   51|   policy = jsonencode({
   52|     Version = "2012-10-17"
   53|     Statement = [{
   54|       Sid       = "DenyInsecureTransport"
   55|       Effect    = "Deny"
   56|       Principal = "*"
   57|       Action    = "s3:*"
   58|       Resource  = [aws_s3_bucket.data.arn, "${aws_s3_bucket.data.arn}/*"]
   59|       Condition = { Bool = { "aws:SecureTransport" = "false" } }
   60|     }]
   61|   })
   62|   depends_on = [aws_s3_bucket_public_access_block.data]
   63| }
   64| 
   65| resource "aws_s3_bucket" "assets" {
   66|   bucket = "simulacra-americana-assets"
   67| }
   68| 
   69| resource "aws_s3_bucket_ownership_controls" "assets" {
   70|   bucket = aws_s3_bucket.assets.id
   71|   rule { object_ownership = "BucketOwnerEnforced" }
   72| }
   73| 
   74| resource "aws_s3_bucket_public_access_block" "assets" {
   75|   bucket                  = aws_s3_bucket.assets.id
   76|   block_public_acls       = true
   77|   block_public_policy     = true
   78|   ignore_public_acls      = true
   79|   restrict_public_buckets = true
   80| }
   81| 
   82| resource "aws_s3_bucket_server_side_encryption_configuration" "assets" {
   83|   bucket = aws_s3_bucket.assets.id
   84|   rule {
   85|     apply_server_side_encryption_by_default { sse_algorithm = "AES256" }
   86|   }
   87| }
   88| 
   89| resource "aws_s3_bucket_versioning" "assets" {
   90|   bucket = aws_s3_bucket.assets.id
   91|   versioning_configuration { status = "Enabled" }
   92| }
   93| 
   94| resource "aws_s3_bucket_policy" "assets" {
   95|   bucket = aws_s3_bucket.assets.id
   96|   policy = jsonencode({
   97|     Version = "2012-10-17"
   98|     Statement = [
   99|       {
  100|         Sid       = "CloudFrontOAC"
  101|         Effect    = "Allow"
  102|         Principal = { Service = "cloudfront.amazonaws.com" }
  103|         Action    = "s3:GetObject"
  104|         Resource  = "${aws_s3_bucket.assets.arn}/*"
  105|         Condition = { StringEquals = { "AWS:SourceArn" = aws_cloudfront_distribution.assets.arn } }
  106|       },
  107|       {
  108|         Sid       = "DenyInsecureTransport"
  109|         Effect    = "Deny"
  110|         Principal = "*"
  111|         Action    = "s3:*"
  112|         Resource  = [aws_s3_bucket.assets.arn, "${aws_s3_bucket.assets.arn}/*"]
  113|         Condition = { Bool = { "aws:SecureTransport" = "false" } }
  114|       }
  115|     ]
  116|   })
  117|   depends_on = [aws_s3_bucket_public_access_block.assets]
  118| }
```

## `infra/secrets.tf`

```hcl
    1| # The shell only. The value is put by hand, never through Terraform, so it
    2| # never lands in state or git. It is JSON with two fields:
    3| #   ANTHROPIC_API_KEY      the model key
    4| #   SIMULACRA_ACCESS_KEYS  a JSON object (as a string) of name → access key; a
    5| #                          request needs one to queue new text (serve/guard.ts)
    6| # docs/DEPLOY.md "Access keys" has the command.
    7| # The IPUMS/NHGIS key is only for rebuilding the cache on a laptop; never here.
    8| 
    9| resource "aws_secretsmanager_secret" "prod" {
   10|   name                    = "simulacra/prod"
   11|   description             = "Simulacra API runtime secrets (ANTHROPIC_API_KEY, SIMULACRA_ACCESS_KEYS)"
   12|   recovery_window_in_days = 7
   13| }
```

## `infra/taskdef.json.tftpl`

```
    1| {
    2|   "family": "simulacra-api",
    3|   "networkMode": "awsvpc",
    4|   "requiresCompatibilities": ["FARGATE"],
    5|   "runtimePlatform": { "cpuArchitecture": "ARM64", "operatingSystemFamily": "LINUX" },
    6|   "cpu": "${cpu}",
    7|   "memory": "${memory}",
    8|   "executionRoleArn": "${execution_role_arn}",
    9|   "taskRoleArn": "${task_role_arn}",
   10|   "volumes": [
   11|     {
   12|       "name": "state",
   13|       "efsVolumeConfiguration": {
   14|         "fileSystemId": "${efs_id}",
   15|         "transitEncryption": "ENABLED",
   16|         "authorizationConfig": { "accessPointId": "${access_point_id}", "iam": "ENABLED" }
   17|       }
   18|     }
   19|   ],
   20|   "containerDefinitions": [
   21|     {
   22|       "name": "api",
   23|       "image": "${image}",
   24|       "essential": true,
   25|       "portMappings": [{ "containerPort": 8080, "protocol": "tcp" }],
   26|       "linuxParameters": { "initProcessEnabled": true },
   27|       "stopTimeout": 30,
   28|       "mountPoints": [{ "sourceVolume": "state", "containerPath": "/state" }],
   29|       "environment": [
   30|         { "name": "NODE_ENV", "value": "production" },
   31|         { "name": "PORT", "value": "8080" },
   32|         { "name": "SIMULACRA_LOG", "value": "1" },
   33|         { "name": "SIMULACRA_AUTORUN", "value": "configs/live-1920.json" },
   34|         { "name": "SIMULACRA_AGENT", "value": "1" },
   35|         { "name": "SIMULACRA_AGENT_PUBLISH", "value": "ask" },
   36|         { "name": "SIMULACRA_PYTHON", "value": "/opt/venv/bin/python" },
   37|         { "name": "SIMULACRA_BUNDLES", "value": "/app/serve/bundles" },
   38|         { "name": "SIMHARNESS_CACHE", "value": "/state/cache" },
   39|         { "name": "SIMULACRA_DAILY_USD", "value": "20" },
   40|         { "name": "SIMULACRA_MONTHLY_USD", "value": "200" },
   41|         { "name": "SIMULACRA_RETAIN_DAYS", "value": "7" },
   42|         { "name": "TRUST_PROXY_HOPS", "value": "2" }
   43|       ],
   44|       "secrets": [
   45|         { "name": "ANTHROPIC_API_KEY", "valueFrom": "${secret_arn}:ANTHROPIC_API_KEY::" },
   46|         { "name": "SIMULACRA_ACCESS_KEYS", "valueFrom": "${secret_arn}:SIMULACRA_ACCESS_KEYS::" }
   47|       ],
   48|       "logConfiguration": {
   49|         "logDriver": "awslogs",
   50|         "options": {
   51|           "awslogs-group": "${log_group}",
   52|           "awslogs-region": "${region}",
   53|           "awslogs-stream-prefix": "api"
   54|         }
   55|       }
   56|     }
   57|   ]
   58| }
```

## `infra/terraform.tfvars.example`

```
    1| # Copy to terraform.tfvars (gitignored) and fill in.
    2| 
    3| # The AWS account this stack deploys to. The provider refuses any other account.
    4| aws_account_id = "123456789012"
    5| 
    6| alert_email = "alerts@example.com"
    7| 
    8| # The deploy role's trusted sub: the repo's immutable subject prefix, as GitHub
    9| # reports it (GET repos/<owner>/<repo>/actions/oidc/customization/sub), plus main.
   10| # Only a workflow running on main can assume the role; a branch, tag, pull
   11| # request or environment gets a different sub.
   12| github_oidc_sub = "repo:<owner>@<owner-id>/<repo>@<repo-id>:ref:refs/heads/main"
```

## `infra/variables.tf`

```hcl
    1| variable "domain" {
    2|   description = "The site's apex domain (DNS hosted at Vercel)."
    3|   type        = string
    4|   default     = "simulacraamericana.com"
    5| }
    6| 
    7| variable "subnet_ids" {
    8|   description = "Default-VPC public subnets for the ALB, the task and EFS (the auth server's two AZs, us-east-1a/b)."
    9|   type        = list(string)
   10|   default     = ["subnet-8c3db5ea", "subnet-35f36514"]
   11| }
   12| 
   13| variable "image" {
   14|   description = "The API image for the FIRST task-definition revision only. CI registers every later one from infra/taskdef.json.tftpl; the service ignores task-definition drift."
   15|   type        = string
   16|   default     = "public.ecr.aws/docker/library/busybox:latest"
   17| }
   18| 
   19| variable "task_cpu" {
   20|   type    = number
   21|   default = 1024
   22| }
   23| 
   24| variable "task_memory" {
   25|   description = "MiB. The worker loads pandas/scipy plus a run's draws alongside Node."
   26|   type        = number
   27|   default     = 4096
   28| }
   29| 
   30| variable "aws_account_id" {
   31|   description = "The AWS account this stack deploys to; the provider refuses any other."
   32|   type        = string
   33|   validation {
   34|     condition     = can(regex("^[0-9]{12}$", var.aws_account_id))
   35|     error_message = "aws_account_id must be a 12-digit AWS account ID."
   36|   }
   37| }
   38| 
   39| variable "alert_email" {
   40|   description = "Subscriber for the alarm topic. SNS emails a confirmation link that must be clicked."
   41|   type        = string
   42| }
   43| 
   44| variable "monthly_budget_usd" {
   45|   description = "AWS Budgets alert threshold for this stack (AWS spend only; Anthropic spend is alerted in the Anthropic console)."
   46|   type        = number
   47|   default     = 150
   48| }
   49| 
   50| variable "github_oidc_sub" {
   51|   description = "The deploy role's trusted OIDC sub, matched exactly: repo:<owner>@<owner-id>/<repo>@<repo-id>:ref:refs/heads/main. Read the prefix from GET repos/<owner>/<repo>/actions/oidc/customization/sub; repo:owner/name:... silently never matches."
   52|   type        = string
   53|   validation {
   54|     condition     = !strcontains(var.github_oidc_sub, "*") && endswith(var.github_oidc_sub, ":ref:refs/heads/main")
   55|     error_message = "github_oidc_sub must name main exactly (…:ref:refs/heads/main), with no wildcard."
   56|   }
   57| }
   58| 
   59| variable "cors_origins" {
   60|   description = "Origins allowed to fetch robot assets (three.js fetches GLBs and textures cross-origin)."
   61|   type        = list(string)
   62|   # The site, plus local builds (pnpm serve :8790, vite dev :5173, vite preview :4173)
   63|   # so the 3D robot loads when the page is run on a laptop.
   64|   default = ["https://simulacraamericana.com", "http://localhost:8790", "http://localhost:5173", "http://localhost:4173"]
   65| }
```

## `infra/vercel-dns.sh`

```bash
    1| #!/usr/bin/env bash
    2| # Every DNS record the AWS side needs, added in Vercel DNS (the zone lives
    3| # there; scope camerons-projects-2a650f0d). Prints the commands by default;
    4| # --apply runs them. These change production DNS, so check the dry run first.
    5| #
    6| #   infra/vercel-dns.sh certs [--apply]      before the full apply: CAA + ACM validation
    7| #   infra/vercel-dns.sh endpoints [--apply]  after it: api. -> ALB, assets. -> CloudFront
    8| #
    9| # The zone before any change:
   10| #   CAA   @  0 issue "pki.goog" | "sectigo.com" | "letsencrypt.org"   (Vercel defaults)
   11| #   ALIAS @  cname.vercel-dns-016.com.
   12| #   ALIAS *  cname.vercel-dns-016.com.
   13| # The explicit api/assets/_validation names below take precedence over the *
   14| # wildcard. Without the amazon.com CAA record ACM never issues.
   15| set -euo pipefail
   16| 
   17| DOMAIN=simulacraamericana.com
   18| MODE=${1:-}
   19| APPLY=${2:-}
   20| cd "$(dirname "$0")"
   21| out() { terraform output -json "$1"; }
   22| 
   23| run() {
   24|   if [ "$APPLY" = "--apply" ]; then "$@"; else printf '%q ' "$@"; echo; fi
   25| }
   26| 
   27| # A name relative to the zone ("_abc.api.simulacraamericana.com." -> "_abc.api").
   28| rel() { local n=${1%.}; echo "${n%.$DOMAIN}"; }
   29| 
   30| case "$MODE" in
   31|   certs)
   32|     run vercel dns add "$DOMAIN" '@' CAA '0 issue "amazon.com"'
   33|     out acm_validation_records | python3 -c '
   34| import json, sys
   35| for r in json.load(sys.stdin).values():
   36|     print(r["name"], r["value"])' | while read -r name value; do
   37|       run vercel dns add "$DOMAIN" "$(rel "$name")" CNAME "${value%.}"
   38|     done
   39|     ;;
   40|   endpoints)
   41|     run vercel dns add "$DOMAIN" api CNAME "$(out api_alb_dns_name | tr -d '"')"
   42|     run vercel dns add "$DOMAIN" assets CNAME "$(out assets_cloudfront_domain | tr -d '"')"
   43|     ;;
   44|   *)
   45|     echo "usage: $0 certs|endpoints [--apply]" >&2
   46|     exit 2
   47|     ;;
   48| esac
   49| if [ "$APPLY" = "--apply" ]; then vercel dns ls "$DOMAIN"; fi
```

## `infra/versions.tf`

```hcl
    1| # Simulacra Americana's AWS stack: the simulation API (ECS Fargate behind an
    2| # ALB, state on EFS), the assets CDN (CloudFront over a private S3 bucket) and
    3| # the private census-derived data bucket. Same account and region as the
    4| # Partyhat auth server, but nothing here references or modifies its resources;
    5| # the only shared object read is the account's GitHub OIDC provider.
    6| #
    7| # State lives in s3://simulacra-americana-tfstate (infra/bootstrap.sh creates it).
    8| # Apply order and the DNS steps between applies: docs/DEPLOY.md, "Stand-up".
    9| 
   10| terraform {
   11|   required_version = ">= 1.10"
   12|   required_providers {
   13|     aws = { source = "hashicorp/aws", version = "~> 6.0" }
   14|   }
   15|   backend "s3" {
   16|     bucket       = "simulacra-americana-tfstate"
   17|     key          = "prod/terraform.tfstate"
   18|     region       = "us-east-1"
   19|     encrypt      = true
   20|     use_lockfile = true
   21|   }
   22| }
   23| 
   24| provider "aws" {
   25|   region              = "us-east-1"
   26|   allowed_account_ids = [var.aws_account_id]
   27|   default_tags {
   28|     tags = { project = "simulacra-americana", managed-by = "terraform" }
   29|   }
   30| }
   31| 
   32| data "aws_caller_identity" "current" {}
   33| data "aws_region" "current" {}
   34| 
   35| locals {
   36|   account_id = data.aws_caller_identity.current.account_id
   37|   region     = data.aws_region.current.region
   38|   name       = "simulacra"
   39| }
```

## `package.json`

```json
    1| {
    2|   "name": "synthetic-voters-toy",
    3|   "private": true,
    4|   "version": "0.1.0",
    5|   "type": "module",
    6|   "packageManager": "pnpm@9.3.0",
    7|   "engines": { "node": ">=22" },
    8|   "scripts": {
    9|     "dev": "vite dev",
   10|     "build": "vite build",
   11|     "serve": "tsx serve/index.ts",
   12|     "prepare": "svelte-kit sync || true",
   13|     "check": "svelte-kit sync && svelte-check --tsconfig ./tsconfig.json --fail-on-warnings",
   14|     "lint": "biome lint --error-on-warnings .",
   15|     "size": "tsx scripts/size-check.ts",
   16|     "test": "vitest run",
   17|     "test:py": "python3 -m pytest -q",
   18|     "gate": "pnpm lint && pnpm check && pnpm size && pnpm test && pnpm test:py"
   19|   },
   20|   "dependencies": {
   21|     "express": "^5.3.0",
   22|     "lucide-svelte": "^0.562.0",
   23|     "three": "^0.181.2",
   24|     "zod": "^4.6.7"
   25|   },
   26|   "devDependencies": {
   27|     "@biomejs/biome": "^2.2.0",
   28|     "@sveltejs/adapter-static": "^3.0.11",
   29|     "@sveltejs/kit": "^2.70.4",
   30|     "@sveltejs/vite-plugin-svelte": "^5.0.0",
   31|     "@types/express": "^5.0.3",
   32|     "@types/node": "^22.15.0",
   33|     "@types/three": "^0.181.0",
   34|     "svelte": "^5.0.0",
   35|     "svelte-check": "^4.1.0",
   36|     "tsx": "^4.20.0",
   37|     "typescript": "^5.8.0",
   38|     "vite": "^6.4.6",
   39|     "vitest": "^4.1.12"
   40|   },
   41|   "pnpm": {
   42|     "onlyBuiltDependencies": ["esbuild", "@biomejs/biome"],
   43|     "auditConfig": { "ignoreCves": ["CVE-2026-128120"] }
   44|   }
   45| }
```

## `pyproject.toml`

```toml
    1| [build-system]
    2| requires = ["setuptools>=69"]
    3| build-backend = "setuptools.build_meta"
    4| 
    5| [project]
    6| name = "synthetic-voters-toy-harness"
    7| version = "0.1.0"
    8| description = "The simulation harness behind /api/simulacra: a calibrated backbone decides the counts, LLM agents supply paired changes and quotes."
    9| requires-python = ">=3.12"
   10| dependencies = [
   11|     "numpy>=2.0",
   12|     "pandas>=2.2",
   13|     "scipy>=1.13",
   14| ]
   15| 
   16| [project.optional-dependencies]
   17| test = ["pytest>=8.0"]
   18| # Only the paid stages (ask, research, whatif) import the SDK, lazily; CI never needs it.
   19| llm = ["anthropic>=1.0"]
   20| build = ["pyreadr>=0.5"]
   21| 
   22| [tool.setuptools]
   23| packages = ["simharness"]
   24| 
   25| [tool.pytest.ini_options]
   26| testpaths = ["tests"]
```

## `requirements.lock`

```
    1| # The harness's runtime dependencies for the API image (pyproject.toml plus the llm extra),
    2| # frozen from a clean Python 3.13 venv. anthropic must support speed='fast'.
    3| annotated-types==0.8.0
    4| anthropic==1.10.0
    5| anyio==4.15.1
    6| docstring_parser==0.18.0
    7| h11==0.16.0
    8| httpcore2==2.13.1
    9| httpx2==2.13.1
   10| idna==3.20
   11| jiter==0.17.0
   12| numpy==2.5.3
   13| pandas==3.0.6
   14| pydantic==2.13.5
   15| pydantic_core==2.46.5
   16| python-dateutil==2.9.0.post0
   17| scipy==1.18.1
   18| six==1.17.0
   19| sniffio==1.3.1
   20| truststore==0.10.4
   21| typing-inspection==0.4.4
   22| typing_extensions==4.16.0
```
