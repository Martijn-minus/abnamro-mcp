from urllib.parse import urlsplit


def bank_host(url: str) -> str | None:
    try:
        parts = urlsplit(url.removeprefix("blob:"))
        host = parts.hostname or ""
        if (
            parts.scheme == "https"
            and parts.username is None
            and parts.password is None
            and parts.port in {443, None}
            and (host == "abnamro.nl" or host.endswith(".abnamro.nl"))
        ):
            return host
    except ValueError:
        pass
    return None
