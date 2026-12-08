# CLI: `aicloud`

`cli/aicloud_cli`, built on the Python SDK with `argparse`. Run it from the repository with `cli/aicloud` (set
`PYTHON` to a Python with `httpx`), or install it: `pip install ./sdk/python ./cli`.

## Sign in

    export AICLOUD_TOKEN=<your token>
    aicloud login --api-url https://api.example.test

`login` checks the token (it prints your organisation) and saves the API URL and the name of the token variable in
`~/.config/aicloud/config.json` (`AICLOUD_CONFIG` to move it). It does not save the token unless you pass
`--token <value>`; then the file is made readable by you only. `--token-env NAME` reads the token from another
variable. `AICLOUD_API_URL` and `--api-url` override the saved URL.

## Commands

Project-scoped commands take `-p/--project <name or id>` (or `AICLOUD_PROJECT`). Every command takes `-o table`
(default) or `-o json`.

| Command | Does |
|---|---|
| `aicloud projects list` | Projects you can see |
| `aicloud projects create NAME [--services a,b] [--gpu-quota N] [--environment E] [--cluster NAME_OR_ID]` | Create a project (organisation admins) |
| `aicloud endpoints list -p P` | Endpoints in a project |
| `aicloud endpoints create -p P NAME [--type dedicated\|serverless\|batch] [--gpu-type H200] [--gpus-per-replica N] [--min-replicas N] [--max-replicas N] [--engine vllm\|nim]` | Create an endpoint |
| `aicloud endpoints deploy -p P ENDPOINT (--model NAME \| --version-id ID) [--strategy replace\|canary] [--traffic-percent N]` | Deploy a model's latest version, or a given version |
| `aicloud endpoints delete -p P ENDPOINT` | Delete an endpoint |
| `aicloud keys list -p P` / `keys create -p P NAME [--scope inference]` / `keys revoke -p P KEY_ID` | API keys. `create` always prints JSON with the one-time `secret` |
| `aicloud bare-metal order -p P NAME --gpu-type H200 [--nodes N] [--image-id ID] [--term on_demand\|reserved\|committed] [--term-months N]` | Order whole GPU servers |
| `aicloud bare-metal list -p P` / `bare-metal release -p P ALLOCATION_ID` | List or release |
| `aicloud clusters list -p P` / `clusters create -p P NAME --shape SHAPE [--region R] [--version V] [--nodes N]` | Managed clusters from catalogue shapes |
| `aicloud clusters scale -p P CLUSTER --nodes N` / `clusters delete -p P CLUSTER` | Scale or delete (name or id) |
| `aicloud slurm submit -p P --cluster C --name N --script FILE\|- [--partition X] [--nodes N] [--gpus-per-node N] [--time-limit MIN]` | Submit a Slurm batch script (`-` reads stdin) |
| `aicloud slurm list -p P --cluster C` | Jobs on a Slurm cluster |
| `aicloud batch submit FILE\|- [--completion-window 24h]` | Batch inference over a JSONL file (OpenAI batch lines, or plain chat bodies). Uses `AICLOUD_API_KEY` |
| `aicloud batch status BATCH_ID [--results [--errors]]` | Status, or the output (error) lines |
| `aicloud chat --model M [--system S] [--max-tokens N] "message"` | One chat completion. Uses `AICLOUD_API_KEY` |

## Output and exit codes

Tables show the main columns; `-o json` prints the API's full JSON (for `jq`). Exit codes: `0` success, `1` an API
or connection error printed as `error: <code>: <message>` on stderr, `2` a usage error.

    aicloud endpoints list -p demo -o json | jq -r '.[] | select(.status=="ready") | .model'

## Tests

`cli/tests` drive `main()` against the real API in-process with mock adapters:

    PYTHONPATH=api:sdk/python:cli api/.venv/bin/python -m pytest cli/tests
