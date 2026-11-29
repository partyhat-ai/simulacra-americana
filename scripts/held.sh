#!/usr/bin/env bash
# Approve or reject what the research agent built, in production. Production holds every
# bundle the agent builds (SIMULACRA_AGENT_PUBLISH=ask); nothing it builds goes live until
# a person runs `approve` here. Each command is a one-off ECS task of the API's own task
# definition (the deployed code, the same EFS state, the same env), whose command is
# `python -m simharness.run <stage>`; it prints the task's output from CloudWatch.
#
#   scripts/held.sh list                       every held bundle: why it waits, what it would put live,
#                                              its checks, and the review agent's verdict and findings
#   scripts/held.sh trace <trace>              the research and review agents' steps for one text
#   scripts/held.sh approve <trace> [--force]  re-run the checks against what is served now; if they
#                                              pass (or --force), put the bundle live
#   scripts/held.sh reject <trace> "<why>"     drop it; its what-if leaves the year's config
#
# Authentication is AWS IAM: the caller needs ecs:RunTask on the simulacra-api task definition,
# iam:PassRole on its two roles, and logs:GetLogEvents on /ecs/simulacra. The router has no
# approval endpoint, and no agent tool can approve (simharness/agent.py, "Approval of a held
# bundle"). approve and reject record the caller's ARN in the trace (--by).
set -euo pipefail

REPO=$(cd "$(dirname "$0")/.." && pwd)
FAMILY=${SIMULACRA_TASK_FAMILY:-simulacra-api}
LOG_GROUP=${SIMULACRA_LOG_GROUP:-/ecs/simulacra}
test "$(aws sts get-caller-identity --query Account --output text)" = "${AWS_ACCOUNT_ID:?set AWS_ACCOUNT_ID to the target AWS account}"
WHO=$(aws sts get-caller-identity --query Arn --output text)
ID_RE='^[0-9]{8}T[0-9]{6}Z-[0-9a-f]{8}$'

# run <arg>...: a one-off task running `python -m simharness.run <arg>...`; prints its output, exits with its code.
run() {
  local o cluster subnets sg overrides arn task code
  o=$(cd "$REPO/infra" && terraform output -json seed_task)
  cluster=$(jq -r .cluster <<<"$o")
  subnets=$(jq -r '.subnets | join(",")' <<<"$o"); sg=$(jq -r .security_group <<<"$o")
  # One JSON string per argument (a reason with quotes stays one argument).
  overrides=$(printf '%s\n' "$@" | jq -R . | jq -cs '{containerOverrides: [{name: "api", command: (["/opt/venv/bin/python", "-m", "simharness.run"] + .)}]}')
  arn=$(aws ecs run-task --cluster "$cluster" --task-definition "$FAMILY" --launch-type FARGATE \
    --network-configuration "awsvpcConfiguration={subnets=[$subnets],securityGroups=[$sg],assignPublicIp=ENABLED}" \
    --overrides "$overrides" --query 'tasks[0].taskArn' --output text)
  echo "started $arn ($*); waiting" >&2
  aws ecs wait tasks-stopped --cluster "$cluster" --tasks "$arn"
  code=$(aws ecs describe-tasks --cluster "$cluster" --tasks "$arn" --query 'tasks[0].containers[0].exitCode' --output text)
  task=${arn##*/}
  # The entrypoint echoes the worker's log too ([worker] lines); only the command's own output is shown.
  aws logs get-log-events --log-group-name "$LOG_GROUP" --log-stream-name "api/api/$task" --start-from-head \
    --query 'events[].message' --output text | tr '\t' '\n' | grep -v '^\[worker\] ' || true
  [ "$code" = "0" ] || { echo "task exited $code" >&2; exit 1; }
}

need_id() { [[ "${1:-}" =~ $ID_RE ]] || { echo "need a trace id like 20261128T120000Z-0123abcd" >&2; exit 2; }; }

case "${1:-}" in
  list)    run held ;;
  trace)   need_id "${2:-}"; run trace --id "$2" ;;
  approve)
    need_id "${2:-}"
    if [ "${3:-}" = "--force" ]; then run approve --id "$2" --force --by "$WHO"; else run approve --id "$2" --by "$WHO"; fi ;;
  reject)
    need_id "${2:-}"; [ -n "${3:-}" ] || { echo "reject needs a reason" >&2; exit 2; }
    run reject --id "$2" --why "$3" --by "$WHO" ;;
  *) sed -n '2,19p' "$0"; exit 2 ;;
esac
