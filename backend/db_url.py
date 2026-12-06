"""Small compatibility helpers for deployment-provided database URLs."""


def normalize_database_url(value: str) -> str:
    """Use the installed PyMySQL driver for MySQL URLs with SQLAlchemy's shorthand."""
    url = value.strip()
    if url.startswith("mysql://"):
        return "mysql+pymysql://" + url[len("mysql://"):]
    return url
