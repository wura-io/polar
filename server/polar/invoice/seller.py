from polar.models import Organization


def seller_details(organization: Organization) -> str:
    notice = "Commercial record only. Not a tax invoice."
    if organization.email:
        return f"{organization.email}\n{notice}"
    return notice
