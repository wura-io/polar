import contextlib
from collections.abc import Generator

from fastapi import Request
from tagflow import tag, text

from polar.models import Organization

from ....components import button, card


class OverviewSection:
    def __init__(self, organization: Organization) -> None:
        self.org = organization

    @contextlib.contextmanager
    def render(self, request: Request) -> Generator[None]:
        """Org profile: website, details, social links."""
        with card(bordered=True):
            with tag.div(classes="flex items-center justify-between mb-4"):
                with tag.h2(classes="text-lg font-bold"):
                    text("Organization Profile")
                with button(
                    variant="secondary",
                    size="sm",
                    ghost=True,
                    hx_get=str(
                        request.url_for(
                            "organizations:edit_details",
                            organization_id=self.org.id,
                        )
                    ),
                    hx_target="#modal",
                ):
                    text("Edit")

            has_content = False

            # Website
            if self.org.website:
                has_content = True
                with tag.div(classes="mb-4"):
                    with tag.div(classes="text-sm font-semibold mb-2"):
                        text("Website")
                    with tag.div(classes="text-sm text-base-content/80"):
                        with tag.a(
                            href=str(self.org.website),
                            target="_blank",
                            rel="noopener noreferrer",
                            classes="link link-primary",
                        ):
                            text(str(self.org.website))

            # Details: about, product description, intended use
            if hasattr(self.org, "details") and self.org.details:
                details = self.org.details

                if details.get("about"):
                    has_content = True
                    with tag.div(classes="mb-4"):
                        with tag.div(classes="text-sm font-semibold mb-2"):
                            text("About")
                        with tag.div(
                            classes="text-sm text-base-content/80 whitespace-pre-wrap"
                        ):
                            text(details["about"])

                if details.get("product_description"):
                    has_content = True
                    with tag.div(classes="mb-4"):
                        with tag.div(classes="text-sm font-semibold mb-2"):
                            text("Product Description")
                        with tag.div(
                            classes="text-sm text-base-content/80 whitespace-pre-wrap"
                        ):
                            text(details["product_description"])

                if details.get("intended_use"):
                    has_content = True
                    with tag.div(classes="mb-4"):
                        with tag.div(classes="text-sm font-semibold mb-2"):
                            text("Intended Use")
                        with tag.div(
                            classes="text-sm text-base-content/80 whitespace-pre-wrap"
                        ):
                            text(details["intended_use"])

            if not has_content:
                with tag.p(classes="text-sm text-base-content/60"):
                    text("No profile information available.")

            yield
