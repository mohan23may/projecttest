# Platform assistant: script

`assistant-journey.mp4` (6 minutes 22 seconds, 1440x900, H.264 with AAC) shows the platform assistant
(`docs/ASSISTANT.md`) planning "I'm onboarding my risk data into the clusters" on the **risk-models** project: the
plan and its position, the stepper and the insights (the Xid error as Critical), the region options with why, cost,
risk and sources, **Go to step** with the pre-filled sovereign settings, the person committing with **Make project
sovereign**, the capacity step and the rule behind its recommendation, the compute step's options kept for review,
the data step's **Finish an upload**, the first job and evidence steps, two questions to the assistant, and the safety
model. The steps match `docs/TEST-SCENARIO.md` section D4 (rows 1 to 9 and 12).

It was recorded on the in-browser build (`web/artifact/dist`, built from `d955e9b`): the API runs in the browser on
simulated back ends, so GPUs, clusters, prices, usage and partner systems are all simulated, and the data is the build's
Harbour Bank sample (a fictitious bank). The in-browser build runs the deterministic planner (`mock`) only; the
gateway mode, where a model words the plan, is mentioned in the narration but not shown. The voice is generated offline
with Piper (en_US lessac voice, high-quality model) without clipping, and mixed to -16 LUFS with peaks below -3 dBFS (AAC 192 kbit/s, 48 kHz). A few clips are sped up by at most 4% so the voice stays in step with the screen.

The simulated metering adds GPU-hours as the clock moves, so the page clock was held at the moment of loading for the
recording (Playwright's fixed time; timers keep running). Before recording, the script asked the in-page API for the
plan and two answers and stopped unless the numbers the narration reads were the ones the panel shows: step 1 of 6 and
"1 of 6 steps is done", 792 GPU-hours, about 2,409 over 3 months, 8,431.50 against 49,056.00 USD, break-even at 14,016
GPU-hours, the H200 quota of 32 with 16 held, 2.80 against 3.50 USD, the on-demand cards at 6,263.40 and 8,431.50 USD
"at your use", Reuse risk-batch (recommended, already in place, 0.00 USD extra), the Slurm and Kubernetes clusters at
15,184.00 and 20,440.00 USD for 1 month, the data options in order (finish the upload, register a new dataset, upload
at medium risk), busy 14%, the Xid error as critical, the confidential dataset, and the answers' amounts and sources.
After the questions it read the answer on screen again and found the same numbers. They match the frames.

## Set-up before recording

None. The sample data is as the build seeds it; everything is done on camera: signing in, opening the panel, the plan,
**Go to step**, **Make project sovereign**, **Use this** on the reservation (left as a draft, not reserved), the
dataset sheet (**Check upload** refused because no file is at the location; then cancelled) and the questions.

## Script

| Starts at | Step | Narration |
|---|---|---|
| 0:00 | Opening: risk-models | This is the platform assistant in the AI Cloud console. We sign in as an admin of Harbour Bank, a fictitious bank, and open its risk-models project, where the dataset risk-features-2026q3 is registered, awaiting upload. The back ends are simulated, so the GPUs, clusters, prices and usage you'll see are sample data. |
| 0:21 | The Assistant button | The assistant sits in the top bar, next to Guide. It plans a workflow from what you type, and shows each step: where you are, the options with why, their cost and risk, and the sources they were read from. It only reads. A person commits every step, with the page's own button. |
| 0:38 | Open the panel | Alt, Shift and A opens it too. The panel takes its own column, so the page is not covered, and it offers six prompts to try. We type our own: I'm onboarding my risk data into the clusters. |
| 0:50 | Plan it | Plan. The assistant matched the workflow, onboard data to the clusters, and says where we are: step 1 of 6, decide where the data may live. 1 of 6 steps is done. |
| 1:02 | The stepper and the insights | The stepper lists six steps, each with its status and reason: region, capacity, compute, data, the first job, and evidence. Compute is done: risk-batch, a Kubernetes cluster with eight H200s in Sydney, is ready. Under Worth knowing: risk-batch was busy 14 percent of the time. risk-train reported a GPU Xid error, marked Critical, in red. And risk-features-2026q3 is classified confidential. |
| 1:29 | Region options: Sovereign Sydney, recommended | Step 1 has two options. Sovereign Sydney is recommended, because risk-features-2026q3 is classified confidential: a sovereign project keeps its data and control plane in Sydney and Melbourne. Cost: the rate card prices GPU-hours by SKU, not by region, so there is no uplift. The risk is low: two regions to fail over between. |
| 1:53 | Region options: Shared default, high risk | The shared default region may place work in every active region, including the Seoul preview region in Korea. Same prices, but the risk is high: confidential data could be placed outside Australia. Each card names its sources, parted by a middle dot: regions, sovereignty policies, and the datasets with their classification. |
| 2:12 | Go to step: the pre-filled form | Go to step opens Capacity, Regions, at the sovereign settings. The control plane region is filled in as Sydney and marked Suggested by assistant, and a chip suggests Make project sovereign. The banner says it plainly: check the fields, then press Make project sovereign. Nothing changes until you do. |
| 2:31 | The person commits | Now the person presses Make project sovereign: the page's own button, with its own permission check and audit. The banner says Committed. The panel plans again: step 1, decide where the data may live, is done. Next: step 2, hold the GPU capacity. |
| 2:48 | Capacity: no values suggested | Go to step opens the reservation form. The banner says the assistant suggests no values: its recommended option is to stay on demand, which needs no change here. It doesn't fill in a form for an option it doesn't recommend. |
| 3:01 | Capacity: the rule and the numbers | Why on demand? The recommended card states the rule: reserve only when the use you expect would cost more on demand than the reservation commits you to. This project used 792 GPU-hours in the last 30 days, about 2,409 over three months: 8,431.50 dollars on demand, against 49,056 committed for eight reserved H200s. The reservation pays off only from 14,016 GPU-hours. The on-demand cards are priced at your use: H100 at 6,263.40. The GPU count and term are assumed, and each card says so. |
| 3:40 | Use this: a reservation draft | To reserve anyway, Use this on the reservation fills in the region, GPU type, count and months, each one marked. Nothing is reserved. It stays a draft until someone presses Reserve, and we don't. |
| 3:53 | Compute: reuse risk-batch, then new clusters | Step 3, the cluster and scheduler, is done, but its options stay for review. Reuse risk-batch comes first: recommended, already in place, at no extra cost. Then new clusters: Slurm with eight H100s at 15,184 dollars a month, or Kubernetes with eight H200s at 20,440. The step stays done. |
| 4:15 | Data: finish the upload first | Step 4 brings the data in. risk-features-2026q3 is registered as confidential, but no file has arrived, so the recommended option is to finish its upload, keeping its name and classification. Registering a new dataset comes second, and a console upload third, at medium risk. |
| 4:34 | The dataset sheet: Finish an upload | Go to step opens Add a dataset in Finish an upload mode, with the dataset and its location suggested. The sheet stops at the panel's edge, so both stay usable. In this simulated build no file has been put there, so Check upload refuses: upload missing, nothing has been uploaded yet. Nothing half-done is used. We cancel. |
| 4:54 | First job and evidence | Step 5 runs the first job through the project's queue, admitted against the GPU quota, once the data is in. Step 6 records assurance evidence: where each running resource's data and control plane are, checked against the policy. Neither has a choice to make, so each shows only its action. |
| 5:12 | Ask: plain answers with their sources | You can also ask. With step 2 selected, What will it cost answers in plain sentences: 49,056 dollars for the reservation, 6,263.40 and 8,431.50 on demand, at your use. Which option suggests on-demand H200, with the rule behind it. Under each answer, only the sources it used. |
| 5:35 | The safety model | The safety model. The assistant only reads: its tools call the existing read routes as you, and roll back. It never commits; the page's button does. The intent is not stored or logged, and it's gone on reload. Every read keeps its route's permission checks, so a non-admin sees the admin steps blocked, and another organisation's project is never found. The audit records the workflow id and the step count only. Closed, the button shows progress: two of six. |
| 6:04 | Close | There is also a gateway mode, where a model behind the platform's own gateway words the plan, checked against what the tools returned. This demo used the deterministic planner, on simulated back ends. That's the platform assistant: it plans, explains and pre-fills, and you commit. |

## Not shown, and why

- **Committing the capacity, compute and data steps.** **Use this** fills in the reservation and **Go to step** the
  dataset sheet, but neither is committed, to keep the walk to one commit. **Use this** on a new cluster is pointed at,
  not pressed.
- **A finished upload.** The simulated build has no file at the dataset's location, so **Check upload** is refused
  (`upload_missing`) on camera; a successful check is not shown.
- **The gateway (model) mode.** The in-browser build runs the mock planner only.
- **A non-admin's plan, the audit record and reload.** Narrated in the safety section (rows 11 and 13 of D4 cover
  them); the console has no audit log screen.

## Checks

- Sync: **Plan** is pressed at 0:51 as the narration says "Plan."; **Make project sovereign** is pressed at 2:33,
  during "Now the person presses Make project sovereign", and the "Step 1 ... is done" note is on screen by 2:34.
- Frames every 12 seconds from 0:02 to 6:14 (32 frames), and at 0:50, 0:51, 0:52, 0:53, 2:32, 2:33, 2:34, 2:35 and
  2:36: no error, spinner or blank page apart from the `upload_missing` refusal the narration describes; the panel
  never covers the page's form buttons, and the dataset sheet ends at the panel's edge.
