from app.indexers.flaresolverr import decide_flaresolverr_route, detect_cloudflare


def test_detects_cloudflare_403_with_cf_ray():
    assert detect_cloudflare(403, {"CF-RAY": "abc", "server": "cloudflare"}, "blocked")
    assert detect_cloudflare(503, {}, "Just a moment... challenge-platform")
    assert not detect_cloudflare(403, {"server": "nginx"}, "forbidden")
    assert not detect_cloudflare(200, {"server": "cloudflare"}, "ok")
    assert not detect_cloudflare(503, {}, "service unavailable")


def test_indexer_switch_forces_flaresolverr():
    decision = decide_flaresolverr_route(
        use_flaresolverr=True,
        cloudflare_fallback=True,
        flaresolverr_url="http://127.0.0.1:8191/v1",
    )
    assert decision.use_flaresolverr
    assert decision.reason == "indexer_switch"


def test_cloudflare_fallback_after_direct_challenge():
    decision = decide_flaresolverr_route(
        use_flaresolverr=False,
        cloudflare_fallback=True,
        flaresolverr_url="http://127.0.0.1:8191/v1",
        direct_status=403,
        headers={"server": "cloudflare", "cf-ray": "xyz"},
        body="Attention Required! | Cloudflare",
    )
    assert decision.use_flaresolverr
    assert decision.reason == "cloudflare_fallback"
    assert decision.cloudflare_detected


def test_no_fallback_without_cloudflare_signature():
    decision = decide_flaresolverr_route(
        use_flaresolverr=False,
        cloudflare_fallback=True,
        flaresolverr_url="http://127.0.0.1:8191/v1",
        direct_status=403,
        headers={"server": "nginx"},
        body="forbidden",
    )
    assert not decision.use_flaresolverr
    assert decision.reason == "http_error_without_cloudflare"


def test_no_fallback_when_disabled_or_url_missing():
    disabled = decide_flaresolverr_route(
        use_flaresolverr=False,
        cloudflare_fallback=False,
        flaresolverr_url="http://127.0.0.1:8191/v1",
        direct_status=503,
        headers={"cf-ray": "1"},
        body="Just a moment",
    )
    assert not disabled.use_flaresolverr
    assert disabled.reason == "cloudflare_fallback_disabled"

    missing = decide_flaresolverr_route(
        use_flaresolverr=False,
        cloudflare_fallback=True,
        flaresolverr_url="",
        direct_status=503,
        body="cloudflare challenge",
        headers={},
    )
    assert not missing.use_flaresolverr
    assert missing.reason == "flaresolverr_url_missing"


def test_direct_success_stays_direct():
    decision = decide_flaresolverr_route(
        use_flaresolverr=False,
        cloudflare_fallback=True,
        flaresolverr_url="http://127.0.0.1:8191/v1",
        direct_status=200,
        headers={},
        body="<rss></rss>",
    )
    assert not decision.use_flaresolverr
    assert decision.reason == "direct"
