# Blutbild-Buddy 2.0 specification

Status: 27 December 2026. Steps 1 to 6 of the build order are built and tested with invented data and a pretend language model. Not tested yet: a real DS720+, real language model programs and many different real reports. Step 7 is postponed. What was built differently from the plan is listed under [Changes while building](#changes-while-building).

## Purpose and scope

Blutbild-Buddy 2.0 is a private, self-hosted web app that turns lab and doctor’s reports into an understandable, long-term overview for a household. It replaces the current Streamlit app with a new interface, real accounts and strict separation between people.

A design mock shows how it should look and behave. It is not part of this repository. Where the mock and this specification differ, the specification counts.

**Goals**

- Keep every function of the current app, unless this document says otherwise.
- Each account sees only the people it owns or was given access to.
- Reports, values and texts stay on the user’s own hardware. A local language model is the main case.
- One command starts the app with Docker, also on a small NAS. It also runs without Docker.
- Every dependency allows free commercial use, even though the app is for private use.
- Medical knowledge can be corrected and extended without changing program code.

**Not goals**

- No diagnoses, no treatment advice and no use as a medical device.
- No public sign-up and no hosting for strangers.
- No connection to doctors, labs or health insurers.
- No phone app from an app store. The website works on phones instead.

## Decisions and open questions

The design direction is settled. The medical content of version 1 was compared with published sources, corrected and extended from 94 to 215 markers. The 48 newest, mostly antibodies, cell types and blood gases, have no ranges of their own and use the printed range. That was done by an AI. No doctor or lab specialist has checked it, and the app says so at every entry.

| Topic | Decision |
| --- | --- |
| Audience | Private use in a household, invited accounts only |
| Look | As in the mock, orange accent, credit to Basalt under Settings, About and in the README |
| Status and urgency | Set by fixed rules, never by the language model |
| Open written finding | Moves its area to “Needs attention”, even if all lab values are fine |
| Shared explanations | Any user can write a missing one; only admins can update an existing one |
| Review | Can be done later; unreviewed data never counts |
| Languages | The interface is German and English; reports can be in any language |
| Deployment | One container by default, light enough for a small NAS; the same app also runs without Docker |
| Medical knowledge | Separate, versioned data with a review state per entry |
| Reference device | Synology DS720+ with 2 GB of memory, running Docker |
| Language model | A local model on another computer is the main case; cloud services are an extra |

Version 2 is built in the same repository, on the long-lived branch `v2`, which starts from the release `v1.0.0`. The current app stays on `main` until version 2 replaces it.

**Open questions**

- [ ] Who can check the medical content? So far it was only compared with published sources.
- [x] New installations start in the language of the browser. Each account can change its own.
- [x] The app shows “contact your doctor today” for values beyond a limit at which labs inform a doctor at once. Without such a limit it says that it cannot judge the urgency.
- [x] Access is only meant from the home network and VPN. The internet would need a second sign-in step, which does not exist.
- [ ] Should children and pregnancy get their own ranges? For now, nearly all ranges and all limits of the app apply only to adults; for children, the ranges printed in the report count. The app does not know about a pregnancy, so its own ranges may not fit then.

### Changes while building

| Topic | Built like this |
| --- | --- |
| Requests to the model | Always one at a time. There is no setting for more |
| Suggested patterns by the model | Left out. Fixed rules already compare all listed connections |
| Texts about a person | Written by everyone who can edit. People with view access can read them and ask the assistant |
| Conversations with the assistant | Only visible to the account that asked |
| Limits for “Notable” | Not used while a value is still inside the personal or printed range. “Act soon” always counts |
| Close to the limit | Less than 10% from the limit, but never more than a quarter of the width of the range |
| Same value, same day | Already saved values are left out of an import by themselves |
| Reading a report again | Nothing is deleted. Differences, new and missing entries become questions |
| Printed names | A name that a person has assigned to a marker is remembered for that person |
| No language model | Reports can be uploaded and typed in by hand beside the page |
| Blood pressure and pulse | Added after the first tests, see “Blood pressure and pulse” |
| Report for the doctor | Added after the first tests, see “Report for the doctor” |
| Unknown marker names | Added after the first tests, see “Names the app does not know” |
| Backups | Contain the report files, but not the key that protects the access key of the model. Copies before an upgrade contain only the database |

## Architecture and local deployment

The default installation is one container and one data folder. No separate database, queue or cache server is needed.

```mermaid
flowchart LR
    B["Browser<br/>computer, tablet or phone"] --> W
    subgraph C["Blutbild-Buddy, one container"]
        W["Web server<br/>delivers the interface, checks every access,<br/>puts long work into a queue in the database"]
        K["Background worker<br/>reads reports, writes texts, runs data checks;<br/>starts when there is work, ends when it is done"]
    end
    W --> D[("One data folder<br/>SQLite database, report files, backups, keys")]
    K --> D
    K --> L["Language model<br/>on another computer, e.g. Basalt;<br/>OpenAI format, must read images"]
```

This works because a household creates little load, and the language model handles one request at a time anyway. The waiting line for long work is a table in the database, so it survives a restart.

| Part | Choice |
| --- | --- |
| Server | Python 3.12 or newer, FastAPI, SQLAlchemy, Alembic for database upgrades |
| Interface | React, TypeScript, Tailwind and Base UI, built in advance and delivered by the server |
| Database | SQLite in write-ahead mode |
| Charts and body map | Own SVG components, no chart library |
| Language model | Any server with the OpenAI chat format and image input |

**With Docker**

- `docker compose up -d` starts everything. The compose file has exactly one service.
- Ready-made images exist for standard PCs (amd64) and for ARM devices such as many NAS systems.
- The app runs as a normal user, not as root, with a read-only file system apart from the data folder.
- It listens only on the same computer by default. Opening it to the home network is one documented setting.
- An optional second compose file adds a proxy for HTTPS. It is not part of the default.

**Without Docker**

- The release is a single Python package that already contains the finished interface. Node.js is only needed for development.
- Installation: `uv tool install blutbild-buddy` or `pipx install blutbild-buddy`. Start: `blutbild-buddy serve`.
- Linux, macOS and Windows are supported. The documentation includes a systemd example for Linux.
- The same commands work in both cases: `serve`, `backup`, `restore`, `import-v1`, `reset-password` and `doctor`, which checks the setup.

**Settings**

- Only the data folder, address and port come from environment variables. Everything else is set in the app.
- `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY` still work, but only as starting values for the first launch.
- Upgrades change the database automatically at start, after saving a backup copy.

**Limits**

- Only one copy of the app may use a data folder. A lock file enforces this.
- The data folder must be on a local disk. SQLite is not reliable on network shares.

## Running on a small NAS

The reference device is a Synology DS720+ with its standard 2 GB of memory. The app must run there beside other services without slowing them down. The language model runs on another computer.

The DS720+ has an [Intel Celeron J4125 with four cores and 2 GB of memory](https://global.download.synology.com/download/Document/Hardware/ProductSpec/DiskStation/20-year/DS720+/enu/Product_Spec_DS720+_enu.pdf), expandable to 6 GB. [Intel lists SSE4.2](https://www.intel.com/content/www/us/en/products/sku/197305/intel-celeron-processor-j4125-4m-cache-up-to-2-70-ghz/specifications.html) as its instruction set extension, but not AVX. No part of the app may therefore need AVX.

**Limits the app must keep on the DS720+**

| What | Limit |
| --- | --- |
| Memory while nobody uses it | 150 MB |
| Memory while reading a report | 350 MB |
| Memory limit in the compose file | 512 MB |
| Processor load while nobody uses it | Below 1% of one core |
| Processor use for background work | One core at most, at low priority |
| Unpacked Docker image | 300 MB |
| Opening a screen, with 20,000 stored results | Below 1 second |

These limits look realistic. In a first measurement on a test computer, a minimal web server needed about 75 MB and a worker at most 160 MB while preparing scanned pages. The current app needed about 280 MB with one open page and an empty database. The limits still have to be confirmed on a real NAS.

**How the app stays small**

- The background worker starts when there is work and ends when it is done.
- Pages of a report are prepared one at a time, never the whole file at once.
- Charts, the body map and tables are drawn in the browser, not on the NAS.
- Large data libraries such as pandas are not used. A small connection to the language model replaces the OpenAI package.
- Status and risks are calculated only when results or rules change, not each time a screen opens.
- Checking a password uses about 19 MB, and only one check runs at a time.
- While nobody uses it, the app writes nothing to the disk, so it does not keep the drives awake. Docker or other services still can.
- Report files are stored once and are not copied into every nightly backup.

**Installation on a Synology**

- Ready-made images only. Nothing is built on the NAS.
- The compose file avoids new Docker features, so that Container Manager can use it as a project without changes.
- User and group number can be set, so that the shared folder has the right permissions.
- The guide covers folder, port, HTTPS through the DSM reverse proxy, updates and backup to another device.
- The image is tested on a real DS720+ before each release, because its Linux kernel is much older than that of a normal PC.

## Medical knowledge as data

Everything medical lives in one versioned knowledge package, separate from the program. A correction to a range or threshold must never need a code change.

**Why the current register needs an upgrade.** It holds 94 markers, each with one adult range that has no source, sex or age. For total testosterone, 280 to 800 ng/dl is stored for everyone, so typical values of women would count as too low. The risk rules use one margin of 20% for all markers, although a deviation that is harmless for one marker can be dangerous for potassium.

**What an entry contains**

| Field | Purpose |
| --- | --- |
| Fixed ID | For example `ldl_cholesterol`. Never changes, even if names do |
| Names and spellings | German and English, plus the names labs print |
| Material | Blood, urine or stool. The same name in blood and urine makes two markers |
| Result type | Number, in words or titer |
| Units | Standard unit, accepted units and conversion factors |
| Default ranges | Any number, each limited by sex, age and special conditions |
| Limits for “Notable” | Per marker, above and below, or “no limit known” |
| Limits for “Act soon” | Per marker, above and below, or “no limit known” |
| Meaningful direction | Whether high, low or both matter |
| Counts as current for | For example 12 months |
| Area and core marker | Where it appears on the body map, and whether the area needs it |
| Not to be judged | For tumour markers, infection tests and drug levels |
| Source and review | Reference, state, reviewer and date |

The package also holds the areas, the risk rules, the list of checked medical connections and the related markers that the language model gets as context.

**Review state.** Every range, factor, limit and rule is either *unchecked*, *checked* or *rejected*.

- Everything taken over from the current app starts as *unchecked*.
- An unchecked default range is shown as such and never leads to “Notable” or “Act soon”.
- An unchecked limit for “Notable” or “Act soon” is not used. The general rules under *Status and risk rules* apply instead.
- Unit conversions must be checked before use. Until then, the app keeps units apart and says so. Different spellings of the same unit, such as 10³/µl and G/l, are not conversions and work from the start.

This way the app is useful before the medical review is finished, because the ranges printed in the reports always come first.

**Updates**

- The app ships with a package. A newer one can be loaded as a file without updating the app.
- Local changes by an admin are stored separately and survive updates. If both changed the same entry, the admin decides.
- Before an update is applied, the app shows what changes and how many results would get a different status.
- After an update, all statuses and risks are calculated again. Results themselves never change.
- Texts written with an older version of the entry are marked as outdated, not deleted.

**Automatic checks for every package:** no overlapping ranges, no lower limit above an upper limit, no spelling that belongs to two markers, conversions that work in both directions, and no *checked* entry without source, reviewer and date.

**Candidates for the extended list**, to be confirmed in the medical review:

| Area | Markers |
| --- | --- |
| Kidneys and urine | Albumin/creatinine ratio in urine, blood in urine |
| Blood lipids | Non-HDL cholesterol, ApoB |
| Blood count and iron | Reticulocytes, RDW, soluble transferrin receptor |
| Blood clotting | INR/Quick, aPTT |
| Digestion | Lipase, amylase, tTG-IgA |
| Inflammation and immunity | Procalcitonin, IgG, IgA, IgM, anti-CCP |
| Vitamins and bones | PTH, zinc, selenium, holotranscobalamin |
| Hormones | DHEA-S, AMH, IGF-1 |

## Accounts, people and access

An *account* is someone who signs in. A *person* is someone whose results are kept. They are separate, so a parent can manage a child’s results without the child having an account.

Every person has exactly one owner. The owner can share the person with other accounts, to view or to edit.

| Action | Owner | Can edit | Can view | Admin without access |
| --- | --- | --- | --- | --- |
| See results, reports, risks and texts | Yes | Yes | Yes | No |
| Export results | Yes | Yes | Yes | No |
| Upload, review and correct | Yes | Yes | No | No |
| Create or update interpretations and risk texts | Yes | Yes | No | No |
| Ask the assistant about this person | Yes | Yes | Yes | No |
| Change the profile | Yes | Yes | No | No |
| Share, transfer, merge or delete the person | Yes | No | No | No |

**What only admins can do**

- Invite, block and delete accounts, and hand out the admin role. The last admin cannot be removed.
- Change the language model, the medical knowledge and the backup settings.
- Update existing shared explanations, one by one or all at once.
- See background tasks without file names, values or texts, and see the activity log.

**Rules**

- The server checks access on every request. Hiding a button is never the only protection.
- Asking for something without access gives the same answer as asking for something that does not exist.
- Conversations with the assistant belong to the account that wrote them. Even the person’s owner cannot read them.
- If sharing ends, access ends at once, including open pages and running tasks started by that account.
- An account that owns people can only be deleted after they were transferred or deleted.
- To merge two people, the same account must own both. The app shows a preview and makes a backup copy first.

**Signing in**

- At first launch the app prints a one-time setup code in its log. Only someone with this code can create the first admin.
- New accounts are created through an invitation link that works once and expires after seven days.
- Passwords have at least 12 characters and are stored as Argon2id hashes. Repeated wrong attempts are slowed down.
- A second step with an authenticator app is optional. It is recommended as soon as the app can be reached from the internet.
- Users see their signed-in devices and can sign them out.

**Known limit:** whoever runs the server can read the database, and an admin could misuse a password reset to get into an account. The app therefore logs every reset and tells the user at the next sign-in. It cannot prevent it.

## Data

The app always keeps what the report printed. Everything else, such as a cleaned-up value or a status, can be calculated again from it.

**Main records**

| Record | Belongs to | Holds |
| --- | --- | --- |
| Person | Owner | Name, date of birth, sex for reference ranges, height, weight, conditions and medication |
| Report | Person | File, checksum, date, lab or practice, state |
| Entry | Report | One reading exactly as printed, with page and position |
| Result | Entry | Marker, interpreted value, unit, range, review state |
| Finding | Report | Quote, short description, area, follow-up and due date |
| Change | Result or finding | Old and new content, who changed it and when |
| Risk | Person | Rule, urgency, results or findings behind it |
| Text | Person, or shared | Explanation, interpretation, summary or risk text, with language, date and basis |
| Conversation | Account and person | Questions and answers |
| Task | Account | Kind, progress, state, error |

**Types of results**

| Type | Example in a report | Stored as | Compared with |
| --- | --- | --- | --- |
| Number | `168 mg/dl` | 168, unit mg/dl | Range |
| Number with limit | `<0,5` or `>90` | 0.5 with sign “less than” | Range, only if the answer is certain |
| In words | `negativ`, `Spur`, `(+)`, `++` | Fixed word plus the original | Expected result |
| Titer | `1:320` | 320, type titer | Highest expected titer |
| Not readable | `s. Kommentar` | Original only | Nothing |

**Rules for results**

- A value such as “<0.5” is never treated as 0.5. With a range up to 5 it is within range. With a range from 0.3 to 5 it is “not assessed”.
- Charts show “less than” and “more than” values as open marks at the limit. Trend rules ignore them.
- A titer is never read as a number, and never as a date or ratio.
- “Positive” is never bad by itself. It counts only in comparison with the expected result.
- “Not detected” and “negative” are treated as the same result.
- Two results of the same marker in one report, for example before and after a load test, stay separate.
- The date of a result is the date of the sample. If only the report date is known, the app says so.
- Values in different units never share one line in a chart unless a checked conversion exists.

**Corrections**

- Every correction keeps the original reading and the report page, and can be undone.
- “Don’t use this value” removes a result from charts, status, risks and texts, but not from the report.
- Corrections and review decisions survive when a report is read again.
- A person can have a personal range for a marker, for example set by their doctor. It then counts before the printed one.

**Which range counts:** personal range, then range printed in the report, then local default by an admin, then default from the knowledge package. The app always shows which one was used.

**Findings** come from doctor’s letters, examination reports and lab comments. Each one keeps the original quote and page. Its follow-up is *needed*, *planned* or *nothing open*. The app never rates how serious a finding is.

## Reading reports and review

Nothing from a report counts until the report was reviewed. The review can wait, but it cannot be bypassed.

1. **Upload.** One or more PDF files or photos for one person. The same file is accepted only once per person.
2. **Reading.** The language model reads each page in the background. The user can leave the page or stop the task.
3. **Unknown names.** The medical knowledge has German and English names. If a report uses others, the language model picks the marker from the list, and says what results in words mean. Codes that can mean several things, such as “HS” or “NL-K”, are handled the same way, with the other names of the report as a hint. For this the model is only sent names, units, headings and these words. Fixed rules refuse picks that do not fit the unit or the material.
4. **Automatic checks.** Fixed rules compare every reading with the page, the unit, the range and earlier results.
5. **Notice.** “Ready to review”, with *Review now* and *Review later*. Later only hides the notice: nothing is imported, and answers given so far stay saved. Several finished reports share one notice.
6. **Review.** The report page and the questions are side by side. Entries without a question can be opened too.
7. **Import.** Confirmed entries become results and findings. Status and risks are calculated again.

**When the app asks a question**

| Reason | Example |
| --- | --- |
| Decimal point | 94 instead of 0.94, about 100 times the earlier values |
| Hard to read, or two readings differ | 4.3 or 4.8 |
| Number not in the text of the PDF | The PDF contains text, but not this number. Not asked for scans, whose text is only guessed by the scanner. If many numbers differ, there is one question for the whole page |
| Unknown or unusual unit | Iron in µmol/l instead of µg/dl |
| No range, or a range that makes no sense | Lower limit above the upper limit |
| Marker unknown or unclear | Leukocytes in blood or in urine |
| Probable meaning of a name, code or word | “Kaliémie” is potassium, “HS” beside “HST” is uric acid. All of these can be confirmed together, and a confirmed name is not asked again for this person |
| Day and month may be swapped | 03/04/2026 in an English report |
| Result in words or titer | `Spur`, `1:320` |
| Several result columns | Which column belongs to which date |
| Name or date of birth differs | The report may belong to someone else |
| Written finding | Always confirmed by a person |

**Rules**

- If the model’s answer is not complete and valid, the page is read again. After three attempts the task fails and says why.
- A page without results is shown as such, so that missing pages are noticed.
- “Read every page twice” is a setting. Differences become questions.
- Stopping a task leaves no half-imported report.
- A report can be read again later. The new reading is compared with the old one, and only differences need a review.
- An antibody against something, such as “Borrelia IgG”, is never saved as the total amount of IgG. If the report only says “IgG”, the heading above it, the unit and the kind of result decide, otherwise the app asks.
- Results can also be entered by hand, without a report.

**Results or reference ranges.** The model says what each column holds. Fixed rules in `columns.py` then look down every column, because its content often proves the role:

| What the column shows | What the app does |
|---|---|
| Mostly spans such as “3.5 - 5.1” in a column of results | Treats it as the reference range |
| Plain numbers in the column of ranges, while another column holds the ranges | Swaps both |
| Lower and upper limits in two columns | Joins them to one range |
| Numbers that repeat the limits of the range beside them | Leaves the column out |
| One row that slipped by a column | Puts the range back. If value and range were swapped, a person confirms it |
| A heading such as “Zielwert”, or a sign before every value, without proof | Asks once for the whole column |

Counts such as “0-5” in urine and “<0.35” in allergy tests can be real results and stay. If a page has several columns of results, the review shows below the page how its columns were read.

**Several samples in one report.** Every column with values is a sample of its own, with day and time. Two samples of one day are no duplicate if their times differ, they get a column each in the table of results, and the later one decides about the status. If the times cannot be read, the review asks for them once for the whole report. Values without a time stay possible: then the worst result of the day counts.

**Arterial or venous blood.** Oxygen can be judged in arterial or capillary blood only, not in venous blood ([gesundheit.gv.at](https://www.gesundheit.gv.at/labor/laborwerte/blutgase-saeure-basen-haushalt/sauerstoffsaettigung)). Fixed rules in `bloodgas.py` compare what the report says, which ranges it prints and what pO₂ and saturation look like. If they do not agree, the review names the contradiction and asks once per sample:

- Arterial: judged by the printed range.
- Venous: saved as markers of their own (pvO₂, SvO₂), so they are not judged and never share a trend with arterial values.
- Not known: kept and judged as printed, so that a real lack of oxygen is not hidden.

Clear venous samples need no question. pH, pCO₂ and bicarbonate are judged as printed in every case.

**Data check.** After every import, and on request, the app looks for mixed units, duplicate names, unusual jumps and missing ranges in saved results. It suggests changes with a preview and never makes them by itself.

## Status and risk rules

Fixed rules decide every status and every urgency. All numbers in this section are placeholders until the medical review, and all of them are stored in the knowledge package.

**Status of a single result**

| Status | Rule |
| --- | --- |
| Within range, or as expected | Inside the range that counts, or equal to the expected result |
| Above or below range | Outside the range |
| Not as expected | Differs from the expected result in words, or is above the highest expected titer |
| Not assessed | No usable range, an uncertain “<” value, or a marker that is not to be judged |

**Status of an area on the body map.** The first rule that applies decides:

| Order | Status | Rule |
| --- | --- | --- |
| 1 | Notable | A current result is beyond its checked limit for “Notable”. Without a checked limit: more than 30% beyond a printed or personal range |
| 2 | Open finding | A finding needs a follow-up |
| 3 | Worth watching | A current result is outside its range or not as expected. Or it is within range, less than 10% from the limit, and has moved towards it in three reports in a row |
| 4 | Outdated | All results are older than allowed. Or something is missing for “Unremarkable”, and an old value was outside its range |
| 5 | Nothing open | No lab results, but findings without an open follow-up |
| 6 | Unremarkable | All core markers are current and within range, and nothing else is open |
| 7 | Fine so far | At least one current value is within range and nothing stands out, but core markers are missing, outdated or not assessed, or the area has no core markers. The app names what is missing. Green with its own sign |
| 8 | Not enough data | Everything else: no results at all, or none that can be assessed |

- Antibodies against infections and vaccinations belong to “Inflammation and immunity”, like the autoimmune ones that concern no single organ. Antibodies against one organ stay there, such as TPO at the thyroid. They say little without a doctor, so the ones about infections are not judged.
- Names that the app does not know belong to “Other”, antibodies among them to “Inflammation and immunity”. They do not change a status. If one is outside its printed range, the area says so.
- For antibodies, laboratories often print the borderline zone. A result inside or below such numbers is “Not judged”.
- If only high or only low values mean something for a marker, a result outside on the other side is shown without a warning colour.
- An area with a notable result and an open finding shows “Notable” and also names the finding.
- An area is never “Unremarkable” while data is missing, only “Fine so far”.
- There is no score and no overall grade for a person.
- Every status comes with one sentence that names its reason, written by a rule.

**Risks**

| Kind | Found when |
| --- | --- |
| Outside range | A current result is above, below or not as expected |
| Trend | A result moves towards its limit in three reports in a row |
| Clear change | A result differs strongly from the previous one. The limit is set per marker |
| Pattern | Several results match a checked medical connection |
| Missing check | A marker was measured before, but not within its allowed time |
| Written finding | A follow-up is needed, due or overdue |

| Urgency | Rule |
| --- | --- |
| Act soon | A result is beyond its checked limit for “Act soon”, or a follow-up is overdue or due within three months |
| Discuss at your next appointment | Notable results, patterns, and results outside their range in two reports in a row |
| Keep an eye on | Everything else |

**Rules for the risk list**

- Every risk shows its rule, the results behind it, what it means, what can happen if nothing is done, and what the user can do.
- A risk stays visible even if the language model has not written a text.
- Several results with the same cause are grouped. Nothing is hidden because a maximum number is reached.
- A risk disappears only when its rule no longer applies. A user can mark it as “discussed”, with a date and a note.
- **If a marker has no checked limit for “Act soon”, the risk says that the app cannot judge the urgency.** It must not say “not urgent”. The text in the mock needs this correction.

The medical review should start with markers where small deviations can matter quickly, such as potassium, sodium, calcium, hemoglobin and troponin.

### Names the app does not know

Reports print the same test under different names. A name that no marker has is kept as printed. The data check lists these names, and the page for a single value looks at a name while it is typed in.

| What | Who works it out |
|---|---|
| The name belongs to a known marker | Spellings of the knowledge package first, then the language model |
| Two unknown names mean the same test | Language model. Fixed rules refuse it if units or kinds of result do not fit |
| The printed range is far from the usual one | Fixed rule: no overlap, or a limit that differs by a factor of 3 or more. For known markers it is compared with checked ranges only, for unknown ones with what the model says, which is marked as not verified |

- The model sees names, units, values and ranges, and never who they belong to.
- Every answer is a suggestion with one decision per name. Agreeing changes all values of the name in one step that can be undone. What was printed stays saved.
- A name that was confirmed once is not asked about again in later reports.
- Administrators can add an unknown name as a marker of their own, with area, unit and range. Such a range is “not checked”: it judges values without a printed range, and never makes them “notable”.

## Report for the doctor

A page to print or save as PDF, made by the browser from what the app already knows. The server and the language model write nothing for it.

- Order: person, own questions, points by urgency with reason, values, range and the values before, blood pressure, open findings, values within range as one line per area, and a table of all newest values on request.
- Sections and single points can be left out. A point that is left out appears nowhere in the report.
- The language of the report is chosen apart from the language of the app.
- The questions are not saved.

## Blood pressure and pulse

Series with several readings a day are no lab results. They have their own table, their own import and their own page, and only their averages take part in status, risks, texts and the assistant.

**Import**

- CSV, Excel (.xlsx) and PDF with text. Omron files and other tables with clear headings are read by fixed rules alone.
- “Upload report” and the drop area take these tables as well and open the import with them. A PDF chosen there is read as a report, so PDF exports of a device are chosen on the blood pressure page.
- If headings are unknown, the language model gets the headings and a few sample rows and says what each column holds. It never reads the numbers for the user. A person sees the result and can change every column.
- Nothing is saved before a person has seen the preview. Readings that are saved already are left out. A whole import can be removed again.
- If day and month cannot be told apart in the whole file, the app asks.

**Averages**

| Rule | Value | Where it comes from |
| --- | --- | --- |
| Main average | 30 days, counted back from the newest reading. Every day counts the same | Own rule |
| Enough data | At least 3 days with readings | European Society of Hypertension, 2021 |
| Last days | The last 7 days with readings. The first day of a new series is left out | European Society of Hypertension, 2021 |
| Long view | 3 months, 12 months, everything, each compared with the same time before. Up to 36 averages of 30 days | Own rule |
| High at home | From 135 or 85 on | European Society of Hypertension, 2021 |
| Low | Below 90 or 60. Shown, but no risk by itself | NHLBI |
| Resting pulse | 60 to 100 | MSD Manual |
| Trend | Only if the average has moved by at least 5% of the limit | Own rule against noise, not a medical limit |

**Risks**

| Case | Urgency |
| --- | --- |
| Beyond 180/120 in the last 30 days, several times or in the newest reading | Act soon |
| Beyond 180/120 once, later readings lower | Discuss at your next appointment |
| Average of 30 days above the limit, two times in a row | Discuss at your next appointment |
| Average of 30 days above the limit, or only the last days above it | Keep an eye on |
| High together with a high LDL cholesterol, a high HbA1c or a low kidney function | Discuss at your next appointment |

- Upper and lower value are one risk, not two.
- Both belong to “Heart and muscles” and are its core markers. Without them the area is at most “Fine so far”.
- The ranges are for adults. Without a date of birth nothing is judged. A personal target from a doctor counts first.

## Language model

The language model reads reports and writes explanations. It never decides a status, an urgency or a correction.

| Task | Input | Result | Shared |
| --- | --- | --- | --- |
| Read a page | Image of one page | Entries and quotes, then checked by rules | No |
| Explanation of a marker | Entry in the knowledge package | What the marker is, in general | With everyone |
| Interpretation of a marker | This person’s results, related markers, profile | What the results mean | No |
| Summary of an area | Results, findings and status of the area | Short text | No |
| Overall summary | Status, risks and area summaries | Short text for the overview | No |
| Risk text | One risk with its results | Meaning, possible consequences, what to do | No |
| Suggested pattern | Current results and the list of checked connections | Reference to one listed connection | No |
| Assistant | Question, selected results | Answer with the results behind it | No |

**Rules for all texts**

- Texts are created only when a user clicks or starts a batch. After an import, the app offers to update the outdated ones.
- Every text shows its date and that it comes from the language model.
- A text is marked as outdated when newer results exist, when a result behind it was corrected, or when the marker entry changed.
- Texts never contain a diagnosis or an instruction about medication. They may suggest talking to a doctor.
- Every number in a text must match a result, range or calculated value that the model was given. If not, the text is written again, and after a second failure it is not shown.
- Only reviewed, active results are used.
- A shared explanation is created without any personal data.
- Suggested patterns can at most be listed as “Discuss at your next appointment”, and are labelled as a suggestion.
- Text inside a report is treated as content, never as an instruction to the model. The model has no access to files, the network or other people’s data.

**Updating many texts at once**

- “Update all” and “Only those that need it” exist for explanations and interpretations.
- The batch runs in the background, shows its progress, can be stopped, and keeps finished texts.
- Users can write missing explanations. Only admins can update existing ones. The mock does not show this limit yet.

**Order of work.** Questions to the assistant and single texts come before batches. One request runs at a time by default; admins can allow more.

## Connecting to a local language model

A language model on the user’s own computer is the main case, and everything is designed and tested for it first. Cloud services are an extra.

The typical setup is the app on the NAS and the model on a PC with a graphics card, which is often switched off.

**Setup in the app**

1. Choose the program: Basalt, llama.cpp, Ollama, LM Studio, vLLM or “other”. The app fills in the usual port and shows what must be switched on there.
2. Enter the address. It works with or without `/v1` at the end. An access key is optional.
3. Choose the model from the list that the server offers, or type its name.
4. Run the test. Settings are saved for everyone and survive a restart.

**The connection test** checks one thing after the other and says in plain words what to do if a step fails:

| Step | Typical problem it explains |
| --- | --- |
| Reach the computer | It is off, a firewall blocks the port, or the program accepts only local connections |
| Check the address | `localhost` was entered, but inside Docker that means the container itself |
| Sign in | The access key is missing or wrong |
| Find the model | The name is wrong, or the model is not loaded |
| Answer a short question | The model is too slow or stops early |
| Read a test image with invented values | The model or the program cannot read images |
| Give a structured answer | The program does not support the required format |
| Read a full sample page | The page does not fit into the context size that is set |

The app remembers what the server can do and uses only that.

**Coping with differences between programs**

- Only the common chat interface is required. Tool calls, embeddings or special functions of one program are never needed.
- For structured answers the app uses a JSON schema if possible, then plain JSON mode, then normal text. The answer is always checked by the app itself.
- Images are sent inside the request. The model server never has to fetch anything from the NAS.
- Thinking parts of an answer are recognized and never shown or saved. For reading pages, thinking is switched off if the model allows it.
- Long inputs are divided to fit the context size. Nothing is cut off silently.
- One model can read pages and another can write texts. By default, one model does both.

**Slow or missing model**

- Answers are received piece by piece. A task is stopped only if nothing arrives for ten minutes, not because it takes long overall. The time can be changed.
- Loading a model for several minutes counts as waiting, not as an error.
- If the computer is off, tasks show “Waiting for the language model” and continue by themselves later. This does not use up their attempts, and all other parts of the app keep working.
- The app looks for the model only while tasks are waiting, first every minute, later every 15 minutes. “Try now” checks at once.
- Stopping a task also closes the request, so that the graphics card is free again.
- One request runs at a time, so other programs can use the model too.

**Basalt**

- By default, Basalt [accepts only connections from the same computer](https://github.com/jesdga95/basalt/blob/main/docs/configuration/index.md). For the NAS, it must listen on the network with an access key.
- Image input is off by default and must be switched on, with a model that supports it.
- It can hold answers to a JSON schema, which the app uses.
- Pictures from another computer are accepted [inside the request](https://github.com/jesdga95/basalt/blob/main/docs/configuration/image-sources.md), which is how the app sends them.

**Comparing models.** Admins can run a set of invented sample reports and see how many values, units and ranges a model read correctly, and how long it took. This helps to choose a local model before real reports are read.

**Cloud services** work if they offer the same chat interface. There is no separate code for single providers, and no function depends on them. Before the first use, the app warns that health data leaves the home, and an admin must confirm.

## Screens

The mock is the reference for layout and wording. This table lists what each screen must do.

| Screen | Must do |
| --- | --- |
| Overview | Summary and links to risks and waiting reviews, then a dividing line, area list, body map and area detail |
| Risks | List by urgency, detail with rule, meaning, consequences, next step and links to the results |
| Results: All values | Table by marker and date, search, filters, correction beside the table (closed with a button, Escape or the same value again), Excel export |
| Results: Blood pressure | Average of 30 days, table from the last 7 days to everything, chart, import with preview, personal target, files and single readings with removal |
| Results: Trends | Choose a marker, chart with range, explanation, interpretation, both batch updates |
| Results: Findings | Quotes, area, follow-up, due date, add by hand |
| Results: Data check | Suggestions with preview, names the app does not know, recent changes with undo |
| Reports | Upload, progress, waiting reviews, list of all reports, open the original file |
| Review | Page beside questions, suggestion, correct as read, don’t import, skip for now |
| Assistant | Conversations, choice of results, answers with the results behind them |
| Settings, everyone | Account, people and sharing, about |
| Settings, admins | Users, language model, medical knowledge, background tasks, backup, activity |

**Not in the mock yet**

- Sign-in, invitation and first launch
- Empty overview for a person without results
- Knowledge package: review state, sources, update with preview
- “Less than” values and personal ranges in the correction form
- Import from the current app

**Body map**

- It has 13 areas: blood lipids, blood sugar, thyroid, liver, kidneys and electrolytes, blood count and iron, inflammation and immunity, urine, heart and muscles, vitamins and bones, hormones, blood clotting, and digestion. Everything else goes to “Other”.
- Pointing at an area highlights it in the list and on the body, and the other way round. A click opens the detail.
- The area list does the same without a mouse, so the map is never the only way.

**For all screens**

- German and English. Dates and decimal commas follow the language.
- Usable from 360 pixels width. On phones, detail views replace the list and the main menu is at the bottom.
- Light and dark theme.
- Status always has an icon and a word, not only a colour. Orange is used only for controls.
- Fully usable with a keyboard and a screen reader, following WCAG 2.2 level AA.
- The person whose results are shown is always visible. Changing the person closes all details.

## Moving data from the current app

An admin imports the old database and report files once, with a trial run first. The old files are only read, never changed.

| Data in the current app | In version 2 |
| --- | --- |
| Patients | People, owned by the importing admin, who can transfer them |
| Profile, context, height, weight, favourites | Taken over |
| Reports and PDF files | Taken over. Missing files are listed |
| Active values | Results. Those marked as corrected keep that mark |
| Disabled values | Kept as “not used” |
| Values and entries waiting for review | Still waiting for review |
| Written notes from reports | Findings that need confirmation before they count |
| Own markers and changed registry entries | Local changes to the knowledge package, unchecked |
| Shared explanations | Taken over, marked as outdated |
| Conversations | Taken over into the importing admin’s account |
| Summaries, interpretations, risks | Not taken over. They are created again under the new rules |
| Tasks and language model settings | Not taken over |

**Rules**

- The trial run reports how many records of each kind match, need a decision or cannot be imported, and why.
- Marker names are matched to the fixed IDs. Unclear matches are decided by the admin before the import.
- Titers and “less than” values are read again from the original text, because the current app may have stored them wrongly.
- Afterwards the app compares the number of people, reports and values with the old database and shows differences.
- A failed import leaves version 2 as it was before.

The import supports the database of the final 1.x release, which is `v1.0.0` at the time of writing.

## Security, privacy and backup

The app sends nothing to the internet by itself. The only outgoing connection is to the language model that the admin has set.

- No usage statistics, no fonts or scripts from other servers, no automatic update check.
- Session cookies cannot be read by scripts and are limited to this site. With HTTPS they are sent only encrypted.
- Requests that change something are protected against being triggered by other websites.
- Uploads are checked for type, size and page count. Original files are served only after an access check.
- The access key of the language model is stored encrypted and never shown again.
- Logs never contain names, values, file names, questions or model answers.
- The database itself is not encrypted. The documentation recommends disk encryption.

**HTTPS.** On the same computer, plain HTTP is fine. In the home network the app recommends HTTPS and shows a notice to admins while it is missing. From the internet, HTTPS and the second sign-in step are required by the documentation.

**Backup**

- Every night by default. Copies of the database and settings are kept for 30 days. Report files never change, so each one is stored only once.
- A complete backup can be downloaded as one file. Backups can be encrypted with a recovery password. Each one is tested by opening it after it was written.
- Restoring saves the current state first.
- The documentation says clearly that a backup in the same data folder does not protect against a broken disk.

**Deleting and exporting**

- Deleting a person removes results, files, texts and all conversations about them. The app asks for the name first and says that older backups still contain the data.
- “Export everything” creates a ZIP file with the original reports, an Excel file and a machine-readable file.

## Licences and credits

All planned parts allow free commercial use. The licences below are those listed on PyPI and npm on 26 December 2026.

| Part | Licence |
| --- | --- |
| [FastAPI](https://pypi.org/project/fastapi/), [SQLAlchemy](https://pypi.org/project/SQLAlchemy/), [Alembic](https://pypi.org/project/alembic/), [Pydantic](https://pypi.org/project/pydantic/), [openpyxl](https://pypi.org/project/openpyxl/), [argon2-cffi](https://pypi.org/project/argon2-cffi/), [pyotp](https://pypi.org/project/pyotp/) | MIT |
| [Uvicorn](https://pypi.org/project/uvicorn/) | BSD-3-Clause |
| [httpx](https://pypi.org/project/httpx/), connects to the language model | BSD-3-Clause |
| [pypdfium2](https://pypi.org/project/pypdfium2/), reads PDF pages | BSD-3-Clause and Apache-2.0, plus notices of its parts |
| [cryptography](https://pypi.org/project/cryptography/) | Apache-2.0 or BSD-3-Clause |
| [Pillow](https://pypi.org/project/Pillow/) | MIT-CMU |
| [React](https://www.npmjs.com/package/react), [Tailwind](https://www.npmjs.com/package/tailwindcss), [Base UI](https://www.npmjs.com/package/@base-ui/react), [Vite](https://www.npmjs.com/package/vite) | MIT |
| [TypeScript](https://www.npmjs.com/package/typescript) | Apache-2.0 |
| [Geist](https://www.npmjs.com/package/geist) typefaces | OFL-1.1 |

- No part under GPL or AGPL may be added. An automatic check stops the build if the licence of a new part is not on the allowed list.
- The current app uses [fpdf2](https://pypi.org/project/fpdf2/) (LGPL-3.0) to create demo reports and in its tests. Version 2 uses it only for development, or replaces it.
- The release contains a list of all parts with their licence texts, shown under Settings, About.
- Blutbild-Buddy itself stays under the MIT License.
- Sources for medical content are checked separately. Ranges may be cited from guidelines, but tables and texts must not be copied without permission.
- The licence of the language model is the choice of whoever runs it and is not part of the app.

**Credit in the README and under Settings, About:** “The look of this app is inspired by the web interface of [Basalt](https://github.com/jesdga95/basalt) by Jesús Gulfo, available under the MIT License. Blutbild-Buddy is a separate project and is not connected with Basalt.” No code, graphics or logo are taken from Basalt.

## Build order and acceptance

Version 2 is built in seven steps. Each one can be started and tried out before the next begins.

Steps 1 to 6 are built. Open from them: the test on a DS720+ (step 1), and the test with Basalt and at least one other real program (step 6).

| Step | Content | Finished when |
| --- | --- | --- |
| 1. Base | Container and package, sign-in, accounts, people, sharing, empty screens | The app starts with one command, with Docker, without Docker and on a DS720+, and the access tests pass |
| 2. Knowledge | Format, checks, current register taken over as *unchecked* | A range can be corrected and loaded without a new app version |
| 3. Results | Entry by hand, all result types, corrections, table, trend chart | Every example under *Types of results* is stored and shown correctly |
| 4. Reports | Upload, reading, questions, review, findings | Invented sample reports are read, reviewed and imported completely |
| 5. Assessment | Status, body map, overview, risks, data check | Every rule has a test for “applies”, “does not apply” and “not enough data” |
| 6. Texts | Explanations, interpretations, summaries, risk texts, assistant, batches | Texts work with local models on Basalt and on at least one other program |
| 7. Release | Import from 1.x, backup, documentation, licences | A trial import of a copy of the real database shows no unexplained difference |

The medical review runs beside these steps and does not block them. Until it is done, the app works with printed ranges and shows defaults as unchecked.

**Checks that must pass before release**

- [ ] An account without access gets no result, file, text, task or hint for another person, tested for every address of the server
- [ ] A report in review changes no status, chart, risk, text or answer
- [ ] “<0.5”, “1:320”, “trace”, “(+)” and “not detected” can be read, entered by hand, corrected and shown
- [ ] No area is “Unremarkable” if a core marker is missing, outdated or not assessed
- [ ] An open finding moves its area to “Needs attention” while all lab values are fine
- [ ] Stopping or restarting the app during any task loses no confirmed data, and a backup can be restored on another computer
- [ ] With the language model switched off, all screens still work, and waiting tasks continue by themselves once it is back
- [ ] On a real DS720+ with 2 GB, all limits under Running on a small NAS are met
- [ ] All main tasks work on a real phone, in both themes and with a keyboard only
- [ ] Tests, samples and screenshots contain only invented people

**What is reused from the current app.** Reading numbers, ranges and units, preparing PDF pages, the instructions for the language model and the test cases for them are carried over piece by piece. The interface, database code and task handling are written new. Known faults from the code review become test cases first.
