"""
Real pictures of the thing a video talks about.

Stock footage can show "a wolf" but not the Yellowstone wolves, the Voyager
probe or the Antikythera mechanism. Wikipedia and Wikimedia Commons can, and
their images are freely licensed. Each picture is turned into a short Ken
Burns clip (slow zoom over a blurred fill) that the composer uses like any
other clip.

Commons images mostly require attribution, so every picture used comes back
with a credit line for the video description.
"""
import html
import math
import os
import re
import time
import unicodedata

import ffmpeg
import requests

# Wikimedia asks automated clients to identify themselves.
USER_AGENT = "AutoShortsAI/1.0 (open-source YouTube Shorts generator) python-requests"
WIKIPEDIA_API = "https://en.wikipedia.org/w/api.php"
COMMONS_API = "https://commons.wikimedia.org/w/api.php"

# Pictures smaller than this look soft at 1080 wide.
MIN_WIDTH = 700
MIN_HEIGHT = 450
# Width / height limits. Satellite camera strips are often 1:5 or longer and
# would show as a thin sliver in the frame.
MIN_ASPECT, MAX_ASPECT = 0.4, 2.2
# A standard Wikimedia thumbnail step: odd widths get throttled harder.
THUMB_WIDTH = 1280
# Seconds between calls to Wikimedia.
MIN_INTERVAL = 0.6
# Pictures tried per scene before giving up on it.
MAX_TRIES = 3
IMAGE_MIMES = ("image/jpeg", "image/png", "image/webp")

# Words in a Commons title that mean a diagram, map or scan rather than a photo
# of the subject. Those are dull to watch, so they are never shown: stock
# footage is more fun than a chart.
WEAK_TITLE_WORDS = ("map", "diagram", "logo", "flag", "coat of arms", "chart", "signature",
                    "icon", "locator", "svg", "stamp", "page ", "scan", "graph", "wikidata",
                    "screenshot", "plot", "infographic", "schema", "table", "text of",
                    "patent", "newspaper", "manuscript", "certificate", "herbarium",
                    "light curve", "spectrogram", "orbit of", "orbits of",
                    # Drawings and artwork of things, not photos of them.
                    "concept", "artist", "illustration", "rendering", "render ", "drawing",
                    "schematic", "simulation", "footprint", "deployed", "cad ",
                    # Data products: elevation maps, 3D glasses images.
                    "altimetry", "topograph", "elevation", "anaglyph", "dtm", "color-coded",
                    "spectrometer", "neutron", "false color", "false-color", "abundance")
# Each word counts only at the start of a word: "graph" is a graph, but
# "photograph" and "geograph.org.uk" are photos.
WEAK_PATTERN = re.compile("|".join(r"(?<![a-z])" + re.escape(w) for w in WEAK_TITLE_WORDS))

FRAME_W, FRAME_H = 1080, 1920
# Box the picture is fitted into when it is not already portrait.
BOX_W, BOX_H = 980, 1080
BOX_CENTER_Y = 900
BORDER = 8
FPS = 30
# The slow push-in runs at one speed in every clip, so a picture that stays on
# screen across clips keeps zooming in from where the last clip stopped,
# instead of jumping back out. It holds still once it reaches MAX_ZOOM.
ZOOM_PER_SECOND = 0.025
MAX_ZOOM = 1.25


# Words that describe how a shot looks, not what it shows.
STYLE_WORDS = {"the", "and", "with", "from", "for", "into", "photo", "image", "picture", "view",
               "close", "closeup", "dramatic", "aerial", "shot", "detail", "behind", "display",
               "glass", "of", "in", "on", "at", "a", "an", "like", "looking"}


def _fold(text):
    """Lowercase without accents, so "Niño" in a search matches "Nino" in a file name."""
    decomposed = unicodedata.normalize("NFKD", (text or "").lower())
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _tokens(text):
    words = re.findall(r"[^\W_]+", _fold(text))
    # Matching is by substring, so "dune" also finds "dunes"; plurals are cut
    # back to that shared stem.
    words = [w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in words]
    words = [w for w in dict.fromkeys(words) if w not in STYLE_WORDS]
    long_words = [w for w in words if len(w) >= 3]
    # A name made only of short words ("Io") still has to be matched on them.
    return long_words or [w for w in words if len(w) == 2]


def _has(token, text):
    """True when text mentions token: a substring for real words, a whole word for 2-3 letters."""
    if len(token) > 3:
        return token in text
    return re.search(rf"(?<![^\W_]){re.escape(token)}(?![^\W_])", text) is not None


def _strip_html(text):
    text = re.sub(r"<[^>]+>", "", text or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


class ImageFinder:
    def __init__(self, folder):
        self.folder = folder
        os.makedirs(folder, exist_ok=True)
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        self.used = set()
        self.credits = []
        self.subject = ""
        # Words nearly every picture search of this video shares ("mars"):
        # a picture named only by one of them is not about the scene.
        self.topic_words = set()
        self._subject_pool = None
        self._last_request = 0.0
        # Downloaded pictures, in the order shown; the first is the hook's.
        self.shown = []
        # Clip path -> (picture, seconds it had been on screen when the clip starts).
        self.clips = {}
        # The picture on screen at the end of the last clip played, and how
        # long it had been showing; None when footage was last.
        self.on_screen = None

    # ---------------------------------------------------------------- search
    def _request(self, url, params=None, stream=False, timeout=10):
        """
        GET with spacing between calls and retries on 429/503: Wikimedia
        throttles bursts, and a throttled call usually works seconds later.
        """
        for attempt in range(3):
            wait = MIN_INTERVAL - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            response = self.session.get(url, params=params, stream=stream, timeout=timeout)
            if response.status_code not in (429, 503) or attempt == 2:
                response.raise_for_status()
                return response
            try:
                delay = float(response.headers.get("Retry-After", 0))
            except ValueError:
                delay = 0
            response.close()
            time.sleep(min(max(delay, 2 ** (attempt + 1)), 10))

    def _get(self, url, params):
        params = dict(params, format="json", formatversion=2)
        return self._request(url, params).json()

    def _commons_info(self, titles):
        """imageinfo for Commons files, in the order given."""
        if not titles:
            return []
        data = self._get(COMMONS_API, {
            "action": "query",
            "titles": "|".join(titles),
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": THUMB_WIDTH,
        })
        pages = {p.get("title"): p for p in data.get("query", {}).get("pages", [])}
        return [pages[t] for t in titles if t in pages]

    def _wikipedia_lead(self, query, exact=False):
        """
        Lead pictures of Wikipedia articles: the article titled exactly `query`
        (following redirects) when exact, else the best search matches. Each
        page gets "article" set to the article it illustrates.
        """
        if exact:
            params = {"titles": query, "redirects": 1}
        else:
            params = {"generator": "search", "gsrsearch": query, "gsrlimit": 3}
        data = self._get(WIKIPEDIA_API, dict(params, action="query", prop="pageimages",
                                             piprop="name", pilicense="free"))
        pages = sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 0))
        articles = {f"File:{p['pageimage']}": p.get("title", "") for p in pages if p.get("pageimage")}
        found = self._commons_info(list(articles))
        for page in found:
            page["article"] = articles.get(page.get("title"), "")
        return found

    def _commons_search(self, query, limit=12):
        data = self._get(COMMONS_API, {
            "action": "query",
            "generator": "search",
            "gsrsearch": f"{query} filetype:bitmap",
            "gsrnamespace": 6,
            "gsrlimit": limit,
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": THUMB_WIDTH,
        })
        return sorted(data.get("query", {}).get("pages", []), key=lambda p: p.get("index", 99))

    @staticmethod
    def _describe(page):
        """Everything that says what a picture shows, lowercased."""
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        parts = [page.get("title", ""), page.get("article", ""),
                 _strip_html(meta.get("ImageDescription", {}).get("value")),
                 _strip_html(meta.get("ObjectName", {}).get("value")),
                 _strip_html(meta.get("Categories", {}).get("value"))]
        return _fold(" ".join(parts)).replace("_", " ")

    @staticmethod
    def _name(page):
        """What the picture is called: file title, article and object name."""
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        parts = [page.get("title", ""), page.get("article", ""),
                 _strip_html(meta.get("ObjectName", {}).get("value"))]
        name = _fold(" ".join(parts)).replace("_", " ")
        # "Victoria Crater taken by Mars Reconnaissance Orbiter" is a picture of
        # the crater, not of the orbiter.
        return re.sub(r"\b(taken|captured|imaged|photographed) by\b[^|]*", "", name)

    @classmethod
    def _score(cls, page, query):
        """Query words in the picture's name count double those in its description."""
        tokens = _tokens(query)
        name, text = cls._name(page), cls._describe(page)
        return sum(2 for t in tokens if _has(t, name)) + sum(1 for t in tokens if _has(t, text))

    @classmethod
    def _relevant(cls, page, query, share=0.5, topic_words=()):
        """
        True when the picture is labelled with enough of the query's words,
        at least one of them in its name. Search engines happily return a
        different shipwreck for "Antikythera mechanism", and a description
        that only names the camera ("taken by Mars Reconnaissance Orbiter")
        brings up whatever that camera photographed; this keeps both off screen.
        The name must also match a word beyond the video's topic: for "dry ice
        frost Mars", a photo named only "Mars" is the whole planet, not the frost.
        """
        tokens = _tokens(query)
        if not tokens:
            # Nothing to judge the picture by, so it cannot be shown as a match.
            return False
        name, text = cls._name(page), cls._describe(page)
        hits = sum(1 for t in tokens if _has(t, text))
        specific = [t for t in tokens if t not in topic_words] or tokens
        named = any(_has(t, name) for t in specific)
        return named and hits >= max(1, math.ceil(len(tokens) * share))

    @staticmethod
    def _usable(page):
        """(url, credit) for a picture worth showing, else None."""
        info = (page.get("imageinfo") or [None])[0]
        if not info or info.get("mime") not in IMAGE_MIMES:
            return None
        width, height = info.get("width") or 0, info.get("height") or 0
        if width < MIN_WIDTH or height < MIN_HEIGHT:
            return None
        if not MIN_ASPECT <= width / height <= MAX_ASPECT:
            return None
        meta = info.get("extmetadata") or {}
        license_name = _strip_html(meta.get("LicenseShortName", {}).get("value"))
        if not license_name or "fair use" in license_name.lower() or "non-free" in license_name.lower():
            return None
        artist = _strip_html(meta.get("Artist", {}).get("value"))
        artist = re.sub(r"No machine-readable author provided\.\s*|\s*\(based on copyright claims\)\.?|\s*assumed",
                        "", artist).strip() or "Unknown author"
        name = page["title"].removeprefix("File:").rsplit(".", 1)[0]
        credit = f"{name} — {artist[:80]}, {license_name}, via Wikimedia Commons"
        return info.get("thumburl") or info.get("url"), credit

    def _safe(self, fetch, *args, **kwargs):
        try:
            return fetch(*args, **kwargs)
        except Exception as e:
            print(f"      ⚠️ Image search failed ({fetch.__name__.strip('_')}): {str(e)[:100]}")
            return []

    def subject_pool(self):
        """
        Pictures of the video's subject itself: its Wikipedia article's lead
        picture, then Commons files labelled with the subject's name. Fetched
        once per video and shared by every scene that needs a fallback.
        """
        if self._subject_pool is None:
            pool = []
            if self.subject:
                pool += self._safe(self._wikipedia_lead, self.subject, exact=True)
                pool += [p for p in self._safe(self._commons_search, self.subject, 20)
                         if self._relevant(p, self.subject, share=1.0)]
            self._subject_pool = pool
        return self._subject_pool

    @staticmethod
    def _rating(page):
        """2 for a Commons featured picture, 1 for a quality or valued image, else 0."""
        meta = (page.get("imageinfo") or [{}])[0].get("extmetadata") or {}
        categories = _strip_html(meta.get("Categories", {}).get("value")).lower()
        if "featured pictures" in categories or "pictures of the day" in categories:
            return 2
        return 1 if "quality images" in categories or "valued images" in categories else 0

    def candidates(self, query, prefer_subject=False):
        """
        Unused, relevant photos for the query, best first, as (title, url,
        credit). Commons' featured, quality and valued pictures come first:
        those are the striking ones. Maps, diagrams, charts, scans and drawings
        are left out (see WEAK_TITLE_WORDS).
        """
        def scene_specific():
            # sorted() keeps the search order among pictures rated the same.
            yield from sorted(self._safe(self._commons_search, query, 20), key=lambda p: -self._rating(p))
            yield from self._safe(self._wikipedia_lead, query)

        def subject():
            # Of the subject's pictures, the best-rated first, then the ones
            # closest to what this scene says.
            yield from sorted(self.subject_pool(),
                              key=lambda p: (-self._rating(p), -self._score(p, query)))

        if prefer_subject:
            sources = [(subject(), 1.0), (scene_specific(), 0.5)]
        else:
            sources = [(scene_specific(), 0.5), (subject(), 1.0)]

        seen = set()
        for pages, share in sources:
            for page in pages:
                title = page.get("title", "")
                if title in self.used or title in seen:
                    continue
                seen.add(title)
                # Subject-pool pages were checked against the subject already.
                if share < 1.0 and not self._relevant(page, query, share, self.topic_words):
                    continue
                found = self._usable(page)
                if not found:
                    continue
                # Title and the start of the description: a drawing is often
                # only called a "concept" in the text.
                label = f"{title} {self._describe(page)[len(title):len(title) + 300]}".lower()
                if WEAK_PATTERN.search(label):
                    continue
                yield (title, *found)

    # ---------------------------------------------------------------- render
    def _download(self, url, path):
        with self._request(url, stream=True, timeout=20) as r:
            with open(path, "wb") as f:
                for chunk in r.iter_content(chunk_size=65536):
                    f.write(chunk)
        return path

    @staticmethod
    def render_clip(image_path, output_path, duration, start=0.0):
        """
        A silent 1080x1920 clip with a slow push-in on the picture. Portrait
        pictures fill the frame; others sit in a bordered box over a blurred,
        darkened copy of themselves, so nothing important is cropped away.
        start is how many seconds the picture has already been on screen: the
        zoom carries on from there.
        """
        probe = ffmpeg.probe(image_path)
        stream = next(s for s in probe["streams"] if s.get("width"))
        width, height = int(stream["width"]), int(stream["height"])
        frames = max(int(duration * FPS), FPS)
        step = ZOOM_PER_SECOND / FPS
        zoom = f"min(1+{step:.7f}*(on+{start * FPS:.1f}),{MAX_ZOOM})"
        center_x, center_y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"

        source = ffmpeg.input(image_path)
        if height / width >= 1.4:
            video = (
                source
                .filter("scale", FRAME_W * 2, FRAME_H * 2, force_original_aspect_ratio="increase")
                .filter("crop", FRAME_W * 2, FRAME_H * 2)
                .filter("zoompan", z=zoom, d=frames, x=center_x, y=center_y,
                        s=f"{FRAME_W}x{FRAME_H}", fps=FPS)
            )
        else:
            scale = min(BOX_W / width, BOX_H / height)
            fg_w = int(width * scale) // 2 * 2
            fg_h = int(height * scale) // 2 * 2
            copies = source.filter_multi_output("split", 2)
            background = (
                copies[0]
                .filter("scale", FRAME_W, FRAME_H, force_original_aspect_ratio="increase")
                .filter("crop", FRAME_W, FRAME_H)
                .filter("gblur", sigma=35)
                .filter("eq", brightness=-0.18, saturation=1.2)
                .filter("zoompan", z=1, d=frames, s=f"{FRAME_W}x{FRAME_H}", fps=FPS)
            )
            # Zoomed at twice the size, then shown at 1x: zoompan rounds to
            # whole pixels, which judders at the final size.
            picture = (
                copies[1]
                .filter("scale", fg_w * 2, fg_h * 2)
                .filter("zoompan", z=zoom, d=frames, x=center_x, y=center_y,
                        s=f"{fg_w}x{fg_h}", fps=FPS)
                .filter("pad", fg_w + 2 * BORDER, fg_h + 2 * BORDER, BORDER, BORDER, color="white")
            )
            top = max(BOX_CENTER_Y - (fg_h + 2 * BORDER) // 2, 0)
            video = ffmpeg.overlay(background, picture, x="(W-w)/2", y=top)

        (
            video
            .filter("setsar", 1)
            .output(output_path, vcodec="libx264", pix_fmt="yuv420p", r=FPS,
                    t=frames / FPS, preset="veryfast", an=None)
            .run(overwrite_output=True, quiet=True)
        )
        return output_path

    def _render(self, image_path, clip_path, duration):
        """render_clip, carrying the zoom on when this picture is already on screen."""
        on_screen = self.on_screen
        start = on_screen[1] if on_screen and on_screen[0] == image_path else 0.0
        self.render_clip(image_path, clip_path, duration, start=start)
        self.clips[clip_path] = (image_path, start)
        return clip_path

    def showed(self, clip_path, seconds):
        """Records that clip_path played for `seconds`; footage (not a picture clip) resets it."""
        if clip_path in self.clips:
            image_path, start = self.clips[clip_path]
            self.on_screen = (image_path, start + seconds)
        else:
            self.on_screen = None

    def lengthen(self, clip_path, duration):
        """Renders a picture clip again, `duration` seconds long, from the same zoom."""
        image_path, start = self.clips[clip_path]
        self.render_clip(image_path, clip_path, duration, start=start)

    def clip_for(self, query, name, duration, prefer_subject=False):
        """
        Finds a picture for the query (pictures of the video's subject first
        when prefer_subject) and renders it as a clip at least `duration`
        seconds long. Returns the clip path, or None.
        """
        query = (query or "").strip() or self.subject
        if not query:
            return None
        print(f"   🖼️ Searching picture for: '{query}'...")
        clip_path = os.path.join(self.folder, f"{name}.mp4")

        candidates = self.candidates(query, prefer_subject)
        # A picture that fails to download or decode just passes to the next.
        for tries, (title, url, credit) in enumerate(candidates):
            if tries == MAX_TRIES:
                break
            self.used.add(title)
            extension = os.path.splitext(url.split("?")[0])[1].lower() or ".jpg"
            image_path = os.path.join(self.folder, f"{name}{extension}")
            try:
                self._download(url, image_path)
                self._render(image_path, clip_path, duration)
            except Exception as e:
                stderr = getattr(e, "stderr", None)
                detail = stderr.decode("utf8", "replace")[-200:] if stderr else str(e)[:160]
                print(f"      ⚠️ Skipping {title[:60]}: {detail}")
                continue
            if credit not in self.credits:
                self.credits.append(credit)
            self.shown.append(image_path)
            print(f"      ✅ {credit[:100]}")
            return clip_path

        if prefer_subject and self.shown:
            # A scene that must show the subject gets the opening picture
            # again rather than unrelated footage; at the end this also
            # makes the replay loop back to the same image.
            try:
                self._render(self.shown[0], clip_path, duration)
                print("      ↩️ Reusing the opening picture.")
                return clip_path
            except Exception as e:
                print(f"      ⚠️ Could not reuse the opening picture: {str(e)[:120]}")
        elif len(self.shown) >= 2:
            # Another photo of the subject, but not the one just on screen.
            image_path = self.shown[-2]
            try:
                self._render(image_path, clip_path, duration)
                print("      ↩️ Reusing an earlier picture.")
                return clip_path
            except Exception as e:
                print(f"      ⚠️ Could not reuse an earlier picture: {str(e)[:120]}")

        print("      ⚠️ No usable picture found.")
        return None


if __name__ == "__main__":
    finder = ImageFinder(os.path.join(os.getcwd(), "assets", "video_clips"))
    finder.subject = "Antikythera mechanism"
    for i, (q, pref) in enumerate([("Antikythera mechanism fragment", True),
                                   ("Antikythera mechanism behind display glass", False),
                                   ("Solar eclipse dramatic sky", False),
                                   ("Antikythera mechanism model reconstruction", True)]):
        print(finder.clip_for(q, f"test_picture_{i}", 4, prefer_subject=pref))
    print(finder.credits)
