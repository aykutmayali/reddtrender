import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone

from karma_radar import (
    KARMA_TARGET_SUBREDDITS,
    KarmaRadarService,
)
from storage import TrendStore


def make_post(
    post_id,
    title,
    score,
    comments,
    subreddit="r/ChatGPT",
    selftext="",
    hours_old=2,
    over_18=False,
    stickied=False,
    link_flair_text="",
):
    created = datetime.now(timezone.utc) - timedelta(hours=hours_old)
    return {
        "id": post_id,
        "title": title,
        "subreddit": subreddit,
        "author": "tester",
        "score": score,
        "upvote_ratio": 0.9,
        "num_comments": comments,
        "url": f"https://reddit.com/r/test/comments/{post_id}",
        "created_utc": created.timestamp(),
        "selftext": selftext,
        "is_self": True,
        "link_flair_text": link_flair_text,
        "over_18": over_18,
        "spoiler": False,
        "stickied": stickied,
        "trend_category": "Test",
    }


class KarmaRadarScoringTest(unittest.TestCase):
    """Opportunity scoring logic."""

    def _build_service(self, tmpdir, posts_snap1, posts_snap2, subreddits=None):
        store = TrendStore(db_path=os.path.join(tmpdir, "karma.db"))
        store.create_snapshot(posts_snap1)
        snap2_id = store.create_snapshot(posts_snap2)
        target = subreddits or ["ChatGPT"]
        service = KarmaRadarService(store=store, target_subreddits=target)
        return service, snap2_id

    def test_fresh_post_scores_higher_than_old(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fresh = make_post("p1", "ChatGPT prompt tips", 80, 5, hours_old=2)
            old = make_post("p2", "ChatGPT prompt tricks", 80, 5, hours_old=30)
            service, snap_id = self._build_service(
                tmpdir, [fresh, old], [fresh, old]
            )
            report = service.find_comment_opportunities(snapshot_id=snap_id)
            opps = report["opportunities"]
            ids = [o["id"] for o in opps]
            self.assertIn("p1", ids)
            self.assertIn("p2", ids)
            fresh_opp = next(o for o in opps if o["id"] == "p1")
            old_opp = next(o for o in opps if o["id"] == "p2")
            self.assertGreater(fresh_opp["opportunity_score"], old_opp["opportunity_score"])

    def test_high_score_low_comments_beats_opposite(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            goldmine = make_post("g1", "ChatGPT new feature", 500, 3, hours_old=3)
            crowded = make_post("g2", "ChatGPT discussion thread", 500, 200, hours_old=3)
            service, snap_id = self._build_service(
                tmpdir, [goldmine, crowded], [goldmine, crowded]
            )
            report = service.find_comment_opportunities(snapshot_id=snap_id)
            opps = report["opportunities"]
            goldmine_opp = next(o for o in opps if o["id"] == "g1")
            crowded_opp = next(o for o in opps if o["id"] == "g2")
            self.assertGreater(goldmine_opp["opportunity_score"], crowded_opp["opportunity_score"])

    def test_relevance_boosts_expertise_topics(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            relevant = make_post(
                "r1", "Best LLM prompt engineering workflow", 100, 10,
                selftext="chatgpt claude api",
            )
            generic = make_post(
                "r2", "Random cooking recipe discussion", 100, 10,
                subreddit="r/ChatGPT",
            )
            service, snap_id = self._build_service(
                tmpdir, [relevant, generic], [relevant, generic]
            )
            report = service.find_comment_opportunities(snapshot_id=snap_id)
            opps = report["opportunities"]
            rel_opp = next(o for o in opps if o["id"] == "r1")
            gen_opp = next(o for o in opps if o["id"] == "r2")
            self.assertGreater(rel_opp["opportunity_score"], gen_opp["opportunity_score"])


class KarmaRadarFilteringTest(unittest.TestCase):
    """Posts that should be excluded from results."""

    def _run_opportunities(self, tmpdir, posts, subreddits=None):
        store = TrendStore(db_path=os.path.join(tmpdir, "filter.db"))
        store.create_snapshot(posts)
        snap_id = store.create_snapshot(posts)
        target = subreddits or ["ChatGPT", "programming"]
        service = KarmaRadarService(store=store, target_subreddits=target)
        return service.find_comment_opportunities(snapshot_id=snap_id)

    def test_nsfw_posts_excluded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            posts = [
                make_post("n1", "ChatGPT safe post", 100, 5),
                make_post("n2", "ChatGPT nsfw post", 100, 5, over_18=True),
            ]
            report = self._run_opportunities(tmpdir, posts)
            ids = [o["id"] for o in report["opportunities"]]
            self.assertIn("n1", ids)
            self.assertNotIn("n2", ids)

    def test_stickied_posts_excluded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            posts = [
                make_post("s1", "ChatGPT normal post", 100, 5),
                make_post("s2", "ChatGPT weekly megathread", 100, 5, stickied=True),
            ]
            report = self._run_opportunities(tmpdir, posts)
            ids = [o["id"] for o in report["opportunities"]]
            self.assertIn("s1", ids)
            self.assertNotIn("s2", ids)

    def test_removed_posts_excluded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            posts = [
                make_post("d1", "ChatGPT good discussion", 100, 5),
                make_post("d2", "[removed] ChatGPT old post", 100, 5),
            ]
            report = self._run_opportunities(tmpdir, posts)
            ids = [o["id"] for o in report["opportunities"]]
            self.assertIn("d1", ids)
            self.assertNotIn("d2", ids)

    def test_non_target_subreddits_excluded(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            posts = [
                make_post("t1", "ChatGPT prompt tip", 100, 5, subreddit="r/ChatGPT"),
                make_post("t2", "Random food post", 100, 5, subreddit="r/food"),
            ]
            report = self._run_opportunities(tmpdir, posts, subreddits=["ChatGPT"])
            ids = [o["id"] for o in report["opportunities"]]
            self.assertIn("t1", ids)
            self.assertNotIn("t2", ids)


class KarmaRadarCommentAnglesTest(unittest.TestCase):
    """Comment angle suggestion tests."""

    def setUp(self):
        self.service = KarmaRadarService.__new__(KarmaRadarService)

    def test_limitation_post_suggests_workaround(self):
        post = {"title": "ChatGPT can't handle long prompts", "selftext": "", "link_flair_text": ""}
        angles = self.service.suggest_comment_angles(post)
        self.assertTrue(len(angles) >= 1)
        self.assertTrue(any("workaround" in a.lower() or "çözüm" in a.lower() for a in angles))

    def test_comparison_post_suggests_experience(self):
        post = {"title": "ChatGPT vs Claude comparison", "selftext": "", "link_flair_text": ""}
        angles = self.service.suggest_comment_angles(post)
        self.assertTrue(any("karşılaştırma" in a.lower() or "deneyim" in a.lower() for a in angles))

    def test_help_post_suggests_practical_advice(self):
        post = {"title": "How to use the API effectively?", "selftext": "", "link_flair_text": ""}
        angles = self.service.suggest_comment_angles(post)
        self.assertTrue(any("öneri" in a.lower() or "pratik" in a.lower() for a in angles))

    def test_generic_post_gets_default_angle(self):
        post = {"title": "Interesting weather today", "selftext": "", "link_flair_text": ""}
        angles = self.service.suggest_comment_angles(post)
        self.assertTrue(len(angles) >= 1)

    def test_max_three_angles(self):
        post = {
            "title": "How to compare and find alternative tools for new workflow automation",
            "selftext": "looking for help with chrome extension setup",
            "link_flair_text": "",
        }
        angles = self.service.suggest_comment_angles(post)
        self.assertLessEqual(len(angles), 3)


class KarmaRadarAgeWindowTest(unittest.TestCase):
    """Verify the age scoring sweet spot at 1-6 hours."""

    def test_sweet_spot_1h_to_6h(self):
        scores = []
        for hours in [0.3, 1, 3, 6, 12, 24, 48]:
            score = KarmaRadarService._age_score(hours)
            scores.append((hours, score))

        hour_1_score = dict(scores)[1]
        hour_3_score = dict(scores)[3]
        hour_6_score = dict(scores)[6]
        hour_48_score = dict(scores)[48]

        self.assertGreaterEqual(hour_3_score, hour_6_score)
        self.assertGreater(hour_1_score, hour_48_score)
        self.assertGreater(hour_6_score, hour_48_score)


class KarmaRadarSubredditConfigTest(unittest.TestCase):
    """Verify the target subreddit configuration."""

    def test_all_groups_present(self):
        self.assertIn("ai_llm", KARMA_TARGET_SUBREDDITS)
        self.assertIn("dev_tools", KARMA_TARGET_SUBREDDITS)
        self.assertIn("productivity", KARMA_TARGET_SUBREDDITS)

    def test_flat_list_contains_all(self):
        flat = KarmaRadarService._flat_subreddits()
        for group in KARMA_TARGET_SUBREDDITS.values():
            for sub in group:
                self.assertIn(sub, flat)

    def test_custom_subreddits_override(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TrendStore(db_path=os.path.join(tmpdir, "custom.db"))
            post = make_post("c1", "Python asyncio tips", 100, 5, subreddit="r/Python")
            store.create_snapshot([post])
            snap_id = store.create_snapshot([post])

            service = KarmaRadarService(store=store, target_subreddits=["Python"])
            report = service.find_comment_opportunities(snapshot_id=snap_id)
            ids = [o["id"] for o in report["opportunities"]]
            self.assertIn("c1", ids)


if __name__ == "__main__":
    unittest.main()
