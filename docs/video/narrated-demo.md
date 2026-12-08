# Narrated demo: script

`narrated-demo.mp4` (about 2 minutes 35 seconds) runs the console against the API in mock mode
(`AUTH_MODE=mock`, mock adapters): training, the model's replies, GPUs and partner systems are simulated. The voice is
generated offline with Piper (en_US lessac voice).

| Starts at | Step | Narration |
|---|---|---|
| 0:01 | Account | This is the AI Cloud console. An operator has already set up the Harbour Bank account: the organisation, its billing account, and the services it is entitled to. The administrator signs in through single sign-on. |
| 0:15 | Project workspace | First, we create a project. A project is the team's workspace, where resources, GPU quota, and permissions live. We call it demo lab, and give it a quota of twenty-four GPUs. |
| 0:28 | Adding data | Next, we add data. We upload a file of support conversations. The console checks the format, counts the training examples, and reports any problems before training starts. |
| 0:39 | Model | The model catalogue lists open models, with their licence and provenance. Only models with an approved licence can be fine-tuned or deployed. We will start from Qwen two point five. |
| 0:51 | Training | Now we fine-tune. We pick the base model, our dataset, and the LoRA settings, and start the job. It runs on the training cluster, and the console follows its progress step by step. |
| 1:05 | Evaluation and approval | When training finishes, the new version is evaluated against its base model. It passes the quality gate, so we approve it for deployment. |
| 1:15 | Inference | We create an endpoint and deploy the approved version. In the playground, a chat goes through the gateway to the model, and the reply comes back with its token counts. |
| 1:27 | Tokens and the API | Every request is tokenised and metered by the gateway: input tokens, cached tokens, and output tokens. Applications call the same models with an API key, in OpenAI or Anthropic format. Serverless models are priced per million tokens. |
| 1:43 | Bare metal | For customers who want whole servers, bare metal is self-service. We order an H100 node. It comes from hosts that passed burn-in, on the tenant's own network overlay. The acceptance report is signed, and billing starts from the moment the node is accepted. |
| 1:59 | AI workloads | AI workloads run on managed Kubernetes and Slurm. We create a Slurm cluster and submit a batch job, launch a distributed training job from a template, which waits in the project's queue, and open a JupyterLab workspace for interactive work. |
| 2:15 | Usage and billing | Finally, usage. The metering system reports GPU hours, node hours, and tokens for every resource, and the billing platform prices them. The console total matches the invoice, and a daily reconciliation checks the ledger against billing and inventory. That is the platform, end to end, from account to invoice. |
