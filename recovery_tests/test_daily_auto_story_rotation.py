"""Daily Auto Story: off by default, and the archive pick must rotate daily."""
from datetime import datetime, timezone

import webhook


def _posts(count=5):
    return [
        {
            "id": f"post-{index}",
            "media_type": "IMAGE",
            "media_url": f"https://example.test/{index}.jpg",
            "timestamp": "2026-11-20T10:00:00+00:00",
        }
        for index in range(count)
    ]


def test_daily_auto_story_is_off_by_default():
    assert webhook.AUTO_STORY_DAILY_ENABLED is False


def test_archive_pick_rotates_across_days_without_history():
    posts = _posts(5)
    day_one = datetime(2026, 12, 1, 19, 0, tzinfo=timezone.utc)
    day_two = datetime(2026, 12, 2, 19, 0, tzinfo=timezone.utc)
    first = webhook.choose_daily_archive_post(posts, [], now=day_one)
    second = webhook.choose_daily_archive_post(posts, [], now=day_two)
    assert first is not None and second is not None
    assert first["id"] != second["id"]


def test_recently_used_posts_are_still_excluded():
    posts = _posts(5)
    now = datetime(2026, 12, 1, 19, 0, tzinfo=timezone.utc)
    picked = webhook.choose_daily_archive_post(posts, [], now=now)
    stories = [
        {
            "source_type": "daily_archive",
            "source_media_id": picked["id"],
            "created_at": "2026-12-01T19:00:00+00:00",
        }
    ]
    again = webhook.choose_daily_archive_post(posts, stories, now=now)
    assert again is not None
    assert again["id"] != picked["id"]


def test_single_eligible_post_still_picks_it():
    posts = _posts(1)
    now = datetime(2026, 12, 1, 19, 0, tzinfo=timezone.utc)
    assert webhook.choose_daily_archive_post(posts, [], now=now)["id"] == "post-0"
