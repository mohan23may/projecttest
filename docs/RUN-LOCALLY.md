# Run the whole platform on your own computer

This starts the console on your PC with **real** training and serving instead of mocks:

1. **Upload** training data in the browser: a chat file (`.jsonl`), a document (`.pdf`, `.docx`, `.txt`, `.md`,
   `.html`, `.csv`, `.json`) or a `.zip` of a whole folder.
2. **Fine-tune** a Qwen model with LoRA. You pick the model and settings, then watch the progress bar and the live
   trainer log.
3. **Evaluate and approve** the new version.
4. **Deploy** it to an endpoint.
5. **Chat** with it in the playground. Answers come from the base model plus your trained adapter.
6. See the **usage** it recorded: GPU-seconds and tokens.

Everything stays on your computer in the `local-data` folder. The only download is the base model from Hugging Face.

## What you need

| | |
|---|---|
| Python | 3.10 to 3.13, from https://www.python.org/downloads/. On Windows, tick "Add python.exe to PATH". |
| Node.js | 20 or later (the LTS version), from https://nodejs.org |
| Git | from https://git-scm.com (or download the repository as a zip instead) |
| Disk | about 6 GB: PyTorch, plus 1 GB for Qwen 0.5B or 3 GB for Qwen 1.5B |
| GPU | Optional. With an NVIDIA GPU the script installs PyTorch with CUDA. Without one, training runs on the CPU. |

## Start it (Windows)

Open **PowerShell** and run:

```powershell
git clone -b claude/phase-5a-rating-sync https://github.com/mohan23may/projecttest.git
cd projecttest
powershell -ExecutionPolicy Bypass -File scripts\run-local.ps1
```

The first run takes 5 to 15 minutes, because it installs PyTorch and the web console. Later runs start in about 10
seconds. When it is ready, your browser opens http://localhost:3000. Leave the PowerShell window open; press Enter in
it to stop everything.

To use the CPU even when you have an NVIDIA GPU, add `-Cpu`.

## Start it (macOS or Linux)

```bash
git clone -b claude/phase-5a-rating-sync https://github.com/mohan23may/projecttest.git
cd projecttest
bash scripts/run-local.sh
```

Apple Silicon Macs train on the GPU (MPS). Press Ctrl+C to stop.

## Walk through it

1. **Sign in.** Click *Sign in* next to `dev@harbourbank.test` (a developer), then open the project **my-lab**. The script
   created it.
   - To create your own project, sign in as `admin@harbourbank.test`. You will see a *New project* form.
   - The six steps at the top of the project page are links. Follow them in order.
2. **Upload a dataset.** On *Datasets*, choose a file and press *Upload*. You can use any of these:
   - `examples\qwen-finetune\support-chats.jsonl`: 48 invented banking-support chats. Use it for a first run.
   - Your own folder: zip it (right-click, then *Send to > Compressed (zipped) folder*) and upload the zip. Every PDF,
     Word, text, Markdown, HTML, CSV and JSON file inside it is read. Other files are listed as skipped, with the
     reason.
   - Scanned PDFs that contain only images have no text to read, and are skipped.

   The report shows how many words each file gave and how many training examples it made. Documents are cut into
   pieces of about 300 words.
3. **Fine-tune.** On *Fine-tuning jobs*, fill in the form:
   - **Base model**: `qwen2.5-0.5b-instruct` for a CPU or a small GPU. Use `qwen2.5-1.5b-instruct` with an NVIDIA GPU of
     8 GB or more.
   - **Dataset**: the one you uploaded.
   - **Stop after steps**: `20` for a first try (a few minutes on a CPU). `0` trains every epoch.
   - Leave the other settings at their defaults.

   Press *Start fine-tuning*. The first job downloads the model (about 1 GB for 0.5B), then the progress bar and the
   trainer log update live. Loss going down means the model is learning your data.
4. **Evaluate and approve.** When the job succeeds, open *Models*. Your model (for example `my-assistant`) is at the
   bottom, with version v1 as a *candidate*. Press *Evaluate*, wait for "gate passed", then press *Approve*.
5. **Deploy.** On *Endpoints*:
   - Create an endpoint, for example `assistant`.
   - Pick your approved version and press *Deploy*.
   - Or deploy the catalogue model `qwen2.5-0.5b-instruct (base model)` to a second endpoint, so you can compare
     before and after training.
6. **Chat.** On *Playground*, pick the endpoint and ask something your data covers. Under each answer the console
   shows:
   - the token counts;
   - that it was served by the base model plus your LoRA adapter;
   - the device (cuda, mps or cpu) and how long it took.

   The first message loads the model, which takes up to a minute.
7. **Usage.** *Usage and billing* shows the job's GPU-seconds and the chat tokens. Usage is collected every minute in
   local mode. The prices are invented placeholders.

## How long training takes

Measured times for Qwen 0.5B on a laptop CPU:
- 24 steps on the 48 example chats: about 40 seconds;
- 6 epochs: about 3 minutes.

An NVIDIA GPU is 10 to 50 times faster. A folder of books is much bigger. For example, 5 PDF books (about 940,000
words) became 4,641 training examples:
- one epoch is about 1,160 steps at batch size 4;
- on a CPU that is several hours;
- on a recent NVIDIA GPU it is 10 to 30 minutes for 0.5B.

Use *Stop after steps* to try a short run first.

## What to expect from the results

The models are small and the data is small, so judge results with care:
- A 0.5B model learns the tone and topics of your data quickly.
- It also invents details that sound plausible: phone numbers, fees, dates.
- Training on documents teaches the model to *write like* them. It does not reliably *recall facts* from them.
- To answer questions from a set of books, retrieval (searching the books for each question) works better than
  fine-tuning, and both together work best.

Check the answers against the source before relying on them.

## Single sign-on (Keycloak and oauth2-proxy)

The steps above use the development sign-in (`AUTH_MODE=mock`). To try the production sign-in on this computer, with
Docker:

```bash
bash scripts/sso-local.sh            # builds and starts Keycloak, oauth2-proxy, the API and the console
# open http://localhost:4180
bash scripts/sso-local.sh down       # stop
```

| Part | Locally |
|---|---|
| Keycloak 26.8.2 (dev mode) | http://localhost:8080; realms `platform` (customers) and `operators` imported from `deploy/local/keycloak` |
| oauth2-proxy v7.15.6 | http://localhost:4180: the only address you open. Cookie `__Host-console`, PKCE, access token forwarded to the API |
| API | `AUTH_MODE=oidc`, SQLite database migrated with `alembic upgrade head`, two tenants seeded by `api/scripts/sso_local_seed.py`. Outside mock mode the API refuses to start without a signing key: `api/scripts/make_signing_key.py` creates `/data/signing.pem` on the volume once (mode 0600) and `BAREMETAL_SIGNING_KEY_FILE` points at it. `ORG_ADMIN_MIN_LOA=1`: contract accept, reservations and invoices need a fresh sign-in (step-up, docs/SECURITY.md) |
| Console | Built with `NEXT_PUBLIC_AUTH_MODE=oidc`: no development sign-in page, nothing in localStorage |
| Secrets | Random, written by the script to `.env.sso` (git-ignored): Keycloak admin password, client secret, cookie secret, user passwords |

Sign in as `alice@harbourbank.test` (organisation admin: Keycloak asks you to set up an authenticator app the first
time), `dev@harbourbank.test` (developer) or `admin@other.test` (another tenant), with `LOCAL_USER_PASSWORD` from
`.env.sso`. *Sign out* ends the Keycloak session as well.

Differences from production: plain HTTP on localhost (browsers accept `Secure` and `__Host-` cookies on
`http://localhost`; if yours does not, use Chrome or Firefox), the realm import is a simplified copy of
`infra/modules/keycloak` (org admins get OTP through a required action instead of the role-conditional flow; no
customer identity providers), and organisations are seeded directly instead of by an operator. The operator realm has
a user `ops@platform.test` with the `platform-operator` role; the operators' oauth2-proxy is not part of the local stack.
This setup has not been run in this repository's checks (no Docker there): see `docs/SECURITY.md`, "Verified and not
verified".

## What is real and what is still a stand-in in local mode

| Step | Local mode |
|---|---|
| Storage of uploads | Real files in `local-data\storage` |
| Document reading | Real (pypdf, python-docx) |
| Fine-tuning | Real LoRA training (`examples/qwen-finetune/train_lora.py`), adapter in `local-data\jobs\<job>\output\adapter` |
| Serving and chat | Real: transformers loads the base model and your adapter |
| Token counts | Real, from the model's tokenizer |
| Evaluation scores | **Simulated** (mock). The gate and approval flow are real; the scores are not. |
| GPU types and quota | Labels for the quota check. The job runs on whatever this computer has. |
| Prices | Invented placeholders from the mock billing adapter |

## Use the adapter elsewhere

The trained adapter is a standard PEFT LoRA folder. You can:
- chat with it from the command line:
  `python examples/qwen-finetune/chat.py --adapter local-data/jobs/<job>/output/adapter`;
- serve it with vLLM:
  `vllm serve Qwen/Qwen2.5-0.5B-Instruct --enable-lora --lora-modules mine=local-data/jobs/<job>/output/adapter`.

## Problems

| Symptom | Fix |
|---|---|
| "running scripts is disabled on this system" | Start it with `powershell -ExecutionPolicy Bypass -File scripts\run-local.ps1` as shown above. |
| Job fails with "CUDA out of memory" | Lower *Batch size* to 1 or 2 and *Max tokens per example* to 256, or use the 0.5B model. |
| Job fails at once | Open the job: the trainer log shows the error. `local-data\api.err.log` has the API's messages. |
| The model download fails | Check your internet connection. Hugging Face must be reachable the first time. |
| Port 3000 or 8000 is in use | `scripts\run-local.ps1 -WebPort 3001 -ApiPort 8001` |
| Start again from nothing | Stop it, delete the `local-data` folder, run the script again. |
| Reinstall Python packages | Delete the `.venv-local` folder and run the script again. |
