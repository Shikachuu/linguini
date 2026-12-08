"""Web tools: recipe search on DuckDuckGo and reading the pages it found."""

from __future__ import annotations

import hashlib
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal, Protocol, TypedDict

import anyio.to_thread
from ddgs import DDGS
from ddgs.exceptions import DDGSException
from pydantic import Field
from pydantic_ai import FunctionToolset, ModelRetry, RunContext, ToolReturn
from pydantic_ai.common_tools.web_fetch import WebFetchLocalTool
from pydantic_ai.messages import BinaryContent, ModelMessage, ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.ui.vercel_ai.response_types import SourceUrlChunk

from linguini.chat.deps import AgentDeps
from linguini.chat.redact import redact_text

log = logging.getLogger(__name__)

MAX_HITS = 6
MAX_URL_CHARS = 400
TITLE_CHARS = 120
SEARCH_ATTEMPTS = 2
PAGE_CHARS = 12_000
RAW_PAGE_CHARS = 80_000
FETCH_TIMEOUT = 10
FETCH_MAX_BYTES = 5 * 1024 * 1024
SNIPPET_CHARS = 300
REGIONS: dict[str, str] = {"hu": "hu-hu", "en": "us-en"}
SEARCH_UNAVAILABLE = "Web search is unavailable right now. Answer from your own knowledge and say it has no source."


class WebError(Exception):
    """A search or fetch that failed for reasons the model cannot fix."""


class SearchHit(TypedDict):
    """One search result."""

    title: str
    url: str
    snippet: str


class WebPage(TypedDict):
    """A fetched page as markdown."""

    url: str
    title: str
    content: str


class WebClient(Protocol):
    """Where the web tools get their results; tests and evals pass a fake."""

    async def search(self, query: str, region: str) -> list[SearchHit]:
        """Search the web."""
        ...

    async def fetch(self, url: str) -> WebPage:
        """Fetch one page as markdown."""
        ...


def _fetcher() -> WebFetchLocalTool:
    return WebFetchLocalTool(
        max_content_length=RAW_PAGE_CHARS,
        allow_local_urls=False,
        timeout=FETCH_TIMEOUT,
        max_download_bytes=FETCH_MAX_BYTES,
    )


MARKDOWN_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")
LIST_MARKERS = " \t*-+#|>"


def without_navigation(markdown: str) -> str:
    """Drop lines that hold nothing but links, such as menus and footers, and keep only the text of other links.

    Returns:
        The page text, with recipe content much closer to the start.
    """
    kept = []
    for line in markdown.splitlines():
        if MARKDOWN_LINK.search(line) and not MARKDOWN_LINK.sub("", line).strip(LIST_MARKERS):
            continue
        kept.append(MARKDOWN_LINK.sub(r"\1", line))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


@dataclass
class LiveWeb:
    """DuckDuckGo search and the SSRF-protected page fetcher from pydantic-ai."""

    _fetcher: WebFetchLocalTool = field(default_factory=_fetcher)

    async def search(self, query: str, region: str) -> list[SearchHit]:
        """Search through ddgs in a worker thread, since its client blocks, trying once more after a failure.

        ddgs reports every engine failing, including rate limits and blocks, as "No results found.", so that is a
        failure here too.

        Returns:
            Up to ``MAX_HITS`` results.

        Raises:
            WebError: when every attempt fails.
        """

        def run() -> list[dict[str, Any]]:
            return DDGS().text(query, region=region, safesearch="moderate", max_results=MAX_HITS)

        failure = "no https results"
        for _ in range(SEARCH_ATTEMPTS):
            try:
                rows = await anyio.to_thread.run_sync(run, abandon_on_cancel=True)
            except DDGSException as exc:
                failure = f"{type(exc).__name__}: {str(exc)[:120]}"
                continue
            hits = [
                SearchHit(title=str(r.get("title", "")), url=str(r.get("href", "")), snippet=str(r.get("body", "")))
                for r in rows
                if str(r.get("href", "")).startswith("https://")
            ]
            if hits:
                return hits
        raise WebError(failure)

    async def fetch(self, url: str) -> WebPage:
        """Fetch a page and convert it to markdown.

        Returns:
            The page without navigation lines; the tool cuts it to ``PAGE_CHARS`` characters.

        Raises:
            WebError: when the page cannot be read or is not text.
        """
        try:
            result = await self._fetcher(url)
        except ModelRetry as exc:
            raise WebError(str(exc)) from exc
        if isinstance(result, BinaryContent):
            raise WebError(f"not a text page ({result.media_type})")
        return WebPage(url=result["url"], title=result["title"], content=without_navigation(result["content"]))


def _citable(url: str) -> bool:
    return url.startswith("https://") and len(url) <= MAX_URL_CHARS and redact_text(url) == url


def found_urls(messages: Sequence[ModelMessage]) -> set[str]:
    """URLs that recipe_search returned since the user's last message, so a run resumed after a question can read them.

    Returns:
        The URLs.
    """
    found: set[str] = set()
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        if any(isinstance(part, UserPromptPart) for part in message.parts):
            found.clear()
        for part in message.parts:
            if (
                isinstance(part, ToolReturnPart)
                and part.tool_name == "recipe_search"
                and isinstance(part.content, list)
            ):
                found.update(str(hit.get("url")) for hit in part.content if isinstance(hit, dict))
    return found


def fetched_urls(messages: Sequence[ModelMessage]) -> set[str]:
    """URLs of the pages fetch_page read anywhere in this conversation.

    Returns:
        The URLs.
    """
    return {
        str(part.content.get("url"))
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart) and part.tool_name == "fetch_page" and isinstance(part.content, dict)
    }


def source_id(url: str) -> str:
    """A stable id for a source card.

    Returns:
        A short hash of the URL.
    """
    return "src-" + hashlib.sha256(url.encode()).hexdigest()[:16]


web_toolset: FunctionToolset[AgentDeps] = FunctionToolset(id="web")


@web_toolset.tool
async def recipe_search(
    ctx: RunContext[AgentDeps],
    query: Annotated[str, Field(min_length=2, max_length=120)],
    language: Literal["hu", "en"],
) -> list[SearchHit] | str:
    """Search the web for recipes and cooking pages.

    Only search for food and cooking. Read a promising result with fetch_page before using it.

    Args:
        query: The dish or question, in the user's language, e.g. 'paprikás csirke recept'.
        language: 'hu' to prefer Hungarian sites, 'en' for everything else.

    Returns:
        A short list of results with title, url and a snippet, or a notice that search is unavailable.
    """
    web = ctx.deps.web
    if web is None:
        return SEARCH_UNAVAILABLE
    try:
        hits = await web.search(query, REGIONS[language])
    except WebError as exc:
        log.error("recipe search failed for run %s: %s", ctx.deps.run_id, exc)
        return SEARCH_UNAVAILABLE
    hits = [h for h in hits if _citable(h["url"])][:MAX_HITS]
    ctx.deps.web_found.update(h["url"] for h in hits)
    return [SearchHit(title=h["title"][:TITLE_CHARS], url=h["url"], snippet=h["snippet"][:SNIPPET_CHARS]) for h in hits]


@web_toolset.tool
async def fetch_page(ctx: RunContext[AgentDeps], url: Annotated[str, Field(max_length=500)]) -> ToolReturn | str:
    """Read a page that recipe_search returned in this conversation turn.

    The app shows every page you read as a source under your reply.

    Args:
        url: A url exactly as recipe_search returned it.

    Returns:
        The page title, url and markdown content, or why it could not be read.

    Raises:
        ModelRetry: when the url did not come from recipe_search in this turn.
    """
    web = ctx.deps.web
    if web is None:
        return SEARCH_UNAVAILABLE
    if url not in ctx.deps.web_found:
        raise ModelRetry("Only read a url that recipe_search returned in this turn; search first.")
    try:
        page = await web.fetch(url)
    except WebError as exc:
        log.warning("fetching a page failed for run %s: %s", ctx.deps.run_id, exc)
        return f"The page could not be read ({str(exc)[:200]}). Try another result."
    title = page["title"].strip()[:TITLE_CHARS] or url[:TITLE_CHARS]
    return ToolReturn(
        return_value=WebPage(url=url, title=title, content=page["content"][:PAGE_CHARS]),
        metadata=[SourceUrlChunk(source_id=source_id(url), url=url, title=title)],
    )
