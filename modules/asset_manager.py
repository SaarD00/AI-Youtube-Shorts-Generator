import os
import requests
import random
import re
from dotenv import load_dotenv

from modules.images import ImageFinder, _tokens

# Footage beside a real picture should show the phenomenon, not people or
# animals: a bird on icy branches is not Martian frost.
DISTRACTOR_WORDS = {"people", "person", "man", "men", "woman", "women", "girl", "boy", "child",
                    "children", "kid", "family", "couple", "friend", "tourist", "walking",
                    "bird", "dog", "cat", "animal", "horse", "selfie", "portrait", "face"}


def _label_words(label):
    """A clip's tag or URL words, with plurals also cut back ("birds" -> "bird")."""
    words = set(re.findall(r"[a-z]+", label.lower()))
    return words | {w[:-1] for w in words if w.endswith("s")}

# Clips larger than this on their long side are skipped when a smaller file
# exists: the composer outputs 1080x1920, so 4K downloads only cost time.
MAX_SIDE = 1920


class AssetManager:
    """
    Finds stock footage for each scene. Pexels is the main source and Pixabay
    (free key, optional) fills in when Pexels has nothing unused. A clip is
    never used twice in the same video.
    """

    def __init__(self):
        load_dotenv()
        # A value left over from .env.example ("your_...") counts as unset.
        self.api_key = self._key("PEXELS_API_KEY")
        self.pixabay_key = self._key("PIXABAY_API_KEY")
        if not self.api_key and not self.pixabay_key:
            raise RuntimeError("No footage key: set PIXABAY_API_KEY (or PEXELS_API_KEY) in your .env file.")
        self.base_url = "https://api.pexels.com/videos/search"
        self.headers = {
            "Authorization": self.api_key or ""
        }
        self.used_ids = set()
        
        # Ensure download directory exists
        self.assets_dir = os.path.join(os.getcwd(), "assets", "video_clips")
        os.makedirs(self.assets_dir, exist_ok=True)

        # Real pictures of the subject (Wikipedia / Wikimedia Commons). Set
        # SUBJECT_IMAGES=0 to use stock footage only.
        self.images = None
        if os.getenv("SUBJECT_IMAGES", "1").lower() not in ("0", "false", "no", "off"):
            self.images = ImageFinder(self.assets_dir)

    @property
    def image_credits(self):
        """Attribution lines for every picture used, for the video description."""
        return list(self.images.credits) if self.images else []

    @staticmethod
    def _key(name):
        value = (os.getenv(name) or "").strip()
        return None if not value or value.startswith("your_") else value

    @staticmethod
    def _best_file(files):
        """
        files: [(width, height, url)]. Largest that fits MAX_SIDE, else smallest.
        """
        files = [f for f in files if f[2]]
        if not files:
            return None
        fitting = [f for f in files if max(f[0], f[1]) <= MAX_SIDE]
        if fitting:
            return max(fitting, key=lambda f: f[0] * f[1])[2]
        return min(files, key=lambda f: f[0] * f[1])[2]

    def _pexels(self, query):
        if not self.api_key:
            return []
        params = {
            "query": query,
            "per_page": 10,
            "orientation": "portrait",
            "size": "medium"      # 'medium' is usually HD ready, saves bandwidth
        }
        response = requests.get(self.base_url, headers=self.headers, params=params, timeout=10)
        if response.status_code != 200:
            print(f"      ⚠️ Pexels API Error: {response.status_code}")
            return []
        clips = []
        for video in response.json().get('videos', []):
            url = self._best_file([(f.get('width') or 0, f.get('height') or 0, f.get('link'))
                                   for f in video.get('video_files', [])])
            if url:
                # The page URL is a slug of the clip's description.
                clips.append({"id": f"pexels:{video['id']}", "duration": video.get('duration', 0),
                              "url": url, "portrait": True,
                              "label": (video.get('url') or "").replace("-", " ").lower()})
        return clips

    def _pixabay(self, query):
        if not self.pixabay_key:
            return []
        response = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": self.pixabay_key, "q": query[:100], "per_page": 20, "safesearch": "true"},
            timeout=10,
        )
        if response.status_code != 200:
            print(f"      ⚠️ Pixabay API Error: {response.status_code}")
            return []
        clips = []
        for hit in response.json().get('hits', []):
            sizes = hit.get('videos', {}).values()
            files = [(s.get('width') or 0, s.get('height') or 0, s.get('url')) for s in sizes]
            url = self._best_file(files)
            if url:
                width, height = max(((f[0], f[1]) for f in files), key=lambda wh: wh[0] * wh[1])
                clips.append({"id": f"pixabay:{hit['id']}", "duration": hit.get('duration', 0),
                              "url": url, "portrait": height > width,
                              "label": (hit.get('tags') or "").lower()})
        return clips

    def search_video(self, query, duration_min=4, strict=False):
        """
        Searches for a portrait video matching the query that this video has
        not used yet. Clips whose tags or description share the most words
        with the query win. With strict (the caller has a picture to fall back
        on), a clip needs two or more of the query's words and no people or
        animals the query did not ask for. Returns the URL or None.
        """
        queries = [query]
        if " " in query:
            # Simplify query if the full one finds nothing: last word is usually the noun.
            queries.append(query.split()[-1])
        # Judged against the full query, so the one-word retry cannot pull in
        # a clip that only matches "computer" in some unrelated sense.
        tokens = _tokens(query)
        min_hits = min(2, len(tokens)) if strict else 1
        unwanted = DISTRACTOR_WORDS - set(tokens)

        fallback = None
        for attempt in queries:
            print(f"   🔍 Searching footage for: '{attempt}'...")
            for source in (self._pexels, self._pixabay):
                try:
                    clips = [c for c in source(attempt) if c["id"] not in self.used_ids]
                except Exception as e:
                    print(f"      ❌ Error searching {source.__name__.strip('_')}: {e}")
                    continue
                if strict:
                    clips = [c for c in clips
                             if not unwanted & _label_words(c.get("label", ""))]
                if not clips:
                    continue
                for clip in clips:
                    clip["hits"] = sum(1 for t in tokens if t in clip.get("label", ""))
                best_hits = max(c["hits"] for c in clips)
                top = [c for c in clips if c["hits"] == best_hits]
                # Prefer portrait clips that are not too short (at least 4 seconds).
                preferred = [c for c in top if c["portrait"] and c["duration"] >= duration_min]
                selected = random.choice(preferred or top)
                if best_hits < min_hits and tokens:
                    # Nothing tagged like the query here; another source may do better.
                    fallback = fallback or selected
                    continue
                self.used_ids.add(selected["id"])
                return selected["url"]
            if attempt != queries[-1]:
                print(f"      ⚠️ No matching results. Retrying with '{queries[-1]}'...")

        if fallback and not strict:
            self.used_ids.add(fallback["id"])
            return fallback["url"]
        if fallback:
            print("      ⚠️ Only off-topic footage found; skipping it.")
        return None

    def download_video(self, url, filename):
        """
        Downloads the video content to a local file.
        """
        save_path = os.path.join(self.assets_dir, filename)
        
        # No reuse of an existing file: names are per scene, not per clip, so a
        # file left by an earlier run (--keep-cache, or a failed run) would put
        # the previous video's footage into this one.
        try:
            with requests.get(url, stream=True, timeout=15) as r:
                r.raise_for_status()
                with open(save_path, 'wb') as f:
                    for chunk in r.iter_content(chunk_size=8192):
                        f.write(chunk)
            return save_path
        except Exception as e:
            print(f"      ❌ Error downloading {filename}: {e}")
            return None

    def get_videos(self, script_data):
        """
        Two clips per scene (A for the first half of the sentence, B for the
        second). When the scene names something specific ("image"), clip A is
        a real picture of it, so the viewer sees what the narrator is talking
        about; stock footage fills the rest.
        Returns a list of tuples: [(path_a, path_b), (path_a, path_b), ...]
        """
        print("🎥 Starting Double-Feature Video Download...")
        video_pairs = []
        if self.images and script_data:
            self.images.subject = script_data[0].get('subject', '')
            # Words in most of the picture searches are the video's topic.
            queries = [set(_tokens(s.get('image'))) for s in script_data if s.get('image')]
            counts = {}
            for words in queries:
                for w in words:
                    counts[w] = counts.get(w, 0) + 1
            self.images.topic_words = {w for w, n in counts.items()
                                       if len(queries) >= 3 and n > len(queries) / 2}

        for scene in script_data:
            scene_id = scene['id']

            # 1. Get Search Terms
            # Fallback to 'keywords' if visual_1/2 don't exist (compatibility mode)
            query_a = scene.get('visual_1', scene.get('keywords', 'abstract'))
            query_b = scene.get('visual_2', query_a) # Use A if B is missing

            # 2. Clip A: a picture of the subject when the scene names one
            path_a = None
            # The hook, the main point and the ending always show the subject
            # itself: the video opens on it, proves it, and leaves the viewer on it.
            key_scene = (scene_id in (script_data[0]['id'], script_data[-1]['id'])
                         or bool(scene.get('key_text')))
            scene_length = float(scene.get('duration') or 6)
            if self.images and (scene.get('image') or key_scene):
                # Long enough to cover the half of the scene it plays in.
                length = max(scene_length / 2 + 1.0, 3.0)
                path_a = self.images.clip_for(scene.get('image'), f"scene_{scene_id}_picture",
                                              length, prefer_subject=key_scene)
                if path_a:
                    scene['picture'] = True

            if not path_a:
                url_a = self.search_video(query_a)
                if url_a:
                    path_a = self.download_video(url_a, f"scene_{scene_id}_a.mp4")
            if self.images:
                # Clip A plays for the first half of the scene; if clip B shows
                # the same picture, its zoom carries on from there.
                self.images.showed(path_a, scene_length / 2)

            # 3. Clip B. A scene about the subject keeps showing real pictures
            # of it (the hook, main point and ending only the subject itself);
            # stock footage is the last resort there, and must match well.
            path_b = None
            if scene.get('picture'):
                path_b = self.images.clip_for(scene.get('image'), f"scene_{scene_id}_picture_b",
                                              length, prefer_subject=key_scene)
            if not path_b:
                url_b = self.search_video(query_b, strict=bool(scene.get('picture')))
                if url_b:
                    path_b = self.download_video(url_b, f"scene_{scene_id}_b.mp4")

            # 4. Fallback Logic (Self-Healing)
            # If B fails, use A twice. If A fails, use B twice.
            if not path_a and path_b:
                path_a = path_b
                print(f"      ⚠️ Scene {scene_id} Clip A missing. Using Clip B for both.")
            if not path_b and path_a:
                path_b = path_a
                print(f"      ⚠️ Scene {scene_id} Clip B missing. Using Clip A for both.")
                if self.images and path_a in self.images.clips:
                    # The composer plays a clip used twice as one long shot,
                    # so the picture zooms in all the way through the scene.
                    self.images.lengthen(path_a, scene_length + 1.0)
            if self.images:
                self.images.showed(path_b, scene_length if path_b == path_a else scene_length / 2)

            # 5. Final Check
            if path_a and path_b:
                video_pairs.append((path_a, path_b))
                label = "picture + footage" if scene.get('picture') else "A + B"
                print(f"   ✅ Scene {scene_id} Ready ({label}).")
            else:
                print(f"   ❌ Scene {scene_id} Completely Failed (No videos found).")
                video_pairs.append(None)

        return video_pairs

# --- TESTING ---
if __name__ == "__main__":
    manager = AssetManager()
    
    # Test with new dual-visual format
    test_script = [
        {
            "id": 1, 
            "visual_1": "cyberpunk city neon", 
            "visual_2": "hacker typing computer",
            "image": "Tokyo skyline at night",
            "duration": 5
        }
    ]
    
    results = manager.get_videos(test_script)
    print("🎥 Assets Downloaded:", results)