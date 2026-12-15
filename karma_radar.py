"""
Karma Growth Radar for finding optimal commenting opportunities on Reddit.

The service reuses TrendStore and TrendRadarService infrastructure to score
posts where a timely, knowledgeable comment is most likely to earn karma.
All scoring is deterministic and local — no AI API calls or auto-posting.
"""

import re
from datetime import datetime, timezone

from storage import TrendStore
from trend_radar import TrendRadarService


KARMA_TARGET_SUBREDDITS = {
    "ai_llm": [
        "ChatGPT",
        "artificial",
        "LocalLLaMA",
        "ClaudeAI",
        "OpenAI",
        "MachineLearning",
    ],
    "dev_tools": [
        "programming",
        "webdev",
        "chrome_extensions",
        "javascript",
        "Python",
    ],
    "productivity": [
        "productivity",
        "SideProject",
        "indiehackers",
    ],
}

EXPERTISE_KEYWORDS = {
    "ai_tools": [
        "chatgpt", "claude", "openai", "gpt", "llm", "prompt",
        "ai tool", "copilot", "gemini", "anthropic", "model",
        "fine-tune", "fine tune", "rag", "embedding", "token",
        "hallucination", "context window",
    ],
    "dev_workflow": [
        "api", "sdk", "framework", "library", "debug",
        "deploy", "ci/cd", "docker", "git", "vscode",
        "terminal", "cli", "automation", "script", "refactor",
    ],
    "chrome_extensions": [
        "chrome extension", "browser extension", "manifest",
        "content script", "popup", "background script",
        "web store", "addon", "add-on", "firefox extension",
    ],
    "productivity": [
        "productivity", "workflow", "tool", "app", "notion",
        "obsidian", "automation", "template", "system",
        "time management", "side project", "indie",
    ],
    "python": [
        "python", "pip", "django", "flask", "fastapi",
        "pandas", "numpy", "async", "decorator", "typing",
    ],
}

COMMENT_ANGLE_RULES = [
    {
        "keywords": ["limitation", "can't", "doesn't", "broken", "bug", "issue", "problem", "frustrat"],
        "angle": "Çözüm veya workaround deneyimini paylaş",
    },
    {
        "keywords": ["vs", "versus", "comparison", "compare", "better", "alternative", "switch"],
        "angle": "Kişisel karşılaştırma deneyimini paylaş",
    },
    {
        "keywords": ["how to", "how do", "help", "advice", "recommend", "suggestion", "looking for"],
        "angle": "Adım adım pratik öneri sun",
    },
    {
        "keywords": ["launch", "release", "new", "announce", "update", "version"],
        "angle": "İlk deneyim veya ilk izlenim paylaş",
    },
    {
        "keywords": ["workflow", "productivity", "setup", "tool", "stack", "automation"],
        "angle": "Kendi workflow/setup yaklaşımını anlat",
    },
    {
        "keywords": ["prompt", "chatgpt", "claude", "gpt", "llm", "ai tool"],
        "angle": "Etkili kullanım ipucu veya prompt tekniği paylaş",
    },
    {
        "keywords": ["extension", "chrome", "browser", "addon", "plugin"],
        "angle": "Geliştirici perspektifinden teknik bilgi ekle",
    },
    {
        "keywords": ["beginner", "started", "learn", "tutorial", "newbie", "first"],
        "angle": "Öğrenme yolculuğundan somut kaynak öner",
    },
    {
        "keywords": ["open source", "github", "repo", "contribute", "free"],
        "angle": "Projeye katkı veya kullanım deneyimini paylaş",
    },
]

DEFAULT_ANGLE = "Konuyla ilgili kısa, özgün deneyim veya bilgi paylaş"


class KarmaRadarService:
    """Scores Reddit posts for comment-karma opportunity value."""

    def __init__(self, store=None, client=None, target_subreddits=None):
        self.store = store or TrendStore()
        self.client = client
        self.target_subreddits = target_subreddits or self._flat_subreddits()

    def find_comment_opportunities(self, snapshot_id=None, top_n=20):
        """Return ranked comment opportunities from stored snapshot data.

        If *snapshot_id* is ``None`` the latest snapshot is used.  When a
        ``client`` was provided at construction time and no snapshot exists yet,
        a fresh snapshot is collected automatically targeting the karma
        subreddits.
        """
        snapshot = self.store.get_snapshot(snapshot_id)

        if snapshot is None and self.client is not None:
            snapshot = self._collect_karma_snapshot()
        if snapshot is None:
            raise ValueError(
                "Karma Radar icin snapshot yok. Once --karma-snapshot calistirin."
            )

        radar = TrendRadarService(store=self.store).build_radar(
            snapshot["id"],
            top_n=9999,
        )
        ranked_posts = radar["top_posts"]

        target_lower = {s.lower() for s in self.target_subreddits}
        candidates = []
        for post in ranked_posts:
            subreddit_name = self._normalize_subreddit(post.get("subreddit", ""))
            if subreddit_name.lower() not in target_lower:
                continue
            if self._is_excluded(post):
                continue
            opportunity = self._score_opportunity(post, radar.get("previous_snapshot"))
            candidates.append(opportunity)

        candidates.sort(
            key=lambda item: (
                item["opportunity_score"],
                item["momentum_score"],
                item["score"],
            ),
            reverse=True,
        )

        return {
            "snapshot": snapshot,
            "previous_snapshot": radar.get("previous_snapshot"),
            "opportunities": candidates[:top_n],
        }

    def suggest_comment_angles(self, post):
        """Return 2-3 brief comment-angle suggestions for *post*."""
        text = " ".join([
            str(post.get("title", "")),
            str(post.get("selftext", "")),
            str(post.get("link_flair_text", "")),
        ]).lower()

        angles = []
        for rule in COMMENT_ANGLE_RULES:
            if any(kw in text for kw in rule["keywords"]):
                angles.append(rule["angle"])
            if len(angles) >= 3:
                break

        if not angles:
            angles.append(DEFAULT_ANGLE)

        return angles

    def _collect_karma_snapshot(self):
        """Collect a fresh snapshot targeting karma-growth subreddits."""
        service = TrendRadarService(client=self.client, store=self.store)
        result = service.collect_snapshot(
            subreddits=self.target_subreddits,
            label="karma-radar",
        )
        return result["snapshot"]

    def _score_opportunity(self, post, previous_snapshot):
        """Compute an opportunity score for a single post."""
        age_hours = self._post_age_hours(post)
        age_score = self._age_score(age_hours)
        ratio_score = self._comment_ratio_score(post)
        momentum_score = float(post.get("momentum_score") or 0)
        momentum_component = min(30, momentum_score / 20)
        relevance_score = self._relevance_score(post)

        opportunity_score = round(
            age_score + ratio_score + momentum_component + relevance_score, 2
        )

        reasons = self._build_reasons(
            age_hours, age_score, ratio_score, momentum_component, relevance_score, post
        )
        angles = self.suggest_comment_angles(post)

        return {
            "id": post.get("id", ""),
            "title": post.get("title", ""),
            "subreddit": post.get("subreddit", ""),
            "url": post.get("url", ""),
            "created_utc": post.get("created_utc"),
            "age_hours": round(age_hours, 1),
            "score": int(post.get("score") or 0),
            "num_comments": int(post.get("num_comments") or 0),
            "momentum_score": round(momentum_score, 2),
            "opportunity_score": opportunity_score,
            "reasoning": "; ".join(reasons),
            "suggested_angles": angles,
        }

    @staticmethod
    def _age_score(age_hours):
        """Posts 1-6 hours old get maximum age bonus; older posts decay."""
        if age_hours < 0.5:
            return 8
        if age_hours <= 1:
            return 18
        if age_hours <= 3:
            return 25
        if age_hours <= 6:
            return 20
        if age_hours <= 12:
            return 10
        if age_hours <= 24:
            return 4
        return 1

    @staticmethod
    def _comment_ratio_score(post):
        """High score with few comments = golden opportunity."""
        score = max(int(post.get("score") or 0), 1)
        comments = max(int(post.get("num_comments") or 0), 0)
        if comments == 0:
            return min(25, score / 4)
        ratio = score / comments
        if ratio >= 20:
            return 25
        if ratio >= 10:
            return 20
        if ratio >= 5:
            return 14
        if ratio >= 2:
            return 8
        return 3

    @classmethod
    def _relevance_score(cls, post):
        """Score topical relevance to user expertise areas."""
        text = " ".join([
            str(post.get("title", "")),
            str(post.get("selftext", "")),
            str(post.get("subreddit", "")),
            str(post.get("link_flair_text", "")),
        ]).lower()

        matched_areas = 0
        for _area, keywords in EXPERTISE_KEYWORDS.items():
            if any(cls._text_contains(text, kw) for kw in keywords):
                matched_areas += 1

        if matched_areas >= 3:
            return 20
        if matched_areas == 2:
            return 15
        if matched_areas == 1:
            return 10
        return 2

    @staticmethod
    def _text_contains(text, keyword):
        if len(keyword) <= 3 and keyword.replace("-", "").isalnum():
            return re.search(rf"\b{re.escape(keyword)}\b", text) is not None
        return keyword in text

    @staticmethod
    def _post_age_hours(post):
        created_utc = post.get("created_utc")
        if not created_utc:
            return 24
        created = datetime.fromtimestamp(float(created_utc), tz=timezone.utc)
        now = datetime.now(timezone.utc)
        return max((now - created).total_seconds() / 3600, 0)

    @staticmethod
    def _is_excluded(post):
        """Filter out posts that cannot or should not receive comments."""
        if post.get("over_18"):
            return True
        if post.get("locked"):
            return True
        if post.get("stickied"):
            return True
        title_lower = str(post.get("title", "")).lower()
        if "[removed]" in title_lower or "[deleted]" in title_lower:
            return True
        return False

    @staticmethod
    def _normalize_subreddit(value):
        """Strip the ``r/`` prefix for case-insensitive comparison."""
        value = str(value).strip()
        if value.startswith("r/"):
            return value[2:]
        return value

    @staticmethod
    def _flat_subreddits():
        """Return a flat list of all target subreddit names."""
        flat = []
        for group in KARMA_TARGET_SUBREDDITS.values():
            flat.extend(group)
        return flat

    @staticmethod
    def _build_reasons(age_hours, age_score, ratio_score, momentum_component, relevance_score, post):
        reasons = []
        if age_score >= 18:
            reasons.append(f"Taze gönderi ({age_hours:.0f}sa)")
        if ratio_score >= 20:
            comments = int(post.get("num_comments") or 0)
            reasons.append(f"Az yorum ({comments}), yüksek skor")
        if momentum_component >= 10:
            reasons.append("Yükselen momentum")
        if relevance_score >= 15:
            reasons.append("Uzmanlık alanı konusu")
        if not reasons:
            reasons.append("Genel fırsat")
        return reasons
