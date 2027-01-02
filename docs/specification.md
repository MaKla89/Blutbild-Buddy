# What Blutbild-Buddy does

This document describes how the app behaves and which rules it follows. Version 1 is in the [release v1.0.0](https://github.com/MaKla89/Blutbild-Buddy/releases/tag/v1.0.0) and has nothing in common with this code.

## Purpose and scope

Blutbild-Buddy is a private, self-hosted web app that turns lab and doctor’s reports into an understandable, long-term overview for a household.

**Goals**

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

**Basic decisions**

| Topic | Decision |
| --- | --- |
| Audience | Private use in a household, invited accounts only |
| Status and urgency | Set by fixed rules, never by the language model |
| Review | Can be done later, or handed to the language model; data that neither has checked never counts |
| Languages | The interface is German and English; reports can be in any language |
| Reference device | Synology DS720+ with 2 GB of memory, running Docker |
| Language model | A local model on another computer is the main case; cloud services are an extra |

**Not built**

- A second step when signing in. The app is therefore only meant for the home network and VPN.
- Automatic backups at night, encrypted backups, and an export of everything in one file.
- An import of the data of version 1.
- Joining two people to one.
- Own ranges for children and during a pregnancy. For children, the ranges printed in the report count. The app does not know about a pregnancy, so its own ranges may not fit then.

**In use:** on a DS720+, with real reports, a real Omron export and Mistral 5 Nano as the local model.

**Not tested yet:** reports from many different laboratories, exports of blood pressure devices other than Omron, and every program for language models.

**Not checked by a doctor:** the medical content was compared with published sources by an AI. The app says so at every entry.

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
- A ready-made image is on GitHub, for standard PCs (amd64) and for ARM devices (arm64). GitHub builds it from this repository when a release is published, and checks first that the app starts.
- The image can also be built from the source code, with `compose.build.yaml` instead of `compose.yaml`. That needs no special functions of Docker.
- The app runs as a normal user, not as root, with a read-only file system apart from the data folder.
- It listens only on the same computer by default. Opening it to the home network is one documented setting.

**Without Docker**

- The app is a single Python package that contains the finished interface. Installing it from the repository needs Node.js once.
- Installation: `uv tool install`, see the README. Start: `blutbild-buddy serve`.
- The same commands work in both cases: `serve`, `backup`, `restore`, `reset-password` and `doctor`, which checks the setup.

**Settings**

- Only the data folder, address and port come from environment variables. Everything else is set in the app.
- `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY` still work, but only as starting values for the first launch. The key is then saved with the address. With another address the app forgets it, like a key that was entered by hand.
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
| Opening a screen, with 20,000 stored results, of which up to 5,000 of one person | Below 1 second |

The app runs on a DS720+, but these numbers have not been measured there yet. On a normal computer, the results of a person with 5,000 results open in about half a second, and with 20,000 of one person in about 1.5 seconds.

**How the app stays small**

- The background worker starts when there is work and ends when it is done.
- Pages of a report are prepared one at a time, never the whole file at once.
- Charts, the body map and tables are drawn in the browser, not on the NAS.
- Large data libraries such as pandas are not used. A small connection to the language model replaces the OpenAI package.
- Status and risks are calculated when a page is loaded and never saved, so they are always up to date.
- Checking a password uses about 19 MB, and only one check runs at a time.
- While nobody uses it, the app writes nothing to the disk, so it does not keep the drives awake. Docker or other services still can.
- After a crash, background work is tried again after a pause that grows from 5 seconds to 5 minutes.

The installation on a Synology is described in [nas.md](nas.md).

## Medical knowledge as data

Everything medical lives in one versioned knowledge package, separate from the program. A correction to a range or threshold must never need a code change.

**What an entry contains**

| Field | Purpose |
| --- | --- |
| Fixed ID | For example `ldl_cholesterol`. Never changes, even if names do |
| Names and spellings | German and English, plus the names labs print |
| Material | Blood, urine or stool. The same name in blood and urine makes two markers |
| Result type | Number, in words or titer |
| Units | Standard unit, accepted units and conversion factors |
| Default ranges | Any number, each limited by sex, age and special conditions |
| Limits for “Notable” | Per marker, above and below, or “no limit known”. A second one only for a unit that cannot be converted |
| Limits for “Act soon” | Per marker, above and below, or “no limit known”. A second one only for a unit that cannot be converted |
| Meaningful direction | Whether high, low or both matter |
| Counts as current for | For example 12 months |
| Area and core marker | Where it appears on the body map, and whether the area needs it |
| Not to be judged | For tumour markers, infection tests and drug levels |
| Source and review | Reference, state, reviewer and date |

The package also holds the areas, the risk rules, the list of checked medical connections and the related markers that the language model gets as context.

**Consequences and symptoms.** The package says for many results above or below the range what can follow if they last, and what a person may notice. Each entry is in German and English, has a source and a review state, and contains no numbers. Only *checked* entries are used. One entry can belong to several markers, such as creatinine above and eGFR below the range.

**Review state.** Every range, factor, limit and rule is either *unchecked*, *checked* or *rejected*.

- New entries start as *unchecked*.
- An unchecked default range is shown as such and never leads to “Notable” or “Act soon”.
- An unchecked limit for “Notable” or “Act soon” is not used. The general rules under *Status and risk rules* apply instead.
- Unit conversions must be checked before use. Until then, the app keeps units apart and says so. Different spellings of the same unit, such as 10³/µl and G/l, are not conversions and work from the start.

**Ranges that depend on the test.** If the usual range differs so much between laboratories that one number could call a wrong result normal, the package has no range. This goes for free testosterone and troponin I. Without a printed range such a result is “Not assessed”, except beyond a checked limit.

The app is useful even without checked entries, because the ranges printed in the reports always come first.

**Updates**

- The app ships with a package. A newer one can be loaded as a file without updating the app.
- Local changes by an admin are stored separately and survive updates. If both changed the same entry, the admin decides.
- Before an update is applied, the app shows what changes and how many results would get a different status.
- After an update, all statuses and risks are calculated again. Results themselves never change.
- Texts written with an older version of the entry are marked as outdated, not deleted.

**Automatic checks for every package:** no overlapping ranges, no lower limit above an upper limit, no spelling that belongs to two markers, conversions that work in both directions, and no *checked* entry without source, reviewer and date.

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
| Share, transfer or delete the person | Yes | No | No | No |

**What only admins can do**

- Invite, block and delete accounts, and hand out the admin role. The last admin cannot be removed.
- Change the language model and the medical knowledge.
- Update existing shared explanations, one by one or all at once.
- See background tasks without file names, values or texts, and see the activity log.
- Save, download, add, delete and restore backups.

**Rules**

- The server checks access on every request. Hiding a button is never the only protection.
- Asking for something without access gives the same answer as asking for something that does not exist.
- Conversations with the assistant belong to the account that wrote them. Even the person’s owner cannot read them.
- Deleting a conversation stops its unanswered question tasks. An answer is saved only while the same task, message, conversation, account and person still belong together.
- If sharing ends, access ends at once, including open pages and running tasks started by that account. Its list of tasks no longer shows anything about that person.
- Retrying a model task only affects tasks of the calling account and people it can still access. Changing the model settings as an administrator retries all tasks.
- If “edit” becomes “view”, tasks of that account that would change something are stopped. Questions to the assistant go on.
- If an account is blocked, all its tasks are stopped. If somebody is no administrator any more, their tests of the language model are stopped.
- After signing out, waiting uploads of this browser are not sent any more.
- An account that owns people can only be deleted after they were transferred or deleted.

**Signing in**

- At first launch the app prints a one-time setup code in its log. Only someone with this code can create the first admin.
- New accounts are created through an invitation link that works once and expires after seven days.
- Passwords have at least 12 characters and are stored as Argon2id hashes. Repeated wrong attempts are slowed down.
- Users see their signed-in devices and can sign them out.

**Known limits:** whoever runs the server can read the database. An admin could misuse a password reset to get into an account, so the app logs every reset and tells the user at the next sign-in. An admin can also download a backup, which holds everyone’s results, so the app logs every download. It cannot prevent either.

## Data

The app always keeps what the report printed. Everything else, such as a cleaned-up value or a status, can be calculated again from it.

**Main records**

| Record | Belongs to | Holds |
| --- | --- | --- |
| Person | Owner | Name, date of birth, sex for reference ranges, height, known conditions and notes |
| Medication | Person | Name, active ingredient, and its steps: from when on, dose, how often, reason |
| Weight file | Person | Imported scale table and its source |
| Weight reading | Person | Day, optional time, value, kg or lb, note and source file |
| Report | Person | File, checksum, date, lab or practice, state |
| Entry | Report | One reading exactly as printed, with page and position |
| Result | Entry | Marker, interpreted value, unit, range, review state |
| Finding | Report | Quote, short description, area, follow-up and due date |
| Change | Result or finding | Old and new content, who changed it and when |
| Risk | Person | Rule, urgency, results or findings behind it |
| Text | Person, or shared | Explanation, interpretation, summary or risk text, with language, date and basis |
| Conversation | Account and person | Questions and answers |
| Task | Account | Kind, progress, state, error |

Weight is no longer edited in the person profile. The old profile value remains only as an explicitly undated fallback until the first home-weight reading exists; the app never invents a date for it. The profile links to Data → Weight.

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
- Values in different units never share one line in a chart unless a checked conversion exists. A marker with units that cannot be converted, such as lipoprotein (a) in mg/dl and nmol/l or neutrophils in % and as a number of cells, stays one marker. Each of its units has its own chart with its own range, below the newest value in that unit.
- Every account can choose the unit in which it sees a marker, under the trends. The choice is offered if a checked conversion gives another number. All markers of blood glucose, from the laboratory and from home, share one choice, and so do the blood lipids. Results that cannot be converted into the chosen unit keep their own.
- A chosen unit only changes what is shown: overview, trends, results, risks and the report for the doctor. A converted result also names its original value in the tables, and the report for the doctor says that values were converted. Status and risks are worked out from the saved values. Corrections, the data check, the texts and answers of the language model and the Excel export keep the original unit.
- Converted numbers are rounded to three digits, or to whole numbers if they are longer. HbA1c has one decimal in % and none in mmol/mol.
- If a report prints the same result in two units that can be converted, such as HbA1c in % and mmol/mol, both are saved, and the chart shows one point.

**Corrections**

- After an answer in the review, its buttons stay locked until the next question is there, so that a quick second click does not change the answer.
- Every correction keeps the original reading and the report page, and can be undone.
- The mark “AI” is part of this. If a person leaves out or corrects such a value, it loses the mark, and undoing the change brings the mark back. A value that somebody has confirmed since keeps no mark.
- If somebody else changed the same result, finding or personal range since the page was opened, nothing is saved, and the app asks to reload the page. This goes for every field, also the date and the note.
- “Don’t use this value” removes a result from charts, status, risks and texts, but not from the report.
- Corrections and review decisions survive when a report is read again.
- A person can have a personal range for a marker, for example set by their doctor. It then counts before the printed one.

**Which range counts:** personal range, then range printed in the report, then local default by an admin, then default from the knowledge package. The app always shows which one was used.

**Glucose from the laboratory** is either fasting or not fasting. There is no third marker for “not stated”.

- Fasting glucose has its usual range and limits.
- Glucose that is not fasting has no range, because none is generally agreed. The range printed in the report does not count either, because laboratories often print the one for fasting. It is not judged, and never “Notable”. Only the limits for “Act soon” stay, below 2.5 and above 20 mmol/l. A personal range still counts.
- If the report does not say which one it is, the review asks. An answer goes for one blood sample and is never remembered for the next one. A second copy of a value that was answered is not asked about.
- Values that version 2.8 or older saved without this statement are not guessed. The data check asks once for each of them. Until then they are marked “fasting?”, are not judged except beyond the limits for “Act soon”, and are left out of the charts with readings from home.

**Findings** come from doctor’s letters, examination reports and lab comments. Each one keeps the original quote and page. Its follow-up is *needed*, *planned* or *nothing open*. The app never rates how serious a finding is.

## Reading reports and review

Nothing from a report counts until a person has reviewed it, or until the *AI review* that a person started has checked it. The review can wait, but it cannot be bypassed.

1. **Upload.** One or more PDF files or photos for one person. The same file is accepted only once per person.
2. **Reading.** The language model reads each page in the background. The user can leave the page or stop the task.
3. **Unknown names.** The medical knowledge has German and English names. If a report uses others, the language model picks the marker from the list, and says what results in words mean. Codes that can mean several things, such as “HS” or “NL-K”, are handled the same way, with the other names of the report as a hint. For this the model is only sent names, units, headings and these words. Fixed rules refuse picks that do not fit the unit or the material.
4. **Automatic checks.** Fixed rules compare every reading with the page, the unit, the range and earlier results.
5. **Notice.** “Ready to review”, with *Review now* and *Review later*. Later only hides the notice: nothing is imported, and answers given so far stay saved. Several finished reports share one notice.
6. **Review.** The report page and the questions are side by side. Entries without a question can be opened too. A question that was answered shows its answer instead of the form, with *Change answer* and *Next open question*. It keeps its number, and the list below says which ones are answered. If the app suggests a value, the form is filled with it, and both buttons name the value that they save. After an answer, the page goes to the start of the next question, and after the last one to the button for the import.
7. **Import.** Confirmed entries become results and findings. Status and risks are calculated again.

**Readings from home among the reports**

- Before a PDF or photo is read, the language model gets a small picture of the first page and says whether it is a report, readings from home (blood pressure, blood glucose or weight), or neither. Only if the first page is no report, it looks at the next ones, up to three. One page of a report is enough to read the whole file as a report, and so is an answer that cannot be used.
- A report that only mentions a weight or a blood pressure stays a report, and so does a long-term measurement that a practice evaluated.
- For readings from home, nothing is read. The app asks, and a person opens the import with the same file or lets it be read as a report. In the import, the rules are the same as for a file that was chosen there.
- A file with several kinds of readings waits in each of their imports. When the readings of all of them are saved, the file leaves the reports. Until then it stays there, and it can be deleted.
- The app does not ask again after a person has said that it is a report, or if results of it are saved. *Read again* also looks at files from before this check.

**When the app asks a question**

| Reason | Example |
| --- | --- |
| Decimal point | 94 instead of 0.94, about 100 times the earlier values |
| Hard to read, or two readings differ | 4.3 or 4.8. The question names both, also if a value is read differently from the saved one |
| Another value in the row of the PDF | The PDF contains text, and it has 23 in this row instead of 17, or has the value in another column. The review suggests what stands there. If many rows differ after a second reading, there is one question for the whole page |
| Number not in the text of the PDF | The PDF contains text, but not this number. Not asked for scans, whose text is only guessed by the scanner. If many numbers differ, there is one question for the whole page |
| Very far outside of the range | Potassium 9.8. Beyond the checked limit for “Act soon”, or without one, more than ten times beyond the range. Not asked if a similar value was saved before |
| Unknown or unusual unit | Iron in µmol/l instead of µg/dl |
| A range that makes no sense | Lower limit above the upper limit |
| Glucose without a statement about fasting | “Glukose” or “GLU”, but not “Glukose (nüchtern)” or “Gelegenheitsblutzucker”. Answered with *Fasting* or *Not fasting*, for each blood sample |
| Marker unknown or unclear | Leukocytes in blood or in urine, or protein in the blood with a result in words, which only exists in urine |
| Probable meaning of a name, code or word | “Kaliémie” is potassium, “HS” beside “HST” is uric acid. All of these can be confirmed together, and a confirmed name is not asked again for this person |
| Day and month may be swapped | 03/04/2026 in an English report |
| Result in words or titer that looks misread | `Spur` for potassium, which is always a number, or `1:380`, which no laboratory dilutes to |
| A column without a clear date | “Vorwert” without a day. Asked once for the whole column, which can also be left out |
| Two samples with the same values | Potassium 4.0 and sodium 138 at 08:10 and at 14:30 as well |
| The same sample as in another report | Nearly the same values, but another date |
| A date that cannot be right | A column from 2099, or from before the date of birth |
| Name or date of birth differs | The report may belong to someone else |
| Written finding | Always confirmed by a person or an AI review. Several findings of a report are one question with a list |

A missing range is a note beside the value and not a question, because a person can seldom add one. The value is then not judged.

**The text of the PDF as a second witness.** Many PDFs contain their text, with the place of every word. After reading a page, fixed rules look for the row of each value in it:

- A value is *proven* if exactly one row has this name, the value, the unit and the range agree with it, and nothing else is left over in the row, apart from marks such as “+” or “H”. If a cell of the row is empty, the place of the value has to fit its column too.
- A proven value was not misread. So the app does not ask about it because it was hard to read, because two readings differ, because of its decimal point, an unusual titer, or because it is far out of range. A value that would be “Act soon” is still asked about, and so is everything that the text cannot answer: what a name means, the unit, the range, the day and duplicates. As long as the name itself is a question, a value far out of range stays one too, because it can be a sign that the name was understood wrongly.
- If another number stands in the row, the review asks and suggests it. An AI review can settle this if it reads the same as the text.
- If more than three values and more than 20 % of a page stand in other rows or columns, the model probably slipped by a row. The page is then read once more. The model learns which tests are affected, but not what the text says. If it stays that way, there is one question for the page, and the text of this page proves nothing.
- Whenever a row is not certain, for example because a name stands there twice as often as it was read, or a value stands on two lines, nothing changes and the other checks go on as before.
- Photos have no text, and the text of a scan is only guessed by the scanner. Both prove nothing.

**One answer for the same name.** If a person says what a name means, or keeps it as another marker, this goes for the same printed name in all reports of the person that are not imported yet, and in those that are read later. It does not go for names such as “IgG” that mean nothing alone, for another material, for a value whose unit does not fit the marker, or where another marker was suggested. Everything else that is unclear about such a value stays a question. If the answer is changed, the values that followed it change too. Values that were settled this way are shown as answered and can be changed one by one.

**Accept all suggestions.** A shortcut for one report, for people who do not want to look at every question. It is not recommended, and a dialog says so before anything happens, with the number of questions that it answers and that stay open.

- It takes the value that the app suggests. Without one, it assumes that the value, the unit, the range and the sentence were read correctly. If the same value is already there for this day, the second one is left out.
- These stay open: every value that would be “Act soon”, a value that cannot be read, stands in another column of the PDF or differs from another one of the same day, one that would replace a saved value, a suggestion that the rules doubt as well, a name with several meanings or with similar markers to choose from, names such as “IgG” that mean nothing alone, and whether glucose was measured fasting.
- Of the questions about the whole report, it only answers the one about numbers that differ from the text of the PDF, and only if no other one is open and no rows seem to have slipped. Whose report it is, dates and times, the kind of blood, the role of a column, samples with the same values and the same sample in two reports stay with a person. Without a date of the report, nothing is accepted.
- No person has checked what is accepted this way, so it carries the mark “AI” everywhere, as after an AI review, and the review says “suggestion accepted, not checked”. Finishing the review does not remove this mark. Only confirming or changing the single value does. If the question about numbers that differ from the text is accepted, all values of that page that had no question get the mark as well.
- The answers can be changed one by one, and nothing is imported before the review is finished. If an AI review was started before, they count right away, as every other answer does.
- Questions in other open reports stay open, also for the same name, and accepted names are not remembered.

**AI review.** A person with the right to edit can hand the open questions to the language model, for one report or for all that wait for a review. Without that click it never runs.

- The model gets one small question at a time, together with pictures of the page: copy this row, which marker of the list is it, what does this word mean, does this column hold results, copy this sentence. It is not told what was read before.
- It sees the whole page, made from the original again and about 15 % larger than at the first reading (about 230 instead of 200 DPI for A4). If the PDF has text, it also gets an enlarged cutout: the row with two rows above and below, under the headings of the columns, at up to 400 DPI and 2400 pixels wide. The text of the PDF only says where the row stands, and is not sent to the model. If the place is not certain, for example because the name stands there more often than it was read, there is no cutout. Photos, and scans without text, never have one.
- Some programs accept only one picture, or have little room. Then the review goes on with the page alone, and if that is still too much, with a smaller one.
- For an unknown name, the list of markers has all names that the medical knowledge has, in German, English and other spellings. If the context of the model is too small for all of them, or not known, each marker gets fewer, with English and German first.
- The day of a column stays with a person. Only reports that an older version of the app has read can still have this question at single values.
- Fixed rules compare its answer with the first reading. It counts only if the model says that it saw the place clearly, both readings agree (or it agrees with the second reading, the text of the PDF or the suggested decimal point), and no rule has a doubt left. Otherwise the question stays open and says why that was not enough. If the readings differ, it shows all of them below each other, with unit and range.
- These always stay with a person: whose report it is, a missing or unclear date and the times of samples, arterial or venous blood, the same sample in two reports, a value that differs from a saved one, whether glucose was measured fasting, and every value that would be “Act soon”.
- What is answered, and what was read without doubt, counts right away, while the review stays open. As long as a question about the whole report is open, nothing from it counts. An open question about the day of a column only holds back this column.
- Answers of the AI are light blue in the review and say “answered by the AI”. Everything that no person has confirmed carries the mark “AI” in the overview, the results, the trends, the risks, the assistant, the report for the doctor and the Excel file.
- A mark goes away when a person confirms or changes the value, or finishes the review, except for suggestions that were accepted unchecked. Every answer can be taken back, and so can the whole AI review of a report. What a person confirmed or changed stays then.
- An answer of the AI about a name counts for this report only. Names are remembered only if a person confirmed them.

**One list of everything with the mark.** “Review AI values” under Data, also linked from Reports, lists every value and finding with the mark “AI”, which no person has confirmed, across all reports. Each one stands beside its row in the report, with the value marked, and a person confirms it, corrects it or leaves it out. Every answer is saved at once. The app only marks a row if the text of the PDF leaves no doubt about the place. For photos, scans and all other cases it shows the whole page. A finding that is left out is deleted, which can be undone, and does not come back when the review of its report goes on.

**After an update.** At its first start, a version with new rules looks at the reports that wait for a review and removes questions it would not ask any more. Answers stay.

**Rules**

- If the model’s answer is not valid, the page is read again, and the model is told what was wrong. After three attempts the task fails and says why. An answer that was cut off is not asked for again, because it would be cut off again: the task fails at once and says what helps.
- A page without results is shown as such, so that missing pages are noticed.
- “Read every page twice” is a setting. The second time, the picture has another size and position, so that a mistake is less likely to be repeated. Differences become questions.
- Stopping a task leaves no half-imported report.
- A report can be read again later. The new reading is compared with the old one, and only differences need a review. What was deleted or corrected after the import stays that way. If a person leaves out something that was saved before, a result is no longer used and a finding is deleted. Both can be undone. A value is recognised even if the heading of its column, its name or its time is read differently the next time: the same marker, day, value and unit in the same report is the same value, unless both times are known and different.
- “00:00” is no time. Laboratories and models write it if they know none.
- The same value of the same day is saved only once. This is checked again at the moment of the import, because another report may have been imported in the meantime. If the values differ, a person decides.
- If the date of a report changes in the review, its values are compared with the saved ones again. If it changes after the import, the saved values move along, except those whose date a person changed.
- If a report is deleted, its values that another report contains as well stay and belong to that one from then on. What a person had left out stays left out. The same goes for a duplicate that was filtered out: it counts again if the value that was used is deleted.
- No date in the future or before the date of birth is accepted, and no value below zero for a marker that cannot be negative.
- What a person types in is checked by the same rules for duplicates, decimal points and values very far outside. The app asks back once, and the person can save it all the same.
- An antibody against something, such as “Borrelia IgG”, is never saved as the total amount of IgG. If the report only says “IgG”, the heading above it, the unit and the kind of result decide, otherwise the app asks.
- Results can also be entered by hand, without a report.
- Names that a person entered or kept, and that the app does not know, can be chosen again under “Your own markers”. If a later report prints such a name, it is not asked about.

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

**The day of a column.** A column without a date of its own, such as “Ergebnis”, has the day of the sample at the top of the page if it is the only one of its kind and all other columns with values are older. Columns without values do not matter. In every other case the review asks once for each column and never guesses: if the heading says that the values are from before (“Vorwert”), if several columns have no date, if there is no day of the sample on the page, or if day and month can be swapped. Until then the values of this column are not compared with saved ones, and they do not count. After an AI review, the rest of the report counts meanwhile.

**Samples with the same values.** Models tend to read one of two samples and write it down for both. If two columns of a page share at least three numbers in the same rows and at least 80 % of them are equal, the page is read once more, and the model is told why. Values with a sign do not count, because “<0.35” is often in every column. If the columns stay the same, there is one question for the page: both samples side by side, where values can be corrected or a sample left out. This also happens if a report that was imported before is read again.

**One sample in two reports.** A second report sometimes gives the day on which it was printed instead of the day of the sample. If two reports from up to 60 days apart share at least three numbers and all of them are equal (from five shared numbers on, 80 % are enough), the review asks whether it is one sample. If so, it gets one day, preferably the day of the sample, and its values are saved once. The answer that these are two samples is remembered. The data check looks for the same in reports that were imported before.

**Arterial or venous blood.** Oxygen can be judged in arterial or capillary blood only, not in venous blood ([gesundheit.gv.at](https://www.gesundheit.gv.at/labor/laborwerte/blutgase-saeure-basen-haushalt/sauerstoffsaettigung)). Fixed rules in `bloodgas.py` compare what the report says, which ranges it prints and what pO₂ and saturation look like. If they do not agree, the review names the contradiction and asks once per sample:

- Arterial: judged by the printed range.
- Venous: saved as markers of their own (pvO₂, SvO₂), so they are not judged and never share a trend with arterial values.
- Not known: kept and judged as printed, so that a real lack of oxygen is not hidden.

Clear venous samples need no question. pH, pCO₂ and bicarbonate are judged as printed in every case.

**Check against the reports.** On request, the app reads every page of the finished reports again and compares it with what is saved now, for example because older values were saved before today's checks existed. It covers measured values, not written findings.

- If the PDF contains its own text and every value of a page stands there in its row and column, and no row of a known test is left over, the page needs no model. The text of a scan is only guessed and proves nothing, so scans and photos are always read by the model.
- For all other pages, the model copies the whole page once more, from a picture that is made from the original again, larger and moved a little. It does not learn what is saved.
- Fixed rules compare both readings row by row. Where value, unit or range differ, a value was missed or is not there any more, or the day is another one, the model looks at this one row again in a third picture. If that agrees with the saved value, there is no question. If all readings differ, the app shows all of them and says that it is not certain.
- A person sees every difference beside the page and takes over the new reading, or says that the saved value is right. Nothing changes by itself. Every change can be undone. The same difference is not shown again, also not after another check.
- What was left out or deleted before is not offered again. Neither is a value that is saved from another report.
- A match does not remove the mark “AI”, because the same model can make the same mistake twice. An answer by a person does. A check with another model is a better second opinion.
- It runs in the background with low priority, for all reports or only for those not checked yet. Every page is kept as soon as it is read, so a stopped check goes on where it was. A page that cannot be read does not end the check. It is named, and its report stays “not checked”.
- Reports that wait for a review and values without a report cannot be checked. The app says how many there are.

**Data check.** After every import, and on request, the app looks for mixed units, duplicate names, unusual jumps, missing ranges, and glucose without a statement about fasting in saved results. It suggests changes with a preview and never makes them by itself.

It also looks for values that are saved more than once for the same day, within one report as well, unless both times are known and different:

- Same value: one stays, preferably one with a range and a time. The copies can be left out one by one or all at once, which can be undone. The table of results then hides them, except under “Corrected or left out”.
- Different values from different reports: a person has a look.
- Two reports that are probably of one sample with two dates: the values of one of them can be left out together.
- Dates in the future or before the date of birth are pointed out.
- Two samples of one page are never merged, even if they agree in a value. If they agree in nearly all values (the rule of “Samples with the same values”), the values of one sample are probably missing. Then the app suggests reading the report again, unless a person confirmed the values in the review.

## Status and risk rules

Fixed rules decide every status and every urgency. The numbers in this section are stored in the knowledge package.

**Status of a single result**

| Status | Rule |
| --- | --- |
| Within range, or as expected | Inside the range that counts, or equal to the expected result |
| Above or below range | Outside the range |
| Not as expected | Differs from the expected result in words, or is above the highest expected titer |
| Not assessed | No usable range, an uncertain “<” value, or a marker that is not to be judged |

- For laboratory results, a checked “Notable” limit takes precedence over a containing printed or personal range. Crossing it makes the result above or below, so the area and risk rules also react. For home readings, a personal target still counts first: a result within that target is not marked notable just because it crosses another checked limit. An unchecked limit never has this effect.

**Status of an area on the body map.** The first rule that applies decides:

| Order | Status | Rule |
| --- | --- | --- |
| 1 | Notable | A current result is beyond its checked limit for “Notable”. Without a checked limit: more than 30% beyond a printed or personal range |
| 2 | Open finding | A finding needs a follow-up |
| 3 | Worth watching | A current result is outside its range or not as expected. Or it is within range, less than 10% from the limit, and has moved towards it in three reports in a row |
| 4 | Outdated | All results are older than allowed. Or something is missing for “Unremarkable”, and an old value was outside its range |
| 5 | Nothing open | No lab results, but findings without an open follow-up |
| 6 | Unremarkable | All core markers are current and within range, and nothing else is open |
| 7 | Clarified | Nothing else is open, but a result outside its range was clarified with a doctor |
| 8 | Fine so far | At least one current value is within range and nothing stands out, but core markers are missing, outdated or not assessed, or the area has no core markers. The app names what is missing. Green with its own sign |
| 9 | Not judged | There are current results, but none that the app can judge, for example only antibodies against infections or only names that it does not know |
| 10 | No data | There are no results at all |

- “Breathing and blood gases” has no core markers, because nobody needs them for a check-up. It holds pH, bicarbonate, base excess, oxygen, carbon dioxide and lactate.
- Tumour markers, drug levels and LDH belong to “Other”: they say little about one organ.
- Antibodies against infections and vaccinations belong to “Inflammation and immunity”, like the autoimmune ones that concern no single organ. Antibodies against one organ stay there, such as TPO at the thyroid. They say little without a doctor, so the ones about infections are not judged.
- Names that the app does not know belong to “Other”, antibodies among them to “Inflammation and immunity”. They do not change a status, but an area that has nothing else is “Not judged”, or “Outdated” after 12 months. If one is outside its printed range, the area says so.
- For antibodies, laboratories often print the borderline zone. A result inside or below such numbers is “Not judged”.
- If only high or only low values mean something for a marker, a result outside on the other side is shown without a warning colour.
- An area with a notable result and an open finding shows “Notable” and also names the finding.
- If core markers are missing, an area with a clarified result stays “Fine so far” as long as another value is within range. It names what is missing and what was clarified.
- An area is never “Unremarkable” while data is missing, only “Fine so far”.
- The list beside the body map has four groups: “Needs attention” (1 to 3), “Unremarkable” (6 to 8), “Unclear” (4, 5 and 9) and “No data” (10). If core markers are missing, the list names them below the area.
- There is no score and no overall grade for a person.
- If one sample has a marker in two units, the worse status counts. If both are the same, the main unit of the marker counts.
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

Trends and clear changes are looked for in each unit on its own if units cannot be converted. Only units of the newest sample count, because an old unit says nothing about today. The same movement in two units is one point.

| Urgency | Rule |
| --- | --- |
| Act soon | A result is beyond its checked limit for “Act soon”, or a follow-up is overdue or due within three months |
| Discuss at your next appointment | Notable results, patterns, and results outside their range in two reports in a row |
| Keep an eye on | Everything else |

**Rules for the risk list**

- Every risk shows its rule, the results behind it, what it means, why it matters if nothing is done, what the user might notice, and what the user can do.
- A risk stays visible even if the language model has not written a text.
- Several results with the same cause are grouped. Nothing is hidden because a maximum number is reached.
- A risk is open until its rule no longer applies or the results behind it were clarified with a doctor. A user can also mark it as “discussed”, with a date and a note. That alone changes nothing.
- **If a marker has no checked limit for “Act soon”, the risk says that the app cannot judge the urgency, and names the marker.** It must not say “not urgent”.
- “No open risks” is only said if there are saved results. Without any, the page says that there is nothing to check yet.

### Clarified with a doctor

Sometimes a doctor explains an unusual result, such as a high CK after weight training. A person with the right to edit can then note this for that one result, with the date and the reason. A note from “discussed” is filled in if it is not older than the result.

- The value, its status and its sign stay the same. It is shown in grey and with the word “clarified”, no longer makes its area stand out, and its risk moves from the open ones to “Clarified”. The rules still decide the status. The person only records that it has an explanation.
- It goes for this one result. A risk always looks at the newest results, so it is open again if a newer one is unusual, with the earlier note beside it. A “discussed” mark from before the explanation belongs to the older result and is not shown for the new one.
- A pattern of several results is only settled when every one of them that is outside its range is clarified. Until then it stays open and names what is left.
- Results beyond the limit for “Act soon” can be clarified as well, because a doctor may know the reason. The person has to confirm that a doctor has seen exactly this value.
- Averages and readings of blood pressure and home glucose, a weight loss, missing checks and written findings cannot be clarified. Home readings change with every measurement, so a personal target fits better. A finding has its own follow-up.
- **The BMI is the exception**, because it has no personal target and is worked out again with every weight. The point “BMI in the obesity range” is clarified as a whole, with date and reason. The app remembers the newest weight reading and its BMI of that moment, and new readings do not open the point again. It is only open again if
  - the BMI reaches the next class of obesity, 35 or 40 (MSD Manual),
  - the newest weight is more than 5 % above the remembered one,
  - or the remembered reading is no longer there, because it may have been a mistake.

  If the height was corrected since, the lower BMI of the remembered reading counts, so that a class is not missed. Changing the note does not change the remembered weight. The BMI and its category are shown as before, and the points about a weight loss are not affected. The note belongs to the risk and not to a value, so it can be changed and removed there, but is not in the history of changes or in the Excel file.
- If the value, its unit or its marker is corrected, the note no longer counts, because it was about another value. Clarifying is a change like every other: it is in the history and can be undone.
- The report for the doctor lists clarified results with their values and the note, apart from the main points. The Excel file has a column for them. The language model gets the note with the result, and no background about consequences and symptoms for it. A clarified BMI stands in the same part of the report, and the language model gets its note as well.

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
- Administrators can delete such a marker again. Its results stay, under the name that was saved with them, and count as unknown names again.

## Report for the doctor

A page to print or save as PDF, made by the browser from what the app already knows. The language model writes nothing for it. Only ideas from a saved Holistic Analysis can be added, see below.

- Order: person, own questions, points by urgency with reason, values, range and the values before, results that were clarified with a doctor, blood pressure, home glucose, home weight and BMI, other findings, ideas of the language model on request, values that are too old on request, values within range as one row per area, and a table of all newest values on request.
- **It is short at first.** Ticked are the points that the rules flag, known conditions, current medication, and blood pressure with pulse. Blood glucose and weight with BMI at home are only ticked if the rules currently flag something about them. Not ticked are values within the range, other findings in words, all charts, the table, values that are too old, medication that is not taken any more, and ideas. Every part can be ticked. The choice is not saved.
- “Values within the range” also holds the values that the app does not judge.
- Values outside the printed range of a marker that the app does not know are always in the report.
- The last lines name the parts with saved data that are left out, so that a short report does not look complete: blood glucose, weight, other findings, own notes, values within the range and values that are not judged. They do not name conditions or blood pressure, because those are only missing if the person took them out, and nothing about a point that was left out. If a point about the weight was left out, the weight beside the name is missing as well.
- If a point was discussed with a doctor, the day and what was noted about it stand below the point.
- **The person’s own notes** on values and findings are a choice of their own, not ticked at first, because they can be private. They stand below the value, marked as a note of the patient. Without them, the last lines say that some were left out.
- Sections and single points can be left out. A point that is left out appears nowhere in the report.
- **Values that are too old** are a choice of their own, not ticked at first. They stand in their own part and never among the main points. Without them, no part of the report shows them, and its last lines say that some were left out.
- **Charts** of the blood pressure, blood glucose and weight at home are not ticked at first and can be added one by one. They show the last twelve months before the newest reading with one average per month, or per week if there are only about three months. Every day counts the same in the blood pressure. Below each chart stand the lowest and the highest single reading, because an average hides them. Blood glucose has one chart per context, with the same scale for the same unit. Weight has one chart in the unit that the account prefers, or else in the one of its newest reading.
- **Ideas from the Holistic Analysis** can be ticked one by one, up to five, and none is at first. The report says that they are ideas of a language model, no diagnoses, and not checked, and it names the values behind each one. An idea that names a value or finding of a point that was left out cannot be chosen. If the analysis is not available in the language of the report, the other one is used, and the page says so.
- The language of the report is chosen apart from the language of the app.
- The questions are not saved.

## Blood pressure and pulse

Series with several readings a day are no lab results. They have their own table, their own import and their own page, and only their averages take part in status, risks, texts and the assistant.

**Single readings by hand**

- A person can enter one reading with a day, the upper and lower value, and optionally a time, a pulse, an irregular heartbeat and a note. Without a time, they can say whether it was in the morning or in the evening.
- Impossible values are refused. The same reading at the same time is only saved once. Without a time, both can be real and are saved.
- It belongs to no file, so removing an import never deletes it, also if the file contains it. An import leaves it out as already saved.

**Import**

- CSV, Excel (.xlsx) and PDF with text. Omron files and other tables with clear headings are read by fixed rules alone.
- “Upload report” and the drop area take these tables as well and open the import with them. The headings decide whether a table holds blood pressure, home blood glucose or home weight, and the numbers if the headings do not say it. A table with both pressure and another series opens the import of blood pressure, and so does one that nobody can assign. Several files wait for their import one after the other. PDF files and photos that hold readings from home are noticed as well, see *Readings from home among the reports*.
- If headings are unknown, the language model gets the headings and a few sample rows and says what each column holds. In this step it reads no numbers. A person sees the result and can change every column.
- If that is not enough, a person can let the language model copy the readings, see *Readings copied by the language model*.
- Nothing is saved before a person has seen the preview. Readings that are saved already are left out, also if one of the files has no pulse or no time. A missing pulse or time is added, but not the time of a clock that was set differently. Two different pulses are two readings, and so are one in the morning and one in the evening, and the order of the rows in a file makes no difference.
- If at least three readings, and at least half of the new ones around the saved days, equal saved ones except for the same number of full hours, the clock was probably set differently. They are left out unless the person decides otherwise.
- A whole import can be removed again. Readings that another import contains as well stay. A single reading that was deleted is not imported again unless the person asks for it. Then it belongs to both files.
- If day and month cannot be told apart in the whole file, the app asks. This goes for dates with slashes and with hyphens, because American apps write both. One clear date decides for all of them.

**Averages**

| Rule | Value | Where it comes from |
| --- | --- | --- |
| Main average | 30 days, counted back from the newest reading. Every day counts the same | Own rule |
| Enough data | At least 3 days with readings | European Society of Hypertension, 2021 |
| Last days | The last 7 days with readings. The first day of a new series is left out | European Society of Hypertension, 2021 |
| Long view | 3 months, 12 months, everything, each compared with the same time before. Up to 36 averages of 30 days | Own rule |
| High at home | From 135 or 85 on | European Society of Hypertension, 2021 |
| Clearly high at home: the area is “Notable” | Average of 30 days from 150 or 95 on | NICE guideline NG136, stage 2 |
| Low | Below 90 or 60. Shown, but no risk by itself | NHLBI |
| Resting pulse | 60 to 100 | MSD Manual |
| Trend | Only if the average has moved by at least 5% of the limit | Own rule against noise, not a medical limit |

The chart shows the averages for each day, week or month. Two bars behind them show the lowest to the highest reading, one for the upper and one for the lower value. Where both overlap, that part is drawn stronger and a sentence below the chart says so.

“Trends: Blood pressure” shows the explanation of each marker and the interpretation of each available pressure or pulse average below the chart. It is offered only for averages with at least 3 days; single readings are never interpreted. The text uses the same fixed-rule assessment and the same write/update control.

**Risks**

| Case | Urgency |
| --- | --- |
| Beyond 180/120 in the last 30 days, several times or in the newest reading | Act soon |
| Beyond 180/120 once, later readings lower. If the order of the readings of a day is not known, because one has no time, the very high one counts as the newest | Discuss at your next appointment |
| Average of 30 days from 150/95 on | Discuss at your next appointment |
| Average of 30 days above the limit, two times in a row | Discuss at your next appointment |
| Average of 30 days above the limit, or only the last days above it | Keep an eye on |
| High together with a high LDL cholesterol, a high HbA1c or a low kidney function | Discuss at your next appointment |

- Upper and lower value are one risk, not two.
- Both belong to “Heart and muscles” and are its core markers. Without them the area is at most “Fine so far”.
- The ranges are for adults. Without a date of birth nothing is judged. A personal target from a doctor counts first.

## Home blood glucose

Home meter readings are not laboratory results. They have their own tables, import and page, and only their averages and the single readings beyond a checked limit take part in status, risks, texts and the assistant.

- A person can enter one reading with a day, an optional time, a note, a value and unit, and one of these contexts: `fasting`, `before_meal`, `after_meal`, `bedtime` or `random`.
- CSV and Excel (.xlsx) imports use fixed rules for known headings. If one column names glucose, columns that are only called “Value” are not used, and neither are columns for insulin, carbohydrates, alerts or averages. The unit can stand in its own column, behind the value or in the heading, and the time beside the date. For unknown headings, the language model can identify the columns from the headings and a few rows; a person sees the result and can change every column before confirming. Nothing is saved during the preview, and the model reads no numbers in this step. If that is not enough, a person can let it copy the readings, see *Readings copied by the language model*.
- “Upload report” recognizes these tables and opens this import, see *Blood pressure and pulse*.
- If day and month cannot be told apart in the whole file, the app asks, as for blood pressure. The preview always shows exactly what would be saved with the chosen options.
- An imported reading is recognised again only when day, time, context, value and unit agree. Equal values at different times remain different readings. A row that stands twice in one file with the same time is saved once; without a time, both can be real and are saved. A shared import keeps one reading while another file still contains it. A deleted reading is not imported again unless the person asks for it.
- For each context, the average covers the six calendar months up to the newest home reading of any context. It is counted from that reading and not from today, so that averages, and the texts about them, do not change overnight. If the newest reading is older than six months, the averages count as outdated, like other old results. The unit that the account has chosen counts, or else the one of the newest reading; a checked knowledge-package conversion makes `mg/dl` and `mmol/l` comparable. With one reading, its value is used directly. Readings outside this period stay saved but do not enter the average.
- The overall summary names the averages and says that single meter readings are kept separately, but does not use their raw count as a fact. An equal reading that leaves an average and all rule results unchanged does not make a saved text outdated.
- Home-meter and laboratory plasma ranges are not interchangeable. The knowledge package therefore has no universal normal range for these context markers. Checked limits can still trigger “Act soon”: below 70 mg/dl (American Diabetes Association) and above 20 mmol/l. The upper one is the limit of laboratories (Campbell and Horvath 2012), used here for meters as well. A personal target from a doctor can be set for each context. Status and urgency always come from fixed rules, never from the language model.
- An average hides single readings, so these are looked at as well, for all contexts together. The limits are for adults, as in the laboratory:

| Case | Urgency |
| --- | --- |
| Beyond a limit in the last 30 days, several times or in the newest reading | Act soon |
| Beyond a limit once, later readings not | Discuss at your next appointment |

- If the average is beyond the same limit, it is one risk, not two.
- The chart shows one context at a time, in the chosen unit or in the one of its newest reading: averages for each day, week or month, with the lowest and highest reading behind them. Single readings beyond a checked limit stand out, so that an average does not hide them. A personal target is shown as a band. The limits are drawn for adults only, and the upper one only if a reading comes near it.
- Laboratory values of glucose are never merged with home readings, because a meter may be off by 15 % (ISO 15197:2013). They stand in the same chart as diamonds without a line, in the unit of the context, and enter no average, target or risk of the home readings. A fasting value from the laboratory only appears with fasting readings, and one that is not fasting only with the other contexts. Each chart shows the values of its time span and up to 91 days after the last reading. Values with “<” or “>” are left out.
- The readings of the three months before the newest HbA1c are compared with it. The table of the American Diabetes Association (Standards of Care 2026, from 507 adults) says which average glucose belongs to an HbA1c, and in which range 95 % of people are. Between two rows the app interpolates. If the average of the readings is outside this range, a hint names possible reasons. It is no risk and changes no status. The app says why there is no comparison if there are readings from fewer than 10 days, if more than 75 % of them were taken only before meals or only after them, or if the HbA1c is outside 5 to 12 %. These two limits for the readings are rules of this app, not of a source. There is no comparison for children.
- The page of the HbA1c shows this average with its range as an estimate, also without readings from home, in the unit for blood glucose. The table of its values has it for each of them. It is no result, and enters no status, risk or text.
- Single readings, imported files and their removal are shown separately from laboratory values. The Excel export has a separate home-glucose sheet.
- A single reading that is already saved with the same day, time, value, unit and situation is not saved again. If it was deleted before, it comes back. Readings without a time are always saved, because two equal ones can be real. The same counts for a single weight.

## Readings copied by the language model

For blood pressure with pulse, blood glucose and weight from home. The fixed rules always come first. The offer appears if they cannot read a file, are not sure about its columns, find nothing or leave rows out. The model only starts when a person presses the button.

- It works for photos (JPG, PNG, WebP), PDF files with or without text, Excel files and every text file, for example with one column per day or a date above several readings. A file can have up to 40 MB, 60 pages or 120,000 characters.
- The model copies date, time, values, unit, situation and note as they are written. The rules of the import then work out numbers, dates and units, and find duplicates and impossible values, as for every other table.
- **Text:** the model gets numbered lines in parts, with the headings and the last date before them. Fixed rules look up every value in its line, and every date and time in the line, above it in the same column, or in the nearest date above. Lines with numbers but without a reading are listed.
- **Pictures:** every page is read twice, the second time in another size. Both readings are compared, and differences are shown. A mistake that is the same both times can only be noticed by the person, who sees the picture beside the list.
- What could not be confirmed, or what the model calls unsure, is not ticked and is not saved unless the person ticks or corrects it. Every reading can be corrected or left out.
- If dates have no year, the app asks for it and does not guess.
- Saving is the confirmation by a person, so these readings carry no “AI” mark and do not appear under *Review AI values*.
- The work goes on if the person leaves the page, and the readings wait on the import page, for 30 days at most. Only the account that asked sees them. Files and pictures are deleted when the readings are saved or discarded, when the task fails or is stopped, or when that account loses its access before the work is done. They are no part of a backup.

## Home weight

Home scale readings are not laboratory results. They have their own tables, import and page, and do not change the status of one of the 14 body-map areas.

- A person can enter one reading with a day, an optional time, a note, a value and kg or lb. The preferred unit of the account decides the display unit, or else the newest reading. The checked conversion is exactly `1 lb = 0.45359237 kg`; older readings are converted for charts and comparisons without changing the saved value.
- CSV and Excel (.xlsx) imports use the same fixed-rule recognition as blood pressure and blood glucose. If one column names the weight, columns that are only called “Value” are not used, and neither are columns for targets, changes, averages, or parts of the body such as fat or muscle. For unknown headings, the language model can identify the columns from the headings and a few rows; a person sees the result and can change every column before confirming. Nothing is saved during the preview, and the model reads no numbers in this step. If that is not enough, a person can let it copy the readings, see *Readings copied by the language model*. “Upload report” recognizes these tables and opens this import, also if a heading only names the weight or its unit and the others are unknown.
- An imported reading is recognised again only when day, time, value and unit agree. A shared import keeps one reading while another file still contains it. A deleted reading is not imported again unless the person asks for it. Single readings, imported files and their removal are shown separately from laboratory values.
- The app calculates BMI from the newest weight-series reading and the profile height. Until the first series entry exists, the old profile value can be used only as a marked, undated fallback. BMI categories for adults come from checked WHO entries in the knowledge package; below 18 years no adult category is shown.
- Fixed rules for adults create `discuss` risks, never `act` risks: BMI from 30 kg/m² on (WHO obesity), and weight loss of more than 5 % between a reading 6 to 12 months earlier and the newest reading, or since the highest reading of the last 6 months (MSD Manual, GLIM criteria). For the faster loss, the highest reading needs another one within 5 % of it, and the reading before the newest one has to show the loss as well, because one reading alone can be a mistake; with only two readings, both count. If both rules apply, only the faster loss is shown. The text allows for a loss that was intended. The loss wording is neutral because the reason for the loss is not known. A newest reading older than 12 months creates no risk. The BMI can be marked as clarified, see *Clarified with a doctor*. These risks use the area id `weight`, deliberately outside the body map, and weight readings are not added as laboratory results.
- Trends → Weight shows the newest reading, the BMI, the choice of the unit, and a chart with averages for each day, week or month with the lowest and highest reading behind them, for 3 months, 12 months or all readings. Data → Weight has one line with the newest reading and the BMI, and holds the single readings, like the other home readings.
- The assistant, the Holistic Analysis and the overall text get the average of each month of the last twelve and both risks, whatever area is chosen. A saved text does not become outdated because of a new weight alone, only if the category of the BMI or a point of the rules changes.
- The doctor report has weight and BMI ticked at first only if one of these risks is open, with an optional paper chart. The Excel export has a separate `Weight` sheet.

## Medication

What a person takes, or has taken often, is a course of its own for each medication. Only people enter it. The app does not read it from reports, and it checks neither doses nor interactions.

- Each entry says from when on which dose is taken, how often, and optionally why. It counts until the next entry. An entry can be the end (“I don’t take this medication any longer”), which is saved as the dose 0. Afterwards the medication can be taken again.
- The day can be known exactly, only as month and year, or only as the year. The app shows it as exactly as it was entered, and never makes up a day. The dose and how often can be “not known”.
- Two entries of one medication cannot have the same date, and an end needs a dose before it. Dates in the future or before the birth are refused.
- If somebody else changed an entry in the meantime, nothing is saved, as for results. Entries and medications can be removed after a question, which cannot be undone.
- Data → Medication holds the list and the entries. Trends → Medication shows one chart for each medication, all with the same time axis: steps whose height is the dose. Doses in g, mg and µg are converted, and different intervals count by day. If doses cannot be compared, such as tablets and mg, all have the same height and the page says so.
- The trends of laboratory values, blood pressure, blood glucose and weight mark every start, change and end of a medication in the chart: a number above it, with the name and dose where there is room, and a fine line through the chart. If only the month or the year is known, a pale band takes the place of the line. Numbers that would stand on top of each other share one mark. The list below has the same numbers with dose and reason. It also names changes after the last point, which the chart has no place for.
- All medication is marked in all of these charts, because the app does not know which one affects what. The marks can be hidden with a checkbox. The browser remembers that for all charts.
- **All texts about a person know the medication**: interpretations, areas, risks, the overall summary, the Holistic Analysis and the assistant. For the results of a marker, fixed rules also work out between which results something was started, changed or stopped, because models are bad at comparing dates. If only the month or the year is known and a result falls into it, no order is claimed. The model is told that one thing after the other proves no connection.
- It changes no status, no urgency and no warning. Those come from fixed rules, which do not know the effects of medication.
- A new or changed entry makes the texts about this person outdated. Time alone does not.
- The assistant cannot enter medication. It says where a person can do that.
- The free text in the profile stays for conditions and other notes. If it says something else about medication, the list counts.
- The report for the doctor lists the current medication with its reasons and earlier doses, marked as entered by the person. What is not taken any more can be added. The Excel export has a separate `Medication` sheet.

## Language model

The language model reads reports and writes explanations. It never decides a status, an urgency or a correction.

| Task | Input | Result | Shared |
| --- | --- | --- | --- |
| Read a page | Image of one page | Entries and quotes, then checked by rules | No |
| Check against the reports | Image of one page, then one question about each row that differs | The rows as in the first reading, compared with the saved values by rules | No |
| AI review | Image of one page, an enlarged part of it if possible, and one question about it | One detail, then compared with the first reading by rules | No |
| Explanation of a marker | Entry in the knowledge package | What the marker is, in general | With everyone |
| Interpretation of a marker | This person’s results, related markers, written findings of the area, profile, medication, consequences and symptoms from the knowledge package | What the results mean, and why it matters if they stay like this | No |
| Summary of an area | Results, findings and status of the area, also results with names that the app does not know, and changes of the medication between the results | Short text | No |
| Overall summary | Status, risks, and the newest results outside their printed range that have a name the app does not know | Short text for the overview | No |
| Risk text | One risk with its results, the newest results of related markers, findings of the same area, what was discussed with a doctor, consequences and symptoms from the knowledge package | Meaning, why it matters, what one might notice, what to do | No |
| Holistic Analysis | Everything that the assistant knows | The big picture, up to five possible connections, and what is missing | No |
| Assistant | Question, the conversation so far, selected results and written findings, profile, medication, blood pressure, points found by the rules, ideas of the Holistic Analysis, the risk or analysis where the conversation began | Answer with the results and findings behind it, calculations, and possible causes as ideas | No |

**Rules for all texts**

- Texts are created only when a user clicks or starts a batch. After an import, the app offers to update the outdated ones.
- Where missing or outdated texts can be written together, a list that can be opened names each of them, says whether it is missing or outdated, and leads to it.
- Every text shows its date and that it comes from the language model.
- A text is marked as outdated when newer results exist, when a result behind it was corrected, or when the marker entry changed. Time alone only does this if it changes what the rules say or the age in years: a birthday, a follow-up that becomes due, results that become too old, or a very high or low reading at home that is more than 30 days ago. The raw number of single meter readings alone never makes the overall summary outdated.
- Texts never contain a diagnosis or an instruction about medication. They may suggest talking to a doctor, and may repeat a dose that the person has entered, but no other one.
- The model may use general medical knowledge to connect the facts: results of several markers and areas, written findings, and what the profile says. A possible cause is worded as an idea to discuss with a doctor. In texts, at least two facts must point to it, and the text names them. An idea never changes a status or an urgency, and the model is told not to make a warning less important.
- Risk texts and interpretations explain results and do not only repeat the value, range and status, which stand beside them.
- Consequences and symptoms come from the knowledge package, not from the memory of the model. The text names their source, and that no doctor has checked them. If the package has nothing about a result, the model is told to name none and to say that a doctor can judge it.
- Fixed rules decide whether there is something to warn about: a result outside its range in the direction that matters, a trend towards a limit, or high single readings of blood pressure. For all other results the model is told to name no dangers and no symptoms. For a trend that is still within the range, it is told so.
- Except for the marked general knowledge of the assistant, see below, every number in a text must match a result, range or calculated value that the model was given, with its sign. The sign of a change in percent does not matter. Small whole numbers in normal language, such as “two of 3 values”, are fine. Doses, such as “2 tablets”, are not, unless they were given. If not, the text is written again, and after a second failure it is not shown.
- Only active results are used that a person or an AI review has checked.
- What people noted goes along everywhere: the note of a result or finding, the note of a personal range, and when a point was discussed with a doctor and what was said. The model is told that these are words of the person, not results.
- If only the day of a report is known and not the day of the sample, the model is told so at the value.
- If a text has no room for all points of the rules, the most urgent ones stand there, and the model is told how many are left out.
- Results with a name that the app does not know have no explanation, no background and no risk. The model gets them with their printed range, and is told that nothing else says whether they are usual.
- A shared explanation is created without any personal data.
- Text inside a report is treated as content, never as an instruction to the model. The model has no access to files, the network or other people’s data.

**What the assistant may do**

- It knows the whole profile: age, sex, height, the newest weight-series reading (or the marked undated fallback), BMI, the medication with its doses and changes, and the free text about conditions and background. It also knows every written finding, with its quote, follow-up and note. If only one area is chosen, results, findings and points come from that area, and the profile stays complete.
- It uses the general medical knowledge of the model and looks at all of this together, also if nobody asked for a connection. It takes a position, says how sure it is, and what speaks against it. When asked about causes or connections, it names up to four possible explanations, also rarer ones. For each it says what fits, what does not fit or is missing, and which test would clarify it.
- If the facts show no pattern, it is told to say so instead of making one up.
- These ideas come from the memory of the model and are not checked. Below every conversation it says that they are ideas and not a diagnosis.
- Every statement names the results and findings behind it. A reference that does not exist is refused like a wrong number.

**What the assistant remembers of a conversation**

- With every question, the model gets as much of the same conversation as fits, and never anything from another one.
- Half of the context is for the answer. In the other half, the conversation may take all the room that the facts leave, and at least half of what the instructions and the topic leave. Then the oldest results are left out for it, as described above for little room, but the newest result of each marker stays.
- If it does not fit, the oldest answers of the assistant are left out first. What the person wrote then goes to the model as a list, marked as answered already. Only when that does not fit either are the oldest messages of the person left out. The last question and its answer always stay.
- What was left out is saved with each answer. Below the newest answer, a small note says how many answers, and how many messages of the person, the assistant no longer knows. The conversation itself stays complete on the page.
- If the context length is not known, the app reckons with 16384 for this and never uses more than the half above, so that a conversation does not grow until the program refuses it.
- A suggested change may quote every message of the person that the model still gets.

**Conversations about a risk or the Holistic Analysis**

- Every risk, also a clarified one, and the Holistic Analysis have the button “Talk about this with the assistant”. It opens the assistant with a new conversation about it and some fitting questions. Nothing is sent before the person asks. Without a language model there is no button.
- Such a conversation always knows all areas, like one about everything. In addition, the assistant is told what the conversation is about, so that “this” is clear.
- For a risk it gets the point with its rule and urgency, the results and the finding behind it, consequences and symptoms from the knowledge package, whether a doctor clarified it, and the note about a discussion. The risk text comes along as an explanation of the model, not as a source. If space is tight, at least the last six results of each marker of the risk stay.
- For the Holistic Analysis it gets all of it: the big picture, every connection with all its parts, and what is missing. The references lead to the same results as in the analysis. It is marked as guesses that are no facts, and a number that only stands there is refused, except as general knowledge in braces.
- The text that the person read is saved with the conversation, and is deleted with it. So it stays the topic if the text is written again or the language is changed. Results and the state of the risk are looked up for every answer. If the rules do not find the risk any more, the assistant is told so.

**Changes that the assistant suggests**

- If a person says in a conversation that a value was wrong, should count again or was explained by a doctor, a card with the change appears below the answer. Nothing happens until the person presses its button. The change then goes through the same addresses and checks as on the normal pages.
- It can suggest to stop using a value, to use it again, to correct a number, to mark results as clarified with a doctor, and to mark a risk as discussed. It cannot suggest anything about averages of readings at home, findings, the profile or personal targets. A BMI can only be clarified at its risk.
- The model has to quote the words of the person. The app looks for the quote in their messages and refuses it if it is not there, or if it is only a question. The quote is shown as the reason and saved with the change. For values that are used or not used or corrected it is added to the note. The model is told never to bring up itself that a value might be an error.
- A corrected number must stand in the same message of the person. Results in words, titers, another unit and numbers that can be read in two ways can only be corrected on the page of the value.
- Only results that are behind an open risk can be suggested as clarified. If there are several, none is ticked beforehand. A value beyond the limit for “Act soon” needs the confirmation that a doctor has seen exactly this one, also before it is left out from the chat.
- If the app cannot use a suggestion, the model is asked once more. After that, the answer is shown with a hint how to make the change by hand.
- A card is about the value as it was. If the value has changed since, the card offers nothing any more. A declined suggestion only comes back if the person says it again.
- Changes of results are in the list of changes and can be undone there. The mark “discussed” can be removed at the risk.
- Accounts that may only view get no suggestions, and the model is told so.
- Below every answer, each result has a link to edit it. This works with every model.

**The Holistic Analysis** (German: “Holistische Analyse”) is a view of the risks, beside the points found by the fixed rules.

- It runs only when a person who may edit starts it. It is not part of any batch. Like every text, it is marked as outdated when something behind it changes.
- The model gets the same facts as the assistant: all results, trends, findings, blood pressure, points of the rules, and the whole profile.
- It writes the big picture, up to five possible connections, and what is missing for a clearer picture. Each connection says how certain it is (fits well, possible, or rather unlikely but worth ruling out), what fits, what speaks against it, and what would clarify it. “No connections found” is a valid result.
- Every number and reference is checked like in an answer of the assistant. Each connection has to name at least one result or finding. If the second attempt has mistakes as well, connections with a mistake are left out, and the better one of both attempts counts. If the big picture of both has a mistake, or no connection is left, nothing is shown.
- The assistant gets the ideas in short, so that a person can ask about them: title, certainty, explanation, and what would clarify each. They are marked as earlier guesses of the model that are no facts, prove nothing, and have to be judged anew. They have no references, and a number that only stands there is refused. The assistant does not get them if the analysis is outdated, is written in another language, or if the conversation is only about one area. A conversation that began at the analysis gets all of it instead, see above.
- It never changes a status, a risk or an urgency. If something is “Clear up soon”, the page says first that this comes before all ideas. The report for the doctor only contains the connections that the person ticks there.
- The overview only says how many connections were found, and names none.

**Calculations.** The app does the maths, never the model.

- The app works out the BMI from the newest home-weight reading and the profile height, or from the marked undated profile fallback if no series entry exists. It says what the BMI counts as for adults, by checked WHO limits in the knowledge package. Below 18 years it says that these do not apply. All personal texts know the BMI.
- For the assistant it also works out non-HDL cholesterol, HOMA-IR, the AST/ALT ratio and FIB-4 (only for adults), if all values are from the same sample and the report does not have the result itself. They have no range and never become a risk.
- For everything else, the assistant names a formula. Measured values stand in it as references, so they are always the saved ones. The app checks the formula, works it out, and gives the result back to the model before it writes the answer. The formula with its values stands below the answer, so that a wrong one can be noticed: the fixed numbers in it come from the model.
- Only basic arithmetic, powers, roots, logarithms, minimum and maximum are possible. Results in words and values such as “<0.5” cannot be used. A formula without any value of the person, or a number from the question, is refused.

**Numbers from general knowledge.** The assistant may name a number that it remembers, such as a usual limit, but only marked as such. The app shows it in grey brackets with an asterisk, and says below the answer that it is general knowledge of the language model, no measured value, and not checked. Any other number that was not given is still refused. So is a dose, also with this mark, and a marked number with a reference to a result. In later questions such a number does not count as a fact.

**Updating many texts at once**

- “Update all” and “Only those that need it” exist for explanations and interpretations.
- The batch runs in the background, shows its progress, can be stopped wherever its progress is shown, and keeps finished texts.
- If a text could not be written, the reason stands beside it until a newer attempt works.
- Users can write missing explanations. Only admins can update existing ones.

**Order of work.** Questions to the assistant and single texts come before batches. One request runs at a time.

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
| Use the chosen thinking level, if there is one | The program refuses it. Everything else works all the same |

The app remembers what the server can do and uses only that.

**Coping with differences between programs**

- Only the common chat interface is required. Tool calls, embeddings or special functions of one program are never needed.
- For structured answers the app uses a JSON schema if possible, then plain JSON mode, then normal text. The answer is always checked by the app itself.
- Images are sent inside the request. The model server never has to fetch anything from the NAS.
- Thinking parts of an answer are recognized and never shown or saved. For reading pages, thinking is switched off if the model allows it. For texts and the assistant the model may think. If that leaves no room for the text, it is asked once more without thinking.
- An admin can choose how much the model thinks before texts and answers of the assistant. The settings offer exactly the levels that the server says for this model: Basalt in its list of models (`reasoning`), Unsloth Studio there as well (`capabilities`), LM Studio in a list of its own (`/api/v1/models`, from version 0.4.8), and Strata only for some models, such as Hy4 (`/props`). If the server says nothing, a fixed list is offered: very high, high, medium, low and off. A note says so.
- The level is sent as `reasoning_effort`. Without a choice nothing is sent, and the program decides. If a program refuses the level, the app asks without it, and the connection test says so. Some programs take a level that the model does not have as the nearest one or ignore it, which the app cannot notice. A saved level stays saved if the model no longer offers it, and is marked in the settings.
- The context size belongs to the program of the model, and the app cannot change it. Some programs say it in their list of models (vLLM as `max_model_len`, llama.cpp as `context_length`), and the connection test remembers it. A number that an admin enters in the settings counts first. The app then asks for answers that fit.
- The settings recommend 32768 tokens or more, because the assistant and the Holistic Analysis get all results and have to think about them. Reading reports works from 16384. A hint says so as long as the number is smaller or not known.
- The assistant and the Holistic Analysis get up to half of the room for the facts, at most 600 results and 12 for each marker. If space is tight they get fewer old values, and are told how many are missing. If the number is not known, 32768 is assumed for this. Digits and signs count as one token each, because many models count like this.
- The other half is for thinking and the answer: at least 16000 tokens if the program allows it, at most 32000. Other texts get 8000, or a quarter of the room if that is more. If a program refuses because the longest allowed answer does not fit, it is asked again for a shorter one, for a page down to 2000 tokens.
- One model can read pages and another can write texts. By default, one model does both.

**Slow or missing model**

- Answers are received piece by piece. A task is stopped only if nothing arrives for ten minutes, not because it takes long overall. The time can be changed.
- Loading a model for several minutes counts as waiting, not as an error.
- If the computer is off, tasks show “Waiting for the language model” and continue by themselves later. This does not use up their attempts, and all other parts of the app keep working.
- The app looks for the model only while tasks are waiting, first every minute, later every 15 minutes. “Try now” checks at once. If the program answers but fails more than ten times in a row, the task ends with an error.
- Stopping a task also closes the request, so that the graphics card is free again. A stopped task is never finished as `done`, even if its last model answer arrives at the same time. The stop state is checked before every model turn, including a rewritten text or holistic analysis. After a restart, a stopped running task stays stopped; only an interrupted task without a stop request goes on.
- One request runs at a time, so other programs can use the model too.

**Basalt**

- By default, Basalt [accepts only connections from the same computer](https://github.com/jesdga95/basalt/blob/main/docs/configuration/index.md). For the NAS, it must listen on the network with an access key.
- Image input is off by default and must be switched on, with a model that supports it.
- It can hold answers to a JSON schema, which the app uses.
- Pictures from another computer are accepted [inside the request](https://github.com/jesdga95/basalt/blob/main/docs/configuration/image-sources.md), which is how the app sends them.

**Comparing models.** Admins can run a set of invented sample reports and see how many values, units and ranges a model read correctly, and how long it took. This helps to choose a local model before real reports are read.

**Cloud services** work if they offer the same chat interface. There is no separate code for single providers, and no function depends on them. Before the first use, the app warns that health data leaves the home, and an admin must confirm. An address outside the home without `http://` or `https://` gets `https://`.

## Screens

This table lists what each screen must do.

| Screen | Must do |
| --- | --- |
| Overview | Summary, “Next steps” with the most urgent first, links to the holistic analysis and the report for the doctor, what is included (folded), then a dividing line, one frame with area list and body map, and beside it the area detail: values, the five newest findings with a button for all of them, summary |
| Trends: Lab values | Choose a marker, preferred unit, chart with range, estimated blood glucose for the HbA1c, explanation, interpretation, and below all that both batch updates for all markers |
| Trends: Blood pressure | Average of 30 days, table from the last 7 days to everything, chart, explanations, interpretations, personal target, link to the single readings |
| Trends: Blood glucose | Preferred unit, six-month averages per context, chart of the chosen context with laboratory values beside it, comparison with the HbA1c, explanation, interpretation, its personal target, link to the single readings |
| Risks | List by urgency, then the clarified ones, detail with rule, meaning, consequences, symptoms, next step and links to the results |
| Data: Medication | List of what is taken now and earlier, beside it the course of one medication with the forms to change the dose, stop, correct and delete |
| Trends: Medication | A chart of the doses for each medication, on one time axis, with a table of the entries and their reasons |
| Data: Lab values | Table by marker and date, search, filters, correction beside the table (closed with a button, Escape or the same value again), Excel export |
| Data: Review AI values | Everything that no person has confirmed yet, by report and page, beside its row or the whole page, confirm, correct or leave out in the list, how many are left, link from the reports |
| Data: Blood pressure | One line with the average of 30 days and a link to the trend, manual readings and import with preview, files and single readings with removal |
| Data: Blood glucose | One line with the six-month averages and a link to the trend, manual readings and CSV/XLSX import with preview, files and single readings with removal |
| Data: Weight | One line with the newest reading and the BMI and a link to the trend, manual readings and CSV/XLSX import with preview, files and single readings with removal |
| Data: Findings | Quotes, area, follow-up, due date, add by hand |
| Data: Data check | Check against the reports with its progress and the way to the differences, suggestions with preview, names the app does not know, recent changes with undo |
| Reports | Upload, progress, waiting reviews, files with readings from home and the way to their import, list of all reports, open the original file |
| Review | Page beside questions, suggestion, correct as read, don’t import, skip for now, accept all suggestions |
| Assistant | Conversations, choice of results, the risk or analysis that a conversation is about, answers with the results behind them and links to edit them, cards with suggested changes, deleting a conversation after a question |
| Settings, everyone | Account, people and sharing (opens with the person whose results were open), about |
| Settings, admins | Below a line and a heading of their own: users, language model, medical knowledge, background tasks, backup, activity |

“Data” holds single values: what was measured, entered, imported or corrected. “Trends” holds what follows from them over time. After a home reading is saved, a link leads to its trend. Old addresses below `results/trends` lead to the new ones.

“Next steps” on the overview lists only what is there: risks to clear up soon, reviewed reports that are not imported, reports to review, files with readings from home, differences from the reports, questions of the data check, values that only the AI has read, and last the other risks. With a single report, the entry leads right to it. People who may only look see the risks alone.

**Body map**

- It has 14 areas: blood lipids, blood sugar, thyroid, liver, kidneys and electrolytes, blood count and iron, inflammation and immunity, urine, heart and muscles, breathing and blood gases, vitamins and bones, hormones, blood clotting, and digestion. Everything else goes to “Other”. Home weight is not a 15th body-map area.
- Pointing at an area highlights it in the list and on the body, and the other way round. A click opens the detail.
- The area list does the same without a mouse, so the map is never the only way.
- The body is in the middle of its half of the frame. The name of the chosen area stands beside it if there is room, otherwise below it.
- From 1152 pixels on, the frame and the detail are two equal halves. The frame stays in view while the page scrolls, but only if it is not higher than the window.

**For all screens**

- A new page starts at its top. Going back, with the browser or with a “Back to …” link, returns to the old place in the list.
- If a list stands beside its details, the first entry is open and marked. On a phone nothing is open at first, so nothing is marked.
- In every list where choosing a row shows its details, also in the menu of the settings, the chosen row has a grey background and an orange bar at its left edge. On a large screen the menu of the settings stays in view while the page scrolls.
- Buttons and links that delete something are red. On every page with readings from home, the form for one reading comes first, then the import, the files and the single readings. The link from a trend to its readings is always above the figures.
- If a button that ends a task cannot be used yet, a sentence below it says why.
- German and English. Dates and decimal commas follow the language.
- Large screens are used up to 2240 pixels on the overview, trends, risks, results and reports, and the header has the same edges. Pages that are mostly text or a form (assistant, report for the doctor, settings) stay at 1296 pixels. Running text never gets longer than about 80 characters per line, and the page of a report is not made higher than the window.
- What belongs together stands beside each other where there is room: chart and texts, a risk and its results, a form and the import. The preview of an import gets the whole width.
- Usable from 360 pixels width. On phones, detail views replace the list and the main menu is at the bottom. It has room for five entries there, so the assistant is in the bar at the top, and the switch between light and dark is in the settings.
- Light and dark theme.
- Status always has an icon and a word, not only a colour. Orange is used only for controls.
- Fully usable with a keyboard and a screen reader, following WCAG 2.2 level AA.
- The person whose results are shown is always visible. Changing the person closes all details.
- The menu with the persons at the top also adds a person and signs out, and says which account is signed in. An account without a person has this menu too, under its own name.

## Security, privacy and backup

The app sends nothing to the internet by itself. The only outgoing connection is to the language model that the admin has set.

- No usage statistics, no fonts or scripts from other servers, no automatic update check.
- Session cookies cannot be read by scripts and are limited to this site. With HTTPS they are sent only encrypted.
- Requests that change something are protected against being triggered by other websites.
- Uploads are checked for type, size and page count. Original files are served only after an access check.
- The access key of the language model is stored encrypted and never shown again.
- Logs never contain names, values, file names, questions or model answers. Of an unexpected error, only its kind and the place in the code are logged.
- The database itself is not encrypted. The documentation recommends disk encryption.

**HTTPS.** On the same computer, plain HTTP is fine. In the home network the documentation recommends a proxy with HTTPS.

**Backup**

- Settings, Backup and the command `blutbild-buddy backup` save one file with the database and the reports, also while the app is running, and check it. It does not contain the key that protects the access key of the model.
- Admins can download a backup, add a file up to 4 GB, delete one and restore one. Downloading and restoring need the own password again. All of it is in the activity log.
- The list shows every ZIP file in the folder `backups`, also one that was copied there.
- Saving and restoring go on by themselves when the browser is closed. Only one of them runs at a time.
- Before an upgrade of the database, a copy of it is saved by itself.
- Restoring saves the current state first. It replaces everything, and an older backup is upgraded. If anything goes wrong, nothing changes.
- While the app restores, it waits up to 20 seconds for running requests, stops the background worker and answers every new request with “a backup is being restored”. If requests do not end in that time, it does not restore.
- After a restore every sign-in, open link and background task is gone.
- The documentation says clearly that a backup in the same data folder does not protect against a broken disk.

**Deleting and exporting**

- Deleting a person removes results, files, texts and all conversations about them. The app asks for the name first and says that older backups still contain the data.
- Deleting a report removes its file, results and findings, and also what the history of changes says about them.
- All results, findings, blood pressure readings, home glucose readings, home weight readings, medication and personal ranges can be saved as an Excel file, with all notes. For each result it also says from which report and laboratory it is, and whether its date is the day of the sample or of the report. Numbers are not rounded to six significant digits: signed values and ranges use a round-trip-safe representation of the stored number, and ordinary numeric cells remain numeric.

## Licences and credits

All parts allow free commercial use. Their licences and texts are listed in the app under Settings, About, in a list that is folded at first.

- No part under GPL, LGPL or AGPL may be added. A test fails if the licence of a new part is not on the allowed list.
- Blutbild-Buddy itself is under the MIT License.
- Ranges may be cited from guidelines, but tables and texts must not be copied without permission.
- The licence of the language model is the choice of whoever runs it and is not part of the app.

**Credit in the README and under Settings, About:** “The look of this app is inspired by the web interface of [Basalt](https://github.com/jesdga95/basalt) by Jesús Gulfo, available under the MIT License. Blutbild-Buddy is a separate project and is not connected with Basalt.” No code, graphics or logo are taken from Basalt.
