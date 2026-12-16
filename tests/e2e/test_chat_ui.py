import re

from chat_models import Scripted
from conftest import OpenPage
from flows import create_household, pantry_row, send, sign_in
from idp import FakeIdp
from playwright.sync_api import Page, expect


def open_new_chat(page: Page) -> None:
    page.get_by_role("button", name="New chat").first.click()
    expect(page).to_have_url(re.compile(r"/chat/[^/]+$"))


def test_tool_call_streams_and_can_be_undone(page: Page, home: str, server_url: str) -> None:
    open_new_chat(page)
    send(page, "add 1 kg rizs")
    changes = page.get_by_role("list", name="Added to the pantry")
    expect(changes.get_by_text("rizs: 0 kg -> 1 kg", exact=True)).to_be_visible()
    expect(page.get_by_text(re.compile(r"^Done: "))).to_be_visible()
    expect(page.get_by_role("heading", level=2)).to_have_text("add 1 kg rizs")

    changes.get_by_role("button", name="Undo").click()
    expect(changes.get_by_text("Undone")).to_be_visible()
    page.goto(f"{server_url}/h/{home}/inventory")
    expect(pantry_row(page, "rizs").get_by_text("0 kg", exact=True)).to_be_visible()


def test_history_survives_reload(page: Page, home: str) -> None:
    open_new_chat(page)
    send(page, "hello")
    expect(page.get_by_text("echo: hello (history=0)")).to_be_visible()
    send(page, "add 2 pcs tojas")
    expect(page.get_by_text("tojas: 0 pcs -> 2 pcs", exact=True)).to_be_visible()
    page.reload()
    expect(page.get_by_text("echo: hello (history=0)")).to_be_visible()
    expect(page.get_by_text("tojas: 0 pcs -> 2 pcs", exact=True)).to_be_visible()


def test_undo_last_turn(page: Page, home: str, server_url: str) -> None:
    open_new_chat(page)
    send(page, "add 3 pcs alma")
    expect(page.get_by_text("alma: 0 pcs -> 3 pcs", exact=True)).to_be_visible()
    page.get_by_role("button", name="Undo last turn").click()
    expect(page.get_by_text("Undid 1 pantry changes")).to_be_visible()
    page.goto(f"{server_url}/h/{home}/inventory")
    expect(pantry_row(page, "alma").get_by_text("0 pcs", exact=True)).to_be_visible()


def test_model_failure_keeps_the_chat_usable(page: Page, home: str) -> None:
    open_new_chat(page)
    send(page, "boom")
    expect(page.locator("[data-sonner-toast]")).to_be_visible()
    send(page, "hello again")
    expect(page.get_by_text(re.compile(r"^echo: hello again"))).to_be_visible()


def test_mobile_shows_one_pane_at_a_time(server_url: str, idp: FakeIdp, open_page: OpenPage) -> None:
    page = open_page(phone=True)
    sign_in(page, server_url, idp)
    create_household(page)
    expect(page.get_by_role("link", name="Pantry")).to_be_visible()
    open_new_chat(page)
    expect(page.get_by_role("heading", name="Chats")).to_be_hidden()
    send(page, "hello")
    expect(page.get_by_text("echo: hello (history=0)")).to_be_visible()
    page.get_by_role("link", name="Back to chats").click()
    expect(page.get_by_role("heading", name="Chats")).to_be_visible()
    expect(page.get_by_role("link", name=re.compile(r"^hello"))).to_be_visible()


def test_desktop_shows_threads_beside_the_conversation(page: Page, home: str) -> None:
    open_new_chat(page)
    expect(page.get_by_role("heading", name="Chats")).to_be_visible()
    expect(page.get_by_placeholder("Message the kitchen")).to_be_visible()


def test_long_conversation_keeps_the_newest_reply_in_view(page: Page, home: str) -> None:
    open_new_chat(page)
    for turn in range(10):
        send(page, f"turn {turn}")
        expect(page.get_by_text(re.compile(rf"^echo: turn {turn} "))).to_be_visible()
    expect(page.get_by_text(re.compile(r"^echo: turn 9 "))).to_be_in_viewport()
    expect(page.get_by_placeholder("Message the kitchen")).to_be_in_viewport()

    page.reload()
    expect(page.get_by_text(re.compile(r"^echo: turn 9 "))).to_be_in_viewport()

    page.get_by_text(re.compile(r"^echo: turn 0 ")).scroll_into_view_if_needed()
    expect(page.get_by_text(re.compile(r"^echo: turn 9 "))).not_to_be_in_viewport()
    send(page, "latest")
    expect(page.get_by_text(re.compile(r"^echo: latest "))).to_be_in_viewport()


def test_chat_link_reopens_the_last_chat(page: Page, home: str) -> None:
    open_new_chat(page)
    send(page, "hello")
    expect(page.get_by_text("echo: hello (history=0)")).to_be_visible()
    thread_url = page.url
    page.get_by_role("link", name="Recipes").click()
    expect(page.get_by_role("heading", name="Recipes")).to_be_visible()
    page.get_by_role("link", name="Chat", exact=True).click()
    expect(page).to_have_url(thread_url)
    expect(page.get_by_text("echo: hello (history=0)")).to_be_visible()


def test_reply_and_queued_message_survive_leaving_the_chat(page: Page, home: str, scripted: Scripted) -> None:
    open_new_chat(page)
    send(page, "wait")
    expect(page.get_by_text("Working")).to_be_visible()
    send(page, "after")
    expect(page.get_by_text("Queued")).to_be_visible()
    page.get_by_role("link", name="Recipes").click()
    expect(page.get_by_role("heading", name="Recipes")).to_be_visible()
    for _ in range(100):
        if scripted.gate is not None:
            break
        page.wait_for_timeout(50)
    assert scripted.gate is not None
    scripted.release_from_thread()
    page.get_by_role("link", name="Chat", exact=True).click()
    expect(page.get_by_text(re.compile(r"released"))).to_be_visible()
    expect(page.get_by_text(re.compile(r"^echo: after "))).to_be_visible()
    expect(page.get_by_text("Queued")).to_be_hidden()


def test_hovering_a_chat_does_not_change_which_chat_the_link_reopens(page: Page, home: str) -> None:
    open_new_chat(page)
    send(page, "older")
    expect(page.get_by_text(re.compile(r"^echo: older "))).to_be_visible()
    older_url = page.url
    open_new_chat(page)
    expect(page).not_to_have_url(older_url)
    send(page, "newer")
    expect(page.get_by_text(re.compile(r"^echo: newer "))).to_be_visible()
    newer_url = page.url
    page.get_by_role("link", name=re.compile(r"^older")).hover()
    page.wait_for_timeout(500)
    page.get_by_role("link", name="Recipes").click()
    page.get_by_role("link", name="Chat", exact=True).click()
    expect(page).to_have_url(newer_url)


def test_assistant_questions_are_answered_in_a_form_that_survives_reload(page: Page, home: str) -> None:
    open_new_chat(page)
    send(page, "ask 1")
    form = page.get_by_role("region", name="Questions from the assistant")
    expect(form.get_by_text("Question 1?")).to_be_visible()
    page.reload()
    form = page.get_by_role("region", name="Questions from the assistant")
    form.get_by_role("radio", name=re.compile(r"Vegan")).check()
    form.get_by_role("button", name="Send answers").click()
    expect(page.get_by_text("Done: {'Diet': ['Vegan']}")).to_be_visible()
    expect(form.get_by_role("button", name="Send answers")).to_be_hidden()
    page.reload()
    expect(page.get_by_role("region", name="Questions from the assistant").get_by_text("Vegan")).to_be_visible()


def test_pages_the_reply_used_are_listed_as_sources(page: Page, home: str) -> None:
    open_new_chat(page)
    send(page, "web paprikás csirke")
    sources = page.get_by_role("region", name="Sources")
    link = sources.get_by_role("link", name=re.compile(r"Paprikás csirke"))
    expect(link).to_have_attribute("href", "https://receptek.test/paprikas")
    expect(link).to_have_attribute("target", "_blank")
    page.reload()
    expect(page.get_by_role("region", name="Sources").get_by_role("link")).to_have_count(1)


def test_a_fact_saved_in_chat_shows_in_settings_and_can_be_undone(page: Page, home: str, server_url: str) -> None:
    open_new_chat(page)
    send(page, "remember - [allergy] Lili: peanuts (severe)")
    changes = page.get_by_role("list", name="Updated the household profile")
    expect(changes.get_by_text("Saved: Lili - peanuts (allergy)", exact=True)).to_be_visible()

    page.goto(f"{server_url}/h/{home}/settings")
    safety = page.get_by_role("region", name="Allergies, intolerances and diets")
    expect(safety.get_by_text("peanuts", exact=True)).to_be_visible()
    expect(safety.get_by_role("link", name="from chat")).to_be_visible()

    page.go_back()
    page.get_by_role("list", name="Updated the household profile").get_by_role("button", name="Undo").click()
    expect(page.get_by_text("Undone")).to_be_visible()
    page.goto(f"{server_url}/h/{home}/settings")
    expect(page.get_by_text("Nothing saved yet.")).to_be_visible()
    page.get_by_role("button", name="Recently removed (1)").click()
    expect(page.get_by_text(re.compile(r"Lili: peanuts"))).to_be_visible()
