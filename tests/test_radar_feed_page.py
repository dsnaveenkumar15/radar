
from tests.test_radar_site import client, cluster, digest, publish_digests, settings  # noqa: F401


def test_sources_explains_the_feed_and_shows_its_address(settings):
    publish_digests(settings.data_root, digest("2026-10-02", [cluster("c1", "breaking")]))
    html = client(settings).get("/sources").text
    assert 'id="subscribe"' in html and 'id="feed-url"' in html and "radar.localhost/feed.xml" in html
    assert 'data-copy="feed-url"' in html and "breaking" in html and 'href="/feed.xml"' in html
    assert '<script src="/static/radar-feed.js' in html


def test_the_old_feed_page_address_goes_to_the_subscribe_box(settings):
    r = client(settings).get("/feed", follow_redirects=False)
    assert r.status_code == 301 and r.headers["location"] == "/sources#subscribe"


def test_nav_has_no_rss_entry_and_the_xml_stays_for_readers(settings):
    publish_digests(settings.data_root, digest("2026-10-02", [cluster("c1", "breaking")]))
    c = client(settings)
    html = c.get("/archive").text
    assert ">RSS</a>" not in html
    assert 'rel="alternate" type="application/rss+xml"' in html and 'href="/feed.xml"' in html
    xml = c.get("/feed.xml")
    assert xml.headers["content-type"].startswith("application/rss+xml") and "<rss version=\"2.0\">" in xml.text
