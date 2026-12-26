"""What the background worker can do."""

from blutbild_buddy import extract, files, llm, review
from blutbild_buddy.models import Person, Report
from blutbild_buddy.worker import Failed, Run


def read_report(run: Run) -> dict:
    """Make pictures of the pages, let the model copy them, and prepare the questions."""
    with run.database.write() as db:
        report = db.get(Report, run.report_id)
        report.state, report.error, kind = "reading", None, report.kind
        original = files.original(run.folder, report)
        db.commit()
    count = _make_pages(run, original, kind)
    done = dict(run.payload.get("pages", {}))  # finished before a break
    run.progress(len(done), count)
    client = run.client()
    with run.database.read() as db:
        areas = list(run.store.knowledge(db).areas)
    twice = run.model.read_twice
    for number in range(1, count + 1):
        for again in range(2 if twice else 1):
            key = f"{number}b" if again else str(number)
            if key in done:
                continue
            run.check()
            jpeg = files.page_file(run.folder, run.report_id, number).read_bytes()
            done[key] = extract.read_page(client, jpeg, areas).model_dump()
            run.progress(number if again or not twice else number - 1, pages=done)
    pages = [(number, extract.Page(**done[str(number)]),
              extract.Page(**done[f"{number}b"]) if f"{number}b" in done else None,
              files.page_file(run.folder, run.report_id, number, "txt").read_text("utf-8"))
             for number in range(1, count + 1)]
    with run.database.write() as db:
        report = db.get(Report, run.report_id)
        if report is None:
            raise llm.Stopped
        person = db.get(Person, report.person_id)
        knowledge = run.store.knowledge(db)
        head, found = extract.entries(knowledge, pages, review.known(db, person, report))
        review.save_reading(db, report, head, found)
        db.commit()
    empty = [number for number, page, *_rest in pages if not page.rows and not page.findings]
    return {"entries": len(found), "empty_pages": empty}


def _make_pages(run: Run, original, kind: str) -> int:
    ready = files.pages_ready(run.folder, run.report_id)
    if ready is None:
        from blutbild_buddy import pages

        try:
            for number, count, jpeg, text in pages.read(original, kind):
                run.check()
                files.write(files.page_file(run.folder, run.report_id, number), jpeg)
                files.write(files.page_file(run.folder, run.report_id, number, "txt"),
                            text.encode("utf-8", "replace"))
                ready = count
        except pages.FileProblem as error:
            raise Failed(error.code) from error
        except OSError as error:
            raise Failed("file_not_saved") from error
        files.pages_done(run.folder, run.report_id, ready)
    with run.database.write() as db:
        db.get(Report, run.report_id).pages = ready
        db.commit()
    return ready


JOBS = {"report": read_report}
