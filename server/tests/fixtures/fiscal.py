from uuid import UUID

from polar.fiscal.schemas import FiscalConfiguration


def fiscal_configuration(product_id: UUID) -> FiscalConfiguration:
    return FiscalConfiguration.model_validate(
        {
            "enabled": True,
            "environment": "simulation",
            "series": 15,
            "first_number": 98,
            "starts_on": "2026-01-01",
            "products": {str(product_id): None},
            "issuer": {
                "size": "ME",
                "name": "Prestadora ficticia",
                "tax_id": "12.ABC.345/01DE-35",
                "municipality": "3550308",
                "postal_code": "01001000",
                "street": "Rua Teste",
                "number": "5",
                "neighborhood": "Centro",
            },
            "default_profile": {
                "description": "Servico de teste",
                "national_code": "010701",
                "municipality": "3550308",
                "service": "continuous",
                "iss_withheld": False,
                "simples_rate_bps": 600,
            },
        }
    )
