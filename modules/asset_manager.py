import os
import requests
import random
from dotenv import load_dotenv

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
        self.api_key = os.getenv("PEXELS_API_KEY")
        self.pixabay_key = os.getenv("PIXABAY_API_KEY")
        if not self.api_key and not self.pixabay_key:
            raise RuntimeError("PEXELS_API_KEY is not set. Create a .env file or set the environment variable before running.")
        self.base_url = "https://api.pexels.com/videos/search"
        self.headers = {
            "Authorization": self.api_key or ""
        }
        self.used_ids = set()
        
        # Ensure download directory exists
        self.assets_dir = os.path.join(os.getcwd(), "assets", "video_clips")
        os.makedirs(self.assets_dir, exist_ok=True)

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
                clips.append({"id": f"pexels:{video['id']}", "duration": video.get('duration', 0),
                              "url": url, "portrait": True})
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
                              "url": url, "portrait": height > width})
        return clips

    def search_video(self, query, duration_min=4):
        """
        Searches for a portrait video matching the query that this video has
        not used yet. Returns the download URL or None.
        """
        queries = [query]
        if " " in query:
            # Simplify query if the full one finds nothing: last word is usually the noun.
            queries.append(query.split()[-1])

        for attempt in queries:
            print(f"   🔍 Searching footage for: '{attempt}'...")
            for source in (self._pexels, self._pixabay):
                try:
                    clips = [c for c in source(attempt) if c["id"] not in self.used_ids]
                except Exception as e:
                    print(f"      ❌ Error searching {source.__name__.strip('_')}: {e}")
                    continue
                if not clips:
                    continue
                # Prefer portrait clips that are not too short (at least 4 seconds).
                preferred = [c for c in clips if c["portrait"] and c["duration"] >= duration_min]
                selected = random.choice(preferred or clips)
                self.used_ids.add(selected["id"])
                return selected["url"]
            if attempt != queries[-1]:
                print(f"      ⚠️ No unused results. Retrying with '{queries[-1]}'...")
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
        NEW LOGIC: Downloads TWO videos per scene (A and B).
        Returns a list of tuples: [(path_a, path_b), (path_a, path_b), ...]
        """
        print("🎥 Starting Double-Feature Video Download...")
        video_pairs = []

        for scene in script_data:
            scene_id = scene['id']
            
            # 1. Get Search Terms
            # Fallback to 'keywords' if visual_1/2 don't exist (compatibility mode)
            query_a = scene.get('visual_1', scene.get('keywords', 'abstract'))
            query_b = scene.get('visual_2', query_a) # Use A if B is missing
            
            # 2. Search & Download Clip A
            url_a = self.search_video(query_a)
            path_a = None
            if url_a:
                path_a = self.download_video(url_a, f"scene_{scene_id}_a.mp4")
            
            # 3. Search & Download Clip B
            url_b = self.search_video(query_b)
            path_b = None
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

            # 5. Final Check
            if path_a and path_b:
                video_pairs.append((path_a, path_b))
                print(f"   ✅ Scene {scene_id} Ready (A + B).")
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
            "visual_2": "hacker typing computer"
        }
    ]
    
    results = manager.get_videos(test_script)
    print("🎥 Assets Downloaded:", results)