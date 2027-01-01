![Blutbild-Buddy: your lab results, finally in one place](docs/images/banner.webp)

# Blutbild-Buddy

A private, self-hosted web app that turns lab and doctor’s reports into an understandable, long-term overview for a household. It works with a language model on your own computer.

> [!CAUTION]
> ## This app keeps your medical data in order. It does not give medical advice.
>
> Blutbild-Buddy is for information and for preparing the talk with your doctor. It does not make diagnoses, does not recommend treatments and does not replace a doctor.
>
> - **AI can make mistakes.** A language model reads values from your reports and writes explanations, summaries, possible connections and answers. All of this can be incomplete or wrong, even if it sounds certain.
> - **Your original reports count.** Compare important values with them, also values that you or the AI have already checked.
> - **Ask your doctor** before you change medication or treatment, and do not delay getting help because of something you read here. In an emergency, call your local emergency number (112 in Europe).
> - **No doctor has checked the medical knowledge in this app.** An AI compared it with published sources.
> - **This app was mostly vibe-coded.** An AI wrote most of the code, the tests and this text. A person said what to build and tried it out. There are many automatic tests, and the AI reviewed its own work several times, but that does not replace an independent check of the code or its security. See the [known risks](#good-to-know).

<img src="docs/images/clip.gif" width="100%" alt="A clip of 33 seconds: a language model reads four laboratory reports and a person checks them, the results become one line, the line lands in the overview, the assistant answers a question, then the report for the doctor, and a house that stands for your own network">

![The overview: a body map, the status of every health area, and the newest results of one area](docs/images/overview.webp)

> **New in version 3.** Keep track of your medication, with a mark in every chart when something changed. All texts and the assistant now know everything that belongs to their topic, also your notes and what your doctor said. The tab “Results” is now called “Data”. The [changelog](CHANGELOG.md) lists everything and says what to do before updating.

> **Coming from version 2?** Everything you have saved stays. **Coming from version 1?** Version 2 was written from scratch, and version 3 builds on it. Data of [version 1](https://github.com/MaKla89/Blutbild-Buddy/releases/tag/v1.0.0) cannot be taken over. The app is in use on a Synology DS720+, with real reports and Mistral 5 Nano as a local language model. Reports from other laboratories, other devices and other models can still cause surprises, so keep your original reports.

## What it does

### From a report to checked values

- **Reads reports.** Upload a PDF or a photo. It can be in any language. A language model reads it, fixed rules look for reading errors, impossible dates and values that are very far outside of their range, and nothing counts before you, or the AI review you started, has checked it. If a report does not say whether glucose was measured fasting, the app asks, because the usual range only fits fasting glucose.
- **AI review, if you want it.** For one report or for all, the language model can answer the review questions by looking at the page again, one question at a time. Only clear answers count. They stay marked with “AI” until you confirm them, one list shows all of them beside the original report, and you can undo everything. If you are in a hurry, you can also accept all suggestions of a report at once. That is not recommended, and those values carry the same mark.
- **Checks saved values again.** The language model can read all finished reports once more, without knowing what is saved, and fixed rules compare both. You see values that differ, were missed or are not on the page, and decide about each one. Every change can be undone. A model can make the same mistake twice, so this finds many errors, but not all.
- **Sorts out names.** The same test has many names. The language model suggests which unknown names belong together, and ranges that look wrong are pointed out. You decide.
- **Counts every sample once.** The app points out values that were saved twice, also if two reports give different dates for the same sample. Overlapping blood pressure exports are recognised as well. Deleting a report keeps the values that another report contains too.

![The review: the offer to let the AI answer on top, the report on the left, a question about a missing decimal point on the right](docs/images/review.webp)

![The check against the reports: a saved value that differs, what was read now, and the marked row of the report below](docs/images/differences.webp)

### Your readings from home and your medication

- **Keeps your readings from home: blood pressure and pulse, blood glucose, and weight.** Enter single readings by hand, or import a CSV or Excel file. For blood pressure, the CSV or PDF export of an Omron device works as well. Each has its own chart, and all of them count for the risks, the texts and the assistant.
  - **Blood pressure:** averages from the last days up to several years, also for the heart area.
  - **Blood glucose:** with the situation of each measurement, such as fasting or after a meal. Your laboratory values stand beside the averages, and dangerously low or high readings stand out. The app also says if the readings do not fit your HbA1c, and which average usually belongs to it.
  - **Weight:** in kg or lb, with its course and your BMI. The app points out if your weight falls by more than 5 % within months.
- **Copies readings from photos and unusual lists.** If the app cannot read a file with readings from home, your language model can try, also with a photo of a handwritten list. You compare every reading with the original before it is saved. If you upload such a photo or PDF as a report, the app asks and offers the right import.
- **Knows your medication.** Enter what you take or have taken often, with dose, since when and why. Every change and the end stay known, with a chart for each medication. All texts, the Holistic Analysis and the assistant take it into account. The app does not check doses or interactions.

![The trend of the weight from home, with the newest reading, the BMI, and marks where a medication changed](docs/images/weight.webp)

![The trends of the medication: what is taken now and what was stopped, with every change of the dose](docs/images/medication.webp)

### See what matters

- **Shows where you stand.** A body map and a status for each of 14 health areas, with the reason for it. Missing data is never shown as “fine”. A list names your next steps, the most urgent first. You choose the units in which you see your values.
- **Finds what needs clearing up.** Values outside their range, trends, combinations of values, and findings that need a follow-up, sorted by urgency. If your doctor has explained a value, mark it as clarified, and the alert goes away until a new result is unusual too. For your BMI, it stays away until the BMI or your weight goes up clearly.

<p align="center"><img src="docs/images/phone.webp" width="720" alt="Overview, trend and risks on a phone, in the light theme"></p>

### Understand it, and prepare the appointment

- **Explains.** What a marker is and what your results mean, in plain words. For many results outside their range, also what they can lead to and what you might notice, with the source. An assistant answers questions and names the values and findings behind each answer. If you tell it that a value was wrong or that your doctor has explained it, it offers the change, and you decide with a button.
- **Connects the dots.** The assistant looks at your results, findings, readings from home and profile together and names possible causes, with what fits, what does not, and what would clarify it. The Holistic Analysis does the same for everything at once and shows what it found on one page. A button at every risk and at the analysis opens a conversation about exactly that. These are ideas for the talk with your doctor, not diagnoses, and they can be wrong. The app does the maths, from your BMI to other formulas.
- **Prepares the appointment.** A short report for your doctor, in German or English, to print or save as PDF. At first it only holds what every practice asks for and what the app flags: known conditions, current medication, the main points with what you noted from a talk with a doctor, and blood pressure. You can add more, such as your other notes, charts of your readings from home or ideas from the Holistic Analysis.

![The Holistic Analysis: the big picture, and possible connections with what fits, what speaks against them and what would clarify them](docs/images/holistic.webp)

![The report for the doctor: the choice of what it contains on the left, and the page itself on the right](docs/images/doctor.webp)

### For the whole household

Every household member has an account and decides who may see or edit their results.

Statuses and urgencies are always set by fixed rules, never by the language model. All results can be entered and corrected by hand, and exported to Excel, together with your readings from home, your medication and your personal ranges.

All people and results in these pictures are invented. The texts of the language model in them are examples. Yours depend on your results and your model.

## Start with Docker

There is a ready-made image for PCs (amd64) and ARM devices. You only need the file [`compose.yaml`](compose.yaml), in a folder named `blutbild-buddy`:

```bash
mkdir blutbild-buddy
cd blutbild-buddy
curl -O https://raw.githubusercontent.com/MaKla89/Blutbild-Buddy/main/compose.yaml
docker compose up -d
```

Open <http://localhost:8421>. The app asks for a setup code, so that nobody else can create the first account. You find it with:

```bash
docker compose logs
```

By default only this computer can open the app. Settings go into a file named `.env` beside `compose.yaml`:

| Setting | Default | Meaning |
| --- | --- | --- |
| `BLUTBILD_BIND` | `127.0.0.1` | `0.0.0.0` opens the app to your home network |
| `BLUTBILD_PORT` | `8421` | Port on this computer |
| `BLUTBILD_DATA` | a Docker volume | Folder for all data, for example `./data` |
| `PUID`, `PGID` | `1000` | User and group that own this folder |

For a Synology NAS there is a [separate guide](docs/nas.md).

To update, download the new image and start it. The data stays. Before an upgrade, the app saves a backup of the database:

```bash
docker compose pull
```

```bash
docker compose up -d
```

`latest` in `compose.yaml` is always the newest release. To stay on one version, write its number instead, for example `3.0.0`. All versions are on the [page of the image](https://github.com/MaKla89/blutbild-buddy/pkgs/container/blutbild-buddy).

If you built the image yourself before, run `git pull` once in the same folder and then the two commands above. Your data and your `.env` file stay.

## Start without Docker

You need [uv](https://docs.astral.sh/uv/) and, until there is a finished package, Node.js 22.22 or newer.

```bash
uv tool install git+https://github.com/MaKla89/Blutbild-Buddy
```

```bash
blutbild-buddy serve
```

The setup code appears in the terminal. `BLUTBILD_DATA`, `BLUTBILD_HOST` and `BLUTBILD_PORT` change the data folder, address and port. Everything else is set in the app.

## Connect a language model

The app needs a program that offers the common chat interface (`/v1/chat/completions`) and a model that can read images. It usually runs on a PC with a graphics card, not on the NAS. If the PC is off, tasks wait and continue later. Without a model, everything except reading and writing texts still works.

| Program | Usual port | What to switch on |
| --- | --- | --- |
| [Basalt](https://github.com/jesdga95/basalt) | 8080 | `--host 0.0.0.0`, `--api-key …`, `--vision dynamic` |
| llama.cpp | 9931, in Docker and older versions 8080 | `--host 0.0.0.0`, `--api-key …`, `--mmproj …` for images |
| Ollama | 11434 | `OLLAMA_HOST=0.0.0.0` and `OLLAMA_CONTEXT_LENGTH=32768`, at least 16384. The default is [only 4096 with less than 24 GB of graphics memory](https://docs.ollama.com/context-length) |
| LM Studio | 1234 | “Serve on local network” |
| vLLM | 8000 | `--api-key …` |

Then open Settings, Language model:

1. Choose the program and enter the address of the PC, such as `http://192.168.1.20:8080`. Inside Docker, `localhost` is the container itself.
2. Choose a model from the list and start the test. It says step by step what works and what to do if something does not.
3. Look at the context length. The test finds it out by itself with vLLM and new versions of llama.cpp. For all other programs, enter the number that is set there, so that the app sends and asks for only as much as fits. 32768 or more is best for the assistant and the Holistic Analysis. Reading reports works from 16384. See [what the context length changes](#what-the-context-length-changes).
4. If you like, choose how much the model thinks before it writes texts and answers. The app offers the levels that the server names for this model. Basalt, LM Studio (0.4.8 or newer) and Unsloth Studio name them, Strata only for some models. Otherwise you see the usual levels. More thinking takes longer and needs more room.
5. If you have several models, compare them with the invented sample reports.
6. If the model makes many reading errors, switch on “Read every page twice”. It takes twice as long, and differences become questions in the review.

A cloud service with the same interface works too. The app asks you to confirm this first, because reports with names and values then leave your home. It also asks for some VPN addresses, such as those of Tailscale.

### What the context length changes

The context length says how much text the model can handle at once, counted in tokens: the question with everything that the app sends along, and the answer. It is set in two places. The program that runs the model decides how much really fits. The number in the app, under Settings, Language model, only tells the app about it, and should be the same.

For the Holistic Analysis and the assistant, the app keeps about half of it for thinking and the answer. The other half is for your results, findings and profile, and in the chat also for the conversation.

| | With enough room | If it gets tight |
| --- | --- | --- |
| Holistic Analysis | Knows up to 600 results with their history | The oldest results are left out, so slow trends are harder to see. The newest result of each marker always stays |
| Chat with the assistant | Also remembers the whole conversation | The oldest results are left out as well. Of the conversation, the oldest answers of the assistant go first, and your own oldest messages only after that. A note below the newest answer says so. Your last question and its answer always stay |
| Reading reports | Works from 16384 | A page may not fit, and the app says so |

- **If the app does not know the number,** it reckons with 32768 for your results, and only with 16384 for the conversation, so the assistant forgets sooner. If the program really has less, answers can fail, or some programs silently cut off the beginning.
- **If the number in the app is too high,** the same can happen. **If it is too low,** the app sends less than would fit.
- **More is not free.** A larger context needs more graphics memory and can make answers slower. If the model gets very slow or does not start, choose a smaller one.

After a change in the program, run the connection test again, or change the number in the app too.

## Commands

| Command | What it does |
| --- | --- |
| `blutbild-buddy serve` | Starts the app |
| `blutbild-buddy backup [file]` | Saves a backup and checks it, also while the app is running |
| `blutbild-buddy restore <file>` | Replaces all data by a backup. Stop the app first. The state before is saved |
| `blutbild-buddy reset-password <name>` | Creates a link for a new password and unblocks the account |
| `blutbild-buddy doctor` | Checks the setup |

With Docker, put `docker compose exec blutbild-buddy` in front.

## Backup and restore

Admins find both under Settings, Backup:

- **Save** a backup while everyone goes on working. It holds everything, also the original reports.
- **Download** it and keep it on another device. The file is not encrypted and holds everyone’s results.
- **Restore** one from the list, or add a downloaded file first, for example on a new computer. The backup replaces everything for everyone. The app saves the present state first, so there is a way back. Afterwards everyone signs in again with the name and password from that time.

On a new computer, create any account with the setup code first, then add and restore the file. The access key of the language model is not part of a backup and must be entered again there.

If the app does not start any more, restore with the command. It needs a stopped app:

```bash
docker compose stop
```

```bash
docker compose run --rm blutbild-buddy blutbild-buddy restore /data/backups/<file>
```

```bash
docker compose start
```

## Good to know

- **Who sees what.** Only the owner of a person and the accounts it was shared with. Admins manage accounts, but the app shows them nobody’s results. A backup that an admin downloads does hold them all; every download is in the activity log.
- **Home network or VPN only.** Do not open the app to the internet. A second sign-in step does not exist yet.
- **HTTPS.** Without it, others in the same network could read passwords and results. Put a proxy such as Caddy, or the one of your NAS, in front of the app. The proxy must send the header `X-Forwarded-Proto`; most do so by themselves.
- **Backups.** A backup in the data folder does not protect against a broken disk. Copy it to another device. Backups are not encrypted.
- **The database is not encrypted.** Use disk encryption if others can reach the disk.
- **Data folder.** It must be on a local disk, not on a network share.
- **Medical knowledge.** Admins can correct ranges, limits and spellings under Settings, Medical knowledge, without a new version of the app. The range printed in a report always comes first. The app’s own ranges are made for adults and may not fit during a pregnancy.
- **Internet.** The app contacts only the language model that you set up. It cannot see what that program does with the data: some, such as Ollama, also offer models that run in a cloud. Choose one that is stored on your own computer. Only installing and updating need the internet.

## Development

```bash
uv sync
```

```bash
cd web && npm ci && npm run build
```

```bash
uv run blutbild-buddy --data data serve
```

To look around without any real data, start the app with invented people and a pretend language model. The password is at the top of the file:

```bash
uv run python tests/demo.py --port 8501
```

To try your own changes with Docker, use `compose.build.yaml` instead. It builds the image from your folder instead of downloading it, and names it `blutbild-buddy:local`:

```bash
docker compose -f compose.build.yaml up -d --build
```

This replaces a running Blutbild-Buddy from the same folder and uses its data. For invented data only, set `BLUTBILD_DATA` to another folder first. `docker compose -f compose.yaml up -d` goes back to the published image, but that one cannot open a database that your build has already upgraded.

Publishing a release on GitHub builds the image for everyone, see [docker.yml](.github/workflows/docker.yml). The tag of the release, such as `v2.1.0`, becomes the version of the image.

`npm run dev` in `web/` starts the interface with live updates beside a running server. The rules for changes are in [AGENTS.md](AGENTS.md). What the app does in detail is in the [specification](docs/specification.md).

## Licence and credits

Blutbild-Buddy is available under the [MIT License](LICENSE). All parts with their licences are listed in the app under Settings, About.

The Docker image also contains Python and parts of Debian 12, from the image [`python:3.13-slim-bookworm`](https://hub.docker.com/_/python). They have their own licences, some of them the GPL. The licence texts are in the image under `/usr/share/doc`, and the source code is available from [Debian](https://sources.debian.org/).

The look of this app is inspired by the web interface of [Basalt](https://github.com/jesdga95/basalt) by Jesús Gulfo, available under the MIT License. Blutbild-Buddy is a separate project and is not connected with Basalt.
