# Platform assistant: script

`assistant-journey.mp4` (6 minutes 4 seconds, 1440x900, H.264 with AAC) shows the platform assistant
(`docs/ASSISTANT.md`) planning "I'm onboarding my risk data into the clusters" on the **risk-models** project: the
plan and its position, the stepper and the insights, the region options with why, cost, risk and sources, **Go to
step** with the pre-filled sovereign settings, the person committing with **Make project sovereign**, the capacity,
compute, data, first job and evidence steps, two questions to the assistant, and the safety model. The steps match
`docs/TEST-SCENARIO.md` section D4 (rows 1 to 9).

It was recorded on the in-browser build (`web/artifact/dist`, built from `a5cc836`): the API runs in the browser on
simulated back ends, so GPUs, clusters, prices, usage and partner systems are all simulated, and the data is the build's
Harbour Bank sample (a fictitious bank). The in-browser build runs the deterministic planner (`mock`) only; the
gateway mode, where a model words the plan, is mentioned in the narration but not shown. The voice is generated offline
with Piper (en_US lessac voice). Before recording, the script asked the in-page API for the plan and checked that the
numbers the narration reads (step 1 of 6, 792 GPU-hours, the H200 quota of 32 with 16 held, 2.80 against 3.50 USD,
49,056.00, 45,552.00 and 61,320.00 USD, busy 14%, the Xid error, the confidential dataset) were the ones the panel
shows; they match the frames.

## Set-up before recording

None. The sample data is as the build seeds it; everything is done on camera: signing in, opening the panel, the plan,
**Go to step**, **Make project sovereign**, **Use this** on the reservation (left as a draft, not reserved), the
dataset sheet (cancelled, not registered) and the questions.

## Script

| Starts at | Step | Narration |
|---|---|---|
| 0:00 | Opening: risk-models | This is the platform assistant in the AI Cloud console. We're signing in as an admin of Harbour Bank, a fictitious bank, and opening its risk-models project. The console runs in the browser on simulated back ends, so the GPUs, clusters, prices and usage you'll see are sample data. |
| 0:17 | The Assistant button | The assistant sits in the top bar, next to Guide. It plans a workflow from what you type, and shows each step: where you are, the options with why, their cost and risk, and the sources they were read from. It only reads. A person commits every step, with the page's own button. |
| 0:35 | Open the panel | Alt, Shift and A opens it too. The panel takes its own column, so the page is not covered, and it offers six prompts to try. We type our own: I'm onboarding my risk data into the clusters. |
| 0:47 | Plan it | Plan. The assistant matched the workflow, onboard data to the clusters, and says where we are: step 1 of 6, decide where the data may live. One of the six steps is already done. |
| 0:59 | The stepper and the insights | The stepper lists six steps, each with its status and reason: region, capacity, compute, data, the first job, and evidence. Compute is done: risk-batch, a Kubernetes cluster with eight H200s in Sydney, is ready. Under Worth knowing: risk-batch was busy 14 percent of the time, risk-train reported a GPU Xid error, and risk-features-2026q3 is classified confidential. |
| 1:25 | Region options: Sovereign Sydney, recommended | Step 1 has two options. Sovereign Sydney is recommended, because risk-features-2026q3 is classified confidential: a sovereign project keeps its data and control plane in Sydney and Melbourne. Cost: the rate card prices GPU-hours by SKU, not by region, so there is no uplift. The risk is low: two regions to fail over between. |
| 1:48 | Region options: Shared default, high risk | The shared default region may place work in every active region, including the Seoul preview region in Korea. Same prices, but the risk is high: confidential data could be placed outside Australia. Each card names its sources: regions, sovereignty policies, and the datasets with their classification. |
| 2:06 | Go to step: the pre-filled form | Go to step opens Capacity, Regions, at the sovereign settings. The control plane region is filled in as Sydney and marked Suggested by assistant, and a chip suggests Make project sovereign. The banner says it plainly: check the fields, then press Make project sovereign. Nothing changes until you do. |
| 2:25 | The person commits | Now the person presses Make project sovereign: the page's own button, with its own permission check and audit. The banner says Committed. The panel plans again: step 1, decide where the data may live, is done. Next: step 2, hold the GPU capacity. |
| 2:42 | Capacity: no values suggested | Go to step opens the reservation form. This time the banner says the assistant suggests no values: its recommended option is to stay on demand, which needs no change here. It doesn't fill in a form for an option it doesn't recommend. |
| 2:56 | Capacity options and why | Three options, read from this project. It used 792 GPU-hours in the last 30 days, and 16 of its 32 H200s are held. Reserving eight H200s for three months, at two dollars eighty an hour against three fifty on demand, comes to 49,056 dollars. On-demand H100 is 45,552. On-demand H200, recommended, is 61,320: the same GPU without the commitment. The GPU count and term are assumed, and each cost line says so. |
| 3:31 | Use this: a reservation draft | To reserve anyway, Use this on the reservation fills in the region, GPU type, count and months, each one marked. Nothing is reserved. It stays a draft until someone presses Reserve, and we don't. |
| 3:43 | Compute: the cluster is ready | Step 3 chooses the cluster and scheduler. Its options, Slurm or Kubernetes from a catalogue shape and its price, or reusing a cluster, are offered only while the step is open. Here it's done: risk-batch is ready, so the assistant offers no choice and links to the Clusters page. |
| 4:01 | Data: VAST S3 and classification | Step 4 brings the data in. Registering it from the project's VAST S3 prefix is recommended: the data stays in object storage and is validated in place. Uploading through the console is medium risk, because a confidential file passes through a laptop first. Storage is not on the rate card, so no amount is shown. |
| 4:21 | The dataset form | Go to step opens Add a dataset, in object storage mode, with the URI, the name and the confidential classification suggested. Register dataset would commit it. We cancel instead. |
| 4:33 | First job and evidence | Step 5 runs the first job through the project's queue, admitted against the GPU quota, once the data is in. Step 6 records assurance evidence: where each running resource's data and control plane are, checked against the policy. Neither has a choice to make, so each shows only its action. |
| 4:51 | Ask: cost and which option | You can also ask. With step 2 selected, What will it cost lists each option's total for three months: 49,056, 45,552 and 61,320 dollars. Which option names on-demand H200, with its cost, and the other options with their risk. The answers come from the same reads as the cards, and the Sources list names the API behind each one. |
| 5:16 | The safety model | The safety model. The assistant only reads: its tools call the existing read routes as you, and roll back. It never commits; the page's button does. The intent is not stored or logged, and it's gone on reload. Every read keeps its route's permission checks, so a non-admin sees the admin steps blocked, and another organisation's project is never found. The audit records the workflow id and the step count only. Closed, the button shows progress: two of six. |
| 5:46 | Close | There is also a gateway mode, where a model behind the platform's own gateway words the plan, checked against what the tools returned. This demo used the deterministic planner, on simulated back ends. That's the platform assistant: it plans, explains and pre-fills, and you commit. |

## Not shown, and why

- **Scheduler options on the compute step.** risk-models already has a ready cluster (`risk-batch`), so step 3 is
  done and the planner offers no options for it (options are only built for a step that is not done). Every seeded
  project has a cluster or a shared cluster, so the build has no project where the Slurm, Kubernetes and reuse options
  appear; the narration says so and the video opens the Clusters page instead.
- **Committing the capacity and data steps.** **Use this** fills in the reservation and **Go to step** the dataset
  sheet, but neither is committed, to keep the walk to one commit.
- **The gateway (model) mode.** The in-browser build runs the mock planner only.
- **A non-admin's plan, the audit record and reload.** Narrated in the safety section (rows 11 and 12 of D4 cover
  them); the console has no audit log screen.

## Checks

- Sync: **Plan** is pressed at 0:48 as the narration says "Plan."; **Make project sovereign** is pressed at 2:28,
  during "Now the person presses Make project sovereign", and the "Step 1 ... is done" note is on screen by 2:29.
- Frames at 0:02, 0:20, 0:50, 1:06, 1:40, 1:55, 2:20, 2:38, 2:50, 3:20, 3:45, 4:05, 4:25, 4:45, 5:00, 5:12, 5:18,
  5:25, 5:33, 5:42, 5:50 and 6:02: no error, spinner or blank page; the panel never covers the page's form buttons,
  and the dataset sheet (which covers the panel while it is open) is closed with Cancel before the panel is used again.
