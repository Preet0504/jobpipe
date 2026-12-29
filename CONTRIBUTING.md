# Contributing to jobpipe

Thanks for helping. jobpipe fills in job applications for real people, so the rules below matter more than they would
in most projects. Small, careful changes are better than big ones.

## Set up

You need [`uv`](https://docs.astral.sh/uv/) and Python 3.12 or newer (uv installs Python for you).

```sh
git clone https://github.com/Preet0504/jobpipe.git
cd jobpipe
uv sync
uv run pytest          # no network, browser, model or account needed
./run.sh ui --demo     # the page with made-up data (run.bat ui --demo on Windows)
```

The tests and the demo use a made-up person. They never need your profile, your Gmail or a model.

## Where things are

| Path | What it does |
|---|---|
| `jobpipe/discover.py`, `match.py` | Find jobs, filter them, score them with the local model |
| `jobpipe/apply.py`, `forms.py`, `answers.py`, `recall.py` | Open a form, read its fields, decide each answer |
| `jobpipe/mail.py`, `report.py`, `store.py` | Read Gmail, the tracker, the database |
| `jobpipe/osutil.py` | Everything that differs between macOS, Windows and Linux. Put OS-specific code here and nowhere else |
| `jobpipe/common.py` | Settings, the local-model client, shared helpers |
| `jobpipe/ui/` | The local web server (`server.py`, `config_api.py`) and the page (`static/`: plain HTML, CSS and JavaScript, no build step) |
| `tests/` | `pytest`. Add a test for every behavior you change |

## Rules that are not negotiable

These are what make the tool safe to use. A change that breaks one will not be merged.

1. **Nothing leaves the computer.** No telemetry, no cloud model, no outside files on the page. The model server must be on `127.0.0.1` or `localhost`.
2. **Never solve or get around a CAPTCHA or bot check.** A person does it in the browser window; jobpipe waits.
3. **Never guess a legal or factual answer.** If the profile does not say, park the question for the person. Never tick statements only they can make ("I completed this myself", "no AI was used").
4. **No personal data in the repository.** Tests, screenshots, fixtures and examples use made-up people and companies. Your own profile, resumes, `data/` and `config/profile.json` are git-ignored; keep them that way. Do not paste logs that contain real emails or application text into issues.
5. **The page stays private.** The server binds to `127.0.0.1`, checks the `Host` header, and requires `x-jobpipe: 1` on every change. Show job and email text with `textContent`, never as HTML.
6. **Email stages need evidence.** The tracker only believes "interview", "assessment" or "offer" when the employer's own, un-hedged words say so (see `vouch()` in `mail.py`). Add a test case for any new rule.

## Making a change

1. Open an issue first for anything bigger than a bug fix, so we agree on the approach.
2. Branch from `main`, keep the change focused, and write tests. `uv run pytest` must pass on your system. CI runs it on Linux, macOS and Windows.
3. If you touch the page, look at it at desktop and phone widths in `--demo` mode, in light and dark.
4. Write plain commit messages that say what changed and why.
5. Open a pull request that says what you changed, how you tested it, and which operating system you tested on.

## Good first contributions

- **Windows and Linux testing.** Support is new. Real-world reports and fixes are the most useful thing right now.
- Support for another application site, behind a test that uses a saved form, not a live one.
- Better wording in the page, or a translation of it.
- More cases for the email-stage rules, from emails you have received (remove names and details first).

## Reporting a bug

Say what you did, what you expected, and what happened, plus your operating system and which model server and model you use.
`jobpipe doctor` prints most of that. Remove personal details first.

## License

By contributing you agree that your work is released under the project's [MIT license](LICENSE).
