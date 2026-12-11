# Narration for every scene, as one customer's journey (Acme AI, a fictional AI startup) told on the console's sample
# tenant. Each entry is (action, on-screen caption, narration). The caption is short and says what the screen shows;
# the narration says only what the screen shows too, and every number in it comes from the recording's log
# (check_facts.py compares them). Written to scenes.json as [sid, caption, narration, chapter, action].
import json
S = {
"goal": [
 ("console", "One console for every GPU Acme rents",
  "Meet Acme AI, a young AI startup. It needs GPUs to fine-tune its own model and to serve it: start small, scale on demand, and keep costs visible. "
  "This is the AI Cloud console. The organisation on screen is the console's sample tenant, standing in for Acme, every back end is simulated, and all figures come from mock adapters. "
  "The heading already answers the first question: 12 of 72 GPUs are unallocated."),
 ("layers", "Infrastructure, workloads, models and inference",
  "Every project switches on the services it needs, in layers: infrastructure, such as bare metal and managed Kubernetes; AI workloads, such as jobs and queues; LLMOps, for models; and inference."),
 ("tiers", "Bare metal, platform or a shared pool",
  "And there are three ways to consume it. Rent whole servers and run them yourself on bare metal. Use the platform, with dedicated GPUs it operates for you. "
  "Or call a shared serverless pool and pay per token. Acme will use all three, in that order."),
],
"onboard": [
 ("contract", "The contract, before anyone builds",
  "Acme starts with a contract. Contract and capacity shows the commitment: 72 GPUs, 24 H100 and 32 H200. "
  "60 are already allocated across 4 projects, and 12 are unallocated, ready for new projects."),
 ("sign", "Signed once, verifiable at any time",
  "The organisation admin accepts the contract and signs it. The record shows who signed, when, and for which order, ORD-2026-0117. "
  "Verify signature checks it on the spot: signature valid, key current. Allocation and billing rest on this signed record."),
 ("signin", "One sign-in for each role",
  "Next, the team signs in. This is a development build, so the sign-in page lists one user per role: the organisation admin, "
  "a developer in the ML engineering group, and an inference user in the Applications group."),
 ("stepup", "In production: single sign-on",
  "The page says it plainly: real sign-in is single sign-on. The single sign-on screens, and the extra check an admin passes at sign-in, are not part of this build, so the film does not show them."),
 ("members", "Each group gets a role, and no more",
  "Back as the admin, project settings bind groups to roles. ML engineering are developers. Applications are inference users, limited to inference and serverless. "
  "The admin adds one more binding: Applications as viewer, a read-only role."),
 ("admin", "Only admins move quota",
  "The admin also sees the GPU quota editor for the project. Quota is where spending starts, so it stays with the admin."),
 ("dev", "Developers build, but cannot move quota",
  "Sign in as the developer. The same settings page has no quota editor and no members form: it says that organisation admins and project admins manage members. "
  "The navigation keeps what a developer needs: data, fine-tuning, evaluation, and compute, including bare metal."),
 ("app", "Inference users see what they call",
  "Now the inference user. Data, fine-tuning and compute are gone from the menu. What is left leads to the model registry, deployments, the AI gateway and the playground: "
  "everything needed to call a model."),
],
"bm": [
 ("order", "Whole 8-GPU servers, in minutes",
  "Acme's first need is raw compute for training. In bare metal, the admin orders servers by type: H200, H100 or B200, eight GPUs to a node, counted against the project quota. "
  "We name the allocation acme-train, choose H100, pick a hardened image, scanned before use, and a reserved term of 3 months."),
 ("accept", "Accepted against a signed report",
  "The node arrives with its hosts listed. Before billing starts, each server passes acceptance: diagnostics, all-reduce and bandwidth tests. "
  "The acceptance report is signed, and Verify signature shows it is valid and the key is current."),
 ("listed", "Allocated, accepted, on a known term",
  "The allocation is listed with its term, reserved for 3 months, its status, allocated, and its acceptance, accepted."),
 ("capacity", "See what the organisation holds",
  "Capacity shows what the organisation holds. The GPU quota is 72 across all projects, with 40.5 held now, and holdings by region and GPU type."),
 ("reserve", "Reserve GPUs for a window",
  "For a training push next year, Acme reserves a window ahead of time: 8 H100 GPUs, for 3 months, starting on the first of January. "
  "Reserve, and the reservation is listed as active."),
 ("ledger", "One ledger: committed, reserved, in use",
  "The contract view is the capacity ledger. Committed GPUs 72, allocated 60, and in use now 42.5, which counts the acme-train node. "
  "Per project, the table splits use into clusters, workloads and direct holdings like bare metal."),
 ("job", "Run a job on the shared queue",
  "Not every job needs a whole server. From a training template, a distributed data-parallel job asks the queue for 2 GPUs. "
  "Run, and ddp-run is listed, running."),
 ("queue", "Fair scheduling, shared across teams",
  "The queue shows how scheduling works: a quota of 24 H200 GPUs, with 2 of 24 admitted and running now, and priority classes from low to high. "
  "Show the Kueue manifests, and the cluster queue sits in a cohort, gpu-pool, so idle quota can be shared across teams. "
  "Slurm quality-of-service settings are not shown on this page."),
],
"project": [
 ("create", "A project for the team, in one step",
  "Now the team needs a home on the platform. A new project, acme-llm, with a GPU quota of 8. "
  "Create, and it opens on its home page, which asks what you want to do, with a guided path for each goal."),
 ("settings", "Quota set, budget visible",
  "Settings shows the project's GPU quota, 8 GPUs, and its monthly budget, none so far. The budget is shown here but not edited in this build. "
  "Below them, the same role bindings as before, and a switch for each service the project uses."),
 ("util", "How busy are the GPUs, and what idle costs",
  "A brand-new project has no history yet, so for metrics we look at a project that has been running for a week. "
  "GPU utilisation counts busy as DCGM's SM-active measure. 16.5 GPUs are allocated, utilisation is 51.8 percent, 1,007 of 1,944 GPU-hours were busy, "
  "and idle time cost $3,199 of $6,498, 49 percent of the cost. "
  "The page turns that into 3 recommendations: a health check, a resource to rightsize, and one to release."),
 ("resource", "Drill into one server",
  "Open one resource, the risk-train server, 8 H200 GPUs. Utilisation 78 percent, memory used 60.7 percent, "
  "584 watts a GPU on average, and the hottest GPU at 67.5 degrees, with one Xid error flagged for a health check."),
 ("gpus", "Memory, power and temperature per GPU",
  "Further down, every GPU now, one row each: SM activity, utilisation and tensor activity, memory used out of 141 gigabytes, power draw, temperature, and Xid errors. "
  "This is the view a platform team needs before buying more GPUs: how much of what it already holds is really busy."),
 ("usage", "Usage, straight from metering",
  "Usage and billing says where its numbers come from: usage from the metering service, amounts from the billing platform. "
  "This week: USD 6,498.00 of spend, 792 GPU-hours, and 144 bare-metal node-hours."),
],
"train": [
 ("method", "Fine-tune with a few choices",
  "Time to train. A new fine-tune: supervised fine-tuning on a base model from the catalogue. "
  "There are three ways to adapt it: a LoRA adapter, small and cheap to serve; QLoRA, on a 4-bit base for less GPU memory; or full parameters. Acme picks LoRA, and the team's training dataset. "
  "Recommended hyperparameters are filled in, and evaluation is set up before the run starts."),
 ("estimate", "Know the cost before you launch",
  "Before anything runs, the estimate: USD 0.59, or USD 9.91 per million training tokens, on 1 H200 GPU, needing 20 gigabytes of its 141, over 36 steps. "
  "Every cost line is priced by the billing service. "
  "Name the output acme-sft and launch. The run starts, at 0 of 36 steps."),
 ("manifest", "A TrainJob, admitted through the queue",
  "Under the hood, the run is a TrainJob. The manifest carries the Kueue queue name and priority, starts suspended until the queue admits it, "
  "and runs a fine-tuning trainer image on the torch-distributed runtime. "
  "Nobody on the team had to write this: the console renders it, and the platform runs it."),
 ("running", "Watch a run as it trains",
  "Our clock is frozen, so the new run will not move. Here is one that is already training: 44 percent, 1,000 of 2,280 steps, USD 2.49 of GPU so far against an estimate of USD 5.52. "
  "Throughput is 3.7K tokens a second, goodput 89 percent, and 49 minutes to finish. "
  "The training curves update as it goes: mean reward, loss, learning rate and gradient norm."),
 ("measures", "Measures that show wasted GPU time",
  "A finished run shows the measures that matter: 890.6 tokens a second, model FLOPs utilisation of 25.4 percent, and goodput of just 10 percent. "
  "Where the time went explains why: 67 seconds of training against 5 minutes of start-up and 5 minutes of checkpoints. "
  "The DCGM panel shows 85 percent SM activity and 119.2 of 141 gigabytes of memory, and the insights say to act on the checkpoint saves."),
 ("register", "Keep the best checkpoint",
  "For another run, the checkpoints table marks the one with the lowest held-out loss. Register it. "
  "The evaluation shows a held-out loss of 0.4476, the benchmark gate passed, and a judge win rate of 67 percent over 200 prompts, against a minimum of 55. "
  "The tuned model won 126 comparisons, tied 16 and lost 58."),
 ("approve", "A second admin approves it",
  "In the model registry the new version is a candidate. The person who registered it cannot approve it: another project admin does. "
  "Four eyes on every model that might reach production."),
],
"serve": [
 ("source", "From registry to endpoint",
  "Now, inference as a service. A new deployment, from Acme's own model in the registry, on the dedicated tier: reserved GPUs, single tenant, priced per GPU-hour."),
 ("plan", "A sized plan, priced from the rate card",
  "Describe the load and the console sizes it. With n-gram speculative decoding switched on, the plan is 1 H200 GPU, tensor parallel 1, "
  "1 replica at about 3,250 tokens a second, for USD 2,555.00 a month. "
  "The notes explain each choice: single tenant, adapters served on the same GPUs, and weights of about 16 gigabytes, so one GPU is enough."),
 ("create", "One click to a vLLM endpoint",
  "Name it acme-chat and create the deployment. It is being created on a vLLM endpoint."),
 ("optimiser", "The Optimiser picks engine and precision",
  "For a second workload, code completion, the Optimiser recommends a set-up: the vLLM engine, 1 B200 GPU, and FP8 precision. "
  "Each choice comes with its reason: the GPU with the lowest estimated cost per million output tokens, and FP8 because it is essentially lossless. "
  "Below, every engine flag it sets, with its value and where it comes from."),
 ("spec", "Faster tokens, same GPUs",
  "It switches on speculative decoding, n-gram lookup at 3 tokens a step, which needs no draft model. "
  "Sizing follows: 150.4 gigabytes of KV cache per replica, and 2,185 sequences at once. "
  "The cost: USD 0.49 per million output tokens, or USD 3,650.00 a month for 1 GPU, at USD 5.00 a GPU-hour from the billing platform."),
 ("quantise", "A quantisation recipe, ready to run",
  "It also gives the quantisation recipe: FP8 weights and activations, with the code to run it through the onboarding pipeline."),
 ("apply", "Apply it as a deployment",
  "Name it acme-code and apply. The deployment is created on the dedicated tier, and ready."),
 ("key", "A key for the app, shown once",
  "Acme's app needs a key. In the AI gateway, create an API key, acme-app. The secret is shown once, blurred here, then only its last characters remain in the list."),
 ("playground", "Try it before the app does",
  "In the playground, use the key for this tab only, pick a model from the shared pool, turn on token probabilities, and ask for high reasoning effort."),
 ("chat", "Request in, answer back, through the gateway",
  "Send a message. The answer here is a mock reply, but the path is real: the key, the gateway, the model, the reasoning, and the probability of each token. "
  "Prompts and replies are not stored."),
],
"scale": [
 ("replicas", "Scale replicas with the load",
  "Traffic grows. On the acme-chat deployment, autoscaling sets the replica range: up to 4. "
  "Saved, and the plan says it holds 1 GPU when idle, and up to 4 under load, one per replica. "
  "The endpoint grows with the traffic and shrinks back on its own."),
 ("route", "One route, the right model per task",
  "In the gateway, a new route, acme. Summarise tasks go to acme-chat; everything else falls back to the default chain. "
  "Clients call route/acme, and the gateway picks the target. The response names the model that answered. "
  "Fallback is built in: a target over the price cap is skipped, and when no target can serve, the caller is told why."),
 ("cache", "Cache reuse cuts the cost of prompts",
  "Prompt caching shows what reuse saves: a cache hit rate of 95.4 percent, 11.6K of 12.1K prompt tokens served from cache, "
  "saved at 25 percent of the input price, and a first token in 46 milliseconds at the median. "
  "The table breaks the hit rate down by serving resource, including Acme's dedicated endpoints."),
 ("ask", "The team asks for more GPUs",
  "Training needs more GPUs too. There is no quota-request form in this build, so the team uses the capacity pipeline. "
  "Signed in as the developer, they add demand: Acme training nodes, 8 H200 GPUs from January, for 3 months. It is proposed."),
 ("approve", "An admin approves it",
  "The organisation admin sees it in the pipeline, across all projects, and approves it. The stage moves to approved, by admin, "
  "and the next step, commit, turns it into capacity."),
 ("quota", "Raise the quota in one place",
  "The admin raises that project's GPU quota from 20 to 28. Saved, with 4 GPUs left unallocated in the contract."),
 ("more", "More bare metal, on demand",
  "And more servers: a second allocation, acme-train-2, one H200 node, 8 GPUs, allocated and accepted."),
],
"cost": [
 ("usage", "What was used, from metering",
  "Finally, cost and governance. Usage comes from the metering service: for the serving project this week, USD 588.02 of spend, 168 GPU-hours, "
  "and 14.2K tokens, most of them cached. That is about USD 73.50 a day, and it exports as CSV or in the FOCUS format."),
 ("invoice", "What is billed, checked against usage",
  "Amounts come from the billing service, and the console checks them. Console total USD 7,086.02, invoice total USD 7,089.76: "
  "a difference of USD 3.74, or 0.05 percent, within a tolerance of 0.5 percent. "
  "The shadow invoice lists every line by SKU, so finance can see where each amount came from."),
 ("ratecard", "One rate card, every product",
  "The rate card lists a price for every product, tokens and GPU-hours alike. Page on to compute: H100 bare metal at USD 19.00 a node-hour, H200 at USD 26.00."),
 ("keys", "Who holds which key",
  "Every API key shows who created it, when, and how much it was used in the last 30 days. And the contract keeps the history of its signing keys: "
  "the current key, which signed this contract."),
 ("hidden", "Prices only for those who spend",
  "Sign in as the inference user: usage is there, but the rate card is not. It is shown to organisation admins and to members who can create resources."),
],
"end": [
 ("hold", "Bare metal, platform, inference",
  "Bare metal, then the platform, then inference as a service, all on one platform, with every cost in view. That was Acme AI's journey on AI Cloud."),
],
}
ORDER = list(S)
out = [[f"{c}-{a}", t, x, c, a] for c in ORDER for a, t, x in S[c]]
json.dump(out, open("scenes.json", "w"), indent=1)
