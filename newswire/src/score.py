"""Relevance scoring: additive keyword points, two streams, no AI.

Ported from the Circuit newswire, with one structural change: Circuit scores a single
beat, this scores TWO, because eJP's two sections apply genuinely different tests.

    major_gift   did somebody GIVE something?   giving 3 + recipient 2 + form 2 + jewish 2
    watching     did somebody CONVENE something happening now?  convening 3 + today 2 +
                                                                jewish 2 + scale 1

The weightings come from eJP's own archive — 1,102 published "What We're Watching" items
and 435 "Major Gifts" items — not from instinct. Two numbers carry the design:

  * The Jewish axis is worth 2 and cannot admit a story alone. 57% of the real Major
    Gifts section is general philanthropy with no Jewish angle whatsoever: a Gates
    Foundation grant, a Boston Ballet endowment, a $6M gift to a Lompoc theatre. A
    filter that required a Jewish angle would delete more than half the section.

  * The watching threshold is 5 and convening+today is exactly 5. So a scheduled event
    happening today clears, and general news about the same institutions does not. The
    previous collector had no such gate and sent troop deployments and a soccer crowd's
    Nazi salute to the events channel — that class is 0 of 1,102 real items.

An item lands in at most one stream. Gifts win ties: "Federation gala raises $2M" is a
gift story with an event attached, and the desk expects it in the gifts channel.

Same limitation as the original, stated plainly: this is literal word matching. It cannot
tell how central a subject is, cannot tell reporting from commentary about it, and cannot
catch a story that avoids its vocabulary. `judge` in scoring.yaml is the dormant seam.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG_FILE = Path(__file__).resolve().parent.parent / "scoring.yaml"

# Below this, it is a label rather than a headline. See the veto in score_stream.
MIN_TITLE_CHARS = 18

# Term boundaries that tolerate the punctuation in real names: "e&", "AI", "Ma'aden",
# "2PointZero". A plain \b breaks on the ampersand and would match "ai" inside "Dubai".
_LEFT = r"(?<![A-Za-z0-9])"
# A trailing plural is allowed, so the word lists can stay singular. Without this,
# "investments" silently failed to match "investment" — a whole class of quiet misses
# that looked like vocabulary gaps and was really a matcher bug.
# Inflections, not just plurals. The original allowed a trailing s/es, which silently
# missed a whole class: "Hillel is AWARDING 65 students", "JCRC LAUNCHES its election
# series", "the foundation is COMMITTING $100 million". Measured on eJP's archive,
# adding -ed/-ing/-d lifted Major Gifts recall from 71% to 84% and events from 57% to
# 71%, at no cost in noise. A trailing "e" is dropped first so donate -> donating and
# pledge -> pledging match from the singular stem.
_RIGHT = r"(?:e|es|ed|ing|s|d)?(?![A-Za-z0-9])"


def _stem(term: str) -> str:
    """donate -> donat, so the suffix group covers donated/donating/donates."""
    t = str(term).strip()
    if len(t) > 4 and t.endswith("e") and " " not in t:
        return t[:-1]
    return t


@dataclass
class Verdict:
    score: int
    axes: list[str]
    matched: list[str]
    vetoed: str | None = None
    bypass: str | None = None
    # Axes hit by the headline alone. The anchor test uses these, not `axes`.
    title_axes: list[str] = field(default_factory=list)

    @property
    def admitted(self) -> bool:
        return self.vetoed is None and (self.bypass is not None or self.score > 0)


def _compile(terms: list[str]) -> re.Pattern:
    parts = [_LEFT + re.escape(_stem(t)) + _RIGHT for t in terms if str(t).strip()]
    return re.compile("|".join(parts), re.IGNORECASE) if parts else re.compile(r"(?!x)x")


class Scorer:
    """Holds one compiled axis set per stream."""

    STREAMS = ("major_gift", "watching")

    def __init__(self, config: dict | None = None):
        self.config = config if config is not None else yaml.safe_load(CONFIG_FILE.read_text())
        self.money = re.compile(
            self.config.get("money_pattern", r"\$|\bbillion\b|\bmillion\b"), re.IGNORECASE)
        self.money_points = int(self.config.get("money_points", 1))
        self.noise = _compile(self.config.get("noise", []))
        # A promise verb is giving vocabulary only when money is attached. "Netanyahu and
        # Eisenkot both pledge to form government" scored `pledge` + `Israel` and posted
        # to Major Gifts. Measured: just 2 of 429 archive gifts match a promise verb AND
        # carry no figure, so requiring one costs almost nothing and removes the class.
        self.promise = _compile(self.config.get("gift_promise_terms", []))
        self.bylines = [b.lower() for b in self.config.get("byline_bypass", [])]

        self.axes: dict[str, list[tuple[str, int, re.Pattern]]] = {}
        self.thresholds: dict[str, int] = {}
        self.anchors: dict[str, set[str]] = {}
        self.min_title_axes: dict[str, int] = {}
        self.companions: dict[str, set[str]] = {}
        self.relevance_axis: dict[str, str | None] = {}
        self.threshold_off_axis: dict[str, int | None] = {}
        for stream, prefix in (("major_gift", "gift"), ("watching", "watching")):
            self.axes[stream] = [
                (a["name"], int(a["points"]), _compile(a.get("terms", [])))
                for a in self.config.get(f"{prefix}_axes", [])
            ]
            self.thresholds[stream] = int(
                self.config.get(f"{prefix}_threshold", self.config.get("default_threshold", 4)))
            self.anchors[stream] = set(self.config.get(f"{prefix}_require_anchor", []) or [])
            # Per-stream, because the two sections need different amounts of it.
            self.min_title_axes[stream] = int(
                self.config.get(f"{prefix}_min_title_axes",
                                self.config.get("min_title_axes", 0)))
            # A relevance axis and the higher bar an item must clear without it.
            # At least one of these must be present, or the item is not of this kind.
            self.companions[stream] = set(
                self.config.get(f"{prefix}_require_companion", []) or [])
            self.relevance_axis[stream] = self.config.get(f"{prefix}_relevance_axis")
            self.threshold_off_axis[stream] = self.config.get(f"{prefix}_threshold_off_axis")

    @property
    def default_threshold(self) -> int:
        return self.thresholds["major_gift"]

    # ---- the gate -----------------------------------------------------------

    def score_stream(self, stream: str, title: str, body: str = "", author: str = "") -> Verdict:
        """Score one item against one stream's axes."""
        text = f" {title} {body} ".replace("\u2019", "'")
        # The veto reads the headline only. A memorial service for people who were killed
        # is a memorial service; the killing belongs in its description, not its verdict.
        noise_hit = self.noise.search(title)
        if noise_hit:
            return Verdict(0, [], [], vetoed=noise_hit.group(0))

        # A headline has to be a headline. The Jewish Link publishes school-column
        # entries whose titles are just an acronym — "JEC", "BPY", "Naaleh", "Ha'azinu" —
        # with the actual content in the body, and they posted on body text alone. The
        # shortest of 419 real headlines that have posted here is 19 characters
        # ("Hosting Hillel Fuld") and only one is under 30, so an 18-character floor
        # costs nothing measurable and removes the whole class.
        if len(title.strip()) < MIN_TITLE_CHARS:
            return Verdict(0, [], [], vetoed="headline too short to be a headline")

        # A question is an essay, not news of something happening. Measured across the
        # whole archive: ZERO of 1,085 What We're Watching items and zero of 429 Major
        # Gifts end in a question mark. It admitted "How can Yiddish fans in Israel
        # benefit from the growing Yiddish scene abroad?" to What We're Watching.
        if title.rstrip().endswith("?"):
            return Verdict(0, [], [], vetoed="question headline")

        title_text = f" {title} ".replace("\u2019", "'")
        total, axes_hit, title_axes, matched = 0, [], [], []
        for name, points, pattern in self.axes[stream]:
            hits = pattern.findall(text)
            if hits:
                total += points
                axes_hit.append(name)
                matched += [h if isinstance(h, str) else h[0] for h in hits[:3]]
            if pattern.search(title_text):
                title_axes.append(name)
        has_money = bool(self.money.search(text))
        if has_money:
            total += self.money_points
            axes_hit.append("money")

        # Giving evidence that is ONLY a promise, with no figure anywhere, is a political
        # or rhetorical pledge rather than a gift.
        promise_only = False
        if stream == "major_gift" and "giving" in axes_hit and not has_money:
            giving_pat = next((p for n, _, p in self.axes[stream] if n == "giving"), None)
            if giving_pat is not None and self.promise.pattern:
                hits = {h if isinstance(h, str) else h[0] for h in giving_pat.findall(text)}
                promise_only = bool(hits) and all(self.promise.search(f" {h} ") for h in hits)

        seen: dict[str, None] = {}
        for m in matched:
            seen.setdefault(m.strip().lower(), None)
        return Verdict(total, axes_hit, list(seen)[:6],
                       bypass=self._byline(author), title_axes=title_axes,
                       vetoed="promise without a figure" if promise_only else None)

    def admits_stream(self, stream: str, verdict: Verdict,
                      source_threshold: int | None = None) -> bool:
        if verdict.vetoed:
            return False
        if verdict.bypass:
            return True
        anchor = self.anchors[stream]
        # No anchor axis, no story. For gifts that means a giving verb; for events a
        # convening word. Checked on the HEADLINE, so a teaser cannot carry an item in.
        if anchor and not (anchor & set(verdict.title_axes)):
            return False
        # The HEADLINE must carry this many distinct signals on its own. The Gulf
        # newswire's rule, and it is the principled version of what a pile of hand-added
        # noise words does badly: body text alone was carrying stories in there, and here
        # a single Jewish word plus a teaser was doing the same. "Duke University
        # Continues Its Anti-Israel Activity" carries one signal and a verb; a real item
        # carries a convening AND a time, or a gift AND a recipient.
        need = self.min_title_axes.get(stream, 0)
        if need and len(set(verdict.title_axes)) < need:
            return False

        # The anchor says an act occurred; a companion says it was an act of THIS kind.
        #
        # Without this, a giving verb plus the word Israel cleared the bar, and the
        # giving axis is full of verbs that are ordinary English: "Why Israeli election
        # deadlock RAISES prospect of yet another poll" and "Israel's election GIVES
        # survivor Netanyahu a path to keep power" both posted to Major Gifts. Neither
        # has money, a recipient, or a gift form, because nothing was given.
        #
        # Note that `jewish` is deliberately NOT a companion. It says the item is on the
        # beat, not that it is a gift, and treating it as both is what let these through.
        companions = self.companions.get(stream) or set()
        if companions and not (companions & set(verdict.axes)):
            return False
        threshold = int(source_threshold) if source_threshold is not None \
            else self.thresholds[stream]
        # An item with no relevance signal at all has to clear a higher bar.
        #
        # "Rupee declines to one-week low as oil rally fans global rate hike worries"
        # scored exactly 4 on `rally` (a price rally, not a protest) plus `global`, and
        # posted to What We're Watching. Requiring a Jewish word outright was measured
        # and costs far too much — 60% of real gifts and a third of real events carry
        # none. Requiring a POINT MORE without one is nearly free: measured at the same
        # 82.6% recall with noise down from 9.0% to 6.2%.
        axis = self.relevance_axis.get(stream)
        off = self.threshold_off_axis.get(stream)
        if axis and off and axis not in verdict.axes:
            threshold = max(threshold, int(off))
        return verdict.score >= threshold

    def candidate_floor(self, verdict: Verdict) -> bool:
        """The looser bar for handing an item to the Gifts Tracker (candidates mode).

        The tracker verifies every candidate with web search, so a false positive costs a
        few seconds of its time while a false negative is a gift eJP runs and we never
        see. Measured on two weeks of Daily Phil Major Gifts (Dec 2026), the normal gate
        dropped "Amsterdam Approves $27 Million Independent Fund to Support Jewish Life"
        (jewish + money, no giving verb), "Civic Spirit awarded four-year grant by TruBob
        Fund" (giving only, score 3) and "Forward board members give $250,000 to endow
        investigative journalism" (giving + money, but no Jewish word). This admits any
        un-vetoed item with a giving verb, or a Jewish word plus money/recipient/gift form.
        """
        if verdict.vetoed:
            return False
        axes = set(verdict.axes)
        if "giving" in axes and verdict.score >= 3:
            return True
        return "jewish" in axes and bool(axes & {"money", "recipient", "gift_form"})

    def route(self, title: str, body: str = "", author: str = "",
              source_threshold: int | None = None) -> tuple[str | None, Verdict | None]:
        """Which channel this item belongs in, if any.

        Scores both streams and returns the admitted one. Gifts win ties — a gala that
        raises money is a gift story with an event attached.
        """
        results = {}
        for stream in self.STREAMS:
            v = self.score_stream(stream, title, body, author)
            if self.admits_stream(stream, v, source_threshold):
                results[stream] = v
        if not results:
            return None, None
        if "major_gift" in results:
            return "major_gift", results["major_gift"]
        return "watching", results["watching"]

    # ---- back-compat shims used by poll.py ---------------------------------

    def score(self, title: str, body: str = "", author: str = "") -> Verdict:
        stream, v = self.route(title, body, author)
        return v or self.score_stream("major_gift", title, body, author)

    def admits(self, verdict: Verdict, source_threshold: int | None = None) -> bool:
        return verdict is not None and verdict.admitted and not verdict.vetoed

    def threshold_for(self, source_threshold: int | None) -> int:
        return int(source_threshold) if source_threshold is not None else self.default_threshold

    def _byline(self, author: str) -> str | None:
        a = (author or "").lower()
        if not a:
            return None
        return next((b for b in self.bylines if b in a), None)

    # ---- categorisation -----------------------------------------------------

    def categorize(self, title: str, body: str = "") -> str:
        """Which channel a story belongs in. Delegates to route()."""
        stream, _ = self.route(title, body)
        return stream or "none"

    # ---- the dormant seam ---------------------------------------------------

    def judge_hook(self, title: str, body: str) -> None:
        """Where a meaning-based relevance judge would go.

        Deliberately unimplemented. `judge: true` in scoring.yaml is refused loudly
        rather than silently ignored, so nobody can believe an AI pass is running when
        it is not. The pattern to copy when the word list starts feeling like a
        treadmill is `ji-govt-watcher/src/classifier.py`: Gemini 2.5 Flash on the free
        tier, structured verdict, no Anthropic key, no per-item cost worth measuring.
        """
        raise NotImplementedError(
            "scoring.yaml sets judge: true, but no judge is implemented. "
            "Set it back to false, or port ji-govt-watcher/src/classifier.py."
        )
