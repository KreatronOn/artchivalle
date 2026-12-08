from archive_common import extract_flatpak_firefox_cookies, BASE_DIR, COOKIE_CARELESS_PATH, COOKIE_CAREFULL_PATH

TARGET_DOMAINS = [".youtube.com", ".tiktok.com", ".google.com"]

extract_flatpak_firefox_cookies(
        TARGET_DOMAINS,
        "pdga9rw3.default-release",         # folder name of the personal profile
        "ddwk185t.careless",                # folder name of the second account's profile
        COOKIE_CAREFULL_PATH,
        COOKIE_CARELESS_PATH,
    )