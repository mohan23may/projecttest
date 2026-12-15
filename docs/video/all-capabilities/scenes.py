# Captions and narration for every scene. Harbour Bank, the console's sample tenant, is the customer throughout.
# Each chapter starts with its card (read from chapters.json) and ends on an "Outcome" scene. Every name, number and
# label the narration or a caption uses is on the screen during that scene: check_screen.py checks it against what
# the recording saw. Each entry is (action, caption, narration); scenes.json gets [sid, caption, narration, chapter, action].
import json
M = json.load(open("chapters.json"))

def card(c):
    m = M[c]
    if m.get("recap"):
        return ("card", "", f"Chapter {m['n']}: {m['title']}. " + " ".join(v for k, v in m["recap"]))
    return ("card", "", f"Chapter {m['n']}: {m['title']}. Objective: {m['objective']} Outcome: {m['outcome']}")

S = {
"goal": [
 ("console", "Harbour Bank on AI Cloud",
  "This is the AI Cloud console, signed in as admin@harbourbank.test. "
  "The heading shows Harbour Bank on usage billing, with 12 of 72 GPUs unallocated, and the projects below."),
 ("layers", "Services, chosen per project",
  "Each project picks its services from the 13 in the plan: infrastructure, AI workloads, LLMOps, inference, and operate."),
 ("tiers", "Bare metal, platform, inference as a service",
  "The three offers meet when a model is deployed. Serverless is inference as a service, priced per token. "
  "Dedicated and shared fleet are the platform, priced per GPU-hour. Self-managed on bare metal is whole servers, per node-hour. "
  "As the sidebar says, the data is simulated in the browser: every figure in this film comes from mock adapters."),
 ("outcome", "Outcome: three offers, one console",
  "Outcome: every tier on one page, and you can move up a tier later."),
],
"org": [
 ("contract", "The contract and its GPUs",
  "The contract is on the Contract and capacity tab, awaiting sign-off, for order ORD-2026-0117. "
  "It commits 72 GPUs: 24 H100 and 32 H200. 60 are allocated to 4 projects, 12 are unallocated, and 34.5 are in use."),
 ("sign", "Sign it, then verify it",
  "The organisation admin accepts the contract and confirms. It now reads: signed by admin@harbourbank.test, on 9 Dec 2026. "
  "Verify signature: signature valid, key current."),
 ("terms", "Terms of the order",
  "The terms of the order set the organisation up: the services ordered, shared and connected tenancy, not sovereign, and usage billing."),
 ("regions", "Regions and sovereignty",
  "Regions and sovereignty lists where the bank can run: Sydney, the default; Melbourne; and Seoul, partner capacity, in preview. "
  "The organisation's sovereign setting is not set."),
 ("outcome", "Outcome: contract signed, 12 GPUs unallocated",
  "Outcome: the contract is signed and verified, with 12 GPUs unallocated for new projects."),
],
"roles": [
 ("signin", "One sign-in page",
  "Everyone signs in on one page. This build uses development sign-in, with one user per role: "
  "the organisation admin of Harbour Bank, a developer in the ML engineering group, and an inference user in the Applications group."),
 ("stepup", "Real sign-in is single sign-on",
  "The page says it: real sign-in is single sign-on. In production that is Keycloak. It is not part of this build, so it is not shown."),
 ("members", "Roles are given to groups",
  "Signed in as the admin, the support-assistant settings give roles to groups. ML engineering is developer, with all services enabled. "
  "Applications is inference user, limited to inference and serverless. A new binding is a group and a role: project admin, developer, inference user or viewer."),
 ("admin", "The admin sets the GPU quota",
  "Only an admin sees the GPU quota editor. This project's quota is 8 GPUs."),
 ("dev", "A developer builds, but cannot change quota",
  "Signed in as the developer, the same page has no quota editor and no members form: organisation admins and project admins manage members. "
  "The menu keeps data, fine-tune, evaluate, and compute: bare metal, clusters and workloads."),
 ("app", "An inference user calls models",
  "Signed in as the inference user, the menu shrinks: model registry, model library, deployments, AI gateway and playground, and the operate pages."),
 ("outcome", "Outcome: each role sees only what it needs",
  "Outcome: a menu shaped by each role."),
],
"bm": [
 ("order", "Order whole GPU servers",
  "For training, the bank rents whole servers in the my-lab project. Order bare-metal servers offers 8-GPU nodes: H200, H100 or B200. "
  "We name it harbour-train, pick H100, a hardened image from the scanned list, and a reserved term of 3 months."),
 ("accept", "Accepted before billing starts",
  "The node arrives with its host, h100-01. Before billing starts it passes acceptance. "
  "The acceptance report is signed, and Verify signature shows it valid, with the key current."),
 ("listed", "Allocated and accepted",
  "Allocations lists harbour-train: 1 node, 8 GPUs, reserved for 3 months, allocated and accepted."),
 ("capacity", "Quotas and holdings",
  "Quotas and reservations shows a GPU quota of 72 across all projects, 40.5 GPUs held, and the holdings by region and GPU type."),
 ("reserve", "Reserve GPUs for a window",
  "To be sure of capacity next year, the bank reserves 8 H100 GPUs for 3 months, starting 1 Jan 2027. "
  "The reservation is listed as active, from 1 Jan to 1 Apr."),
 ("ledger", "The capacity ledger",
  "Back on the contract: 72 committed, 60 allocated, and 42.5 in use, which now counts my-lab's node. "
  "In use by project splits clusters, workloads and direct holdings."),
 ("job", "A job on the shared queue",
  "Not every job needs a whole server. In platform-lab, the PyTorch DDP template asks the queue for 2 GPUs. Run, and ddp-run is running."),
 ("queue", "Kueue queue and cohort",
  "The queue admits it: a GPU quota of 24 H200, 2 GPUs of 24 admitted, and priority classes low, normal and high. "
  "The Kueue manifests put the cluster queue in the cohort gpu-pool."),
 ("outcome", "Outcome: 8 × H100 reserved from 1 Jan",
  "Outcome: the reservation is active, 8 H100 GPUs from 1 Jan, next to what the bank holds today."),
],
"project": [
 ("create", "A project in one step",
  "A new project, harbour-llm, with a GPU quota of 8 and all 13 services in the plan. Create, and it opens on its home page."),
 ("settings", "Quota and budget",
  "Its settings show the GPU quota, 8 GPUs, and the monthly budget: none."),
 ("util", "How busy the GPUs are",
  "A new project has no history, so for metrics we open risk-models. Busy means DCGM SM active. "
  "16.5 GPUs are allocated, utilisation is 51.8%, 1,007 of 1,944 GPU-hours were busy, and idle cost $3,199 of $6,498."),
 ("resource", "One server in detail",
  "One resource, risk-train, 8 H200: utilisation 78%, memory used 60.7%, 584 W a GPU on average, and 1 Xid error, with a health check."),
 ("gpus", "Memory and power per GPU",
  "GPUs now lists every GPU: SM active, memory used of 141 GB, power and temperature."),
 ("usage", "Usage from metering",
  "Usage and billing names its sources: metering for usage, the billing platform for amounts. "
  "Over 7 days: USD 6,498.00, 792 GPU-hours, and 144 bare-metal node-hours."),
 ("outcome", "Outcome: harbour-llm, with an 8-GPU quota",
  "Outcome: harbour-llm is listed with its quota of 8, and the metrics are one click away."),
],
"train": [
 ("method", "Choose the method",
  "In support-assistant, a new fine-tune: supervised fine-tuning, a base model from the catalogue, and LoRA, small adapter weights. "
  "QLoRA and full parameter are the other choices. The training dataset is support-chats, 200 rows."),
 ("estimate", "Know the cost before launch",
  "The estimate: USD 0.59, on 1 H200, 20 GB needed, 36 steps over 180 training rows. "
  "We name the output harbour-sft and launch: status training, 0 of 36 steps."),
 ("manifest", "A TrainJob through the queue",
  "It runs as a TrainJob. The manifest carries the Kueue queue name and priority, and starts suspended until the queue admits it."),
 ("running", "A run in training",
  "Here is a run already in training, fee-maths-grpo: 44%, 1,000 of 2,280 steps, USD 2.49 so far against an estimate of USD 5.52. "
  "Its curves show mean reward."),
 ("measures", "Measures that matter",
  "A finished run, support-70b-qlora: 890.6 tokens a second, model FLOPs utilisation of 25.4%, and goodput of 10%. "
  "DCGM shows 85% SM active and 119.2 of 141 GB used."),
 ("register", "Register the best checkpoint",
  "For support-tone-dpo, the checkpoint with the lowest held-out loss is registered. "
  "Evaluation: held-out loss 0.4476, the benchmark gate passed, and a judge win rate of 67% over 200 prompts."),
 ("approve", "A second admin approves",
  "In the model registry the new version is a candidate. You registered this version: another project admin approves it."),
 ("outcome", "Outcome: model registered, awaiting approval",
  "Outcome: support-tone-dpo has a registered candidate, waiting for another project admin."),
],
"serve": [
 ("source", "From the registry to an endpoint",
  "A new deployment from our own model, support-assistant-lora, on the Dedicated tier: reserved GPUs, single tenant, per GPU-hour."),
 ("plan", "Sized and priced",
  "With N-gram speculative decoding on, the plan is 1 H200, tensor parallel 1, 1 replica at about 3,250 tokens a second, "
  "for USD 2,555.00 a month."),
 ("create", "Create the endpoint",
  "The review shows the vLLM chart. We name it harbour-chat and create the deployment: harbour-chat is being created."),
 ("optimiser", "The Optimiser recommends",
  "For a code workload, the Optimiser recommends vLLM, 1 B200, and FP8 precision, each with its reason."),
 ("spec", "Speculative decoding and cost",
  "Speculative decoding: ngram, 3 tokens per step, with no draft model. "
  "Cost: USD 0.49 per 1M output tokens, USD 3,650.00 a month, at USD 5.00 per GPU-hour from the billing platform."),
 ("quantise", "Quantisation recipe",
  "The quantisation recipe: FP8 W8A8, with the code to run it through the onboarding pipeline."),
 ("apply", "Apply it",
  "We name it harbour-code and apply: harbour-code created on the dedicated tier, ready."),
 ("key", "An inference key, shown once",
  "In the AI gateway, create an API key, harbour-app. This is the only time the key is shown; the console keeps the last four characters only."),
 ("playground", "Try it in the playground",
  "In the playground the key is used for this tab only. We pick a model, show token probabilities, and set reasoning effort to high."),
 ("chat", "A request through the gateway",
  "A mock reply comes back through the gateway, with its reasoning and token probabilities. "
  "Prompts and replies are not stored."),
 ("outcome", "Outcome: endpoints live, key working",
  "Outcome: a key that works through the gateway, used for this tab only."),
],
"scale": [
 ("replicas", "Scale replicas with load",
  "Traffic grows. On harbour-chat, autoscaling sets max replicas to 4: it holds 1 GPU when idle, up to 4 under load."),
 ("route", "Route each task",
  "In the gateway, a new route, harbour: summarise tasks go to harbour-chat, and everything else to the default chain, support-chat. "
  "Clients call route/harbour, and fallback is built in."),
 ("cache", "Savings from the prompt cache",
  "Prompt caching: a hit rate of 95.4%, 11.6K of 12.1K prompt tokens cached, USD 0.0008 saved at 25% of the input price, "
  "and a first token in 46 ms."),
 ("ask", "A developer asks for GPUs",
  "Training needs more GPUs. Signed in as the developer, in risk-models, the team adds demand to the pipeline: "
  "Harbour training nodes, 8 × H200 from Jan 2027, for 3 months. It is proposed."),
 ("approve", "The admin approves",
  "Now a second person signs in: the organisation admin. The pipeline lists the demand from every project, with its stage. The admin approves it, and the stage reads approved, by admin."),
 ("quota", "Quota from 20 to 28",
  "The admin raises the risk-models quota from 20 to 28 GPUs, with 4 GPUs left unallocated."),
 ("more", "One more node",
  "And one more server: harbour-train-2, 1 H200 node, 8 GPUs, allocated and accepted."),
 ("outcome", "Outcome: risk-models quota is 28 GPUs",
  "Outcome: the contract's project table shows risk-models with a GPU quota of 28."),
],
"cost": [
 ("usage", "What was used",
  "Usage for support-assistant over 7 days: USD 588.02, about USD 73.50 a day, 168 GPU-hours, and 14.2K tokens, 11.2K of them cached. "
  "It exports as CSV or FOCUS 1.4."),
 ("invoice", "What was billed",
  "Invoices and reconciliation: console total USD 7,086.02, invoice total USD 7,089.76, a difference of USD 3.74, within tolerance. "
  "The shadow invoice lists every SKU."),
 ("ratecard", "Prices, per product",
  "The rate card prices every product. Page on to compute: node.H100.bare_metal at USD 19.00 per node-hour, node.H200.bare_metal at USD 26.00."),
 ("keys", "Who holds which key",
  "API keys shows who created each key, when, and its use in the last 30 days. The contract keeps its signing keys: current, signed this."),
 ("hidden", "Prices only for those who spend",
  "Signed in as the inference user, usage is there but the rate card is not: it is shown to organisation admins and to members who can create resources."),
 ("outcome", "Outcome: usage, bills, prices and keys on record",
  "Outcome: the rate card is shown to organisation admins and to members who can create resources."),
],
"sell": [
 ("accounts", "The commercial team's view",
  "On the operator console, Commercial lists every customer account. Harbour Bank is not set: all tiers are open. The sales lead signs in."),
 ("propose", "Propose a plan",
  "The sales lead sets Harbour Bank on Growth, with the batch, background and standard tiers and 500 million tokens a month, and sends it for approval."),
 ("approve", "A second person approves",
  "The change waits for approval, and its proposer cannot approve it. The commercial director approves it, and Harbour Bank shows its three tiers."),
 ("plan", "The customer sees its plan",
  "On Service tiers, Harbour Bank sees its plan: Growth, with batch, background and standard. Priority is marked not in your plan."),
 ("rafay", "Rafay screens are labelled",
  "Clusters and Workloads carry the Rafay label in the menu, and the screen says what Rafay provides: managed Kubernetes."),
 ("outcome", "Outcome: plan approved, Rafay screens labelled",
  "Outcome: Harbour Bank's Growth plan is approved by a second person, priority is outside the plan, and Rafay's screens are labelled."),
],
"clouds": [
 ("connect", "Connect an inference cloud",
  "On Inference clouds, the partner lead connects Fireworks AI as fw, in the United States, with one model. No key is typed in: the connection names the secret PROVIDER_KEY_FIREWORKS, and the console shows it as not set."),
 ("grant", "Ask for a customer's access",
  "Check connection answers connected; this demo calls no provider. The partner lead asks for Harbour Bank's access, which now waits for approval."),
 ("approve", "A second person approves",
  "The partner lead cannot approve their own request. The commercial director approves it, and one customer is approved."),
 ("customer", "The customer sees the model",
  "On AI gateway, Connect, Harbour Bank sees ext/fw/chat-large from Fireworks AI, marked leaves our GPUs, with a notice that requests pass through the provider."),
 ("call", "Same key, same gateway",
  "The code sample calls ext/fw/chat-large with the usual base URL and key. Tokens are metered on their own lines and priced in the billing platform."),
 ("outcome", "Outcome: an external model, approved per customer",
  "Outcome: Fireworks AI is connected without a key in the console, Harbour Bank is approved by a second person, and it calls ext/fw/chat-large through the same gateway."),
],
"end": [],
}
ORDER = list(S)
out = []
for c in ORDER:
    for a, t, x in [card(c)] + S[c]:
        out.append([f"{c}-{a}", t, x, c, a])
json.dump(out, open("scenes.json", "w"), indent=1)
