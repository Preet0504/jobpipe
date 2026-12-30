<div align="center">

# job<b>pipe</b>

**Apply to hundreds of jobs without handing your life story to a cloud.**<br>
Finds new-grad and internship roles, scores them against your resumes with a model that runs on *your* computer,
fills in the application forms, and keeps a tracker of every reply.

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-3776ab?logo=python&logoColor=white)
![Playwright](https://img.shields.io/badge/Playwright-browser%20automation-2ead33?logo=playwright&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-local%20models-000000?logo=ollama&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-003b57?logo=sqlite&logoColor=white)

<img src="docs/home.png" alt="jobpipe's Home page: six workers filling in applications at once, with a Start button and a list of what needs you" width="900">

<a href="https://buymeacoffee.com/pretz"><img src="https://img.buymeacoffee.com/button-api/?text=Buy%20me%20a%20coffee&emoji=%E2%98%95&slug=pretz&button_colour=FFDD00&font_colour=000000&font_family=Cookie&outline_colour=000000&coffee_colour=ffffff" alt="Buy me a coffee" height="60"></a><br>
<sub>Free and open source. If it saves you some evenings, this is how to say thanks.</sub>

</div>

---

## Why jobpipe

Applying is the same forty questions, over and over, on a hundred different forms. Tools that automate it usually want your
resume, your visa status and your inbox on someone else's server. jobpipe is the other way round:

- 🔒 **Everything stays on your computer.** The model, your profile, your Gmail password, the tracker. The page only answers requests from your own machine, and jobpipe refuses to talk to a model that isn't on it.
- 🧠 **Bring any local model.** Ollama, LM Studio, llama.cpp, Jan, vLLM: pick from what you already have installed, on the page.
- 🖥️ **One page runs it all.** Start and stop runs, answer questions, edit your profile, read your tracker. No config files to hand-edit.
- 🙋 **It asks instead of guessing.** Legal and factual questions it can't answer from your profile are parked for you, never invented. Statements only you can sign ("I wrote this myself, no AI") are never ticked for you.
- 🚫 **It never fights a CAPTCHA.** A "verify you are human" box goes to your queue; you tick it in jobpipe's own browser window and it carries on.
- 📬 **It reads your replies.** Gmail (read-only) tells jobpipe what was received, rejected, tested or invited to interview.

## A tour

<table>
<tr>
<td width="50%"><b>Home</b>: start a run, watch every worker, answer what it couldn't.<br><img src="docs/home-dark.png" alt="Home page in dark mode"></td>
<td width="50%"><b>Tracker</b> <i>(beta)</i>: one row per application, with its stage, filterable by date.<br><img src="docs/tracker.png" alt="Tracker page"></td>
</tr>
<tr>
<td width="50%"><b>Dashboard</b>: where your jobs went and why some were skipped.<br><img src="docs/dashboard.png" alt="Dashboard page"></td>
<td width="50%"><b>Profile</b>: who you are, what to search for, which model, Gmail. All in forms.<br><img src="docs/profile.png" alt="Profile page"></td>
</tr>
<tr>
<td width="50%"><b>Any local model</b>: detect what you have installed and test it.<br><img src="docs/models.png" alt="Models tab"></td>
<td width="50%"><b>Phone and tablet friendly</b> (still only reachable from your own computer).<br><img src="docs/phone.png" alt="Home page on a phone" width="260"></td>
</tr>
</table>

The screenshots come from the built-in demo, which uses a made-up person and made-up companies.

## Quick start

You need three things: **`uv`** (runs the Python code), **a local model server**, and **Chrome or Edge**. First get the code:

```sh
git clone https://github.com/Preet0504/jobpipe.git
cd jobpipe
```

Then, for your system:

<details open>
<summary><b>macOS</b></summary>

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh     # once
brew install ollama && ollama pull qwen3.5:9b        # or any model you like, or use LM Studio
./run.sh ui
```
</details>

<details>
<summary><b>Windows</b></summary>

```bat
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
:: install Ollama from https://ollama.com/download (or LM Studio), then:
ollama pull qwen3.5:9b
run.bat ui
```
</details>

<details>
<summary><b>Linux</b></summary>

```sh
curl -LsSf https://astral.sh/uv/install.sh | sh
curl -fsSL https://ollama.com/install.sh | sh && ollama pull qwen3.5:9b
./run.sh ui
```
</details>

Then open **http://127.0.0.1:8765** and follow the page:

1. **Profile → About you.** Your name, contact details, schools. A progress bar shows what's still missing.
2. **Profile → Resumes.** Upload your PDF(s) and say what each is good for. jobpipe picks the closest one per job.
3. **Profile → Work & eligibility.** Work authorization and sponsorship. Answer honestly: these go into legal questions.
4. **Profile → Models.** Pick the model you have. Press *Test* to make sure it answers.
5. **Profile → Accounts & system.** Connect Gmail with an app password, and check that everything shows a ✓.
6. Press **Confirm** on the Profile page, then **Start practice run** on Home. A practice run fills real forms and screenshots them but never presses Submit. When you like what you see, turn *Practice run* off.

> Not sure what's wrong? `./run.sh doctor` (or `run.bat doctor`) says what's missing and where to fix it, and the Home page shows the same list until everything is ready.

Want to look around before setting anything up? `./run.sh ui --demo` shows made-up workers, applications and a made-up person. It reads and writes nothing of yours.

## How it works

```mermaid
flowchart LR
    A[Company job boards<br>and Jobright] --> B[Filter<br>title, location, sponsorship,<br>years of experience]
    B --> C[Score with your<br>local model]
    C --> D[Fill the form in<br>jobpipe's own browser]
    D --> E{Anything only<br>you can do?}
    E -- no --> F[Submit and confirm]
    E -- yes --> G[Needs you:<br>question, check, signature]
    G --> D
    F --> H[Gmail replies]
    H --> I[Tracker<br>applied · test · interview · offer · rejected]
```

- **Discovery** reads public company job boards (Greenhouse, Lever, Ashby, Workable and others) and, if you switch it on, your own Jobright search. It does not automate LinkedIn, Glassdoor or Handshake.
- **Matching** applies your rules first (job type, graduation year, seniority words, sponsorship, location, years asked), then asks your model to score what's left against your resumes and pick the best one.
- **Applying** drives a real browser window with Playwright. Answers come from your profile, from answers you saved earlier, and, for new wordings, from your model reasoning over *only* the facts you wrote down, with a check that its answer is a real option on the form.
- **Hand-off.** If a question can't be answered, or a check needs a human, the job lands in *Needs your attention*. "Open filled-in form" re-opens it in jobpipe's window with everything pre-filled; you finish it and jobpipe records the confirmation.
- **Tracking** reads application emails (read-only). A stage beyond "applied" is believed only when the employer's own words support it: an invitation, a scheduled time, a test to take, an offer letter. Hedged lines ("we may invite you…"), quoted replies, tool notices and mail you wrote yourself don't count, and a message that only changes the time of an interview never creates a second entry.

## Using any local model

Under **Profile → Models** choose where your model runs:

| You use | Choose | Address |
|---|---|---|
| Ollama (jobpipe starts it for you) | Ollama | leave empty |
| Ollama you already run | Ollama | `http://127.0.0.1:11434` |
| LM Studio | Other local server | `http://127.0.0.1:1234` |
| llama.cpp `llama-server` | Other local server | `http://127.0.0.1:8080` |
| Jan | Other local server | `http://127.0.0.1:1337` |
| vLLM, or anything speaking the OpenAI chat format | Other local server | its address |

*Find the models I have* lists what the server offers, *Test* asks the model a small question and shows how long it took. The address must be on your computer (`127.0.0.1` or `localhost`): your profile is part of every prompt, so jobpipe won't send it anywhere else. You can use a different model for form questions than for reading jobs and emails.

Rough guidance: 16 GB of memory runs a ~9B model and a couple of workers; 32 GB or more is comfortable with a ~20B model. jobpipe measures your computer and caps parallel workers so it doesn't slow down.

## What it will not do

- **Solve or evade CAPTCHAs and bot checks.** Those go to you.
- **Guess legal or factual answers**, or tick statements only you can make.
- **Send anything off your computer.** There is no account, no server, no telemetry.
- **Automate LinkedIn, Glassdoor or Handshake.** Links from their alert emails land in your To do list.
- **Apply to sites it can't fill reliably.** Unsupported sites are left in *To do* for you.

## Everything in one place

| | |
|---|---|
| **Home** | Start / Stop a run (practice or real, limit, platform, workers), live workers, *Show window*, questions and checks waiting for you, readiness list |
| **Dashboard** | Applied today / all time, where your jobs went, applications per day, results per site, why jobs were skipped |
| **Tracker** | One row per application, stage chips, text search, date range, "emails not counted" note |
| **Profile** | About you · Resumes · Work & eligibility · Your facts · Saved answers · Job search · Models · Accounts & system |

Everything also works from the terminal:

| Command | What it does |
|---|---|
| `ui` | The page (`--port N`, `--demo`) |
| *(none)* | Sync Gmail, discover, match, apply, update tracker. `--dry-run`, `--limit N`, `--only greenhouse`, `--workers N`, `--retry-failed` |
| `doctor` | Is this computer ready? |
| `questions` | Answer parked questions in the terminal |
| `resume` | Re-open applications a check stopped, one at a time |
| `login` | Open jobpipe's browser to sign in to Google or Jobright once |
| `sync` / `status` / `stop` | Read Gmail now · counts · stop the background Gmail watcher |

Use `./run.sh <command>` on macOS and Linux, `run.bat <command>` on Windows.

## Where your data lives

| | |
|---|---|
| `config/profile.json` | Your profile and saved answers (edited on the Profile page) |
| `config/filters.json`, `config/settings.json` | Job search rules; model and browser |
| `resumes/` | Resumes you upload on the page |
| `data/jobs.db` | Every job and its status (SQLite) |
| `data/tracker.xlsx` / `.csv` | Applications, To do, Skipped, as spreadsheets |
| `data/browser/` | The saved sign-ins of jobpipe's own browser window |
| Keychain / Credential Manager | Your Gmail app password. Never in a file |

Each save on the page keeps the file it replaced next to it as `.bak`. `.gitignore` keeps your profile, data and resumes out of git.

## FAQ

<details><summary><b>Will it submit things without me looking?</b></summary>
Only when you turn <i>Practice run</i> off and press <i>Start applying</i>, and only after you confirmed your profile. Your first run defaults to practice.
</details>

<details><summary><b>Is it okay to automate applications?</b></summary>
Many employers accept it; some forbid it in their terms. You are responsible for what is submitted in your name. That's why it never lies for you, never signs for you and stops at human checks.
</details>

<details><summary><b>Why does it say "Sent, not confirmed"?</b></summary>
The Submit button was pressed but no confirmation page appeared. The employer's confirmation email, once Gmail sync sees it, settles it.
</details>

<details><summary><b>Why isn't an email in my tracker?</b></summary>
Emails that don't say which role they are about are not counted unless exactly one application could be meant. The Tracker page shows how many were left out.
</details>

<details><summary><b>Do I have to use Gmail?</b></summary>
Today, yes, for the tracker and for security codes some sites email you. Practice runs work without it.
</details>

## Status and honest limits

- **Beta.** Built and used day to day on macOS. Windows and Linux support (file locks, password store, browser detection, process control) is new and covered by unit tests, but has had far less real-world use: please report what breaks.
- Real submissions have been tested end to end on a few real forms (Greenhouse, Workable); other sites differ. Workday is off by default.
- The **Tracker** stages come from a small local model reading your email. They can be wrong: open the email before acting on an interview or an offer.
- Applications are only as good as your saved answers. A bigger model reads better and is slower.
- Everything depends on third-party forms that change without notice.
- **Any kind of job, not only software.** On Profile → Job search, describe the jobs you want in your own words and press "Fill the lists for me": your local model turns it into title words and search phrases, and reads the same description when it scores every job. The Country setting works for the US, India, the UK, Canada, Australia, Germany, France, Ireland, the Netherlands, Singapore and the UAE, or leave it empty for anywhere.
- It only reads company job boards (Greenhouse, Lever, Ashby, Workable) and your Jobright search. Sites such as Naukri, LinkedIn and Indeed are not automated, so roles that are mostly advertised there (much sales and retail hiring, for example) will be thin.
- Questions on the forms about work authorization are worded for the US. Outside it, expect more questions to land in your Inbox.

## Contributing

Windows and Linux testers are especially welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for how to set up, the rules that keep the tool safe, and where things live.

## Development

```sh
uv sync                 # install
uv run pytest           # no network, browser or model needed; CI runs it on Linux, macOS and Windows
./run.sh ui --demo      # the page with made-up data
```

Layout: `jobpipe/` (pipeline: `discover`, `match`, `apply`, `forms`, `answers`, `recall`, `mail`, `report`, `store`), `jobpipe/osutil.py` (everything that differs per operating system), `jobpipe/ui/` (FastAPI server and the static page: `index.html`, `style.css`, `app.js`, `profile.js`), `tests/`.

The page is plain HTML, CSS and JavaScript with no build step and no outside files. The server binds to `127.0.0.1`, checks the `Host` header, and requires a custom header on every change.

## License

[MIT](LICENSE). Use it, change it, share it. There is no warranty, and you are responsible for the applications submitted in your name.

## Support

jobpipe is free and always will be. If it saved you some evenings, you can [buy me a coffee](https://buymeacoffee.com/pretz). A star on the repo helps too.

<a href="https://buymeacoffee.com/pretz"><img src="https://img.shields.io/badge/buy%20me%20a%20coffee-ffdd00?logo=buymeacoffee&logoColor=black" alt="Buy me a coffee"></a>
