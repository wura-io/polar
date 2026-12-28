"""Organization detail view with horizontal tabs and sidebar."""

import contextlib
from collections.abc import Generator, Sequence
from datetime import UTC, datetime
from uuid import UUID

from fastapi import Request
from tagflow import tag, text

from polar.models import BackofficeNote, Organization, User

from ...components import (
    Tab,
    button,
    card,
    status_badge,
    tab_nav,
)
from ...components._clipboard_button import clipboard_button
from ...components._icon import icon
from ...notes.views import render_notes


class OrganizationDetailView:
    """Render the organization detail view with horizontal section tabs."""

    def __init__(
        self,
        organization: Organization,
        owner_email: str | None = None,
        impersonate_user: User | None = None,
        has_open_case: bool = False,
        notes: Sequence[BackofficeNote] = (),
        viewer_id: UUID | None = None,
    ):
        self.org = organization
        self.owner_email = owner_email
        self.impersonate_user = impersonate_user
        self.has_open_case = has_open_case
        self.notes = notes
        self.viewer_id = viewer_id

    @contextlib.contextmanager
    def section_tabs(
        self, request: Request, current_section: str = "overview"
    ) -> Generator[None]:
        """Render horizontal section navigation tabs."""
        tabs = [
            Tab(
                "Overview",
                str(
                    request.url_for("organizations:detail", organization_id=self.org.id)
                )
                + "?section=overview",
                active=current_section == "overview",
            ),
            Tab(
                "Team",
                str(
                    request.url_for("organizations:detail", organization_id=self.org.id)
                )
                + "?section=team",
                active=current_section == "team",
            ),
            Tab(
                "Files",
                str(
                    request.url_for("organizations:detail", organization_id=self.org.id)
                )
                + "?section=files",
                active=current_section == "files",
            ),
            Tab(
                "Support Cases",
                str(
                    request.url_for("organizations:detail", organization_id=self.org.id)
                )
                + "?section=support_case",
                active=current_section == "support_case",
                dot=self.has_open_case,
                badge_variant="warning",
            ),
            Tab(
                "Settings",
                str(
                    request.url_for("organizations:detail", organization_id=self.org.id)
                )
                + "?section=settings",
                active=current_section == "settings",
            ),
        ]

        with tab_nav(tabs):
            pass
        yield

    @contextlib.contextmanager
    def right_sidebar(self, request: Request) -> Generator[None]:
        """Render right sidebar with contextual actions and metadata."""
        with tag.aside(classes="w-full lg:w-[23rem]"):
            # Actions card
            with card(bordered=True, classes="mb-4"):
                with tag.h3(classes="font-bold text-sm mb-3"):
                    text("Actions")

                with tag.div(
                    classes="flex flex-wrap gap-2 [&_.btn]:w-full [&_.btn]:px-2 [&_.btn]:gap-1"
                ):
                    if self.impersonate_user:
                        with tag.form(
                            classes="flex-auto",
                            hx_post=str(
                                request.url_for("backoffice:start_impersonation")
                            ),
                            hx_swap="none",
                            hx_confirm=f"Impersonate {self.impersonate_user.email}?",
                        ):
                            with tag.input(
                                type="hidden",
                                name="user_id",
                                value=str(self.impersonate_user.id),
                            ):
                                pass
                            with tag.input(
                                type="hidden",
                                name="organization_id",
                                value=str(self.org.id),
                            ):
                                pass
                            with button(
                                size="sm",
                                outline=True,
                                type="submit",
                                title=f"Impersonate {self.impersonate_user.email}",
                            ):
                                icon("hat-glasses")
                                text("Impersonate")

                    with tag.div(classes="flex-auto"):
                        with button(
                            variant="error",
                            size="sm",
                            outline=True,
                            hx_get=str(
                                request.url_for(
                                    "organizations:block_dialog",
                                    organization_id=self.org.id,
                                )
                            ),
                            hx_target="#modal",
                        ):
                            icon("ban")
                            text("Block Organization")

            # Metadata card
            with card(bordered=True, classes="mb-4"):
                with tag.h3(classes="font-bold text-sm mb-3"):
                    text("Metadata")

                with tag.dl(classes="space-y-3 text-sm"):
                    # Slug (copyable)
                    if self.org.slug:
                        with tag.div():
                            with tag.dt(classes="text-xs text-base-content/60 mb-1"):
                                text("Slug")
                            with tag.dd(classes="flex items-center gap-2"):
                                with tag.code(
                                    classes="font-mono text-xs bg-base-200 px-2 py-1 rounded flex-1 min-w-0 truncate",
                                    title=self.org.slug,
                                ):
                                    text(self.org.slug)
                                with clipboard_button(self.org.slug):
                                    pass

                    # Previous slugs
                    if self.org.slug_history:
                        with tag.div():
                            with tag.dt(classes="text-xs text-base-content/60 mb-1"):
                                text("Previous Slugs")
                            with tag.dd(classes="space-y-1"):
                                for entry in self.org.slug_history:
                                    with tag.div(classes="flex items-center gap-2"):
                                        with tag.code(
                                            classes="font-mono text-xs bg-base-200 px-2 py-1 rounded"
                                        ):
                                            text(entry.get("slug", ""))
                                        deleted_at_raw = entry.get("deleted_at")
                                        if deleted_at_raw:
                                            deleted_at_dt = datetime.fromisoformat(
                                                deleted_at_raw
                                            )
                                            days_ago = (
                                                datetime.now(UTC) - deleted_at_dt
                                            ).days
                                            tooltip = deleted_at_dt.strftime(
                                                "Deleted on %Y-%m-%d %H:%M:%S UTC"
                                            )
                                            with tag.span(
                                                classes="text-xs text-base-content/60",
                                                title=tooltip,
                                            ):
                                                text(f"deleted {days_ago}d ago")
                                        if (
                                            "changed_at" in entry
                                            and "released_at" not in entry
                                        ):
                                            with tag.form(
                                                hx_post=str(
                                                    request.url_for(
                                                        "organizations:release_slug",
                                                        organization_id=self.org.id,
                                                    )
                                                ),
                                                hx_confirm=f"Release {entry['slug']} so another organization can take it?",
                                            ):
                                                with tag.input(
                                                    type="hidden",
                                                    name="slug",
                                                    value=entry["slug"],
                                                ):
                                                    pass
                                                with button(
                                                    size="xs",
                                                    outline=True,
                                                    type="submit",
                                                ):
                                                    text("Release")

                    # ID (copyable)
                    with tag.div():
                        with tag.dt(classes="text-xs text-base-content/60 mb-1"):
                            text("Organization ID")
                        with tag.dd(classes="flex items-center gap-2"):
                            with tag.code(
                                classes="font-mono text-xs bg-base-200 px-2 py-1 rounded flex-1 min-w-0 truncate",
                                title=str(self.org.id),
                            ):
                                text(str(self.org.id))
                            with clipboard_button(str(self.org.id)):
                                pass

                    # Contact email (copyable)
                    with tag.div():
                        with tag.dt(classes="text-xs text-base-content/60 mb-1"):
                            text("Contact Email")
                        with tag.dd(classes="flex items-center gap-2"):
                            with tag.code(
                                classes="font-mono text-xs bg-base-200 px-2 py-1 rounded flex-1 min-w-0 truncate",
                                title=self.org.email or "",
                            ):
                                text(self.org.email or "Not set")
                            if self.org.email:
                                with clipboard_button(self.org.email):
                                    pass

                    if self.org.has_hosted_portal:
                        with tag.div():
                            with tag.dt(classes="text-xs text-base-content/60 mb-1"):
                                text("Customer Portal")
                            with tag.dd(classes="flex items-center gap-2"):
                                with tag.code(
                                    classes="font-mono text-xs bg-base-200 px-2 py-1 rounded flex-1 min-w-0 truncate",
                                    title=self.org.hosted_portal_url,
                                ):
                                    with tag.a(
                                        href=self.org.hosted_portal_url,
                                        classes="link",
                                        target="_blank",
                                        rel="noopener noreferrer",
                                    ):
                                        text(self.org.hosted_portal_url)
                                with clipboard_button(self.org.hosted_portal_url):
                                    pass

            # Internal Notes
            with card(bordered=True, classes="mb-4"):
                with tag.h3(classes="font-bold text-sm mb-3"):
                    text("Internal Notes")
                render_notes(
                    self.notes,
                    self.org.internal_notes,
                    earlier_label="Earlier notes and system log",
                    edit_url=lambda note: (
                        str(
                            request.url_for(
                                "organizations:edit_note",
                                organization_id=self.org.id,
                                note_id=note.id,
                            )
                        )
                        if self.viewer_id and note.author_id == self.viewer_id
                        else None
                    ),
                )
                with tag.div(classes="mt-3 pt-3 border-t border-base-300"):
                    with button(
                        variant="secondary",
                        size="sm",
                        outline=True,
                        hx_get=str(
                            request.url_for(
                                "organizations:add_note", organization_id=self.org.id
                            )
                        ),
                        hx_target="#modal",
                    ):
                        text("Add Note")

            yield

    @contextlib.contextmanager
    def main_content(
        self, request: Request, section: str = "overview"
    ) -> Generator[None]:
        """Render main content area (delegated to section components)."""
        with tag.main(classes="flex-1 min-w-0"):
            # Section content will be rendered by specific section components
            yield

    def _render_facts(self) -> None:
        now = datetime.now(UTC)
        facts = [("calendar", f"Created {(now - self.org.created_at).days}d ago")]
        if self.org.status_updated_at:
            days = (now - self.org.status_updated_at).days
            facts.append(("clock", f"In status for {days}d"))
        for icon_name, fact in facts:
            with tag.span(classes="flex items-center gap-1.5"):
                icon(icon_name)
                text(fact)

    @contextlib.contextmanager
    def render(self, request: Request, section: str = "overview") -> Generator[None]:
        """Render the complete detail view with top tabs."""

        # Header
        with tag.div():
            with tag.div(classes="flex flex-wrap items-center justify-between gap-4"):
                with tag.div(classes="flex items-center gap-3 min-w-0 flex-1"):
                    with tag.h1(
                        classes="text-3xl font-bold truncate",
                        title=self.org.display_name,
                    ):
                        text(self.org.display_name)
                    with tag.div(classes="flex-shrink-0"):
                        with status_badge(self.org.status):
                            pass

            with tag.div(
                classes="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm "
                "text-base-content/60"
            ):
                self._render_facts()

        # Section tabs (scrollable on mobile)
        with tag.div(classes="overflow-x-auto"):
            with self.section_tabs(request, section):
                pass

        # Two-column layout: main content + right sidebar (stacks on mobile)
        with tag.div(classes="flex flex-col lg:flex-row gap-6"):
            # Main content (will be filled by section components)
            with self.main_content(request, section):
                yield

            # Right sidebar
            with self.right_sidebar(request):
                pass


__all__ = ["OrganizationDetailView"]
