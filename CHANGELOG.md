# Changelog

All notable changes to Blutbild-Buddy are documented here.
This project adheres to [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Fixed

- **Model texts can no longer sneak invented numbers through marker names or decimal and exponent forms, and tiny nonzero values are not shown as zero.**
- **A stopped text or holistic-analysis task no longer starts another model turn for a rewrite.** The answer is still not saved after a stop.
- **A home result within its personal target no longer changes which same-day result is current just because it crosses a checked Notable limit.** Laboratory results keep the checked-limit behavior.
- **The Excel export no longer rounds high-precision signed values or reference ranges** to six significant digits. The shared formatting used in texts is unchanged.
- **A checked “Notable” limit no longer gets hidden by a containing laboratory printed or personal range.** The result, body-map area and risk list now use the same fixed-rule decision. Home-reading personal targets and unchecked limits keep their existing behavior.
- **An equal home-glucose reading no longer makes the overall summary outdated just because the raw reading count changed.** The six-month averages and their expiry rules are unchanged. Overall summaries saved with the old numeric count may be marked outdated once; no readings or averages are changed.

## [v3.0.0] — 2027-01-01

*Keep track of your medication, and every text now knows everything that you have saved.*

### Please read before updating

- The database gets two new tables for medication. As always, the app saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **Most texts count as outdated once after the update,** because the language model now gets more of your data, see below. Nothing is lost: the old texts stay readable, and one click updates all of them. This can keep your model busy for a while. The same happens when you enter medication.
- **A very high blood pressure can be rated as more urgent than before** if there are several readings from that day and one of them has no time, see “Fixed”.
- If your profile names medication, enter it in the new list and remove it from the profile. Until then the texts still use the profile.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.

### Added

- **Medication, with one trend for each.** Under Data, Medication, you enter what is taken: dose, how often, since when and why. You can change the dose, say that it is not taken any longer, or take it again, each time with a reason. If you only know the month or the year, that is enough. Trends, Medication shows the doses over time.
- **All texts, the Holistic Analysis and the assistant know it.** They also learn between which results something was started, changed or stopped. Medication never changes a status or a warning.
- **The charts of lab values, blood pressure, blood glucose and weight** mark when a medication was started, changed or stopped, with the details in a list below. You can hide the marks.
- **The report for your doctor and the Excel file contain it.**
- **Your notes in the report for your doctor.** If you noted what a doctor said about a point, the report now shows it. Your own notes on values and findings can be added with a tick. They are left out at first, because they may be private.
- **More in the Excel file:** the laboratory and the report of each result, whether its date is the day of the sample or of the report, notes on blood pressure, and a sheet with your personal ranges.
- Trends and risks show your notes on the values.

The app does not check doses or interactions of medication.

### Changed

- **The tab “Results” is now called “Data”,** because it is also the place where you enter and import values, readings from home and medication. Everything in it stays where it was, and old links and bookmarks keep working.
- “Known conditions and medication” in the profile is now “Known conditions and notes”. Its text stays as it is.
- **The texts, the Holistic Analysis and the assistant now get everything that belongs to their topic.** New for them are:
  - results with a name that the app does not know, with the range from the report,
  - your notes on values and on personal ranges,
  - what you noted about a talk with your doctor,
  - whether a date is only the day of the report,
  - for a risk or a value, also the findings and related results of the same part of the body.
- If there are more risks than a text has room for, the model is now told how many were left out.
- Pages open faster for people with thousands of results, and the data check takes less than half as long.

### Fixed

- **Undoing a change brings the mark “AI” back.** Before, a value that only the AI had checked looked as if a person had confirmed it after you left it out or corrected it and then undid that.
- **A very high blood pressure is not rated too low any more.** If one of several readings of a day had no time, a lower one could count as the later one, and the app said “Discuss at your next appointment” instead of “Act soon”.
- **A quick second click in the review no longer changes the answer you just gave.** On a slow connection, the buttons of the old question worked for a moment until the next question appeared.
- **The same blood sugar or weight reading cannot be entered twice by mistake.** The app says that it is already saved. If you had deleted it, it comes back.
- **The Excel file no longer rounds large numbers,** such as 150000 in a range, and the German one always uses a comma for decimals.
- **Behind a reverse proxy, a click after a few seconds of rest could fail in rare cases,** because the app closed idle connections too early.
- An area that only has results with names the app does not know now gets a summary.
- The assistant can suggest to correct a result with a name that the app does not know.

### Tests

- 1,192 server tests and 88 tests in a real browser, 0 failures. They now also run on GitHub for every pull request.

## [v2.11.0] — 2026-12-31

*Choose how much your language model thinks before it writes.*

### Please read before updating

- **Nothing changes by itself.** As long as you choose no level, the program of your model decides, as before.
- **If you choose a level, run “Test the connection” once afterwards.** It tries the level and says if your program refuses it. The levels were tested with a simulated server, not yet with the real programs.
- The database stays as it is. If you come from a version before 2.10.1, please also read the notes of the versions in between below.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.

### Added

- **Choose how much the language model thinks** before it writes texts and answers of the assistant, under Settings, Language model. More thinking can make answers better, but they take longer and need more room. Reports are still read without thinking, if the model allows it.
- **The app offers exactly the levels that the server names for your model.** Basalt, LM Studio (0.4.8 or newer) and Unsloth Studio name them, Strata only for some models. For all others you see the usual levels, with a note.
- **“Test the connection” also tries the chosen level.** If the program refuses it, the app still works and asks without it. Some programs silently ignore a level that the model does not have, or take the nearest one. The app cannot notice that.

### Tests

- 1,160 server tests and 85 tests in a real browser, 0 failures.

## [v2.10.1] — 2026-12-31

*Texts about blood sugar no longer become outdated overnight, and the chosen row of a list is easier to see.*

### Please read before updating

- **Averages of your blood sugar readings at home can change once, without new readings.** They now cover the six months before your newest reading instead of the six months before today, see below. If your newest reading is from today, nothing changes.
- **Some texts can be marked as outdated one last time:** those about blood sugar, the overall summary and the Holistic Analysis.
- The database stays as it is. If you come from a version before 2.10.0, please also read its notes below.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.

### Changed

- **The chosen row of a list is easier to see.** It now has a small orange bar at its left edge, for example on the overview, under Trends and Risks, and in the settings. Until now only its background was slightly different, which was hard to see in the dark theme.

### Fixed

- **Texts about blood sugar no longer become outdated overnight.** The averages of your blood sugar readings at home covered the six months before today. So the oldest readings dropped out from one day to the next, and texts about them, the overall summary and the Holistic Analysis were marked as outdated, although nothing was new. The six months now count back from your newest reading, as for blood pressure.
- If your newest blood sugar reading at home is more than six months old, its averages no longer disappear. They stay visible and count as outdated, like other old results.

### Tests

- 1,136 server tests and 84 tests in a real browser, 0 failures.

## [v2.10.0] — 2026-12-30

*Silence the alert about your BMI once a doctor has explained it, and see much more at once on a large screen.*

### Please read before updating

- **Save a backup first,** under Settings, Backup, and keep a copy on another device. The database changes a little, so that the app can remember a clarified BMI. As always, the app also saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.

### Added

- **Silence the alert about your BMI.** Open the risk “BMI in the obesity range”, choose *Mark as clarified*, and note what the doctor said. It then stays quiet, also with new weight readings, and only comes back if your BMI reaches the next category (35 or 40) or you weigh over 5% more than when you marked it. Your BMI and its category stay visible, and alerts about a weight loss are not affected.

### Changed

- **Large screens are used much better.** The overview, trends, risks, results and reports now get up to about 2,200 pixels instead of 1,300. Lines of text keep a comfortable length. Where there is room, things that belong together stand beside each other: the chart and its explanation, a risk and the results behind it, the averages and the course of your blood pressure. Phones and small windows keep their layout.
- **The overview is balanced.** The list of areas and the body share one frame, with the body in the middle of its side and larger than before. The details of the chosen area fill the other half, with the findings beside the values on a wide screen. If the frame fits into your window, it stays in view while you scroll.
- The overview can show all findings of an area, not only the newest five.

### Tests

- 1,135 server tests and 82 tests in a real browser, 0 failures.

## [v2.9.0] — 2026-12-30

*Check all saved values against their reports again, find your next steps on the overview, and enter a single blood pressure reading by hand.*

### Please read before updating

- **Save a backup first,** under Settings, Backup, and keep a copy on another device. The database changes, so that a blood pressure reading can exist without a file, and the app can remember which reports were checked again. As always, the app also saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **Glucose from the laboratory that was saved without “fasting” needs an answer.** Open Results, Data check, and choose *Fasting* or *Not fasting* for each value. Until then, the app does not judge these values, unless they are dangerously high or low.
- **The check against the reports was only tested with invented reports and a pretend language model,** not with a real one and real scans. Compare each difference with the page before you accept it. The same model can also misread a scan the same way twice, so a value without a difference is not proven right.
- **If you imported blood pressure from a file with dates such as 03-04-2026,** compare a few readings with the file. Until now, the app took the day first without asking. The same goes for blood glucose and weight if the year has only two digits, as in 03-04-26. If the days are wrong, remove the import and repeat it.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.

### Added

- **Check all saved values against their reports again,** under Results, Data check. The language model reads every finished report once more without knowing what is saved, and fixed rules compare both. You see each difference, each value that was missed and each value that is not on the page, beside the page itself. Nothing changes until you agree. It runs in the background, and you can stop it and go on later. If the text of a PDF confirms a page, the model is not needed; scans and photos take the longest.
- **Enter a single blood pressure reading by hand,** under Results, Blood pressure, with pulse, time and note if you like. Until now, blood pressure could only be imported from a file.
- **The overview lists your next steps,** the most urgent first: risks to clear up soon, reports to review or import, questions of the data check, and values that only the AI has read. They replace a loose group of links. The numbers about what is included are folded below.

### Changed

- **Every page now starts at its top, and going back returns to where you were in the list.** Until now, a new page could open somewhere in its middle, most of all on a phone.
- **On a phone, the page of the report stands right below the question about it** in a review. It used to come last, below the whole list.
- “Sign out” has its own entry in the settings. It was only in the list of your devices.
- “People and sharing” opens with the person whose results you were looking at.
- Trends start with the markers. The two boxes that write all texts are below them.
- On a phone, the table of lab values no longer scrolls inside the page, and no entry of a list looks chosen before you open one.
- The pages for blood pressure, blood glucose and weight are built the same way: the form, the import, the files, the single readings. The link from a trend to its readings is always at the top.
- Everything that deletes something is red.
- The explanation of the AI review is one sentence, and the rest can be unfolded. The note about reports to review appears only beside lab values and findings.
- The form for blood glucose starts with the unit of your readings, and averages show three digits instead of five.
- If only the unit is missing in a file with readings from home, the app asks for the unit and not for the columns. The preview for blood pressure says how many readings are new.
- If a review cannot be finished yet, a sentence says why.
- **The report for your doctor is short at first.** It starts with what the app flags, known conditions and medication, and blood pressure with pulse. Values within the range, other findings and all charts are no longer ticked. Blood glucose and weight at home are only ticked if the app flags something about them. You can still tick every part, and the last lines of the report name what is left out. It also takes less space on paper.
- **Glucose from the laboratory is either fasting or not fasting.** If a report does not say which one it is, the review asks. Neither the AI review nor “Accept all suggestions” answers this for you.
- **Glucose that is not fasting has no range any more.** Until now, the range printed in the report was used, which is often the one for fasting. So normal values after a meal could be shown as too high. Only the warnings for dangerously low and high values stay, below 45 and above 360 mg/dl.
- The imports of blood pressure, blood glucose and weight now show the same messages in the same order.

### Fixed

- **A blood pressure file with dates such as 03-04-2026 no longer mixes up day and month without a word.** With hyphens, the app now asks for the order if the file does not show it, as it already did with slashes. For blood glucose and weight, it did not ask yet if the year had only two digits.
- **Work for the language model does not try forever any more.** If the program answers but fails each time, reading a report, an AI review or copying readings now ends with an error after about ten tries. If the computer with the language model is off, the app looks for it every minute at first and then every 15 minutes, and no longer every minute all the time.
- The weight beside the name in the report for your doctor disappears as well if you leave out the point about your weight.
- A report whose review was finished no longer counts as an open AI review.
- A photo or file whose readings the language model should copy is deleted at once if the task fails, or if the account that asked loses its access.
- A column such as “Glucose unit” in a table is recognized as the unit.

### Tests

- 1,130 server tests and 80 tests in a real browser, 0 failures.

## [v2.8.0] — 2026-12-30

*Let the language model copy your readings from home out of a photo or an unusual list, and get asked if you upload such a file as a report.*

### Please read before updating

- **Check older uploads.** If you ever uploaded a photo or PDF of a blood glucose diary under Reports, its values may have been saved as the laboratory value glucose. This version does not change what is saved. Delete that report under Reports, and import the file again under Results, Blood glucose.
- **The new parts were only tested with invented files and a pretend language model.** How well a real one reads handwriting, or tells a diary from a laboratory report, is not known yet. Try it with one photo first, and compare every reading with the original.
- **The database keeps its structure this time.** A backup before the update is still a good idea, under Settings, Backup. Readings that the language model has copied but you have not saved yet are not part of a backup.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.

### Added

- **The language model can copy readings from home** out of photos, scanned PDF files and unusual lists, for blood pressure with pulse, blood glucose and weight. The app offers it on the import page if it cannot read a file by itself. A photo is read twice, and in other files the app looks up every value and date. What is uncertain is not ticked. You compare every reading with the original, and nothing is saved before that. For photos, the model must be able to read pictures.
- **A photo or PDF with readings from home is noticed under Reports.** If it holds blood pressure, blood glucose or weight that somebody measured at home, the app asks before it reads the file as a report, and opens the right import with it. Once the readings are saved, the file leaves the reports. You can still let it be read as a report. Until now, blood glucose from a photographed diary could become a laboratory value without a question.

### Changed

- Before a report is read, the language model takes a short look at it to see what kind of page it is. That is usually one question with a small picture, so reading takes slightly longer.
- “Morning” or “evening” in the time column of a blood pressure table now counts as the part of the day.
- The README describes your readings from home in one place, with weight and a picture of its trend.

### Tests

- 1,069 server tests and 74 tests in a real browser. One browser test failed once, because it left the page before its upload had arrived. The app was fine, the test is corrected and passes.

## [v2.7.0] — 2026-12-29

*Keep track of your weight at home, answer fewer questions after uploading a report, and go through everything that only the AI has read in one list.*

### Please read before updating

- **Save a backup first,** under Settings, Backup, and keep a copy on another device. The database gets three new tables for your weight. As always, the app also saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **Reports that are already uploaded only profit from the new check against the PDF after *Read again*.** What you decided before stays, and differences become questions. Only the single question for a column without a date also reaches reports that still wait for a review, at the first start.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.
- **The new checks were only tested with invented reports and a pretend language model,** not with real laboratory PDFs. Keep comparing important values with your original reports.

### Added

- **Weight at home.** Enter single readings in kg or lb under Results, Weight, or import a CSV or Excel file. Trends, Weight shows the course and the BMI. Weight also stands in the report for the doctor, the Excel file, the assistant and the Holistic Analysis.
- **A hint if the weight falls by more than 5 %** within 6 months, or within 6 to 12 months. The app cannot know whether that was intended, and the text says so.
- **The language model can find unknown columns** in files with blood glucose and weight too, as it already does for blood pressure. You check the columns before anything is saved.
- **Accept all suggestions.** A shortcut in the review of a report: the app takes its own suggestions, and assumes that the rest was read correctly. This is not recommended, because reading errors can slip through. What was accepted this way carries the mark “AI” everywhere, also after the import, until you confirm the single value. Values that would be “Act soon”, values that contradict each other, names with several meanings, and questions about dates or the person stay open for you.
- **Review everything with the “AI” tag in one list.** The button *Review AI values* under Results, also linked from Reports, goes through all values and findings that only the AI has read, across all reports. Each one stands beside its row in the original report. Confirm it, correct it or leave it out, and stop whenever you like. For photos and scans the app shows the whole page, because it cannot be sure about the row.

### Changed

- **Weight is no longer part of the profile.** The profile links to the readings instead. A weight that was saved there stays, marked as undated, until the first reading exists.
- **One question for a column without a date, instead of one for every value.** Many reports have a column such as “Vorwert” beside the new results. If it had no date, or was empty, the app asked you to check the date of every single value. Now the new results simply get the day of the sample, and you are asked once for each column whose day is not clear. You can also leave such a column out. Reports that are already waiting for a review change at the first start.
- **Fewer questions about PDFs that contain their text.** The app now looks up every value in the text of the PDF. If the name, value, unit and range stand there in one row, it no longer asks because a value was hard to read or is far out of range. Values that would be “Act soon” still need your check. Photos and scans have no reliable text, so nothing changes for them.
- **Values from the wrong row are noticed.** If the text of the PDF has another value in a row or column, the app asks and suggests it. Until now this went unnoticed if the wrong value was possible and stood elsewhere on the page. If a whole page slipped, the model reads it once more. Reports that were read before only profit after *Read again*.
- **Both readings are shown if they differ.** If the AI review, the second reading of a page or *Read again* finds something else, the question now names what was read before and what was read now, with unit and range. Until now you saw only one of them.
- **The mark “AI” now means “only read by the AI”,** also in the Excel file and in the report for your doctor. Until now it said “only checked by the AI”, but suggestions that you accept without checking carry it too.
- **A column without a date no longer holds back the AI review.** The other values of the report count meanwhile.

### Fixed

- A finding that you deleted while the review of its report was still open came back with the next answer, if an AI review had saved it.
- Values from a column such as “Vorwert” were called duplicates of the new results if the column had no date.
- After *Read again*, a question could name the first reading as “saved so far”, although you had corrected the value since.
- An empty column with an old date could give its date to the whole report.

### Tests

- 1,037 server tests and 69 tests in a real browser, 0 failures.

## [v2.6.0] — 2026-12-29

*See values in the unit that you prefer, let the assistant remember the whole conversation, as far as it fits, and take a report to your doctor that is easier to read and leaves more choices to you.*

### Please read before updating

- **Save a backup first,** under Settings, Backup, and keep a copy on another device. The database gets two new columns, for what the assistant had to leave out of a conversation and for your preferred units. As always, the app also saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **Make sure that the app knows the context length of your language model.** Otherwise the assistant remembers much less of a conversation. Run the connection test under Settings, Language model. If it does not find the number, enter the one that is set in the program that runs the model. 32768 or more is best. The README now explains [what the context length changes](https://github.com/MaKla89/blutbild-buddy#what-the-context-length-changes).
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.
- **The longer memory of the assistant was only tested with a pretend language model.** With a real one, long conversations can take longer to answer, because the model has more to read.

### Added

- **Your preferred units.** Choose under Trends in which unit you want to see a value, for example HbA1c in % or mmol/mol. One choice counts for all blood glucose values from the laboratory and from home, and one for all blood lipids. It is only for your account, and what the reports say stays saved. Texts, answers of the assistant, corrections and the Excel export keep the original unit.
- **The average blood glucose behind an HbA1c.** The page of the HbA1c now shows which average blood glucose usually belongs to it, as an estimate and in your preferred unit, beside the average of your readings from home if there are enough of them.
- **Charts in the report for your doctor.** Blood pressure and blood glucose from home now have simple charts with one average per month, or per week if there are only about three months. The lowest and highest single reading stand below. You can leave out each of them.
- **Ideas from the Holistic Analysis in the report for your doctor.** Tick the connections that you want to talk about. None is ticked at first, and the report marks them as ideas of a language model, with the values behind them.

### Changed

- **The assistant remembers much more of a conversation.** Until now it only knew the last eight messages. Now it gets as much as fits into the context of your model, and what you wrote yourself stays longest. If something has to be left out, a small note below the newest answer says so.
- **Values that are too old are a choice of their own in the report for your doctor.** They are left out at first, and the report says so. If you add them, they stand in their own part.
- **A calmer report for your doctor.** Values, ranges and earlier results stand below each other in columns, with more space between the points and larger text on paper.

### Fixed

- If you left out every main point, the report for your doctor said that nothing needed attention.

### Tests

- 957 server tests and 61 tests in a real browser, 0 failures. The test of the blood pressure import sometimes failed when the list of readings loaded slowly. The app was fine, the test was wrong and is corrected.

## [v2.5.0] — 2026-12-29

*Correct values and talk about single risks right in the chat, see blood glucose from home beside the laboratory values, and give the assistant more room to think.*

### Please read before updating

- **Save a backup first,** under Settings, Backup, and keep a copy on another device. The database gets two new columns, for the suggested changes and for the topic of a conversation. As always, the app also saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **Check the context length of your language model.** 32768 is now recommended for the assistant and the Holistic Analysis, if the memory of your graphics card allows it. Set it in the program that runs the model. If you entered a number in the app under Settings, Language model, change it there too, because it counts first. Then run the connection test there once. Reading reports still works from 16384.
- **On a NAS, change only the version number** in the YAML text. Everything else, such as your port, stays as it is.
- **The new features of the assistant were only tested with a pretend language model.** How well they work depends on your model, so look closely at a suggested change before you press the button.

### Added

- **Change values from the chat.** Tell the assistant that a value was a measurement error, what the right number is, or that your doctor has explained it. A card with the change appears below the answer, and nothing happens until you press the button. Changes of values are in the list of changes and can be undone there. If you mean several values, you tick the right ones, and for very high ones you confirm that a doctor has seen exactly this value.
- **Talk about a risk or the Holistic Analysis with the assistant.** Every risk and the Holistic Analysis have a button that opens a new conversation about it. The assistant then knows the risk with its values, its explanation and what you noted about it, or the whole analysis, and everything else as before. This stays the topic of the conversation, also if the text is written again later.
- **See which texts are missing or outdated.** Below the buttons that write several texts at once, “Show which texts” opens a list. Each entry says whether the text is outdated or not written yet, and leads to it. The overview now also says so if only the text of one area is left.
- **Edit a value right from an answer.** Every result below an answer of the assistant or the Holistic Analysis has a link to edit it.
- **The app finds out the context length by itself** where the program says it, as vLLM and new versions of llama.cpp do. Run the connection test once after the update. A number that you enter still counts first.
- **Ask the assistant about the Holistic Analysis.** It now knows the ideas of the analysis in short, as long as the analysis is not outdated and the conversation is about everything. It is told that they are earlier guesses, not facts, and has to judge them anew.
- **“Upload report” recognizes blood glucose.** A CSV or Excel table with blood glucose readings now opens the import of blood glucose, not the one of blood pressure. If you choose several files, each one waits for the right import. Headings such as “Glycémie” and “Glicemia” are known as well.
- **Laboratory values beside the blood glucose from home.** The chart under “Trends” shows them as diamonds. They stay separate and are in no average. Fasting values from the laboratory only appear with fasting readings.
- **Do the readings fit the HbA1c?** The app compares the average of the three months before the newest HbA1c with the average that is usual for it. If they clearly disagree, it names possible reasons. This is a hint and changes no status. No doctor has checked the numbers behind it.

### Changed

- **Two bars in the blood pressure chart.** Each day, week or month now has one bar for the range of the upper value and one for the lower value, instead of a single bar across both.
- **More room for the assistant and the Holistic Analysis.** They may think twice as long before they write, know up to 600 instead of 250 results if the context is large enough, and send less if it is not. If you use Ollama, please check `OLLAMA_CONTEXT_LENGTH`: with less than 24 GB of graphics memory, its default is only 4096. With many results, a saved analysis can be marked as outdated once.

### Fixed

- The app thought that results take much less room in the language model than they really do. With a small context, old results were then sent although they did not fit.
- If a question to the assistant got no answer, some models, such as Gemma and Mistral, refused the next question in the same conversation.
- A good first attempt of the Holistic Analysis was lost if the second one, which should only correct a small mistake, went wrong.
- A blood glucose reading that stood twice in one file, with the same time, was saved twice. Readings that were saved twice before stay and can be deleted on the page of the readings.
- When the preview of a blood pressure import failed after an option was changed, the import used the new option although the preview still showed the old one.
- A person with only blood glucose readings from home saw an empty overview if the readings were older than six months. The overview now also counts these readings and links to them.
- When you removed a range or a limit in the medical knowledge, the fields below showed the numbers of the removed one. If you typed something that is no number, the old number was saved without a word. Now nothing is saved until the number is right.
- A value that the AI review had answered, but that was then left out because another report already contains it, still looked as if it counted. Confirming it would have saved it twice.
- If the first of several tables could not be read, the others were never opened.

### Tests

- 949 server tests and 58 tests in a real browser, 0 failures.

## [v2.4.0] — 2026-12-28

*The assistant connects the dots and can calculate, a Holistic Analysis looks at everything together, blood glucose from home has its place, and trends are a main tab.*

### Please read before updating

- **Save a backup first,** under Settings, Backup, and keep a copy on another device. The database gets new tables for blood glucose from home. As always, the app also saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **Texts can be marked as outdated once.** This happens if height and weight are in the profile, because the texts now know the BMI. The old ones stay until you have them written again.
- **Complete the profile.** The assistant and the Holistic Analysis use height, weight and your notes on the background, such as known conditions, so they see more if these are filled in.

### Added

- **Blood glucose from home.** Enter single readings or import the CSV or Excel file of a meter, with the situation of each measurement, such as fasting or after a meal. The averages of the last six months are kept apart from laboratory values. They are on their own page, in the report for the doctor and in the Excel file.
- **Dangerous single readings stand out.** Readings of the last 30 days below 70 mg/dl or above 20 mmol/l (360 mg/dl) become a risk, even if the average looks fine. No doctor has checked these limits.
- **A chart for blood glucose from home.** For each situation, such as fasting, it shows the averages over time with the lowest and highest reading, your personal target, and readings that were dangerously low or high.
- **The assistant connects the dots.** It looks at results from all areas, findings, blood pressure and the profile together, uses the medical knowledge of the language model, and names possible causes, also rarer ones. It takes a position and says how sure it is. For each it says what fits, what does not, and what would clarify it. These are ideas of the language model to discuss with a doctor, not diagnoses.
- **Holistic Analysis.** A new view of the risks looks at all results, findings and the profile together. It describes the big picture, up to five possible connections with what fits, what speaks against them and what would clarify them, and what is missing. It runs only when you start it, and changes no status and no risk.
- **General knowledge is marked.** The assistant and the Holistic Analysis may name usual limits and other numbers from general medicine. They have an asterisk, so that nobody takes them for a measured value. Doses stay forbidden.
- **The assistant can calculate.** The app works out the BMI and other common values itself. For everything else, the assistant names a formula, the app does the maths, and the formula stands below the answer.
- **Findings count as sources.** The assistant names the written findings behind an answer, with a link, and knows the notes you added to them.

### Changed

- **“Trends” is now a main tab,** right after the overview. It holds everything that follows from your values over time: charts, averages, explanations and personal targets for blood pressure and blood glucose. “Results” keeps the single values, and is still the place to enter, import, correct and delete them. Old links and bookmarks keep working.
- **On phones, the assistant has moved to the top bar,** because the bottom bar has room for five entries. You can switch between light and dark in the settings there.
- The texts about areas, risks and the overview may say how results fit together, and they know the BMI. If height and weight are in the profile, existing texts are marked as outdated once.

### Fixed

- The chart of the blood pressure no longer cuts off the newest values in German.

### Tests

- 899 server tests and 50 tests in a real browser, 0 failures.

## [v2.3.1] — 2026-12-28

*Corrected limits for three markers, a sharper AI review, and no more unnoticed overwriting when two people edit the same entry.*

### Please read before updating

- **A status can change without new results,** because three limits in the medical knowledge were corrected, see below. This concerns free testosterone, troponin I and lipoprotein (a). Texts about them can be marked as outdated.
- The database stays as it is.

### Changed

- **Three ranges in the medical knowledge were corrected.** A printed or personal range still counts first. No doctor has checked the new limits.
  - *Free testosterone* no longer has a range of its own. Calculated values are about eight times higher than those of a direct test, so a low result could be shown as too high.
  - *Troponin I* no longer has a range of its own, because the upper limit differs from test to test. Above 78.5 ng/l, which is beyond the limit of every test compared, it now counts as “Act soon”.
  - *Lipoprotein (a)* now has limits that fit together in both units: up to 30 mg/dl or 75 nmol/l is within range, and above 50 mg/dl or 125 nmol/l is “Notable”.
- **The AI review sees more detail.**
  - If the PDF has text, it gets an enlarged picture of the row in question, with the headings of its columns. The page itself is larger as well, also for scans and photos.
  - It knows the German names and other spellings of the markers, and not only the English ones.
  - An unreadable date no longer makes it leave a clear value open.

### Fixed

- **Two people who edit the same entry no longer overwrite each other unnoticed.** Until now the app only noticed if the value, unit or range of a result was changed in the meantime. A new date or note was silently replaced by the old one. Now it checks every field, also of doctor's findings and personal targets, and asks you to reload the page.

### Tests

- 829 server tests and 45 tests in a real browser, 0 failures.

## [v2.3.0] — 2026-12-28

*Results that your doctor has explained no longer raise an alert, and texts about risks and trends say what a result can lead to.*

### Please read before updating

- **Save a backup first,** under Settings, Backup, and keep a copy on another device. The database gets a new field. As always, the app also saves a copy of the database before the upgrade. An older version cannot open the database afterwards.
- **Have your texts about risks and trends written again.** All of them are marked as outdated once, because they now explain more. The old ones stay until then.
- **If you come from version 2.2.0 or older,** read the note about Anti-HAV and Anti-HBc under [v2.2.1](#v221--2026-12-28) as well.

### Added

- **Clarified with the doctor.** If your doctor has explained an unusual value, for example a high CK after weight training, you can now make the alert go away: open the risk, choose *Mark as clarified*, and note the date and the reason.
  - The value stays marked as outside its range, but in grey and as *Clarified*. Its area no longer stands out, and the risk moves to the section *Clarified*, where you can undo it.
  - If you marked the risk as discussed before, your note is already filled in.
  - This only counts for this one result. If the next one is unusual too, the alert comes back, with your earlier note beside it.
  - The report for your doctor and the Excel file still show the value, together with your note.

### Changed

- **Texts about risks and trends explain more.** They used to repeat mostly that a value is within, above or below its range. Now they say why it can become a health risk if it stays like this, and what you might notice:
  - Risks have a new part, *What you might notice*.
  - Consequences and symptoms come from the medical knowledge, for about 145 results above or below the range. The source stands below the text. An AI has compared them with it, no doctor has checked them.
  - If the medical knowledge has nothing about a result, the language model is told to name no illnesses. Results within the range get no list of dangers.
  - All risk texts and interpretations count as outdated once, so that you can have them written again.

### Tests

- 791 server tests and 44 tests in a real browser, 0 failures.

## [v2.2.1] — 2026-12-28

*Clearer labels for areas without a status, and two more antibody tests. The app of this version still calls itself 2.2.0 under Settings, About.*

### Please read before updating

- **Open the data check once** if you have results for Anti-HAV or Anti-HBc. It suggests assigning them to the markers the app knows now. They keep their old name until you confirm.

### Changed

- *Not enough data* on the overview is now two different things:
  - **Not judged:** there are recent results, but none that the app can judge, for example only antibodies against infections.
  - **No data:** nothing was measured. These areas have their own group at the end of the list.
- The list of areas names the important values that are missing, for example *Missing: HbA1c*.

### Fixed

- A positive hepatitis A antibody test (Anti-HAV) was shown as *Not as expected*, although it usually means that you are immune. The app now knows Anti-HAV and Anti-HBc (total) and does not judge them, like the other antibodies against infections. For values that are already saved, the data check asks once whether you want to assign them.

## [v2.2.0] — 2026-12-28

*AI review, fewer questions in the review, and blood pressure averages explained.*

### Added

- The blood pressure page explains what the averages of blood pressure and pulse mean, below the chart. It needs readings from at least 3 days.
- **AI review.** If you do not want to answer all questions of a review yourself, let the language model do it, for one report or for all of them:
  - It looks at the page again for each question, without knowing what was read before. Only clear answers count, the rest stays open for you.
  - These values count right away. They are marked with “AI” everywhere, also in the report for your doctor, until you confirm them.
  - The review shows the answers of the AI in light blue. You can change each one, or undo the whole AI review of a report.
  - Some questions always stay with you, for example whose report it is, unclear dates, and every value that would be “Act soon”.

### Changed

- The tab *All values* is now called *Lab values*, because blood pressure readings have their own tab.
- The review asks fewer questions. This also goes for reports that are already waiting for a review:
  - If you say what an unknown name means, this counts for the same name in all your open reports, and in those that are read later.
  - Several findings in words are one list for each report. Untick what you do not want to import.
  - Results in words and titers are only asked about if something looks misread, such as *trace* for a marker that is always a number.
  - A missing range is a note beside the value and no longer a question.

## [v2.1.0] — 2026-12-28

*A ready-made Docker image, every sample counts once, and the German version reads naturally.*

### Please read before updating

- **With Docker, the way to update has changed.** Run `git pull` once more in your folder, then `docker compose pull` and `docker compose up -d`. From then on, the last two are enough. On a NAS, follow the [guide](docs/nas.md#4-backup-and-updates). Your data and your `.env` file stay.
- **Open the data check once.** It now finds reports that are probably of the same sample but have different dates, so that all their values count twice. It also finds dates that cannot be right.
- The database gets new rules. As always, a copy is saved before the upgrade. Blood pressure readings that are saved twice with the same time, values and pulse are reduced to one. The app remembers every import that contained them, so removing one of these imports keeps the reading.
- For blood pressure files that were imported before this version, the app does not know which readings stood in several files. If you remove such an import, import the other file again.

### Added

- A ready-made Docker image for PCs and ARM devices. Nobody has to build it any more, and `compose.yaml` uses it. The [README](README.md#start-with-docker) and the [NAS guide](docs/nas.md) say how to switch and how to update.
- The review and the data check ask if a report has nearly the same values as another one from up to 60 days before or after. If it is one sample, its values are saved once, with the day of the sample.
- The app asks back about values that are very far outside of their range, in the review and when you type something in. It asks about possible duplicates and lost decimal points as well when you type in a value or correct it. *It is right, save it* keeps the value.
- Dates in the future or before the date of birth are not accepted any more. If a column of a report has such a date, the review asks for the right one.
- Importing blood pressure: readings that only differ by full hours are recognised, for example after a wrong clock or in another time zone. You decide whether they are the same.

### Changed

- Deleting a report or a blood pressure import keeps the values that another report or import contains as well. They belong to that one then. A duplicate that was filtered out counts again if the value that was used is deleted.
- A blood pressure reading that you deleted stays away when you import the same file again. The import shows this, and you can take it back in.
- The database itself refuses impossible kinds of entries and the same blood pressure reading twice.
- About 200 German texts are reworded. Some words are now the same everywhere: *Normbereich* for a range of values (*Bereich* only means an area such as the liver), *nicht verwenden* instead of *auslassen*, *abklären* instead of *klären*, *Wissensdatenbank* for the medical knowledge, and *einlesen* for reading a report.
- Settings, About no longer calls the app a preview.
- The columns of the German Excel file have clearer names, such as *Normbereich*, *Name im Bericht* and *Systolisch (mmHg)*.
- Upper and lower blood pressure have new German names in the medical knowledge. Texts about them can be marked as outdated once.

### Fixed

- If you corrected a wrong date in the review, values that had been left out as duplicates of the wrong day stayed left out. Now they are compared again.
- A date that was corrected after *Read again* did not reach the values that were saved before. Now they move along, except those whose date you changed yourself.
- With several samples of one day, a duplicate was only recognised if it was one of the first sample.
- Blood pressure readings were saved twice if one of two exports left out the pulse or the time.
- If you chose *Don’t import* after *Read again* for a finding that was already saved, it stayed saved. Now it is deleted. You can undo this under *Data check*.
- Values below zero were accepted for markers that cannot be negative.
- German sentences with the number 1, such as “1 Messungen an 1 Tagen”, and the sentence that says which areas the assistant uses.
- The German text for deleting a finding now says until when it can be brought back.

### Tests

- 728 server tests and 40 tests in a real browser, 0 failures.

## [v2.0.5] — 2026-12-27

*Clearly high blood pressure is no longer shown too mildly. This version had no release of its own; its changes are part of v2.1.0.*

### Changed

- If the average blood pressure of 30 days is 150/95 or higher, “Heart and muscles” is now *Notable*, and the risks say *Discuss at your next appointment* right away. Before, this only happened from about 175/110 on. The limit is for averages at home and comes from the [NICE guideline NG136](https://www.nice.org.uk/guidance/ng136), where stage 2 starts. A personal target still counts first.
- The status can change without new readings, because the medical knowledge is updated with the app. Texts about it are then marked as outdated.

### Tests

- 684 server tests and 38 tests in a real browser, 0 failures.

## [v2.0.4] — 2026-12-27

*Values that were saved twice: the app no longer creates them, and removes existing ones with one click.*

### Please read before updating

- **Clean up values that are saved twice.** Open *Results*, *Data check* and choose *Filter out all duplicates*. One of each stays, preferably the one with a time. This can be undone.
- **Reports with two samples of one day that were imported before v2.0.3** may hold the values of one sample twice. The data check points this out if nearly all values are the same. For a clean start, open the report, download the original, choose *Delete report* and upload the file again. Deleting removes all values of this report, also those that you corrected.

### Changed

- The data check now also finds values that are saved twice within one report, also under a name that the app does not know. One button filters out all duplicates. Two samples of one page are never merged.
- If two samples of a report have the same values, the data check suggests reading the report again, because the values of the other sample are probably missing.
- The table of results no longer shows duplicates that were filtered out. The filter *Corrected or left out* still does.
- *Undo* takes back all values that were filtered out together.

### Fixed

- *Read again* could save the values of a report a second time, if the model named a column differently or gave a time only once. Now the app recognises them. If the time was not known before, it is added.
- “00:00” is no longer taken for the time of a sample. Laboratories and language models write it if they know none.

### Tests

- 680 server tests and 38 tests in a real browser, 0 failures.

## [v2.0.3] — 2026-12-27

*Reports with several samples: the same values for both are no longer accepted without a question.*

### Please read before updating

- **Check reports with two samples that you have already imported.** If both samples have the same values everywhere, open the report under *Reports* and choose *Read again*. The app asks about every value that is different now, and changes it after you confirm. It keeps the old value in the history.

### Changed

- The button below the summary on the overview now says what its number means: “Write 12 missing or outdated texts”.
- The README and the guides now say what version 2 is in use with: a Synology DS720+, real reports and Mistral 5 Nano as a local language model. The guide for the NAS also explains how to find the setup code if Container Manager shows no log.

### Fixed

- If a report had two samples side by side, the language model could write the values of one sample down for both. The app did not notice. Now it tells the model about it and has the page read once more. If the samples are still the same, the review shows both side by side. There you can correct single values or leave out a sample that does not exist. Nothing is imported before that.
- The instructions for the language model now say more clearly that every column is read on its own.

### Tests

- 674 server tests and 37 tests in a real browser, 0 failures.

## [v2.0.2] — 2026-12-27

*Only the version number and the instructions. The app works like version 2.0.1.*

### Please read before updating

- **If your folder follows the branch `v2`,** switch it to `main` once with `git switch main`. New versions are published there. `git branch --show-current` says which one it follows.

### Changed

- The instructions for installing the app now use `main` instead of the branch `v2`.

### Fixed

- The app shows its version number again, under Settings, About. Versions 2.0.0 and 2.0.1 both called themselves `2.0.0.dev1`, so they could not be told apart.

### Tests

- 670 server tests and 36 tests in a real browser, 0 failures.

## [v2.0.1] — 2026-12-27

*Improvements from the first use of version 2: a clearer review, better pages on phones, and a setting for the context length of the model.*

### Please read before updating

- **Your data stays.** The database has not changed. Get the new version, build it again, and everything goes on as before.
- **Check the protein in the urine.** Version 2.0.0 could save “Protein: negative” from a urine test as the protein in the blood. The update does not change results that are already saved. If *Results* shows “Total protein” with a word such as “negative”, open the value and change its marker to “Protein (urine)”.

### Added

- **Context length of the model**, under Settings, Language model. It is optional. If you enter the number that is set in the program of the model, the app asks for answers that fit, gives models with a large context more room to think, and gives the assistant fewer old values if space is tight. It does not change the program itself.
- Your own markers can be chosen. A name that you typed in once is listed under “Your own markers”, in the review and when you add a result by hand. If a later report prints that name, the app knows it.

### Changed

- **Answered questions in the review are easy to tell from open ones.** An answered question shows your answer instead of the form, such as “✓ Answered: will be imported”, with “Change answer” and “Next open question”.
- If the app suggests a value, the form is already filled with it, and both buttons name the value that they save, such as “Use the suggestion: 4.4 mmol/l” and “Correct as read: 44 mmol/l”.
- On a phone, the review goes to the start of the next question after each answer, and to the import button after the last one.
- If a program refuses to read a page because the longest allowed answer does not fit, the app asks again for a shorter one instead of giving up.

### Fixed

- “Protein: negative” without a urine heading is no longer taken for the protein in the blood. The app suggests the one in the urine and asks.
- “No open risks” was also shown for a person without any results. The page now says that there is nothing to check yet.
- If a risk has several markers and one of them has no checked limit, the note now names that marker.
- On a phone, the table of results no longer covers the navigation at the bottom.
- On a phone, all tabs of the results can be seen, also “Data check”.
- In Trends, a long status no longer squeezes the name of a marker into single letters.

### Tests

- 670 server tests and 36 tests in a real browser, 0 failures.

## [v2.0.0] — 2026-12-27

*Written from scratch: a new app for a whole household, with sign-in, a body map and rules that decide instead of the language model.*

### Please read before updating

- **Data of version 1 cannot be taken over.** Version 2 has a new database and no import. Keep your original reports and upload them again.
- **Install version 2 in a folder with another name**, for example `blutbild-buddy-2`. In the old folder, Docker would give version 2 the data volume of version 1, and the app would probably not start because that volume belongs to another user.
- **Stop version 1 first**, because both use the same container name. Run `docker compose down` in its folder, without `-v`: that option would delete the old data.
- **The address is new:** <http://localhost:8421> instead of port 8501. The app is still open only to the computer it runs on, until you set `BLUTBILD_BIND`.
- **The first start asks for a setup code**, which is in the log of the container. With it you create the first administrator.
- **The language model is set up in the app**, under Settings, Language model. With Docker, `LLM_BASE_URL`, `LLM_MODEL` and `LLM_API_KEY` in the file `.env` no longer have an effect. Without Docker they are only starting values for the first launch. `LLM_TIMEOUT` is gone.

### Added

**Accounts and sharing**

- Every household member has an own account, by invitation. Version 1 had no sign-in at all.
- Each person’s results belong to one account, which decides who may see or edit them. Administrators manage accounts, but the app does not show them other people’s results.

**Overview**

- A body map and 14 health areas, each with a status and the reason for it. Missing data is never shown as “fine”.
- The interface works on phones, with a keyboard and with a screen reader, in a light and a dark theme.

**Reports and review**

- Photos can be uploaded, not only PDFs, and reports can be in any language.
- Nothing from a report counts before a person has reviewed it. The page and the questions are side by side, and the review can wait.
- The app asks about likely reading errors, such as a lost decimal point, a number that is not in the text of the PDF, swapped day and month, or a column that may hold ranges instead of results.
- Several samples in one report are kept apart, also two on the same day. If arterial and venous blood do not fit together, the review asks.
- “Read every page twice” turns differences between two readings into questions.
- Results can be entered by hand, without a report.

**Blood pressure and pulse**

- Import of Omron exports and other tables (CSV, Excel, PDF), with a preview before anything is saved.
- Averages from the last days up to several years. They count for the heart area, the risks and the assistant.

**Risks and doctor’s visits**

- Each risk shows its rule, its urgency and the results behind it, and can be marked as discussed.
- Findings in words can have a follow-up with a due date.
- A short report for your doctor, in German or English, to print or save as PDF.

**Names and medical knowledge**

- The data check finds names that mean the same test and ranges that look wrong. You decide about every suggestion.
- Medical knowledge is now data with sources: 229 markers and 21 patterns. Administrators can correct it without a new version of the app.
- A person can have a personal range for a marker.

**Language model**

- A connection test says step by step what works and what to do if something does not.
- Guides for Basalt, llama.cpp, Ollama, LM Studio and vLLM, and a comparison of models with invented reports.
- One model can read reports and another one can write texts.

**Backup**

- Administrators can save, download and restore backups in the settings, also while others are using the app. There are commands for it too.

### Changed

- **Fixed rules decide every status and urgency.** In version 1 the language model ranked the risks. It now only reads reports, suggests what names mean, and writes texts.
- A text is only shown if the numbers in it were given to the model. New doses of medicine are refused. This check lowers the risk of invented numbers, but cannot rule it out.
- If the computer with the language model is off, tasks wait and continue later. They stop only if no answer arrives for ten minutes, not because they take long.
- Every correction keeps what was printed, and can be undone.
- Units that cannot be converted, such as % and cells per µl, get their own chart and trend within the same marker.
- Conversations with the assistant can be read only by the account that wrote them.
- Built for a small NAS: Streamlit, pandas and Plotly are gone, and the memory limit in Docker is 512 MB instead of 4 GB.

### Security

- Passwords are stored as Argon2id hashes, and the server checks access on every request.
- The access key of the language model is stored encrypted. Version 1 kept it as plain text.
- The app itself contacts only the language model you set up. A cloud service must be confirmed first, because reports then leave your home.
- The container runs without administrator rights and with a read-only file system.

### Removed

- Merging two people.
- Favourite markers on the overview.
- The sliders that limited the overview, trends and chat to a time span. In the assistant you choose health areas instead.

### Known limitations

- Not tested yet: a real NAS, many different real reports, blood pressure devices other than Omron, and every language model program.
- The medical knowledge was compared with published sources by an AI. No doctor has checked it.
- The app’s own ranges are made for adults. For children the printed ranges count, and the app does not know about a pregnancy.
- For the home network or a VPN only. There is no second step when signing in.
- The database and the backups are not encrypted, and there are no automatic backups at night.
- There is no ready-made Docker image. The image is built on your own computer.

### Tests

- 665 server tests and 32 tests in a real browser, 0 failures.

## Older versions

The changes up to v1.0.0 are in the [changelog of version 1](https://github.com/MaKla89/Blutbild-Buddy/blob/v1.0.0/CHANGELOG.md).

[v2.11.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.10.1...v2.11.0
[v2.10.1]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.10.0...v2.10.1
[v2.10.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.9.0...v2.10.0
[v2.9.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.8.0...v2.9.0
[v2.8.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.7.0...v2.8.0
[v2.7.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.6.0...v2.7.0
[v2.6.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.5.0...v2.6.0
[v2.5.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.4.0...v2.5.0
[v2.4.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.3.1...v2.4.0
[v2.3.1]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.3.0...v2.3.1
[v2.3.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.2.1...v2.3.0
[v2.2.1]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.2.0...v2.2.1
[v2.2.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.1.0...v2.2.0
[v2.1.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.0.4...v2.1.0
[v2.0.5]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.0.4...7ac69c1
[v2.0.4]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.0.3...v2.0.4
[v2.0.3]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.0.2...v2.0.3
[v2.0.2]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.0.1...v2.0.2
[v2.0.1]: https://github.com/MaKla89/Blutbild-Buddy/compare/v2.0.0...v2.0.1
[v2.0.0]: https://github.com/MaKla89/Blutbild-Buddy/compare/v1.0.0...v2.0.0
