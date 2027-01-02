"""What the background worker can do."""

from dataclasses import asdict, replace

from sqlalchemy import select

from blutbild_buddy import (
    aireview,
    assistant,
    columns,
    extract,
    files,
    glucose_file,
    holistic,
    home_files,
    home_pages,
    llm,
    llm_readings,
    meaning,
    modeltest,
    pdfrows,
    pressure_file,
    recheck,
    review,
    settings,
    texts,
    topic,
    unknown,
    weight_file,
)
from blutbild_buddy.models import (
    Account,
    Check,
    Conversation,
    Entry,
    Message,
    Person,
    Report,
    Share,
    Task,
)
from blutbild_buddy.worker import Failed, Run

# The next text or page would fail as well.
FOR_ALL = ("key_wrong", "model_unknown", "address_wrong", "bad_certificate")


def read_report(run: Run) -> dict:
    """Make pictures of the pages, let the model copy them, and prepare the questions.
    Readings from home are not read as a report, unless a person wants that."""
    with run.database.write() as db:
        report = db.get(Report, run.report_id)
        report.state, report.error, kind = "reading", None, report.kind
        original = files.original(run.folder, report)
        db.commit()
    count = _make_pages(run, original, kind, run.report_id)
    done = dict(run.payload.get("pages", {}))  # finished before a break
    run.progress(len(done), count)
    client = run.client()
    if kinds := _from_home(run, client, count):
        return {"home": kinds}
    with run.database.read() as db:
        areas = list(run.store.knowledge(db).areas)
    twice = run.model.read_twice
    lines = _lines(run, original, kind, count, run.report_id)
    for number in range(1, count + 1):
        for again in range(2 if twice else 1):
            key = f"{number}b" if again else str(number)
            if key in done:
                continue
            run.check()
            jpeg = files.page_file(run.folder, run.report_id, number).read_bytes()
            if again:
                from blutbild_buddy import pages as pictures

                jpeg = pictures.second_look(jpeg)
            done[key] = _read_page(client, jpeg, areas, lines.get(number, []))
            run.progress(number if again or not twice else number - 1, pages=done)
    pages = [(number, columns.check(extract.Page(**done[str(number)])),
              columns.check(extract.Page(**done[f"{number}b"])) if f"{number}b" in done else None,
              files.page_file(run.folder, run.report_id, number, "txt").read_text("utf-8"))
             for number in range(1, count + 1)]
    meant = _meanings(run, client, pages, count)
    with run.database.write() as db:
        report = db.get(Report, run.report_id)
        if report is None:
            raise llm.Stopped
        person = db.get(Person, report.person_id)
        knowledge = run.store.knowledge(db)
        head, found = extract.entries(knowledge, pages, review.known(db, person, report),
                                      meant, lines)
        review.save_reading(db, person, report, head, found, knowledge)
        db.flush()
        review.ask_same_sample(db, person, report, knowledge)
        db.commit()
    empty = [number for number, page, *_rest in pages if not page.rows and not page.findings]
    return {"entries": len(found), "empty_pages": empty}


def _read_page(client, jpeg: bytes, areas: list[str], lines: list) -> dict:
    def slipped(page) -> str:
        page = columns.check(page)
        return pdfrows.told(page, pdfrows.compare(page, lines))

    return extract.read_page(client, jpeg, areas, slipped=slipped).model_dump()


def _from_home(run: Run, client, count: int) -> list[str]:
    """Whether the file belongs to the import of readings from home. Then a person is asked."""
    if "home" not in run.payload:
        with run.database.read() as db:
            report = db.get(Report, run.report_id)
            if report is None:
                raise llm.Stopped
            sure = review.is_surely_report(db, report)
        kinds = []
        if not sure:
            from blutbild_buddy import pages

            def pictures():
                for number in range(1, min(count, home_pages.MOST_PAGES) + 1):
                    run.check()
                    yield pages.small_look(
                        files.page_file(run.folder, run.report_id, number).read_bytes())

            kinds = home_pages.found(client, pictures())
        run.progress(len(run.payload.get("pages", {})), home=kinds)
    kinds = run.payload["home"]
    if kinds:
        with run.database.write() as db:
            report = db.get(Report, run.report_id)
            if report is None:
                raise llm.Stopped
            review.ask_about_home(report, kinds)
            db.commit()
    return kinds


def _lines(run: Run, original, kind: str, count: int, report_id: str) -> dict[int, list]:
    """What the PDF says itself, word by word. Not for scans, whose text was only guessed."""
    if kind != "pdf":
        return {}
    from blutbild_buddy import cutout

    return {number: cutout.words(original, number) for number in range(1, count + 1)
            if files.page_file(run.folder, report_id, number, "txt").stat().st_size}


def review_report(run: Run) -> dict:
    """The language model answers the open questions of a report, one after the other."""
    with run.database.read() as db:
        report = db.get(Report, run.report_id)
        if report is None or report.state != "review":
            raise llm.Stopped
        knowledge = run.store.knowledge(db)
        entries = list(db.scalars(select(Entry).where(Entry.report_id == report.id)
                                  .order_by(Entry.position)))
        questions = aireview.plan(knowledge, report, entries).ordered()
        original, kind = files.original(run.folder, report), report.kind
    answers = dict(run.payload.get("answers", {}))  # from before a break
    run.progress(sum(one.key in answers for one in questions), len(questions))
    client, pictures, page, large, small = run.client(), aireview.Pictures(), None, b"", b""
    for one in questions:
        if one.key in answers:
            continue
        run.check()
        from blutbild_buddy import cutout, pages

        if one.page != page:
            first = files.page_file(run.folder, run.report_id, one.page).read_bytes()
            page, small = one.page, pages.second_look(first)
            large = pages.closer_look(original, kind, page, first)
        part = cutout.cut(original, page, one.spot) if kind == "pdf" and one.spot else None
        answers[one.key] = aireview.ask(client, pictures, large, small, part, one)
        run.progress(sum(each.key in answers for each in questions), answers=answers)
    with run.database.write() as db:
        report = db.get(Report, run.report_id)
        account = db.get(Account, run.account_id)
        if report is None or account is None or report.state != "review":
            raise llm.Stopped
        outcome = aireview.apply(db, db.get(Person, report.person_id), report,
                                 run.store.knowledge(db), answers, client.model, account.name)
        db.commit()
    return outcome


def check_values(run: Run) -> dict:
    """Reads the pages of finished reports again and compares them with what is saved. Every
    page is kept as soon as it is read, so a later check goes on where this one was stopped."""
    left, failed = list(run.payload["reports"]), list(run.payload.get("failed", ()))
    counts = dict(run.payload.get("counts") or {"reports": 0, "values": 0, "found": 0})
    before, total = run.payload.get("before", 0), run.payload["pages"]
    while left:
        run.check()
        pages = 1  # if it is gone
        try:
            pages, unread, values, found = _check_report(run, left[0], before, total)
            if unread:
                failed.append(left[0])
            counts["reports"] += 1
            counts["values"] += values
            counts["found"] += found
        except _Gone:
            pass  # deleted, or read again in the meantime
        except Failed:
            failed.append(left[0])
        left.pop(0)
        before += pages
        run.progress(before, max(total, before), reports=left, failed=failed, counts=counts,
                     before=before)
    return counts | {"failed": failed}


class _Gone(Exception):
    """The report is not there any more, or is being read or reviewed again."""


def _finished(db, report_id: str) -> Report:
    report = db.get(Report, report_id)
    if report is None or report.state != "done":
        raise _Gone
    return report


def _check_report(run: Run, report_id: str, before: int, total: int) -> tuple[int, list, int, int]:
    """(pages, pages that could not be read, values that were compared, differences)"""
    from blutbild_buddy import cutout
    from blutbild_buddy import pages as pictures

    with run.database.write() as db:
        report = _finished(db, report_id)
        original, kind, reading = files.original(run.folder, report), report.kind, report.reading
        name, areas = settings.load_model(db).model, list(run.store.knowledge(db).areas)
        check = db.get(Check, report_id)
        if check is None:
            check = Check(report_id=report_id)
            db.add(check)
            db.flush()
        same = {"reading": reading, "model": name, "rules": recheck.RULES}
        work = dict(check.work)
        if any(work.get(one) != value for one, value in same.items()):
            work = same | {"pages": {}, "answers": {}}
        db.commit()
    count = _make_pages(run, original, kind, report_id)
    lines, unread = _lines(run, original, kind, count, report_id), []

    def keep() -> None:
        with run.database.write() as db:
            check = db.get(Check, report_id)
            if check is None:
                raise _Gone
            check.work = work
            db.commit()

    def first(number: int) -> bytes:
        return files.page_file(run.folder, report_id, number).read_bytes()

    def compared(db, report: Report) -> tuple[list, list]:
        knowledge, person = run.store.knowledge(db), db.get(Person, report.person_id)
        saved = recheck.saved_values(db, report)
        read = [(number, columns.check(extract.Page(**work["pages"][str(number)])), None,
                 files.page_file(run.folder, report_id, number, "txt").read_text("utf-8"))
                for number in range(1, count + 1) if work["pages"].get(str(number))]
        return saved, recheck.compare(knowledge, person, report, saved, read,
                                      review.known(db, person, report), lines)

    for number in range(1, count + 1):
        if str(number) not in work["pages"]:
            run.check()
            with run.database.read() as db:
                mine = [one for one in recheck.saved_values(db, _finished(db, report_id))
                        if one.page == number]
                agrees = recheck.text_agrees(run.store.knowledge(db), mine, lines.get(number, []))
            page = None  # the text of the PDF says it all
            if not agrees:
                try:
                    page = _read_page(run.client(), pictures.closer_look(
                        original, kind, number, first(number)), areas, lines.get(number, []))
                except (llm.Unreachable, llm.Stopped):
                    raise
                except llm.ModelError as error:
                    if error.code in FOR_ALL:
                        raise
                    unread.append(number)
                    continue
            work["pages"] = work["pages"] | {str(number): page}
            keep()
        run.progress(before + number, max(total, before + count))

    with run.database.read() as db:
        report = _finished(db, report_id)
        headings = (report.printed or {}).get("columns", {})
        # The headings of the new reading belong to its rows.
        fresh = {number: [{"header": one["header"]} for one in page["columns"]
                          if one["role"] in ("result", "range")]
                 for number, page in work["pages"].items() if page}
        asked = [one for doubt in compared(db, report)[1]
                 if (one := doubt.question(headings | fresh)) is not None]
    looks = aireview.Pictures()
    for one in sorted(asked, key=lambda each: each.page):
        if one.key in work["answers"]:
            continue
        run.check()
        page = first(one.page)
        part = cutout.cut(original, one.page, one.spot) if kind == "pdf" else None
        work["answers"] = work["answers"] | {one.key: aireview.ask(
            run.client(), looks, pictures.closer_look(
                original, kind, one.page, page, pictures.CLOSEST),
            pictures.second_look(page), part, one)}
        keep()
    with run.database.write() as db:
        report = _finished(db, report_id)
        if report.reading != reading or db.get(Check, report_id) is None:
            raise _Gone
        knowledge = run.store.knowledge(db)
        saved, doubts = compared(db, report)
        found = [item for doubt in doubts if (item := recheck.judge(
            knowledge, doubt, work["answers"].get(doubt.key))) is not None]
        found.sort(key=lambda one: one["page"])
        values = sum(1 for one in saved if one.result and str(one.page) in work["pages"])
        recheck.write_down(db, report, found, values, unread, name)
        kept = db.get(Check, report_id).kept
        db.commit()
    return count, unread, values, sum(1 for one in found if one["key"] not in kept)


def _meanings(run: Run, client, pages: list, count: int) -> meaning.Meanings:
    """Names in other languages. Only asks if the medical knowledge does not know them."""
    if "meant" in run.payload:
        return meaning.Meanings(**run.payload["meant"])
    with run.database.read() as db:
        report = db.get(Report, run.report_id)
        if report is None:
            raise llm.Stopped
        knowledge = run.store.knowledge(db)
        rows, words, around = extract.to_ask(
            knowledge, pages, review.known(db, db.get(Person, report.person_id), report))
    if not rows and not words:
        return meaning.Meanings()
    meant = meaning.ask(client, knowledge, rows, words, around, run.check)
    run.progress(count, meant=asdict(meant))
    return meant


def _make_pages(run: Run, original, kind: str, report_id: str) -> int:
    ready = files.pages_ready(run.folder, report_id)
    if ready is None:
        from blutbild_buddy import pages

        try:
            for number, count, jpeg, text in pages.read(original, kind):
                run.check()
                files.write(files.page_file(run.folder, report_id, number), jpeg)
                files.write(files.page_file(run.folder, report_id, number, "txt"),
                            text.encode("utf-8", "replace"))
                ready = count
        except pages.FileProblem as error:
            raise Failed(error.code) from error
        except OSError as error:
            raise Failed("file_not_saved") from error
        files.pages_done(run.folder, report_id, ready)
    with run.database.write() as db:
        db.get(Report, report_id).pages = ready
        db.commit()
    return ready


def write_texts(run: Run) -> dict:
    """One text or many. Finished ones are kept, also if the task is stopped."""
    left = [tuple(one) for one in run.payload["items"]]
    language, done = run.payload["language"], run.payload.get("written", 0)
    failed = list(run.payload.get("failed", ()))
    total = done + len(failed) + len(left)
    while left:
        run.check()
        kind, key = left[0]
        try:
            _write_text(run, kind, key, language)
            done += 1
        except llm.Unreachable:
            raise
        except llm.ModelError as error:
            if error.code in FOR_ALL:
                raise
            failed.append([kind, key, error.code])
        left.pop(0)
        run.progress(done + len(failed), total, items=left, written=done, failed=failed)
    if failed and total == 1:
        raise Failed(failed[0][2])
    return {"written": done, "failed": failed}


def _write_text(run: Run, kind: str, key: str, language: str) -> None:
    with run.database.read() as db:
        knowledge = run.store.knowledge(db)
        if kind == "explanation":
            if key not in knowledge.markers:
                return
            facts = texts.marker_facts(knowledge, key, language)
            name, person_id = getattr(knowledge.markers[key].name, language), None
            sources = []
        else:
            person = db.get(Person, run.person_id)
            if person is None:
                raise llm.Stopped
            person_id = person.id
            about = texts.facts_of(db, person, knowledge, language)
            facts, sources = about.about(kind, key), about.sources(kind, key)
            if facts is None:
                return  # the result or the risk is gone in the meantime
            names = {"interpretation": knowledge.markers, "area": knowledge.areas}.get(kind, {})
            name = getattr(names[key].name, language) if key in names else ""
    client = run.client(writing=True)
    if kind == "holistic":
        content = holistic.write(client, about, check=run.check)
    else:
        content = texts.write(client, kind, name, language, facts, texts.marker_names(knowledge),
                              check=run.check)
    if sources:
        content["sources"] = sources
    run.check_stop()
    with run.database.write() as db:
        run.check_stop(db)
        if person_id is None or db.get(Person, person_id) is not None:
            texts.save(db, person_id, kind, key, language, content, facts, client.model)
            db.commit()


def _question_message(db, run: Run) -> tuple[Message, Conversation, Person]:
    """The question must still belong to this task, account and person."""
    task = db.get(Task, run.task_id)
    message = db.get(Message, run.payload["message"])
    conversation = db.get(Conversation, message.conversation_id) if message is not None else None
    person = db.get(Person, run.person_id)
    if (task is None or message is None or conversation is None or person is None
            or message.task_id != run.task_id
            or (task.account_id, task.person_id) != (run.account_id, run.person_id)
            or (conversation.account_id, conversation.person_id)
            != (run.account_id, run.person_id)):
        raise llm.Stopped
    return message, conversation, person


def answer_question(run: Run) -> dict:
    run.check_stop()
    with run.database.read() as db:
        message, conversation, person = _question_message(db, run)
        earlier = list(db.scalars(select(Message).where(
            Message.conversation_id == conversation.id, Message.id < message.id, Message.text != "")
            .order_by(Message.id)))
        about = texts.facts_of(db, person, run.store.knowledge(db), run.payload["language"])
        areas = conversation.areas
        began = conversation.topic and topic.Topic.load(about, conversation.topic)
        # Its ideas come from all areas and from what was saved at that time.
        # Whoever asks about the analysis itself gets all of it.
        whole = began and began.saved["kind"] == "holistic"
        analysis = None if areas or whole else texts.saved(db, person.id, about.language).get(
            ("holistic", ""))
        may_edit = person.owner_id == run.account_id or db.scalar(select(Share.role).where(
            Share.person_id == person.id, Share.account_id == run.account_id)) == "edit"
    question = earlier.pop()
    client = run.client(writing=True)
    decided = [one for message in earlier for one in message.suggestions or ()
               if one["state"] != "open"]
    everything = about.holistic() if analysis else None
    ideas = holistic.for_chat(analysis.content) if everything and (
        analysis.basis == texts.basis(everything)) else ""
    text, sources, suggestions, forgotten = assistant.answer(
        client, about, areas, [(one.role, one.text) for one in earlier], question.text,
        may_edit, decided, ideas, began, check=run.check)
    run.check_stop()
    with run.database.write() as db:
        run.check_stop(db)
        message, _conversation, _person = _question_message(db, run)
        message.text, message.sources = text, sources
        message.suggestions = suggestions or None
        message.forgotten = forgotten
        db.commit()
    return {}


def test_model(run: Run) -> dict:
    with run.database.read() as db:
        model = settings.load_model(db)
        areas = list(run.store.knowledge(db).areas)
    if not model.ready:
        raise Failed("not_configured")
    client = run.client_for(model, model.model)

    def report(steps: list[dict]) -> None:
        with run.database.write() as db:
            db.get(Task, run.task_id).outcome = {"steps": steps}
            db.commit()

    outcome = modeltest.test(client, areas, report, model.effort and (
        lambda: run.client_for(model, model.text_model or model.model, effort=model.effort)))
    with run.database.write() as db:
        now = settings.load_model(db)
        if (now.url, now.model) == (model.url, model.model):
            # Both models get the same settings, so the smaller one counts.
            rooms = [client.rooms.get(one, 0) for one in (now.model, now.text_model) if one]
            settings.save_model(db, run.folder, replace(
                now, tested=outcome["ok"], answers=outcome["answers"],
                # A computer that is off says nothing about it.
                context_found=min(rooms) if client.rooms else now.context_found))
            db.commit()
    return outcome


def compare_models(run: Run) -> dict:
    with run.database.read() as db:
        model = settings.load_model(db)
        areas = list(run.store.knowledge(db).areas)
    if not model.ready:
        raise Failed("not_configured")
    left, found = list(run.payload["models"]), list(run.payload.get("found", ()))
    total = len(left) + len(found)
    while left:
        run.check()
        client = run.client_for(model, left[0])
        found.append({"model": left[0]} | modeltest.compare(client, areas, run.check))
        left.pop(0)
        run.progress(len(found), total, models=left, found=found)
    return {"models": found}


def find_columns(run: Run) -> dict:
    """What the columns of an unknown table hold. A person confirms the answer."""
    ask = {"pressure": pressure_file.ask, "glucose": glucose_file.ask,
           "weight": weight_file.ask}.get(run.payload.get("kind", "pressure"))
    if ask is None:
        raise Failed("columns_unknown")
    roles = ask(run.client(), run.payload["rows"])
    if roles is None:
        raise Failed("columns_unknown")
    return {"columns": roles}


def copy_readings(run: Run) -> dict:
    """Readings from home, copied from a text or from pictures. A person checks them all."""
    kind, folder = run.payload["table"], home_files.folder_of(run.folder, run.task_id)
    lines = home_files.load(folder / "lines.json")
    count = 0 if lines is not None else _pages_of_readings(run, folder)
    # The text in parts, or every page twice.
    steps = llm_readings.parts(lines) if lines is not None else [
        (page, again) for page in range(1, count + 1) for again in (False, True)]
    done = list(run.payload.get("found", ()))  # finished before a break
    run.progress(len(done), len(steps))
    client = run.client()
    for step in steps[len(done):]:
        run.check()
        if lines is not None:
            done.append(llm_readings.read_text(client, kind, lines, *step))
        else:
            page, again = step
            jpeg = (folder / f"{page}.jpg").read_bytes()
            if again:
                from blutbild_buddy import pages

                jpeg = pages.second_look(jpeg)
            done.append(llm_readings.read_picture(client, kind, jpeg))
        run.progress(len(done), found=done)
    if lines is not None:
        rows = [row for found, _left in done for row in found]
        left = [line for _found, some in done for line in some]
    else:
        rows, left = [row | {"page": page} for page in range(1, count + 1) for row in
                      llm_readings.merge(kind, *done[2 * page - 2:2 * page])], []
    if not rows:
        raise Failed("readings_none")
    if len(rows) > llm_readings.MOST_READINGS:
        raise Failed("text_too_long")
    home_files.save(folder / "result.json", {
        "table": kind, "name": run.payload["name"], "pages": count, "rows": rows,
        "report": run.payload.get("report", ""),
        "left": left[:100], "left_count": len(left)})
    return {"table": kind, "count": len(rows)}


def _pages_of_readings(run: Run, folder) -> int:
    count = home_files.load(folder / "pages.json")
    if count is None:
        from blutbild_buddy import pages

        file = home_files.original(folder)
        if file is None:
            raise Failed("failed")
        try:
            for number, all_pages, jpeg, _text in pages.read(file, file.suffix[1:]):
                run.check()
                files.write(folder / f"{number}.jpg", jpeg)
                count = all_pages
        except pages.FileProblem as error:
            raise Failed(error.code) from error
        except OSError as error:
            raise Failed("file_not_saved") from error
        home_files.save(folder / "pages.json", count)
        file.unlink()
    return count


def look_at_names(run: Run) -> dict:
    """What unknown names mean, and which of them are the same. All of them, or only the last."""
    with run.database.read() as db:
        knowledge = run.store.knowledge(db)
    rows, start = run.payload["rows"], run.payload["start"]
    return {"all": run.payload["all"],
            "names": unknown.ask(run.client(), knowledge, rows, start, run.check)}


JOBS = {"report": read_report, "review": review_report, "columns": find_columns,
        "readings": copy_readings,
        "names": look_at_names,
        "texts": write_texts, "question": answer_question, "test": test_model,
        "compare": compare_models, "recheck": check_values}
