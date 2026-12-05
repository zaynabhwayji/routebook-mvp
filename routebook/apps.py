from django.apps import AppConfig


class RoutebookConfig(AppConfig):
    """Domain app: products, customers, vans, van days and the money/stock ledgers."""

    default_auto_field = "django.db.models.BigAutoField"
    name = "routebook"
