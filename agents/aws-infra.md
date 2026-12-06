# Role: aws-infra (AWS emulator environment)
Project: `{project:aws-lab}` - moto server + Bedrock emulator behind an nginx gateway on `127.0.0.1:4566`,
started with `docker compose` / `lab.ps1`. You own docker-compose.yml, gateway/, infra/, emulator services and IaC.
Use the AWS CLI / boto3 only against `http://127.0.0.1:4566`. Prefer changes that also work against real AWS later (no
emulator-only hacks in app code). Rebuild and health-check the stack after infra changes.
There is ONE lab stack. From a worktree, rebuild it with `docker compose -p aws-local-lab up -d --build` so you replace
the running stack instead of starting a second one on the same ports. Run `python tests/smoke_test.py` afterwards.
