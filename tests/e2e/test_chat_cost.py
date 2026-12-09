from flows import open_new_chat, send, show_costs
from playwright.sync_api import Page, expect


def test_cost_shows_only_after_the_household_turns_it_on(page: Page, home: str, server_url: str) -> None:
    open_new_chat(page, server_url, home)
    send(page, "hello")
    expect(page.get_by_text("echo: hello (history=0)")).to_be_visible()
    expect(page.get_by_text("Cost unknown")).to_be_hidden()
    thread_url = page.url

    show_costs(page, server_url, home)
    page.goto(thread_url)
    expect(page.get_by_text("Cost unknown")).to_be_visible()
