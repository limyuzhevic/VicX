#!/usr/bin/env python3
"""Unit tests for Kaggle slug handling — fully mocked, no Kaggle quota used.

Kaggle derives the kernel slug from the title; the push response ref
(/code/<owner>/<slug>) is the source of truth for status/output/delete.
"""
import sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import kaggle_render as kr


def test_slugify_and_title():
    assert kr.slugify("Vicx Job 12 1797295950") == "vicx-job-12-1797295950"
    assert kr.slugify("  Santa hears you!! ") == "santa-hears-you"
    slug = "vicx-job-12-1797295950"
    assert kr.slugify(kr.title_for_slug(slug)) == slug


def test_parse_push_ref():
    # canonical shape
    assert kr.parse_push_ref(
        {"ref": "/code/testuser/vicx-job-1-123",
         "url": "https://www.kaggle.com/code/testuser/vicx-job-1-123"},
        "testuser", "intended") == ("testuser", "vicx-job-1-123")
    # url only, nested
    assert kr.parse_push_ref(
        {"kernel": {"url": "https://www.kaggle.com/code/other-owner/derived-slug"}},
        "testuser", "intended") == ("other-owner", "derived-slug")
    # bare owner/slug ref
    assert kr.parse_push_ref({"ref": "testuser/abc-def"},
                             "testuser", "intended") == ("testuser", "abc-def")
    # no ref -> fallback to intended
    assert kr.parse_push_ref({"versionNumber": 1},
                             "testuser", "intended") == ("testuser", "intended")
    assert kr.parse_push_ref({}, "testuser", "intended") == ("testuser", "intended")


def test_run_kernel_uses_assigned_slug():
    calls = {"push": [], "status": [], "download": [], "delete": [], "verify": []}
    orig = {k: getattr(kr, k) for k in
            ("username", "push", "status", "download_outputs", "delete", "verify_gone")}
    try:
        kr.username = lambda: "testuser"
        # Kaggle assigns a DIFFERENT slug than requested (title-derived)
        kr.push = lambda owner, slug, title, code, gpu=True, internet=True: (
            calls["push"].append((owner, slug, title)),
            {"ref": "/code/testuser/vicx-job-7-999-derived",
             "url": "https://www.kaggle.com/code/testuser/vicx-job-7-999-derived"})[1]
        kr.status = lambda owner, slug: (
            calls["status"].append((owner, slug)), {"status": "complete"})[1]
        kr.download_outputs = lambda owner, slug, dest, log=lambda m: None: (
            calls["download"].append((owner, slug)), [])[1]
        kr.delete = lambda owner, slug: calls["delete"].append((owner, slug)) or {}
        kr.verify_gone = lambda owner, slug: (
            calls["verify"].append((owner, slug)), True)[1]

        with tempfile.TemporaryDirectory() as td:
            res = kr.run_kernel("print(1)", "vicx-job-7-999",
                                "Some Title That Slugifies Differently",
                                Path(td), timeout_sec=60, poll_sec=0)
        assigned = ("testuser", "vicx-job-7-999-derived")
        assert res["slug"] == "vicx-job-7-999-derived", res
        assert res["ref"] == "testuser/vicx-job-7-999-derived", res
        assert calls["status"] == [assigned], calls
        assert calls["download"] == [assigned], calls
        assert calls["delete"] == [assigned], calls
        assert calls["verify"] == [assigned], calls
        assert res["deleted"] and res["delete_verified"], res
        # title was fixed so it slugifies to the intended unique slug
        pushed_title = calls["push"][0][2]
        assert kr.slugify(pushed_title) == "vicx-job-7-999", pushed_title
    finally:
        for k, v in orig.items():
            setattr(kr, k, v)


if __name__ == "__main__":
    test_slugify_and_title()
    test_parse_push_ref()
    test_run_kernel_uses_assigned_slug()
    print("KAGGLE SLUG TESTS PASSED")
