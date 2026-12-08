# Getting started

## 1. An API to talk to

Production: your organisation's API URL and an access token from the console. Development, on your own machine:

    cd api
    python -m venv .venv && .venv/bin/pip install -r requirements.txt
    AUTH_MODE=mock .venv/bin/uvicorn app.main:app --port 8000

The development API seeds an organisation "Harbour Bank" with an admin `admin@harbourbank.test`; its token is
`dev:admin@harbourbank.test`. An operator entitles the organisation to the services you will use (on the development API):

    ORG=$(curl -s -H "Authorization: Bearer dev:admin@harbourbank.test" localhost:8000/v1/organisation | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
    curl -s -X PUT localhost:8000/v1/internal/organisations/$ORG/entitlements -H "X-Operator-Key: dev-operator-key" \
      -H "Content-Type: application/json" -d '{"services": ["k8s", "slurm", "gpu_instances", "models", "inference", "serverless", "bare_metal"]}'

## 2. Point the tools at it

    export AICLOUD_API_URL=http://localhost:8000
    export AICLOUD_TOKEN=dev:admin@harbourbank.test          # never commit tokens; use your shell or a secret manager

## 3. Deploy a model and call it

With the CLI (run from the repository with `cli/aicloud`, or `pip install ./sdk/python ./cli`):

    aicloud login
    aicloud projects create demo --services inference,models --gpu-quota 8 --cluster shared-serve
    aicloud endpoints create -p demo chat --gpu-type H200
    aicloud endpoints deploy -p demo chat --model llama-3.1-8b-instruct
    aicloud keys create -p demo my-app            # prints the secret once
    export AICLOUD_API_KEY=<the secret>
    aicloud chat --model demo/chat "Hello"

Or all of it declaratively with OpenTofu: [provider.md](provider.md) and `terraform-provider/examples/full-deployment`.

## 4. Use any OpenAI client for inference

The data plane is OpenAI-compatible at `<api>/v1/inference`:

    from openai import OpenAI
    client = OpenAI(base_url="http://localhost:8000/v1/inference", api_key=os.environ["AICLOUD_API_KEY"])
    client.chat.completions.create(model="demo/chat", messages=[{"role": "user", "content": "Hello"}])

Next: [auth.md](auth.md) for roles and keys, [sdk.md](sdk.md), [cli.md](cli.md).
