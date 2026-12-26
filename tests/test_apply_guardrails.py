"""The 2026-12-22 batch failures, replayed against real pages in Chromium.

Skips without a browser. CI runs it in its own job (see ci.yml).
"""

import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

try:
    import mcp.server.mcpserver as _mcp
    import playwright.async_api as pw
    # Other suites leave stand-ins for both when they are not installed.
    ready = hasattr(pw, "Playwright") and hasattr(_mcp, "__file__")
except ImportError:
    ready = False
if not ready:
    if __name__ == "__main__":      # CI also runs every suite as a script
        sys.exit(0)
    pytest.skip("needs playwright and mcp", allow_module_level=True)

from src import browser, drafts, mcp_server  # noqa: E402


@pytest.fixture(scope="module")
def chrome():
    loop = asyncio.new_event_loop()

    async def start():
        p = await pw.async_playwright().start()
        return p, await p.chromium.launch()
    try:
        p, b = loop.run_until_complete(start())
    except Exception as exc:
        loop.close()
        pytest.skip(f"no Chromium: {type(exc).__name__}")
    yield loop, b
    loop.run_until_complete(b.close())
    loop.run_until_complete(p.stop())
    loop.close()


@pytest.fixture
def run(chrome, profile, monkeypatch):
    """run(html, steps): open the page in a session and run `steps(session)`."""
    loop, b = chrome

    def go(html, steps):
        async def main():
            page = await b.new_page()
            await page.set_content(html)
            s = browser.BrowserSession()
            s.tabs[1] = {"page": page, "fields": {}, "filled": False, "company": "",
                         "title": "", "url": "https://x.test/acme/jobs/4455667"}
            s.active_id = 1
            monkeypatch.setattr(browser, "session", s)
            try:
                await s.read_form()
                return await steps(s)
            finally:
                await page.close()
        return loop.run_until_complete(main())
    return go


def index(s, label):
    return next(i for i, f in s.fields.items() if f["label"] == label)


COUNT = "<script>window.sent=0;document.querySelector('form').addEventListener('submit',e=>{e.preventDefault();sent++})</script>"


# ---- 1. choosing a dropdown option never submits the form
@pytest.mark.parametrize("expanded", ["", 'aria-expanded="true"'])
def test_enter_fallback_never_submits(run, expanded):
    # The option cannot be clicked (something covers it), so the fill falls
    # back to Enter, which would submit the form.
    html = f"""<form><label for=c>SMS consent</label>
      <input id=c role=combobox {expanded} aria-controls=l>
      <div id=l role=listbox style="position:relative"><div role=option>Yes</div>
        <div style="position:absolute;inset:0;z-index:9"></div></div>
      <button>Submit application</button></form>{COUNT}"""

    async def steps(s):
        res = await s.fill_many([{"index": index(s, "SMS consent"), "value": "Yes"}])
        await s.page.keyboard.press("Tab")
        return res[0], await s.page.evaluate("sent")
    res, sent = run(html, steps)
    assert sent == 0 and res["blocked_form_submits"] >= 1


def test_closed_menu_gets_no_enter(run):
    html = f"""<form><label for=c>SMS consent</label>
      <input id=c role=combobox aria-expanded=false aria-controls=l>
      <div id=l role=listbox style="position:relative"><div role=option>Yes</div>
        <div style="position:absolute;inset:0;z-index:9"></div></div>
      <button>Submit</button></form>{COUNT}
      <script>window.enters=0;c.addEventListener('keydown',e=>{{if(e.key==='Enter')enters++}})</script>"""

    async def steps(s):
        await s.fill_field(index(s, "SMS consent"), "Yes")
        return await s.page.evaluate("[sent, enters]")
    assert run(html, steps) == [0, 0]


def test_listbox_typeahead_never_submits(run):
    html = f"""<form><label for=c>Degree</label>
      <button type=button id=c aria-haspopup=listbox>Select One</button>
      <button>Submit</button></form>{COUNT}
      <script>c.addEventListener('keydown',e=>{{if(e.key==='Enter')c.form.requestSubmit()}})</script>"""

    async def steps(s):
        res = await s.fill_field(index(s, "Degree"), "Bachelor's\nDegree")
        return res["blocked_form_submits"], await s.page.evaluate("sent")
    assert run(html, steps) == (1, 0)


# ---- 2 and 3. upload slots, and no letter without a slot
GREENHOUSE = """<form>
  <label for=f>First Name*</label><input id=f aria-required=true>
  <div role=group aria-labelledby=rl><div id=rl>Resume/CV*</div><button type=button>Attach</button>
    <input type=file id=resume style="display:none"></div>
  <div role=group aria-labelledby=cl><div id=cl>Cover Letter{star}</div><button type=button>Attach</button>
    <input type=file id=cover_letter style="display:none"></div>
  <button type=submit>Submit application</button></form>""" + COUNT


def test_hidden_upload_slots_are_reported(run):
    async def steps(s):
        return await mcp_server.read_form()
    slots = [f for f in run(GREENHOUSE.replace("{star}", "*"), steps) if f["kind"] == "file_slot"]
    assert [(f["target"], f["required"], f["filled"]) for f in slots] == [
        ("resume", True, False), ("cover", True, False)]
    slots = [f for f in run(GREENHOUSE.replace("{star}", ""), steps) if f["kind"] == "file_slot"]
    assert [(f["target"], f["required"]) for f in slots] == [("resume", True), ("cover", False)]


def _letter(url, **kw):
    return mcp_server.create_draft("cover_letter", company="Acme", job_title="PM", url=url,
                                   content={"text": "To the Acme Hiring Team,\n\nHello."}, **kw)


def test_no_letter_without_a_slot(run):
    url = "https://x.test/acme/jobs/4455667"

    async def steps(s):
        await mcp_server.read_form()
    assert _letter(url)["reason"] == "form_not_checked"
    no_cover = GREENHOUSE.replace('id=cover_letter', 'id=other').replace("Cover Letter{star}", "Portfolio")
    run(no_cover, steps)
    assert _letter(url)["reason"] == "no_cover_slot"
    assert _letter(url, force=True)["draft_id"] and _letter(url, origin="blank")["draft_id"]
    run(GREENHOUSE.replace("{star}", ""), steps)
    assert _letter(url + "/application?utm=1")["draft_id"]
    run(no_cover, steps)                    # a later page without it changes nothing
    assert drafts.known_cover_slot(url) == "file"
    assert drafts.known_cover_slot("https://x.test/acme/jobs/9999999") is None


def test_cover_letter_text_field_counts(run):
    async def steps(s):
        await mcp_server.read_form()
    run("<form>" + "".join(f"<label>Q{i}<input></label>" for i in range(3))
        + "<label>Cover Letter<textarea></textarea></label></form>", steps)
    assert drafts.known_cover_slot("https://x.test/acme/jobs/4455667") == "text"


def test_a_greenhouse_link_from_the_feed(run, tmp_path):
    """Letter, submit and log for the link format the feed hands out, where the
    job id is only in `token` and the submit ends on another address."""
    from src import config
    board = "https://boards.greenhouse.io/embed/job_app?for=acme&token=5244368007"
    form = "https://job-boards.greenhouse.io/embed/job_app?for=acme&token=5244368007"
    resume = tmp_path / "resume.pdf"
    resume.write_bytes(b"%PDF-1.4")
    html = GREENHOUSE.replace("{star}", "") + """<script>
      document.querySelector('form').addEventListener('submit', e => { e.preventDefault();
        history.pushState({}, '', '/embed/job_app/confirmation' + location.search);
        document.body.innerHTML = '<h1>Thank you for applying.</h1>' })</script>"""

    async def steps(s):
        await s.page.route("**/*", lambda r: r.fulfill(body=html, content_type="text/html"))
        await s.page.goto(form)
        s.tabs[1]["url"] = board
        before = _letter(board)
        await mcp_server.read_form()
        after = _letter(board)
        await s.fill_field(index(s, "First Name*"), "Ana")
        await s.upload_resume(path=str(resume))
        return before, after, await mcp_server.submit_application(company="Acme", job_title="PM")
    before, after, sent = run("<p>blank</p>", steps)
    assert before["reason"] == "form_not_checked" and after["draft_id"]
    assert sent["status"] == "submitted" and "/confirmation" in sent["current_url"]
    assert "form_url" not in sent
    assert [a["url"] for a in config.load_applications()] == [form]


# ---- 4. nothing is sent while something required is empty
def test_submit_refused_until_complete(run, tmp_path):
    files = [tmp_path / "resume.pdf", tmp_path / "cover_letter.pdf"]
    for f in files:
        f.write_bytes(b"%PDF-1.4")
    html = GREENHOUSE.replace("{star}", "*").replace("<button type=submit>", """
      <fieldset><label><input type=radio name=auth value=y required>Yes</label>
        <label><input type=radio name=auth value=n required>No</label></fieldset>
      <label><input type=checkbox name=terms required>I agree</label>
      <button type=submit>""")

    async def steps(s):
        first = await s.submit_application()
        await s.fill_many([{"index": index(s, "First Name*"), "value": "Ana"},
                           {"index": index(s, "Yes"), "value": "yes"},
                           {"index": index(s, "I agree"), "value": "yes"}])
        await s.upload_resume(path=str(files[0]))
        second = await s.submit_application()
        sent = await s.page.evaluate("sent")
        await s.upload_resume(path=str(files[1]), target="cover")
        third = await s.submit_application()
        return first, second, sent, third, await s.page.evaluate("sent")
    first, second, sent, third, sent_after = run(html, steps)
    assert first["status"] == "blocked_required"
    assert {m["label"] for m in first["missing"]} == {
        "First Name*", "Yes", "I agree", "Resume/CV*", "Cover Letter*"}
    assert [m["label"] for m in second["missing"]] == ["Cover Letter*"] and sent == 0
    assert third["status"] != "blocked_required" and sent_after == 1


def test_autofill_upload_does_not_count_as_the_resume(run, tmp_path):
    # Ashby shows both; only the second is required.
    f = tmp_path / "resume.pdf"
    f.write_bytes(b"%PDF-1.4")
    html = """<form><div><label for=a>Autofill from resume</label><input type=file id=a></div>
      <div><label for=r>Resume</label><input type=file id=r required></div>
      <button>Submit</button></form>""" + COUNT

    async def steps(s):
        up = await s.upload_resume(path=str(f))
        return up["verified"], await s.submit_application(), await s.page.evaluate("sent")
    verified, submit, sent = run(html, steps)
    assert verified and sent == 0 and [m["label"] for m in submit["missing"]] == ["Resume"]


def test_multi_select_with_a_choice_is_not_empty(run):
    html = """<form><label for=g>Gender*</label><div class="select__control">{chip}
      <input id=g role=combobox aria-required=true></div><button>Submit</button></form>""" + COUNT

    async def steps(s):
        return (await s.submit_application())["status"]
    assert run(html.replace("{chip}", ""), steps) == "blocked_required"
    assert run(html.replace("{chip}", '<div class="select__multi-value">Decline</div>'), steps) == "attempted"


# ---- 5. a resume autofill that rewrites the form
def test_autofill_is_undone_and_reported(run, tmp_path):
    f = tmp_path / "resume.pdf"
    f.write_bytes(b"%PDF-1.4")
    html = """<form><label for=n>First Name</label><input id=n>
      <label for=s>School</label><input id=s>
      <label for=r>Resume</label><input type=file id=r></form><script>
      r.onchange=()=>setTimeout(()=>{n.value+=n.value;s.value='Old School'},2000)</script>"""

    async def steps(s):
        await s.fill_field(index(s, "First Name"), "Ana")
        res = await s.upload_resume(path=str(f))
        return res, await s.page.evaluate("[n.value, s.value]")
    res, now = run(html, steps)
    assert now == ["Ana", "Old School"]
    assert [(c["label"], c["after"], c["restored"]) for c in res["autofill_changes"]] == [
        ("First Name", "AnaAna", True), ("School", "Old School", False)]


def test_doubled_text_is_caught(run):
    # Doubled as soon as the field is left, then again before the submit.
    html = f"""<form><label for=n>First Name</label><input id=n><button>Submit</button></form>{COUNT}
      <script>let once=0;n.onblur=()=>{{if(!once++)n.value+=n.value}}</script>"""

    async def steps(s):
        i = index(s, "First Name")
        res = await s.fill_field(i, "Ana")
        await s.page.evaluate("n.value='AnaAna'")
        return res, await s.submit_application(), await s.page.evaluate("sent")
    res, submit, sent = run(html, steps)
    assert res["verified"] is True and sent == 0
    assert submit["missing"][0]["problem"] == "holds its answer twice"


def test_repeats_are_not_a_match():
    assert not browser._values_match("Ana", "AnaAna") and not browser._values_match("1", "11")
    assert browser._values_match("4155551212", "(415) 555-1212")
    assert browser._values_match("Coco", "Coco") and browser._values_match("US", "US (+1)")


# ---- 6 and 7. the emailed code
def test_zip_field_is_not_a_code_gate(run):
    async def steps(s):
        return await s.detect_verification_gate()
    gate = run("<form><label for=z>Postal/Zip Code</label><input id=z name=postal_code aria-label='Postal/Zip Code'></form>", steps)
    assert gate["present"] is False and gate["count"] == 0


def test_code_goes_into_the_boxes_only(run):
    boxes = "".join(f"<input maxlength=1 aria-label='security input {i}'>" for i in range(8))
    html = "<form><input id=z aria-label='Verification zip'><div id=gate></div></form>"

    async def steps(s):
        await s.detect_verification_gate()
        # What an earlier look left behind on 2026-12-22.
        await s.page.evaluate("b => {z.setAttribute('data-jacode','0'); gate.innerHTML=b}", boxes)
        await s.page.focus("#z")
        gate = await s.detect_verification_gate()
        short = await s.fill_verification_code("ab12")
        res = await s.fill_verification_code("ab12cd34")
        return gate, short, res, await s.page.evaluate(
            "[z.value, [...gate.children].map(e=>e.value).join('')]")
    gate, short, res, held = run(html, steps)
    assert gate["present"] and gate["mode"] == "segmented"
    assert short["status"] == "error" and res["status"] == "filled"
    assert held == ["", "ab12cd34"]


def test_code_boxes_that_move_focus(run):
    boxes = "".join("<input maxlength=1 oninput='this.nextElementSibling&&this.nextElementSibling.focus()'>"
                    for _ in range(6))

    async def steps(s):
        res = await s.fill_verification_code("123456")
        return res["status"], await s.page.evaluate("[...document.querySelectorAll('input')].map(e=>e.value).join('')")
    assert run(f"<p>Enter the code we sent</p>{boxes}", steps) == ("filled", "123456")
