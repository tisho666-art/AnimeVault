from app.scheduler.rules import SeriesRules, evaluate_release, matches_rules, parse_word_list


def test_parse_word_list_json_and_csv():
    assert parse_word_list('["SubsPlease", "Erai-raws"]') == ["SubsPlease", "Erai-raws"]
    assert parse_word_list("SubsPlease, Judas") == ["SubsPlease", "Judas"]
    assert parse_word_list("") == []


def test_preferred_resolution_rejects_other_quality():
    rules = SeriesRules(preferred_resolution="1080p")
    assert matches_rules("[SubsPlease] Frieren - 01 (1080p).mkv", rules)
    decision = evaluate_release("[SubsPlease] Frieren - 01 (720p).mkv", rules)
    assert not decision.accepted
    assert any("resolución" in reason for reason in decision.reasons)


def test_allowed_and_blocked_groups():
    allowed = SeriesRules(allowed_groups=["SubsPlease"])
    assert matches_rules("[SubsPlease] Frieren - 01 (1080p).mkv", allowed)
    assert not matches_rules("[Erai-raws] Frieren - 01 (1080p).mkv", allowed)

    blocked = SeriesRules(blocked_groups=["Erai-raws"])
    assert matches_rules("[SubsPlease] Frieren - 01 (1080p).mkv", blocked)
    decision = evaluate_release("[Erai-raws] Frieren - 01 (1080p).mkv", blocked)
    assert not decision.accepted
    assert any("bloqueado" in reason for reason in decision.reasons)


def test_required_and_excluded_words():
    rules = SeriesRules(required_words=["1080p", "Multiple Subtitle"], excluded_words=["Batch", "RAW"])
    ok = "[Group] Show - 03 (1080p) Multiple Subtitle.mkv"
    assert matches_rules(ok, rules)
    missing = evaluate_release("[Group] Show - 03 (1080p).mkv", rules)
    assert not missing.accepted
    excluded = evaluate_release("[Group] Show Batch (1080p) Multiple Subtitle.mkv", rules)
    assert not excluded.accepted


def test_preferred_audio_subs():
    rules = SeriesRules(preferred_audio_subs="ESP")
    assert matches_rules("[Group] Show - 01 (1080p) [ESP].mkv", rules)
    assert not matches_rules("[Group] Show - 01 (1080p) [ENG].mkv", rules)
