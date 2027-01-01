UPSTREAM_SERVICES_E82D203: tuple[str, ...] = (
    "adn",
    "amazon",
    "amazondefaultlang",
    "appletvplus",
    "arte",
    "bbciplayer",
    "britbox",
    "ctv",
    "canal+",
    "clarovideo",
    "crave",
    "crunchyroll",
    "dscpus",
    "discoveryplus",
    "disneyplus",
    "fandango",
    "fawesome",
    "fujitv",
    "hbomax",
    "hidive",
    "hulu",
    "hulujp",
    "itv",
    "kocowa",
    "m6",
    "mgm+",
    "my5",
    "meliplay",
    "molotov",
    "moviesanywhere",
    "mubi",
    "nfb",
    "paramountplus",
    "paramountplus4k",
    "peacock",
    "plex",
    "plutotv",
    "rakutentv",
    "skyshowtime",
    "stan",
    "tfo",
    "tubi",
    "tv5unis",
    "tenk",
    "toutv",
    "uplay",
    "universcine",
    "universalplus",
    "viki",
    "vix",
    "wowtv",
    "youtube",
    "iq",
    "itunes",
)


def detect_provider_from_tree(url: str) -> str:
    lowered = url.lower()
    if "crunchyroll.com" in lowered:
        return "crunchyroll"
    if "primevideo.com" in lowered or "amazon." in lowered:
        return "amazon"
    for service in UPSTREAM_SERVICES_E82D203:
        token = service.rstrip("+")
        if token and f"{token}." in lowered:
            return service
    return "upstream"


def audit_upstream_tree(source_dir: Path) -> dict[str, Any]:
    required_dirs = ("Tools", "assets", "binaries", "example_configs", "fuckdl", "scripts")
    present_dirs = [d for d in required_dirs if (source_dir / d).is_dir()]
    bat_count = len(list(source_dir.glob("*.bat"))) if source_dir.is_dir() else 0
    return {
        "exists": source_dir.is_dir(),
        "present_dirs": present_dirs,
        "missing_dirs": [d for d in required_dirs if d not in present_dirs],
        "bat_scripts_detected": bat_count,
        "linux_native_execution": False,
        "supported_service_catalog_count": len(UPSTREAM_SERVICES_E82D203),
    }
