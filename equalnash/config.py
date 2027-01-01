"""Settings, loaded from the environment, or from a .env beside the package."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        # Every setting reads EN_<NAME>. Previously some fields carried "en_"
        # in their own name and the rest did not, so EN_SITE_DEPLOY_URL worked
        # and EN_POST_DAYS silently did nothing. One prefix, no guessing.
        env_prefix="EN_",
    )

    # --- Meta / Instagram -------------------------------------------------
    fb_page_id: str = Field(default="", description="Facebook Page id")
    ig_user_id: str = Field(default="", description="Instagram professional account id")
    meta_app_id: str = Field(default="", description="Meta app id")
    meta_page_token: str = Field(default="", description="Non-expiring Page access token")
    meta_data_access_expires: str = Field(
        default="", description="YYYY-MM-DD when Meta's separate data-access clock runs out"
    )
    graph_version: str = Field(default="v21.0")

    # --- Site -------------------------------------------------------------
    site_name: str = Field(default="Equal Nashville")
    # The account the carousels go out under, and where the site sends
    # corrections when no contact address is configured.
    instagram_handle: str = Field(default="equalnash")
    site_tagline: str = Field(default="Community events across Nashville, in one place")
    # Defaults to the GitHub Pages URL so the site works the moment it is
    # pushed. The custom domain is equalnashville.com; set
    # EN_SITE_URL=https://equalnashville.com in .env to move to it and the
    # builder emits the CNAME file automatically, with base_path falling to ""
    # because a custom domain serves from the root rather than /<repo>/.
    #
    # Change this only AFTER the domain's DNS points at GitHub Pages. Instagram
    # fetches every carousel slide from site_url, so flipping it early does not
    # merely mis-link the site: it points the publisher at URLs that do not
    # serve the images, and a post cannot be unsent.
    site_url: str = Field(default="https://subvurs.github.io/equalnash")
    site_description: str = Field(
        default="A calendar of gatherings, rallies, workshops and mutual-aid events "
        "posted by Nashville community organizations."
    )
    # Named with the EN_ prefix like the other deployment settings so one
    # convention covers the whole .env; a mismatched name here silently
    # disabled deploys on the first deployed run.
    site_deploy_url: str = Field(
        default="", description="token-embedded git URL for the gh-pages branch"
    )

    # --- LLM (local-first router) -----------------------------------------
    llm_backend: str = Field(default="router")
    router_python: str = Field(default="~/subvurs_deploy/router/.venv/bin/python")
    router_cli_cwd: str = Field(default="~/subvurs_deploy")
    router_timeout_sec: int = Field(default=700)

    # --- Storage ----------------------------------------------------------
    data_dir: Path = Field(default=Path("./data"))

    # --- Posting cadence --------------------------------------------------
    # Twice a week. Saturday is by far the busiest day for these events, so
    # Thursday carries the weekend and Monday carries the week ahead.
    post_days: str = Field(default="mon,thu")
    # Event density is lumpy: on the December 2026 corpus the next 14 days
    # held 2 events while the week of MLK day held 11. A fixed window would
    # publish a near-empty post one week and bury 11 events the next, so the
    # window stretches until the post is worth reading.
    post_min_window_days: int = Field(default=7, description="Always include everything this near")
    post_max_window_days: int = Field(default=45, description="Never reach past this")
    # A carousel holds ten slides, the cover included. More events than that
    # do not compete for the slots: the day's set is split into as many
    # carousels as it needs, each covering a contiguous run of dates, and they
    # go out one after another. Every upcoming event in the window is in every
    # posting day's set, however often it has been shown before. A repeat cap
    # ran for the first two posts (Dec 21 and 24, 2026) and was dropped: it
    # made the two posts of one week carry mostly different events, and
    # nothing told a reader of one that the other existed.
    post_target_events: int = Field(default=9, description="Events per carousel, cover excluded")
    post_min_events: int = Field(default=2, description="Below this, skip the post entirely")

    # --- Publishing -------------------------------------------------------
    # Off by default, deliberately. The site can publish itself safely from
    # day one, but posting to Instagram and Facebook is outward-facing and
    # irreversible, and @equalnash is a new account with no posting history.
    # Flip to true in .env once a human has reviewed a dry-run caption.
    publish_enabled: bool = Field(default=False)
    # Facebook gets a text post with a link alongside the Instagram carousel.
    # Off when the Page is not the point; the Instagram post is unaffected.
    publish_facebook: bool = Field(default=True)

    # --- Stories ----------------------------------------------------------
    # Day-of reminders: one story per event happening today, rendered from
    # the same flyer or text slide the carousel uses, posted by the daily run
    # every morning. Stories vanish in 24 hours, so an event that was in
    # Monday's carousel is announced again on its day without wearing on the
    # feed. Off by default like everything outward-facing; its own approval
    # switch so it can be trusted to run unattended before the carousels are.
    stories_enabled: bool = Field(default=False)
    stories_require_approval: bool = Field(default=True)
    # An event that started this many hours before the run is not announced:
    # a 9am clinic is not "today" at 10:30. All-day events are always included.
    stories_grace_hours: int = Field(default=1)

    # --- Approval gate ----------------------------------------------------
    # On a posting day the run builds the post, emails it, and waits for a
    # reply that says APPROVE before anything is sent. The reply is read back
    # over IMAP from the same mailbox the mail goes out of, so approving is one
    # reply in the inbox and nothing else. Set this to false once the pipeline
    # has earned the right to post on its own, and the run posts directly.
    require_approval: bool = Field(default=True)
    imap_host: str = Field(default="imap.gmail.com")
    imap_port: int = Field(default=993)

    # --- Carousel images --------------------------------------------------
    # Organizations post designed flyers, not snapshots, and those flyers are
    # the real event image. Reusing one republishes someone else's artwork, so
    # it is a deliberate setting rather than an assumption. Credit is by
    # @mention in the caption and by tagging the account on the slide. Any
    # organization can opt out via allow_image_reuse in sources.py, and they
    # get a typographic slide built from the facts instead.
    reuse_source_images: bool = Field(default=True)
    # Submissions come from accounts nobody vetted, so their artwork is never
    # reused even when the setting above is on.
    reuse_submission_images: bool = Field(default=False)
    carousel_max_slides: int = Field(default=10)

    # --- Submissions ------------------------------------------------------
    # Organizations submit by posting publicly with one of these tags. Both
    # are registered because the handle is @equalnash while the project is
    # called Equal Nashville, and a submitter may reasonably type either.
    # Neither tag had ever been used on Instagram when this was set up, so
    # anything appearing under them is addressed to us.
    submission_hashtags: str = Field(default="equalnashville,equalnash")
    # Submitted events wait for a human. Events from the curated source list
    # do not: those accounts were vetted when they were added to sources.py.
    submission_requires_review: bool = Field(default=True)

    # --- Review notifications ---------------------------------------------
    smtp_host: str = Field(default="smtp.gmail.com")
    smtp_port: int = Field(default=465)
    smtp_email: str = Field(default="")
    smtp_app_password: str = Field(default="")
    review_notify_email: str = Field(default="")
    # Printed on every event page as the correction address. Empty means the
    # site points corrections at the Instagram account instead, which the
    # About page already names; set it only once an address is meant to be
    # public, because a mailto on a public site is public.
    contact_email: str = Field(default="")

    # --- Pipeline tuning --------------------------------------------------
    fetch_posts_per_account: int = Field(default=25)
    # Posts older than this are skipped without a model call. A post from four
    # months ago almost always announces an event that has already happened.
    # The tradeoff is real but small: an early announcement of a still-distant
    # event (a January march announced in October) would be missed on first
    # run. Daily fetching catches the reminder posts that invariably follow.
    extract_max_post_age_days: int = Field(default=90)
    event_horizon_days: int = Field(default=45, description="How far ahead to list events")
    token_warn_days: int = Field(default=14, description="Warn when data access expires within")

    @property
    def database_path(self) -> Path:
        return self.data_dir / "equalnash.db"

    @property
    def posting_days(self) -> set[int]:
        """Weekday numbers (Monday = 0) on which the social post goes out."""
        names = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
        return {names[d.strip().lower()[:3]] for d in self.post_days.split(",") if d.strip()}

    @property
    def base_path(self) -> str:
        """URL prefix the site is served under.

        GitHub Pages project sites live at /<repo>/, not at the root, so every
        internal link has to carry that prefix. Root-absolute hrefs looked
        right locally and 404'd on everything once deployed — including the
        stylesheet, which is why the live page rendered unstyled. Empty string
        for a custom domain at the root.
        """
        from urllib.parse import urlparse

        return urlparse(self.site_url).path.rstrip("/")

    @property
    def hashtags(self) -> list[str]:
        return [t.strip().lstrip("#") for t in self.submission_hashtags.split(",") if t.strip()]

    @property
    def approver_email(self) -> str:
        """Who may approve a post: the review address, else the mailbox itself."""
        return (self.review_notify_email or self.smtp_email).strip().lower()

    @property
    def has_smtp(self) -> bool:
        return bool(self.smtp_email and self.smtp_app_password)

    @property
    def has_meta(self) -> bool:
        return bool(self.meta_page_token and self.ig_user_id)


@lru_cache
def get_settings() -> Settings:
    return Settings()
